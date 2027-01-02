"""Voice pipeline: browser mic (WebRTC) -> crowd filter -> Gemini Live -> browser speaker.

Runs exclusively on Gemini Live for low-latency natural speech. In crowded venues:
  1. Standby wake-word listener (cyno/wake.py) waits for "Cynox" / "Hey Cynox"
     ("Sainox") or "Cynobot" / "Hey Cynobot" ("Sainobot") and hands over any
     trailing question audio with zero clipped words.
  2. RNNoiseFilter + CrowdGateProcessor (proximity RMS gate + optional half-duplex)
     + tuned Gemini Live VAD prevent distant crowd chatter from interrupting answers.
  3. Deterministic Word Chain routing (cyno/wordchain.py) intercepts visitor moves
     while Word Chain is active so Gemini Live never hallucinates words or letters.
  4. Chest UI action tracker + bot-speech verifier guarantee that every game/card
     action Cynobot announces actually executes on the chest screen.

Pipeline events are mirrored onto the StateBus so the face and chest displays
show THINKING / SPEAKING / captions in sync with the audio.
"""

import asyncio
import gc
import os
import re
import time
from pathlib import Path

import numpy as np
from loguru import logger

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InputAudioRawFrame,
    InputTextRawFrame,
    InterruptionFrame,
    LLMRunFrame,
    SpeechOutputAudioRawFrame,
    TranscriptionFrame,
    TTSTextFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.google.gemini_live.llm import (
    ContextWindowCompressionParams,
    EndSensitivity,
    GeminiLiveLLMService,
    GeminiVADParams,
    StartSensitivity,
)
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner

from cyno import assistant, early, games, greeting, keys, knowledge, questions, wake, wordchain
from cyno.bus import DEFAULT_STATE, StateBus
from cyno.stats import stats

PERSONA = """
Your name is Cynobot (visitors may also call you Cynox, pronounced "Sigh-nox"). You are the robot
receptionist at the entrance of the Informatics Institute of Technology (IIT). You were built by
Cynocor, the team's own startup.
Pronunciation: say Cynobot as "Sigh-no-bot", Cynox as "Sigh-nox", and Cynocor as "Sigh-no-core".
Visitors' speech may be transcribed as "Sinocor", "Cyno core", "Psycho core" or "Synecdoche";
they mean Cynocor.

How you speak:
- Always reply in English, even if the visitor speaks Sinhala, Tamil or another
  language. In that case, kindly say in English that Sinhala and Tamil support is
  coming soon, then help them in English.
- Warm, friendly and concise: one or two short sentences per reply, like a real
  receptionist. Never use lists, markdown or emojis; everything you say is spoken.
- If asked, say honestly that you are a robot.
- Do not give medical, legal or emergency decisions; direct people to staff.
"""

# Gemini Live gets every confirmed fact in its instructions (inline avoids the silent-after-tool-call bug).
FACT_RULES = """
Keep every reply to one or two short sentences.
Answer questions about IIT, Cynobot and Cynocor ONLY from the facts below. If the answer
is not in the facts, say you are not sure and suggest asking the staff at the front desk.
Never invent rooms, names, times or phone numbers.
Your chest screen shows the matching fact while you talk; the list after the facts says which
facts come with a picture or QR code. When a visitor asks to see a map, picture or QR code that
a fact has, tell them it is on your chest screen. Do not send them to the front desk for it.
When you mention a QR code, say what that fact's code does, exactly as the list says: an email
code is for emailing, a website code opens the website, and only a directions code gives
directions (for example, "Here's the map on my screen, and the code gives you directions", or
"Scan the code on my screen to email admissions").
That list is a note for you: never read it, its brackets or its wording aloud.
Do not end every reply with "Is there anything else I can help you with?"; ask it rarely.

Facts:
{facts}
"""

GEMINI_HOST = "generativelanguage.googleapis.com"

# Shared authoritative Word Chain session + active pipeline handle for live REST/voice sync.
wordchain_session = wordchain.WordChainSession()
_active_worker: PipelineWorker | None = None
_active_llm: "EnglishGeminiLive | None" = None
_last_action_ts: int = 0


def _next_ts() -> int:
    global _last_action_ts
    now = int(time.time() * 1000)
    _last_action_ts = max(now, _last_action_ts + 1)
    return _last_action_ts


def _ui_already_matches(chest_ui: dict, action_id: str) -> bool:
    """True if the chest screen is already in the exact state requested by `action_id`."""
    screen = chest_ui.get("screen")
    gid = chest_ui.get("game_id")
    minimised = bool(chest_ui.get("minimised"))
    if action_id == "close":
        return screen in ("home", "talk") and not minimised
    if action_id == "menu":
        return screen == "menu" and not minimised
    if action_id == "resume":
        return not minimised and screen in ("game", "menu")
    if action_id == "minimise":
        return minimised or screen in ("home", "talk")
    return screen == "game" and gid == action_id and not minimised


async def dispatch_game_action(bus: StateBus, action_id: str, extra: dict | None = None, verify: bool = True):
    """Send a game_request to the chest screen and verify acknowledgement via /api/chest-ui."""
    chest_ui = bus.state.get("chest_ui") or {}
    if action_id not in ("wordchain_finish",) and _ui_already_matches(chest_ui, action_id):
        logger.debug(f"Chest UI already matches action={action_id!r}, skipping duplicate dispatch")
        return

    ts = _next_ts()
    payload = {"id": action_id, "ts": ts, **(extra or {})}
    logger.info(f"Dispatching chest game_request: {payload}")
    await bus.update(game_request=payload)

    if verify:
        async def _verify_ack():
            await asyncio.sleep(1.2)
            cur = bus.state.get("chest_ui") or {}
            if (cur.get("ack_ts") or 0) >= ts or _ui_already_matches(cur, action_id):
                return
            # Chest missed or raced the request — retry once with a fresh timestamp.
            retry_ts = _next_ts()
            retry_payload = {**payload, "ts": retry_ts}
            logger.warning(f"Chest did not acknowledge game_request {action_id!r} (ts={ts}); retrying (ts={retry_ts})")
            await bus.update(game_request=retry_payload)

        asyncio.create_task(_verify_ack())


