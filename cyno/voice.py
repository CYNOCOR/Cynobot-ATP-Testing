"""Voice pipeline: browser mic (WebRTC) -> crowd filter -> Gemini Live -> browser speaker.

Runs exclusively on Gemini Live for low-latency natural speech. In crowded venues:
  1. Standby wake-word listener (cyno/wake.py) waits for "Cynox" / "Hey Cynox"
     ("Sainox") or "Cynobot" / "Hey Cynobot" ("Sainobot") and hands over any
     trailing question audio with zero clipped words.
  2. RNNoiseFilter + CrowdGateProcessor (proximity RMS gate + optional half-duplex)
     + tuned Gemini Live VAD prevent distant crowd chatter from interrupting answers.

Pipeline events are mirrored onto the StateBus so the face and chest displays
show THINKING / SPEAKING / captions in sync with the audio.
"""

import asyncio
import os
import re
import time

from loguru import logger

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InputAudioRawFrame,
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

from cyno import assistant, greeting, knowledge, wake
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


class EnglishGeminiLive(GeminiLiveLLMService):
    """Gemini Live with Cyno fixes.

    1. Input transcription pinned to our languages. Pipecat leaves it on
       auto-detect, which turned an English demo into Sinhala captions.
       CYNO_LANGUAGES (BCP-47, comma separated) is the hint list; add "si-LK"
       when Sinhala support is turned on.
    2. is_connected + ready_for_audio for the session watchdog and zero-delay
       wake-word audio handoff.
    """

    async def _connection_task_handler(self, config):
        from google.genai.types import AudioTranscriptionConfig

        codes = [c.strip() for c in os.getenv("CYNO_LANGUAGES", "en-US").split(",") if c.strip()]
        config.input_audio_transcription = AudioTranscriptionConfig(language_codes=codes)
        logger.info(f"Gemini input transcription languages: {codes}")
        if _gemini_blocked:
            raise ConnectionError("simulated outage: Gemini unreachable")
        _active_llms.add(self)
        try:
            await super()._connection_task_handler(config)
        finally:
            _active_llms.discard(self)

    async def _handle_server_message(self, message):
        # Google closes each connection after ~10 min and warns first; Pipecat then
        # reconnects with its saved resumption handle. Logged so long runs can be checked.
        if getattr(message, "go_away", None):
            logger.info(f"Gemini GoAway: connection closing in {message.go_away.time_left}, will resume")
        await super()._handle_server_message(message)

    @property
    def is_connected(self) -> bool:
        return self._session is not None and self in _active_llms

    @property
    def ready_for_audio(self) -> bool:
        return self.is_connected and bool(getattr(self, "_ready_for_realtime_input", False))


# ---- Outage simulation (CYNO_DEBUG=1 /api/debug/outage): rehearse a Wi-Fi drop without touching the OS ----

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