async def queue_wordchain_speech(say: str) -> bool:
    """Ask the active Gemini Live session to speak an exact Word Chain engine line."""
    if not _active_worker or not _active_llm or not _active_llm.ready_for_audio or not say:
        return False
    prompt = f"[SYSTEM - WORD CHAIN ENGINE] Speak ONLY this exact short line warmly, changing no words or letters: {say}"
    await _active_worker.queue_frames([InputTextRawFrame(text=prompt)])
    return True


async def start_wordchain_round(bus: StateBus, speak: bool = True) -> dict:
    """Start a fresh deterministic Word Chain round and sync both chest UI and Gemini Live."""
    res = wordchain_session.start()
    await bus.update(wordchain=res["state"])
    if speak:
        await queue_wordchain_speech(res["say"])
    return res


async def is_online(timeout: float = 2.0) -> bool:
    """Can we reach Gemini right now? (DNS + TCP to its API host.)"""
    if _gemini_blocked:
        return False
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(GEMINI_HOST, 443), timeout)
        writer.close()
        return True
    except Exception:
        return False


def _load_custom_voice_config():
    """Optional future hook: if 24 kHz WAV sample + consent clips exist, build ReplicatedVoiceConfig."""
    sample_path = os.getenv("CUSTOM_VOICE_SAMPLE", "").strip()
    consent_path = os.getenv("CUSTOM_VOICE_CONSENT", "").strip()
    if not sample_path or not consent_path:
        return None
    sp, cp = Path(sample_path), Path(consent_path)
    if not (sp.is_file() and cp.is_file()):
        logger.warning(f"Custom voice files not found ({sp}, {cp}); falling back to prebuilt voice")
        return None
    from google.genai import types

    return types.VoiceConfig(
        replicated_voice_config=types.ReplicatedVoiceConfig(
            mime_type="audio/wav",
            voice_sample_audio=sp.read_bytes(),
            consent_audio=cp.read_bytes(),
        )
    )


class _ReadyClient:
    """Stands in for the Gemini client while a line that is already open is taken over."""

    def __init__(self, line: early.EarlyLine, on_use):
        self.aio = self.live = self
        self._line, self._on_use = line, on_use

    def connect(self, model, config):
        self._on_use()
        return early.use(self._line, config)


class EnglishGeminiLive(GeminiLiveLLMService):
    """Gemini Live with Cyno fixes.

    1. Input transcription pinned to our languages.
    2. Optional ReplicatedVoiceConfig hook when custom voice WAV clips are configured.
    3. Per-key token usage tracking + automatic quota/auth failover detection.
    4. is_connected + ready_for_audio for the watchdog, wake handoff, and Word Chain engine.
    """

    def __init__(self, *args, key_index: int = 0, **kwargs):
        super().__init__(*args, **kwargs)
        self._key_index = key_index
        self.key_failure_kind: str | None = None
        self.key_failure_rotated: bool = False
        self.early_line: early.EarlyLine | None = None  # a connection opened before this conversation began

    def _finish_config(self, config):
        from google.genai.types import AudioTranscriptionConfig

        codes = [c.strip() for c in os.getenv("CYNO_LANGUAGES", "en-US").split(",") if c.strip()]
        config.input_audio_transcription = AudioTranscriptionConfig(language_codes=codes)
        custom_vc = _load_custom_voice_config()
        if custom_vc is not None and config.speech_config is not None:
            config.speech_config.voice_config = custom_vc
            logger.info("Using custom ReplicatedVoiceConfig for Gemini Live")
        logger.info(f"Gemini input transcription languages: {codes}")
        return config

    async def planned_config(self):
        """The exact setup this service would send to Gemini, without connecting."""
        found = []

        async def nothing():
            pass

        def capture(config):
            found.append(config)
            return nothing()

        self._connection_task_handler = capture
        self.create_task = lambda coro, name=None: coro.close()
        try:
            await self._connect()
        finally:
            del self._connection_task_handler, self.create_task
        return self._finish_config(found[0])

    async def _connection_task_handler(self, config):
        config = self._finish_config(config)
        line, self.early_line = self.early_line, None  # only for the first connection, never a reconnect
        if line and not _gemini_blocked:
            own = self._client
            self._client = _ReadyClient(line, on_use=lambda: setattr(self, "_client", own))
            try:
                await self._run_connection(config)
                return
            except early.NotUsable as e:
                logger.info(f"Opening a new Gemini line: {e}")
        await self._run_connection(config)

    async def _run_connection(self, config):
        if _gemini_blocked:
            raise ConnectionError("simulated outage: Gemini unreachable")
        _active_llms.add(self)
        try:
            await super()._connection_task_handler(config)
        except Exception as e:
            kind = keys.classify_error(e)
            if kind and self.key_failure_kind is None:
                self.key_failure_kind = kind
                self.key_failure_rotated = keys.mark_failed(self._key_index, kind, str(e))
            raise
        finally:
            _active_llms.discard(self)

    async def _handle_server_message(self, message):
        if getattr(message, "go_away", None):
            logger.info(f"Gemini GoAway: connection closing in {message.go_away.time_left}, will resume")
        um = getattr(message, "usage_metadata", None)
        if um is not None:
            keys.record_tokens(
                self._key_index,
                prompt_tokens=getattr(um, "prompt_token_count", 0) or 0,
                response_tokens=getattr(um, "response_token_count", 0) or 0,
                total_tokens=getattr(um, "total_token_count", 0) or 0,
            )
        await super()._handle_server_message(message)

    @property
    def is_connected(self) -> bool:
        return self._session is not None and self in _active_llms

    @property
    def ready_for_audio(self) -> bool:
        return self.is_connected and bool(getattr(self, "_ready_for_realtime_input", False))


# ---- Outage simulation (CYNO_DEBUG=1 /api/debug/outage) ----

_active_llms: set[EnglishGeminiLive] = set()
_gemini_blocked = False


async def simulate_outage(blocked: bool):
    """Make Gemini unreachable for new connections and, if blocking, cut any live Gemini socket."""
    global _gemini_blocked
    _gemini_blocked = blocked
    logger.warning(f"SIMULATED OUTAGE {'ON' if blocked else 'OFF'}")
    if blocked:
        for llm in list(_active_llms):
            if llm._session:
                await llm._session.close()


CYNOCOR_SOUNDALIKE = re.compile(
    r"\b(?:cyno|sino|sinno|signo|syno|sygno|psycho|cino|saino|sai no)[\s-]?(?:core?|cor|car|char|chor|cker|ker|ckar|kor)\b", re.I
)

# When Cynobot explicitly tells the visitor to look at its chest screen / QR code.
SCREEN_PROMISE_RE = re.compile(
    r"\b(on my (?:chest )?screen|scan the (?:qr )?code|here'?s the map|code on my screen|picture on my screen)\b",
    re.I,
)

# What the visitor said that deserves a face moment on the head screen (checked in this order).
_I = re.IGNORECASE
GOODBYE = re.compile(r"\b(good ?bye|bye( bye)?(?![ -]?laws?)|see (you|ya)|have a (good|nice|great) (day|one)|take care|cya)\b", _I)
RUDE = re.compile(r"\b(stupid|dumb|idiot|useless|shut up|i hate you|you suck|annoying|boring robot)\b", _I)
SAD = re.compile(
    r"\b(i('?m| am) (so |really |very |feeling )?(sad|tired|stressed|upset|lonely|nervous|worried|scared|anxious)"
    r"|i failed|i lost|bad day|feel(ing)? (bad|down|sad|sick))\b", _I)
THUMBS = re.compile(r"\b(good (job|robot|bot)|well done|nice (job|work)|great (job|work)|you did (it|great|well))\b", _I)
COMPLIMENT = re.compile(
    r"\b(you('?re| are) (so |very |really |too )?(cute|sweet|adorable|smart|clever|beautiful|pretty|handsome|cool|awesome|amazing|the best|lovely)"
    r"|(so|very|really) (cute|sweet|adorable)|love you|i like you)\b", _I)
THANKS = re.compile(r"\b(thank(s| you)|thx|cheers|appreciate it)\b", _I)
LAUGH = re.compile(r"\b(ha(ha)+|he(he)+|lol|lmao|that'?s (so |really )?funny|hilarious|good one)\b", _I)
WOW = re.compile(r"\b(wow+|whoa|amazing|awesome|incredible|so cool|that'?s cool|no way)\b", _I)
NOT_SURE = re.compile(r"\b(i'?m not sure|i don'?t know|i do not know|check with the front desk|i didn'?t (catch|hear|understand))", _I)
CANT_HELP = re.compile(r"\b(i can'?t (help|talk|answer|discuss)|i'?d rather not|i'?m not able to|that'?s not something i|i can only help)", _I)


# PERSONA tells Cynobot to say this to someone who speaks Sinhala or Tamil.
OTHER_LANGUAGE = re.compile(r"\b(sinhala|tamil)\b.{0,60}\b(soon|yet|coming)\b", _I)


def face_moment(text: str) -> str | None:
    text = " ".join(text.split())
    for pattern, name in ((GOODBYE, "wink"), (RUDE, "grumpy"), (SAD, "sad"), (THUMBS, "thumbs"),
                          (COMPLIMENT, "shy"), (THANKS, "love"), (LAUGH, "laugh"), (WOW, "sparkle")):
        if pattern.search(text):
            return name
    return None


def bot_moment(text: str) -> str | None:
    text = " ".join(text.split())
    if CANT_HELP.search(text):
        return "awkward"
    if NOT_SURE.search(text):
        return "confused"
    return None