# How speech recognition spelled "Cynocor" in tests: cynochar, signocker, Cynocker, sinocor,
# cyno core, psycho core... (first half "sigh-no", second half "core").
CYNOCOR_SOUNDALIKE = re.compile(
    r"\b(?:cyno|sino|sinno|signo|syno|sygno|psycho|cino|saino|sai no)[\s-]?(?:core?|cor|car|char|chor|cker|ker|ckar|kor)\b", re.I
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
# What Cynobot itself said: not sure (confused), or can't help (awkward).
NOT_SURE = re.compile(r"\b(i'?m not sure|i don'?t know|i do not know|check with the front desk|i didn'?t (catch|hear|understand))", _I)
CANT_HELP = re.compile(r"\b(i can'?t (help|talk|answer|discuss)|i'?d rather not|i'?m not able to|that'?s not something i|i can only help)", _I)


def face_moment(text: str) -> str | None:
    text = " ".join(text.split())  # transcripts can arrive with doubled spaces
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
    """Turns pipeline frames into face/chest display state."""

    def __init__(self, bus: StateBus):
        super().__init__()
        self._bus = bus
        self._card_id = None  # fact shown for the current answer
        self._card_score = 0.0
        self._bot_text = ""
        self._user_text = ""
        self._new_bot_turn = True
        self._new_user_turn = True
        self.bot_speaking = False
        self.last_bot_stopped_at = 0.0
        self.user_turns = 0
        self.completed_answers = 0
        self.last_activity = asyncio.get_running_loop().time()  # visitor or Cyno talking

    def _touch(self):
        self.last_activity = asyncio.get_running_loop().time()

    def _choose_card(self):
        """Card for the answer so far: a dict, None to clear, or False for no change."""
        heard = CYNOCOR_SOUNDALIKE.sub("Cynocor", self._user_text)
        sentences = [s for s in re.split(r"(?<=[.?!])\s+", heard) if s.strip()]
        best = knowledge.pick_card(sentences[-1] if sentences else heard, self._bot_text,
                                   confirmed_only=assistant.load()["strict"])
        if not best:
            if self._card_id and knowledge.DECLINE.search(self._bot_text):
                self._card_id, self._card_score = None, 0.0
                return None
            return False
        score, entry = best
        if entry["id"] == self._card_id:
            self._card_score = score
            return False
        if self._card_id and score < self._card_score + 1:
            return False
        if self._card_id is None:
            stats.kb_lookups += 1  # once per answer that showed a fact
        self._card_id, self._card_score = entry["id"], score
        return knowledge.card(entry)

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
            changes = {"expression": "THINKING", "flow_step": "CONVERSE", "user_text": self._user_text, "card": None}
            from cyno import games

            wanted = games.voice_request(frame.text, online=True)
            if wanted:
                changes["game_request"] = {"id": wanted, "ts": int(time.time() * 1000)}
            await self._bus.update(**changes)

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
            await self._bus.update(expression="IDLE")

        elif isinstance(frame, InterruptionFrame):
            # Visitor talked over the robot: stop the mouth and listen.
            self._new_bot_turn = True
            await self._bus.update(expression="IDLE")


class CrowdGateProcessor(FrameProcessor):
    """Proximity noise gate, optional half-duplex, and zero-delay wake-word audio handoff.

    Sits directly after transport.input(). Replaces distant crowd audio with digital
    silence (preserving the continuous audio clock Gemini Live's VAD expects) and
    buffers early frames while Gemini Live completes its setup handshake so any words
    spoken right after "Hey Cynox" / "Hey Cynobot" arrive intact.
    """

    GATE_HANGOVER_SECS = 0.45
    BOT_REVERB_SECS = 0.35

    def __init__(self, llm: EnglishGeminiLive, observer: DisplayObserver, handoff_pcm: bytes = b""):
        super().__init__()
        self._llm = llm
        self._observer = observer
        self._handoff_pcm = handoff_pcm
        self._holding = bool(handoff_pcm)
        self._early_frames: list[InputAudioRawFrame] = []
        self._early_bytes = 0
        self._gate_open_until = 0.0
        self._cfg_cache = wake.load_settings()
        self._cfg_at = 0.0

    def _cfg(self, now: float) -> dict:
        if now - self._cfg_at >= 0.5:
            self._cfg_cache = wake.load_settings()
            self._cfg_at = now
        return self._cfg_cache

    async def _flush_handoff(self, direction: FrameDirection):
        """Send captured post-wake PCM followed by any early WebRTC frames in order."""
        self._holding = False
        pcm = self._handoff_pcm
        self._handoff_pcm = b""
        if pcm:
            step = wake.SAMPLE_RATE * 2 // 25  # 40 ms chunks (1280 bytes at 16 kHz)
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

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if not isinstance(frame, InputAudioRawFrame):
            await self.push_frame(frame, direction)
            return

        now = time.monotonic()
        cfg = self._cfg(now)
        rms = wake.rms_level(frame.audio)
        gate = cfg["mic_gate"]

        # Half-duplex (anti-barge-in): keep mic silent while Cynobot speaks (+ short room reverb tail).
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
                audio=bytes(len(frame.audio)),
                sample_rate=frame.sample_rate,
                num_channels=frame.num_channels,
            )
        )

        if self._holding:
            if self._llm.ready_for_audio:
                await self._flush_handoff(direction)
                await self.push_frame(out_frame, direction)
            else:
                # Cap buffered early audio at ~4 s in case Gemini is slow to connect.
                if self._early_bytes < frame.sample_rate * frame.num_channels * 2 * 4:
                    self._early_frames.append(out_frame)
                    self._early_bytes += len(out_frame.audio)
            return

        await self.push_frame(out_frame, direction)


def _facts_prompt() -> str:
    from cyno import games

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