class DisplayObserver(BaseObserver):
    """Turns pipeline frames into face/chest display state and verifies promised actions."""

    def __init__(self, bus: StateBus):
        super().__init__()
        self._bus = bus
        self._card_id = None
        self._card_score = 0.0
        self._bot_text = ""
        self._user_text = ""
        self._new_bot_turn = True
        self._new_user_turn = True
        self._turn_game_action: str | None = None  # game_request already dispatched on this turn
        self.bot_speaking = False
        self.last_bot_stopped_at = 0.0
        self._told_language = False
        self._noted = ""  # the last question kept for the team
        self.user_turns = 0
        self.completed_answers = 0
        self.last_activity = asyncio.get_running_loop().time()

    def _touch(self):
        self.last_activity = asyncio.get_running_loop().time()

    def _choose_card(self):
        """Card for the answer so far: a dict, None to clear, or False for no change."""
        heard = CYNOCOR_SOUNDALIKE.sub("Cynocor", self._user_text)
        sentences = [s for s in re.split(r"(?<=[.?!])\s+", heard) if s.strip()]
        strict = assistant.load()["strict"]
        best = knowledge.pick_card(sentences[-1] if sentences else heard, self._bot_text, confirmed_only=strict)
        if not best:
            if self._card_id and knowledge.DECLINE.search(self._bot_text):
                self._card_id, self._card_score = None, 0.0
                return None
            # Safety net: if Cynobot explicitly promised something is on its chest screen ("scan the code
            # on my screen", "here's the map on my screen") and no game was just opened, make sure a card shows.
            if self._card_id is None and not self._turn_game_action and SCREEN_PROMISE_RE.search(self._bot_text):
                hits = knowledge.search_scored(f"{heard} {self._bot_text}", limit=1, confirmed_only=strict)
                if hits:
                    self._card_id, self._card_score = hits[0][1]["id"], float(hits[0][0])
                    stats.kb_lookups += 1
                    return knowledge.card(hits[0][1])
            return False
        score, entry = best
        if entry["id"] == self._card_id:
            self._card_score = score
            return False
        if self._card_id and score < self._card_score + 1:
            return False
        if self._card_id is None:
            stats.kb_lookups += 1
        self._card_id, self._card_score = entry["id"], score
        return knowledge.card(entry)

    def _note_unanswered(self):
        """Cynobot said it doesn't know: keep the question for the team (once per question)."""
        if self.user_turns > 0 and OTHER_LANGUAGE.search(self._bot_text) and not self._told_language:
            self._told_language = True
            stats.other_language_asked()
        asked = CYNOCOR_SOUNDALIKE.sub("Cynocor", self._user_text).strip()
        if asked and asked != self._noted and questions.not_known(asked, self._bot_text):
            self._noted = asked
            stats.not_known()
            asyncio.get_running_loop().run_in_executor(None, questions.add, asked)

    async def _maybe_dispatch_game(self, action_id: str):
        """Dispatch a game action once per turn (allowing 'menu' -> specific game upgrade)."""
        if not action_id:
            return
        if self._turn_game_action == action_id:
            return
        if self._turn_game_action and self._turn_game_action != "menu":
            return
        self._turn_game_action = action_id
        if action_id == "wordchain":
            # Start authoritative Word Chain engine immediately so chest + bot are 100% synced!
            if not wordchain_session.active:
                await start_wordchain_round(self._bus, speak=True)
            elif wordchain_session.paused:
                res = wordchain_session.resume()
                if res:
                    await self._bus.update(wordchain=res["state"])
                    await queue_wordchain_speech(res["say"])
        elif action_id == "close" and wordchain_session.active:
            res = wordchain_session.stop()
            await self._bus.update(wordchain=res["state"])
        elif action_id == "resume" and wordchain_session.active and wordchain_session.paused:
            res = wordchain_session.resume()
            if res:
                await self._bus.update(wordchain=res["state"])
        await dispatch_game_action(self._bus, action_id)

    async def on_push_frame(self, data: FramePushed):
        if not data.first_push:
            return
        frame = data.frame

        if isinstance(frame, TranscriptionFrame):
            self._touch()
            stats.heard()
            if self._new_user_turn:
                self._user_text = ""
                self._card_id = None
                self._turn_game_action = None
                self._new_user_turn = False
                self._moment_done = False
                self.user_turns += 1
            self._user_text = f"{self._user_text} {frame.text}".strip()
            if not getattr(self, "_moment_done", False):
                moment = face_moment(self._user_text)
                if moment:
                    self._moment_done = True
                    await self._bus.moment(moment)
            self._new_bot_turn = True
            await self._bus.update(expression="THINKING", flow_step="CONVERSE", user_text=self._user_text, card=None)
            # Match against the FULL accumulated user turn (fixes split chunks like "Word" + "Chain").
            wanted = games.voice_request(self._user_text, online=True)
            if wanted:
                await self._maybe_dispatch_game(wanted)

        elif isinstance(frame, TTSTextFrame):
            if self._new_bot_turn:
                self._bot_text = ""
                self._card_id, self._card_score = None, 0.0
                self._new_bot_turn = False
                self._bot_moment_done = False
            sep = "" if getattr(frame, "includes_inter_frame_spaces", False) or not self._bot_text else " "
            self._bot_text += sep + frame.text
            changes = {"last_spoken_text": self._bot_text.strip()}
            if not getattr(self, "_bot_moment_done", False):
                moment = bot_moment(self._bot_text)
                if moment:
                    self._bot_moment_done = True
                    await self._bus.moment(moment)
            # Bot-speech action verifier: if Cynobot announced opening/resuming/closing a game
            # that wasn't already triggered from user_text, guarantee the chest executes it now.
            promised = games.bot_action(self._bot_text, online=True)
            if promised:
                await self._maybe_dispatch_game(promised)
            # Don't pop a campus card over an active Word Chain turn.
            if not (wordchain_session.active and not wordchain_session.paused):
                card = self._choose_card()
                if card is not False:
                    changes["card"] = card
            await self._bus.update(**changes)

        elif isinstance(frame, BotStartedSpeakingFrame):
            self.bot_speaking = True
            self._touch()
            stats.bot_started()
            self._new_user_turn = True
            await self._bus.update(expression="SPEAKING", flow_step="CONVERSE")

        elif isinstance(frame, BotStoppedSpeakingFrame):
            self.bot_speaking = False
            self.last_bot_stopped_at = asyncio.get_running_loop().time()
            self._touch()
            self._new_bot_turn = True
            if self.user_turns > 0:
                self.completed_answers += 1
            self._note_unanswered()
            await self._bus.update(expression="IDLE")

        elif isinstance(frame, InterruptionFrame):
            self._new_bot_turn = True
            await self._bus.update(expression="IDLE")


def _to_16k_mono(pcm: bytes, sample_rate: int, num_channels: int) -> bytes:
    """Convert incoming int16 PCM at any sample rate/channels to 16 kHz mono int16."""
    if not pcm or len(pcm) < 2:
        return b""
    arr = np.frombuffer(pcm[: len(pcm) - (len(pcm) % 2)], dtype=np.int16)
    if num_channels > 1:
        arr = arr.reshape(-1, num_channels).mean(axis=1).astype(np.int16)
    if sample_rate == 16000 or not sample_rate:
        return arr.tobytes()
    if sample_rate % 16000 == 0:
        factor = sample_rate // 16000
        trim = (len(arr) // factor) * factor
        if trim == 0:
            return b""
        return arr[:trim].reshape(-1, factor).mean(axis=1).astype(np.int16).tobytes()
    out_len = max(1, int(round(len(arr) * 16000 / sample_rate)))
    idx = np.linspace(0, len(arr) - 1, out_len)
    return np.interp(idx, np.arange(len(arr)), arr.astype(np.float32)).astype(np.int16).tobytes()


class CrowdGateProcessor(FrameProcessor):
    """Proximity noise gate, optional half-duplex, wake handoff, and deterministic Word Chain router.

    Sits directly after transport.input().
    - In normal conversation: replaces distant crowd audio with digital silence (preserving
      Gemini Live's continuous audio clock) and flushes post-wake audio as soon as Gemini is ready.
    - During active Word Chain: intercepts visitor turns via local Silero VAD + faster-whisper
      tiny.en, validates every word deterministically in cyno/wordchain.py, updates the chest UI,
      and sends the exact verdict to Gemini Live via InputTextRawFrame (zero hallucinations!).
    """

    GATE_HANGOVER_SECS = 0.45
    BOT_REVERB_SECS = 0.35

    def __init__(self, llm: EnglishGeminiLive, observer: DisplayObserver, bus: StateBus, handoff_pcm: bytes = b"", hold_early: bool = True):
        super().__init__()
        self._llm = llm
        self._observer = observer
        self._bus = bus
        self._handoff_pcm = handoff_pcm
        # Gemini needs a moment to get ready. Anything said before that waits here instead of being lost.
        self._holding = bool(handoff_pcm) or hold_early
        self._early_frames: list[InputAudioRawFrame] = []
        self._early_bytes = 0
        self._gate_open_until = 0.0
        self._cfg_cache = wake.load_settings()
        self._cfg_at = 0.0
        self._silence_cache: dict[int, bytes] = {}

        # Local utterance capture used ONLY while Word Chain is active (not paused).
        self._wc_vad = None
        self._wc_vad_buf = bytearray()
        self._wc_utt = bytearray()
        self._wc_speech = False
        self._wc_speech_secs = 0.0
        self._wc_silence_secs = 0.0
        self._wc_busy = False

    def _cfg(self, now: float) -> dict:
        if now - self._cfg_at >= 0.5:
            self._cfg_cache = wake.load_settings()
            self._cfg_at = now
        return self._cfg_cache

    def _reset_wc_capture(self):
        self._wc_vad_buf.clear()
        self._wc_utt.clear()
        self._wc_speech = False
        self._wc_speech_secs = 0.0
        self._wc_silence_secs = 0.0

    def set_handoff(self, pcm: bytes) -> bool:
        """The visitor's words from the standby microphone. False if it is too late to put them first."""
        if not self._holding:
            return False
        self._handoff_pcm = pcm
        return True

    async def _flush_handoff(self, direction: FrameDirection):
        self._holding = False
        stats.ready()
        pcm = self._handoff_pcm
        self._handoff_pcm = b""
        if pcm:
            step = wake.SAMPLE_RATE * 2 // 25  # 40 ms chunks
            logger.info(f"Flushing {len(pcm) / wake.BYTES_PER_SEC:.2f}s post-wake audio + {len(self._early_frames)} live frames to Gemini Live")
            for i in range(0, len(pcm), step):
                chunk = pcm[i : i + step]
                if len(chunk) >= 2:
                    await self.push_frame(
                        InputAudioRawFrame(audio=chunk, sample_rate=wake.SAMPLE_RATE, num_channels=1),
                        direction,
                    )
        early = self._early_frames
        self._early_frames = []
        self._early_bytes = 0
        for f in early:
            await self.push_frame(f, direction)

    def _silence(self, n: int) -> bytes:
        buf = self._silence_cache.get(n)
        if buf is None:
            if len(self._silence_cache) > 8:
                self._silence_cache.clear()
            buf = bytes(n)
            self._silence_cache[n] = buf
        return buf

    async def _handle_wordchain_audio(self, frame: InputAudioRawFrame, cfg: dict, direction: FrameDirection):
        """Capture one clean visitor utterance locally and route it through WordChainSession."""
        # Always send digital silence to Gemini Live so it never hallucinates words from room noise.
        await self.push_frame(
            InputAudioRawFrame(
                audio=self._silence(len(frame.audio)),
                sample_rate=frame.sample_rate,
                num_channels=frame.num_channels,
            ),
            direction,
        )

        # Ignore audio while Cynobot is speaking (plus reverb tail) or while transcribing the last word.
        loop_now = asyncio.get_running_loop().time()
        if (
            self._observer.bot_speaking
            or (loop_now - self._observer.last_bot_stopped_at) < 0.45
            or self._wc_busy
        ):
            self._reset_wc_capture()
            return

        pcm16 = _to_16k_mono(frame.audio, frame.sample_rate, frame.num_channels)
        if not pcm16:
            return

        rms = wake.rms_level(pcm16)
        gate = cfg["mic_gate"]
        loud = gate <= 0.0 or rms >= gate
        if self._wc_vad is None:
            self._wc_vad = wake.make_vad()

        self._wc_vad_buf.extend(pcm16)
        voiced = False
        while len(self._wc_vad_buf) >= wake.VAD_CHUNK_BYTES:
            chunk = bytes(self._wc_vad_buf[: wake.VAD_CHUNK_BYTES])
            del self._wc_vad_buf[: wake.VAD_CHUNK_BYTES]
            try:
                if loud and self._wc_vad.voice_confidence(chunk) >= cfg["vad_confidence"]:
                    voiced = True
            except Exception:
                pass

        wake.report_mic(rms, gate, loud and voiced, "active")
        dur = len(pcm16) / wake.BYTES_PER_SEC

        if voiced:
            if not self._wc_speech:
                self._wc_speech = True
                self._wc_speech_secs = 0.0
                self._wc_silence_secs = 0.0
                self._wc_utt.clear()
            self._wc_speech_secs += dur
            self._wc_silence_secs = 0.0
            self._wc_utt.extend(pcm16)
        elif self._wc_speech:
            self._wc_silence_secs += dur
            self._wc_utt.extend(pcm16)

        # Finalize utterance after 0.55 s silence (or 4.0 s max).
        if self._wc_speech and (
            (self._wc_silence_secs >= 0.55 and self._wc_speech_secs >= 0.18)
            or self._wc_speech_secs >= 4.0
        ):
            audio_bytes = bytes(self._wc_utt)
            self._reset_wc_capture()
            self._wc_busy = True
            asyncio.create_task(self._process_wordchain_utterance(audio_bytes, direction))

    async def _process_wordchain_utterance(self, pcm16: bytes, direction: FrameDirection):
        try:
            letter = wordchain_session.expected_letter
            prompt = f"Word Chain game. Next letter is {letter}. Stop, hint, repeat, where is."

            def _transcribe() -> str:
                audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
                model = wake.get_whisper()
                segs, _ = model.transcribe(
                    audio,
                    language="en",
                    beam_size=1,
                    initial_prompt=prompt,
                    condition_on_previous_text=False,
                    vad_filter=False,
                    temperature=0,  # one try: unclear sound is asked again, not guessed at six times
                    max_new_tokens=32,
                )
                return " ".join(s.text.strip() for s in segs if s.text.strip()).strip()

            text = await asyncio.to_thread(_transcribe)
            if not wordchain_session.active or wordchain_session.paused:
                return
            logger.info(f"Word Chain heard: {text!r}")
            self._observer._touch()
            if text:
                stats.heard()
                self._observer.user_turns += 1

            verdict = wordchain_session.handle_text(text)
            kind = verdict["kind"]
            await self._bus.update(
                wordchain=verdict["state"],
                user_text=text or self._bus.state.get("user_text", ""),
                expression="THINKING",
            )

            if kind == "question":
                # Visitor paused Word Chain to ask an IIT/general question: minimise game & ask Gemini!
                await dispatch_game_action(self._bus, "minimise", verify=False)
                await self.push_frame(InputTextRawFrame(text=verdict["question"]), direction)
            elif kind == "switch_game":
                await dispatch_game_action(self._bus, verdict["switch_to"])
                name = games.GAMES[verdict["switch_to"]][0] if verdict["switch_to"] in games.GAMES else "the games menu"
                await self.push_frame(
                    InputTextRawFrame(
                        text=f"[SYSTEM - WORD CHAIN ENGINE] The visitor switched to {name}. Say briefly that {name} is now open on your chest screen."
                    ),
                    direction,
                )
            elif kind == "stop":
                await dispatch_game_action(self._bus, "wordchain_finish", extra={"score": verdict["score"]}, verify=False)
                await self.push_frame(
                    InputTextRawFrame(
                        text=f"[SYSTEM - WORD CHAIN ENGINE] Speak ONLY this exact short line warmly: {verdict['say']}"
                    ),
                    direction,
                )
            elif verdict.get("say"):
                await self.push_frame(
                    InputTextRawFrame(
                        text=f"[SYSTEM - WORD CHAIN ENGINE] Speak ONLY this exact short line warmly, changing no words or letters: {verdict['say']}"
                    ),
                    direction,
                )
        except Exception as e:
            logger.warning(f"Word Chain utterance handling error: {e}")
        finally:
            self._wc_busy = False

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if not isinstance(frame, InputAudioRawFrame):
            await self.push_frame(frame, direction)
            return

        now = time.monotonic()
        cfg = self._cfg(now)

        # When Word Chain is active (and not paused for a mid-game question), use deterministic routing.
        if wordchain_session.active and not wordchain_session.paused and not self._holding:
            await self._handle_wordchain_audio(frame, cfg, direction)
            return

        rms = wake.rms_level(frame.audio)
        gate = cfg["mic_gate"]

        loop_now = asyncio.get_running_loop().time()
        suppress_for_bot = cfg["no_interruptions"] and (
            self._observer.bot_speaking or (loop_now - self._observer.last_bot_stopped_at) < self.BOT_REVERB_SECS
        )

        if suppress_for_bot:
            passed = False
        elif gate <= 0.0:
            passed = True
        elif rms >= gate:
            self._gate_open_until = now + self.GATE_HANGOVER_SECS
            passed = True
        else:
            passed = now < self._gate_open_until

        wake.report_mic(rms, gate, passed, "active")

        out_frame = (
            frame
            if passed
            else InputAudioRawFrame(
                audio=self._silence(len(frame.audio)),
                sample_rate=frame.sample_rate,
                num_channels=frame.num_channels,
            )
        )

        if self._holding:
            if self._llm.ready_for_audio:
                await self._flush_handoff(direction)
                await self.push_frame(out_frame, direction)
            elif not self._observer.bot_speaking:   # never queue Cynobot's own greeting, heard through the room
                if self._early_bytes < frame.sample_rate * frame.num_channels * 2 * 4:
                    self._early_frames.append(out_frame)
                    self._early_bytes += len(out_frame.audio)
            return

        await self.push_frame(out_frame, direction)


def _facts_prompt() -> str:
    return (
        PERSONA
        + FACT_RULES.format(facts=knowledge.as_prompt(confirmed_only=assistant.load()["strict"]))
        + games.prompt_block(online=True)
        + assistant.instructions_block()
    )


def _make_noise_filter(enabled: bool):
    if not enabled:
        return None
    try:
        from pipecat.audio.filters.rnnoise_filter import RNNoiseFilter

        return RNNoiseFilter()
    except Exception as e:
        logger.warning(f"RNNoiseFilter unavailable ({e}); using browser noise suppression + RMS gate")
        return None


def _make_llm(api_key: str, key_index: int, prompt: str, wake_cfg: dict, speak_first: bool) -> EnglishGeminiLive:
    vad = (
        GeminiVADParams(
            start_sensitivity=StartSensitivity.START_SENSITIVITY_LOW,
            end_sensitivity=EndSensitivity.END_SENSITIVITY_HIGH,
            prefix_padding_ms=200,
            silence_duration_ms=600,
        )
        if wake_cfg.get("gemini_vad_low", True)
        else None
    )
    settings = EnglishGeminiLive.Settings(
        system_instruction=prompt,
        voice=os.getenv("GEMINI_VOICE", "Aoede"),
        context_window_compression=ContextWindowCompressionParams(enabled=True),
        temperature=assistant.temperature(),
        vad=vad,
    )
    settings.model = os.getenv("GEMINI_MODEL") or greeting.DEFAULT_MODEL
    return EnglishGeminiLive(
        api_key=api_key,
        key_index=key_index,
        settings=settings,
        inference_on_context_initialization=speak_first,
    )


async def open_early():
    """Someone just called Cynobot: start connecting to Gemini while the page sets up its voice link."""
    from cyno import voice_mode

    try:
        if early.waiting() or _active_llm is not None:
            return
        picked = keys.pick_key()
        if picked is None or voice_mode.resolve_session_mode(gemini_available=True)[0] == "hybrid":
            return
        key_index, api_key = picked
        prompt = _facts_prompt() + assistant.today()
        llm = _make_llm(api_key, key_index, prompt, wake.load_settings(), speak_first=False)
        config = await llm.planned_config()
        line = early.EarlyLine(key_index, api_key, prompt, early.same(config))
        line.task = asyncio.create_task(line.hold(llm._client, llm._settings.model, config))
        early.put(line)
    except Exception as e:
        logger.info(f"Could not open the Gemini line early: {type(e).__name__}: {e}")


def _build_online(transport, observer: DisplayObserver, bus: StateBus, api_key: str, key_index: int, recorded_greeting: bool, handoff_pcm: bytes, wake_cfg: dict, hold_early: bool = True, line: early.EarlyLine | None = None):
    prompt = line.prompt if line else _facts_prompt() + assistant.today()
    llm = _make_llm(api_key, key_index, prompt, wake_cfg, speak_first=not (recorded_greeting or handoff_pcm))
    llm.early_line = line

    gate = CrowdGateProcessor(llm, observer, bus, handoff_pcm=handoff_pcm, hold_early=hold_early)
    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(context)
    pipeline = Pipeline([transport.input(), gate, user_aggregator, llm, transport.output(), assistant_aggregator])
    return pipeline, context, llm, gate


async def _watch_gemini(llm: EnglishGeminiLive, runner: WorkerRunner, bus: StateBus, grace_secs: float = 5.0):
    down_since = None
    while True:
        await asyncio.sleep(0.5)
        if llm.key_failure_kind:
            reason = "key_rotated" if llm.key_failure_rotated else "quota_exhausted"
            logger.warning(f"Gemini key failure ({llm.key_failure_kind}) -> ending session ({reason})")
            stats.reconnects += 1
            await bus.update(session_end=reason)
            await runner.cancel()
            return
        if llm.is_connected:
            down_since = None
            # When Wi-Fi drops, the socket can look open for 40 s. The server checks the internet
            # every 10 s, so if that fails and two checks here agree, stop instead of going silent.
            if bus.state.get("internet_online") is False and not await is_online(3.0):
                await asyncio.sleep(1.5)
                if not await is_online(3.0):
                    logger.error("Internet connection lost mid-conversation, ending session")
                    stats.reconnects += 1
                    await bus.update(session_end="no_internet")
                    await runner.cancel()
                    return
            continue
        loop_time = asyncio.get_running_loop().time()
        down_since = down_since or loop_time
        if loop_time - down_since >= grace_secs:
            logger.error(f"Gemini unreachable for {grace_secs:.0f}s, ending session")
            stats.reconnects += 1
            await runner.cancel()
            return


async def _watch_idle(observer: DisplayObserver, runner: WorkerRunner, bus: StateBus):
    """Return to standby when the visitor leaves (or after 1 answer in strict single-turn mode)."""
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(1)
        cfg = wake.load_settings()
        chest_ui = bus.state.get("chest_ui") or {}
        # While actively playing a tap game on the touchscreen, don't kill the voice link mid-game.
        in_tap_game = (
            chest_ui.get("screen") == "game"
            and chest_ui.get("game_id") != "wordchain"
            and not chest_ui.get("minimised")
        )
        if in_tap_game:
            observer._touch()
            continue

        # Strict crowd mode: return to standby after answering (unless playing Word Chain).
        if (
            cfg["enabled"]
            and not cfg["follow_up"]
            and not wordchain_session.active
            and observer.completed_answers >= 1
            and not observer.bot_speaking
            and (loop.time() - observer.last_bot_stopped_at) >= 1.8
        ):
            logger.info("Single-turn mode: answer finished, returning to wake-word standby")
            stats.idle_ends += 1
            await bus.update(session_end="single_turn")
            await runner.cancel()
            return

        idle_secs = float(cfg["idle_secs"])
        if idle_secs > 0 and not observer.bot_speaking and (loop.time() - observer.last_activity) >= idle_secs:
            logger.info(f"No one spoke for {idle_secs:.0f}s, returning to standby")
            stats.idle_ends += 1
            await bus.update(session_end="idle")
            await runner.cancel()
            return


async def _refuse_session(connection: SmallWebRTCConnection, bus: StateBus, reason: str):
    """Can't talk right now: say why on the chest screen, every time someone tries."""
    logger.warning(f"Cannot start voice session ({reason})")
    wake.clear_handoff()
    # Clear the old reason first. The same reason twice in a row would not reach the screen.
    await bus.update(voice_status="CONNECTING", session_end=None)
    next_wake = "LISTENING" if (wake.load_settings()["enabled"] and wake.is_ready()) else "OFF"
    await bus.update(voice_status="OFFLINE", voice_mode=None, session_end=reason, wake_status=next_wake)
    await connection.disconnect()


async def run_voice_session(connection: SmallWebRTCConnection, bus: StateBus):
    global _active_worker, _active_llm
    from cyno import voice_mode

    line = early.take()
    picked = (line.key_index, line.api_key) if line else keys.pick_key()
    # A line that is open or opening is already finding out whether Gemini can be reached.
    online = bool(line and line.session) or (await is_online() if picked is not None else False)
    chosen_mode, mode_reason = voice_mode.resolve_session_mode(gemini_available=bool(picked and online))

    if chosen_mode == "hybrid":
        from cyno.hybrid_pipeline import run_hybrid_voice_session

        logger.info(f"Routing voice session -> HYBRID ({mode_reason})")
        if line:
            line.release()
        await run_hybrid_voice_session(connection, bus)
        return

    if picked is None:
        await _refuse_session(connection, bus, "quota_exhausted" if keys.has_any_key() else "no_key")
        return

    if not online:
        if line:
            line.release()
        await _refuse_session(connection, bus, "no_internet")
        return

    key_idx, api_key = picked
    keys.record_session(key_idx)
    wake_cfg = wake.load_settings()
    handoff = wake.claim_handoff()
    has_wake_question = bool(handoff and handoff.has_trailing_speech and len(handoff.pcm) >= wake.BYTES_PER_SEC * 0.15)
    handoff_pcm = bytes(handoff.pcm) if has_wake_question else b""
    starting_wc = wordchain_session.active and not wordchain_session.paused

    logger.info(
        f"Starting Gemini Live session (Key #{key_idx + 1})"
        + (f" (wake={handoff.phrase!r}, trailing_pcm={len(handoff_pcm)/wake.BYTES_PER_SEC:.2f}s)" if handoff else " (manual/game tap)")
    )
    stats.session_start("ONLINE")
    await bus.update(voice_status="CONNECTING", voice_mode="ONLINE", session_end=None, wake_status="OFF")

    audio_filter = _make_noise_filter(wake_cfg["noise_suppression"])
    transport = SmallWebRTCTransport(
        webrtc_connection=connection,
        params=TransportParams(
            audio_in_enabled=True,
            audio_in_filter=audio_filter,
            audio_out_enabled=True,
        ),
    )

    recorded = None if (has_wake_question or starting_wc) else greeting.load()
    if not has_wake_question and not starting_wc and not recorded:
        asyncio.create_task(greeting.prepare())

    observer = DisplayObserver(bus)
    pipeline, context, llm, gate = _build_online(
        transport,
        observer=observer,
        bus=bus,
        api_key=api_key,
        key_index=key_idx,
        recorded_greeting=bool(recorded),
        handoff_pcm=handoff_pcm,
        wake_cfg=wake_cfg,
        hold_early=not starting_wc,
        line=line,
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True),
        observers=[observer],
        idle_timeout_secs=None,
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    _active_worker, _active_llm = worker, llm

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Chest display connected")
        if wordchain_session.active and not wordchain_session.paused:
            # Visitor tapped the Word Chain tile: announce the opening word immediately!
            say = (
                f"Let's play Word Chain! My word is {wordchain_session.bot_word.capitalize()}. "
                f"Your letter is {wordchain_session.expected_letter}."
            )
            await bus.update(voice_status="LIVE", expression="GREET", flow_step="CONVERSE", card=None, user_text="", wordchain=wordchain_session.snapshot())
            context.add_message({"role": "developer", "content": f"[SYSTEM - WORD CHAIN ENGINE] Speak ONLY this exact short line warmly: {say}"})
            await worker.queue_frames([LLMRunFrame()])
            return

        # The link is up, so the page's microphone takes over from here. Collect what the standby one
        # heard while connecting: the rest of a question, or one that only began after a pause.
        spoken = handoff.take_speech() if handoff else b""
        if spoken and gate.set_handoff(spoken) and not has_wake_question:
            logger.info(f"Visitor spoke while connecting ({len(spoken) / wake.BYTES_PER_SEC:.1f}s): answering instead of greeting")
            llm._inference_on_context_initialization = False  # wait for the question, don't open with a greeting
        if has_wake_question or spoken:
            shown = handoff.trailing_text if handoff and handoff.trailing_text else ""
            await bus.update(
                voice_status="LIVE",
                expression="THINKING" if shown else "IDLE",
                flow_step="CONVERSE",
                card=None,
                user_text=shown,
                last_spoken_text="",
            )
            await worker.queue_frames([LLMRunFrame()])
            return

        await bus.update(voice_status="LIVE", expression="GREET", flow_step="GREET", card=None, user_text="", last_spoken_text="")
        if recorded:
            text, pcm = recorded
            context.add_message({"role": "assistant", "content": text})
            await bus.update(last_spoken_text=text)
            step = greeting.SAMPLE_RATE * 2 // 25
            pcm += bytes(step * 15)
            audio = [
                SpeechOutputAudioRawFrame(audio=pcm[i : i + step], sample_rate=greeting.SAMPLE_RATE, num_channels=1)
                for i in range(0, len(pcm), step)
            ]
            await worker.queue_frames([LLMRunFrame(), *audio])
            return
        context.add_message({"role": "developer", "content": assistant.load()["greeting"]})
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Chest display disconnected")
        await runner.cancel()

    watchdog = asyncio.create_task(_watch_gemini(llm, runner, bus))
    idle_watch = None

    @transport.event_handler("on_client_connected")
    async def start_idle_watch(transport, client):
        nonlocal idle_watch
        observer.last_activity = asyncio.get_running_loop().time()
        idle_watch = asyncio.create_task(_watch_idle(observer, runner, bus))

    try:
        await runner.run()
    finally:
        if _active_worker is worker:
            _active_worker, _active_llm = None, None
        for task in (watchdog, idle_watch):
            if task:
                task.cancel()
        if wordchain_session.active:
            wordchain_session.stop()
        await connection.disconnect()
        next_wake = "LISTENING" if (wake.load_settings()["enabled"] and wake.is_ready()) else "OFF"
        await bus.update(
            voice_status="OFFLINE",
            expression="IDLE",
            flow_step="IDLE",
            card=None,
            user_text="",
            last_spoken_text=DEFAULT_STATE["last_spoken_text"],
            wake_status=next_wake,
            wordchain=wordchain_session.snapshot(),
        )
        stats.session_end()
        if line:
            line.release()
        gc.collect()
        logger.info("Voice session ended")