def _build_online(transport, observer: DisplayObserver, recorded_greeting: bool, handoff_pcm: bytes, wake_cfg: dict):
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
        system_instruction=_facts_prompt(),
        voice=os.getenv("GEMINI_VOICE", "Aoede"),
        # Without compression Google ends audio sessions after 15 min.
        context_window_compression=ContextWindowCompressionParams(enabled=True),
        temperature=assistant.temperature(),
        vad=vad,
    )
    # 3.1 Flash Live spoke 6 of 6 test answers in full.
    settings.model = os.getenv("GEMINI_MODEL") or greeting.DEFAULT_MODEL
    # Do not generate an unprompted reply when we play a recorded greeting OR flush a wake-word question.
    suppress_init_reply = recorded_greeting or bool(handoff_pcm)
    llm = EnglishGeminiLive(
        api_key=os.environ["GOOGLE_API_KEY"],
        settings=settings,
        inference_on_context_initialization=not suppress_init_reply,
    )

    gate = CrowdGateProcessor(llm, observer, handoff_pcm=handoff_pcm)
    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(context)
    pipeline = Pipeline([transport.input(), gate, user_aggregator, llm, transport.output(), assistant_aggregator])
    return pipeline, context, llm


async def _watch_gemini(llm: EnglishGeminiLive, runner: WorkerRunner, grace_secs: float = 5.0):
    """End the session if Gemini stays disconnected so the chest page can reconnect cleanly."""
    down_since = None
    while True:
        await asyncio.sleep(1)
        if llm.is_connected:
            down_since = None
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

        # Strict crowd mode ("Require wake word for every question"): return to standby right after answering.
        if (
            cfg["enabled"]
            and not cfg["follow_up"]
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
            await bus.update(session_end="idle")  # tells the chest page to return to standby
            await runner.cancel()
            return


async def run_voice_session(connection: SmallWebRTCConnection, bus: StateBus):
    has_key = bool(os.getenv("GOOGLE_API_KEY"))
    online = has_key and await is_online()
    if not online:
        reason = "no_key" if not has_key else "no_internet"
        logger.warning(f"Cannot start voice session ({reason})")
        wake.clear_handoff()
        await bus.update(voice_status="OFFLINE", voice_mode=None, session_end=reason)
        await connection.disconnect()
        return

    wake_cfg = wake.load_settings()
    handoff = wake.claim_handoff()
    has_wake_question = bool(handoff and handoff.has_trailing_speech and len(handoff.pcm) >= wake.BYTES_PER_SEC * 0.15)
    handoff_pcm = bytes(handoff.pcm) if has_wake_question else b""

    logger.info(
        f"Starting Gemini Live session"
        + (f" (wake={handoff.phrase!r}, trailing_pcm={len(handoff_pcm)/wake.BYTES_PER_SEC:.2f}s)" if handoff else " (manual tap)")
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

    recorded = None if has_wake_question else greeting.load()
    if not has_wake_question and not recorded:
        asyncio.create_task(greeting.prepare())  # ready for the next visitor

    observer = DisplayObserver(bus)
    pipeline, context, llm = _build_online(
        transport,
        observer=observer,
        recorded_greeting=bool(recorded),
        handoff_pcm=handoff_pcm,
        wake_cfg=wake_cfg,
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True),
        observers=[observer],
        idle_timeout_secs=None,  # kiosk waits until idle watchdog ends it
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Chest display connected")
        if has_wake_question:
            # Visitor asked their question right after "Hey Cynox": skip greeting and listen/answer immediately.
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

        await bus.update(voice_status="LIVE", expression="GREET", flow_step="GREET", card=None, user_text="")
        if recorded:
            text, pcm = recorded
            context.add_message({"role": "assistant", "content": text})
            await bus.update(last_spoken_text=text)
            step = greeting.SAMPLE_RATE * 2 // 25  # 40 ms chunks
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

    watchdog = asyncio.create_task(_watch_gemini(llm, runner))
    idle_watch = None

    @transport.event_handler("on_client_connected")
    async def start_idle_watch(transport, client):
        nonlocal idle_watch
        observer.last_activity = asyncio.get_running_loop().time()
        idle_watch = asyncio.create_task(_watch_idle(observer, runner, bus))

    try:
        await runner.run()
    finally:
        for task in (watchdog, idle_watch):
            if task:
                task.cancel()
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
        )
        stats.session_end()
        logger.info("Voice session ended")
