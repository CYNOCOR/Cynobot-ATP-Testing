"""Always-on local wake-word listener and crowd-filtering settings.

Listens continuously in standby for:
  - "Cynox" / "Hey Cynox"     (pronounced "Sainox")
  - "Cynobot" / "Hey Cynobot" (pronounced "Sainobot")

How it avoids crowd chatter and clipped words:
  1. Proximity volume gate (RMS loudness floor) + Silero VAD drop distant
     crowd speech before transcription ever runs.
  2. Lightweight local faster-whisper (tiny.en, ~75 MB RAM, int8 CPU) checks
     only VAD-active close-range speech windows, biased toward Cynox/Cynobot
     with phonetic matching for "Sainox" / "Sainobot".
  3. A rolling 3.2 s PCM ring buffer + handoff buffer captures every syllable
     spoken right after the wake word while Gemini Live connects, so
     "Hey Cynox, where is the library?" arrives intact with zero lost words.
"""

from __future__ import annotations

import asyncio
import gc
import json
import os
import platform
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from loguru import logger

from cyno.files import save_json

DATA = Path(__file__).resolve().parent.parent / "data"
SETTINGS_PATH = DATA / "wake.json"

SAMPLE_RATE = 16000
BYTES_PER_SEC = SAMPLE_RATE * 2  # 16-bit mono PCM
RING_SECS = 3.2
LISTEN_FRAMES = 1000  # the recogniser looks at 10 s: the sound, then silence. Shorter makes it mishear.
VAD_CHUNK_BYTES = 512 * 2  # Silero VAD requires 512 samples (32 ms) at 16 kHz

INITIAL_PROMPT = "Hey Cynox, Cynox, Sainox, Hey Cynobot, Cynobot, Sainobot, Cynocor."

DEFAULTS = {
    "enabled": True,  # listen for wake words in standby
    "follow_up": True,  # True = stay awake until idle_secs; False = wake word per question
    "idle_secs": 25,  # seconds of silence before returning to standby (0 = never)
    "mic_gate": 0.015,  # normalized RMS floor (0.000 = off .. 0.120 = very close only)
    "vad_confidence": 0.65,  # Silero VAD threshold (0.40 .. 0.90)
    "noise_suppression": True,  # RNNoiseFilter on Gemini Live WebRTC input
    "no_interruptions": False,  # half-duplex: mute mic while Cynobot is speaking
    "gemini_vad_low": True,  # START_SENSITIVITY_LOW + END_SENSITIVITY_HIGH on Gemini Live
}

# ---- Settings (data/wake.json) -------------------------------------------------------


def _default_idle_secs() -> int:
    raw = os.getenv("CYNO_IDLE_SECS")
    if raw is not None and raw.strip() != "":
        try:
            return max(0, min(600, int(float(raw))))
        except ValueError:
            pass
    return DEFAULTS["idle_secs"]


_settings_cache: dict | None = None
_settings_sig: tuple[int, int] | None = None
_settings_checked_at: float = 0.0
_settings_lock = threading.Lock()


def _settings_file_sig() -> tuple[int, int] | None:
    try:
        st = SETTINGS_PATH.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def load_settings() -> dict:
    global _settings_cache, _settings_sig, _settings_checked_at
    now = time.monotonic()
    with _settings_lock:
        if _settings_cache is not None and (now - _settings_checked_at) < 0.5:
            return dict(_settings_cache)
        sig = _settings_file_sig()
        _settings_checked_at = now
        if _settings_cache is not None and sig == _settings_sig:
            return dict(_settings_cache)

    try:
        raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}

    def _bool(k: str) -> bool:
        return bool(raw.get(k, DEFAULTS[k]))

    def _float(k: str, lo: float, hi: float) -> float:
        try:
            return round(max(lo, min(hi, float(raw.get(k, DEFAULTS[k])))), 4)
        except (TypeError, ValueError):
            return DEFAULTS[k]

    def _int(k: str, lo: int, hi: int, default: int) -> int:
        try:
            return max(lo, min(hi, int(float(raw.get(k, default)))))
        except (TypeError, ValueError):
            return default

    parsed = {
        "enabled": _bool("enabled"),
        "follow_up": _bool("follow_up"),
        "idle_secs": _int("idle_secs", 0, 600, _default_idle_secs()),
        "mic_gate": _float("mic_gate", 0.0, 0.15),
        "vad_confidence": _float("vad_confidence", 0.35, 0.95),
        "noise_suppression": _bool("noise_suppression"),
        "no_interruptions": _bool("no_interruptions"),
        "gemini_vad_low": _bool("gemini_vad_low"),
    }
    with _settings_lock:
        _settings_cache = parsed
        _settings_sig = _settings_file_sig()
        _settings_checked_at = time.monotonic()
    return dict(parsed)


def save_settings(changes: dict) -> dict:
    global _settings_cache, _settings_sig, _settings_checked_at
    with _settings_lock:
        _settings_checked_at = 0.0
    cur = load_settings()
    for k in DEFAULTS:
        if k in changes:
            cur[k] = changes[k]
    DATA.mkdir(parents=True, exist_ok=True)
    save_json(SETTINGS_PATH, cur)
    with _settings_lock:
        _settings_cache = None
        _settings_sig = None
        _settings_checked_at = 0.0
    return load_settings()


# ---- Phonetic wake-word matching -----------------------------------------------------

_GREET = r"(?:(?:hey|hi|ok(?:ay)?|yo|hello)[,\s]+)?"

# "Cynox" pronounced "Sainox" / "Sigh-nox" / "Sai-nox".
# Keeps the two-syllable structure so common words like "six", "sinks", "since", "sync" never match.
_CYNOX_RE = re.compile(
    _GREET
    + r"(?:"
    + r"\b(?:cyno|saino|sino|sinno|signo|syno|sygno|cino|cyano|seno|zyno|zeno|psycho)[\s-]?(?:x|ks|cks|ex|ix|ox|ocks)\b"
    + r"|\b(?:cyn|sain|sin|sign|syn|cin|cyan|zyn|sen|sigh\s*n|sai\s*n|cy\s*n)[\s-]?(?:ox|ocks|ex|ix|knocks|nox|nocks|knox)\b"
    + r"|\b(?:sigh|sai|sign|say|cy|si)\s+(?:nox|nocks|knocks|knox|ox|ocks)\b"
    + r")",
    re.IGNORECASE,
)

# "Cynobot" pronounced "Sainobot" / "Sigh-no-bot" / "Sai-no-bot".
_CYNOBOT_RE = re.compile(
    _GREET
    + r"\b(?:cyno|saino|sino|sinno|signo|syno|sygno|cino|cyano|seno|zyno|psycho"
    + r"|sigh\s*no|sai\s*no|sign\s*o|sign\s*a|si\s*no|cy\s*no|say\s*no)"
    + r"[\s-]?(?:bot|bots|botch|bat|bought|boat|pot|box|board)\b",
    re.IGNORECASE,
)


@dataclass
class WakeMatch:
    phrase: str  # canonical display label ("Hey Cynox", "Cynox", "Hey Cynobot", "Cynobot")
    matched: str  # raw matched substring from Whisper
    trailing: str  # anything spoken after the wake phrase in the same window
    end_char: int  # end index in original text


def match_wake_phrase(text: str) -> WakeMatch | None:
    """Match 'Cynox' / 'Hey Cynox' (Sainox) or 'Cynobot' / 'Hey Cynobot' (Sainobot)."""
    if not text or not text.strip():
        return None
    norm = " ".join(text.split())
    # Check Cynobot first so "Cyno bot" doesn't collide with shorter prefixes.
    for regex, base in ((_CYNOBOT_RE, "Cynobot"), (_CYNOX_RE, "Cynox")):
        m = regex.search(norm)
        if m:
            raw = m.group(0).strip()
            has_hey = bool(re.match(r"^(?:hey|hi|ok(?:ay)?|yo|hello)\b", raw, re.I))
            canonical = f"Hey {base}" if has_hey else base
            trailing = re.sub(r"^[\s,.:;!?-]+", "", norm[m.end() :]).strip()
            return WakeMatch(phrase=canonical, matched=raw, trailing=trailing, end_char=m.end())
    return None


# With the hint below, the listener sometimes turns ordinary words into the wake word ("sign the box",
# "signal box"). These signs mean "listen again without the hint": nobody said hey, it is in the middle
# of a sentence, or the same word is repeated. A plain "Hey Cynox, ..." has none and is never delayed.
_OPENING = re.compile(r"(?:^|[.?!,]\s*)(?:(?:oh|so|um|uh|and|well|excuse me|please|hey|hi|ok(?:ay)?|yo|hello)[,\s]+)*$", re.I)
_GREETED = re.compile(r"(?:hey|hi|ok(?:ay)?|yo|hello)\b", re.I)
_ORDINARY = re.compile(
    r"\bsign(?:s|ed|ing)?\s+(?:the|a|an|this|that|these|it|in|out|here|my|your|for|on|at)\b"
    r"|\b(?:signal|signals|signature|simon|science|silence|since|cyan|assign|design|cinema|singing)\b"
    r"|\b(?:say|says|said)\s+no\s+to\b",
    re.I,
)


def doubtful(text: str) -> bool:
    """Is this wake word match worth checking before acting on it?"""
    norm = " ".join(text.split())
    found = [m for r in (_CYNOBOT_RE, _CYNOX_RE) for m in r.finditer(norm)]
    if not found:
        return False
    first = min(found, key=lambda m: m.start())
    return len(found) > 1 or not _GREETED.match(first.group(0)) or not _OPENING.search(norm[: first.start()])


def ordinary_words(text: str) -> bool:
    """Heard without the hint: was it everyday speech that only sounds like the wake word?"""
    return bool(_ORDINARY.search(" ".join(text.split())))


# ---- Model preload & cache (tiny.en + Silero VAD) ------------------------------------

_lock = threading.Lock()
_whisper_model = None
_ready = False
_ready_error: str | None = None
_preload_task: asyncio.Task | None = None

# Live mic loudness (0..1 RMS) for the Cyno Control calibration bar.
_live_mic = {"rms": 0.0, "gate": DEFAULTS["mic_gate"], "passed": False, "source": "idle", "ts": 0.0}


def wake_model_name() -> str:
    return os.getenv("WAKE_WHISPER_MODEL", "tiny.en")


def is_ready() -> bool:
    return _ready


def ready_error() -> str | None:
    return _ready_error


def _whisper_threads() -> int:
    try:
        return max(1, min(8, int(os.environ["WAKE_THREADS"])))
    except (KeyError, ValueError):
        return 1 if platform.machine() in ("arm64", "aarch64") else 2


def get_whisper():
    global _whisper_model
    with _lock:
        if _whisper_model is None:
            from faster_whisper import WhisperModel

            name = wake_model_name()
            # This model is so small that more threads mostly wait for each other: on an M-series Mac one
            # thread answers as fast as four and uses a third of the processor time.
            threads = _whisper_threads()
            # Apple's chips are quicker with full numbers (by 45%, measured); Intel ones with small whole numbers.
            kind = os.getenv("WAKE_COMPUTE") or ("float32" if platform.system() == "Darwin" and threads == 1 else "int8")
            logger.info(f"Loading wake-word listener model ({name}, {kind}, {threads} threads)…")
            _whisper_model = WhisperModel(name, device="cpu", compute_type=kind, cpu_threads=threads, num_workers=1)
            # Warm up once so the first real utterance is fast.
            list(_whisper_model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), language="en", beam_size=1)[0])
        return _whisper_model


def make_vad():
    """Return a fresh SileroVADAnalyzer instance (16 kHz) for per-stream state."""
    from pipecat.audio.vad.silero import SileroVADAnalyzer

    vad = SileroVADAnalyzer(sample_rate=SAMPLE_RATE)
    vad.set_sample_rate(SAMPLE_RATE)
    return vad


def _preload_sync():
    global _ready, _ready_error
    try:
        get_whisper()
        make_vad()
        gc.collect()
        _ready = True
        _ready_error = None
        logger.info(f"Wake-word engine ready ({wake_model_name()} + Silero VAD)")
    except Exception as e:
        _ready_error = f"{type(e).__name__}: {e}"
        logger.warning(f"Wake-word preload failed: {_ready_error}")


PRELOAD_RETRY_SECS = 5


def start_preload(bus=None):
    global _preload_task

    async def _run():
        if not load_settings()["enabled"]:
            # Save ~120 MB RAM when wake-word standby is switched off; loads lazily if turned on later.
            if bus is not None:
                await bus.update(wake_status="OFF")
            logger.info("Wake-word standby is off; skipping tiny.en preload to save RAM")
            return
        if bus is not None:
            await bus.update(wake_status="LOADING")
        await asyncio.to_thread(_preload_sync)
        # The model may still be downloading or the disk busy at boot. Keep trying, less and less often.
        wait = PRELOAD_RETRY_SECS
        while not _ready and load_settings()["enabled"]:
            if bus is not None:
                await bus.update(wake_status="OFF")   # the screen offers "tap to talk" meanwhile
            await asyncio.sleep(wait)
            wait = min(wait * 3, 300)
            await asyncio.to_thread(_preload_sync)
        if bus is not None:
            cfg = load_settings()
            if not cfg["enabled"]:
                await bus.update(wake_status="OFF")
            elif _ready and bus.state.get("voice_status") == "OFFLINE":
                await bus.update(wake_status="LISTENING")

    _preload_task = asyncio.create_task(_run())
    return _preload_task


# ---- Audio helpers & live mic meter --------------------------------------------------


def rms_level(pcm: bytes) -> float:
    """Normalized RMS energy in [0.0, 1.0] for 16-bit signed little-endian PCM."""
    n = len(pcm) - (len(pcm) % 2)
    if n < 2:
        return 0.0
    samples = np.frombuffer(pcm, dtype=np.int16, count=n // 2).astype(np.float32)
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(float(np.dot(samples, samples)) / samples.size)) / 32768.0


def report_mic(rms: float, gate: float, passed: bool, source: str):
    _live_mic["rms"] = round(rms, 4)
    _live_mic["gate"] = round(gate, 4)
    _live_mic["passed"] = bool(passed)
    _live_mic["source"] = source
    _live_mic["ts"] = time.time()


def mic_meter_snapshot() -> dict:
    age = time.time() - _live_mic["ts"]
    if age > 2.5:
        return {"rms": 0.0, "gate": load_settings()["mic_gate"], "passed": False, "source": "idle", "active": False}
    return {**_live_mic, "active": True}


# ---- Zero-delay handoff buffer (Standby /ws/wake -> Active Gemini Live) --------------


@dataclass
class WakeHandoff:
    phrase: str
    trailing_text: str
    pcm: bytearray = field(default_factory=bytearray)  # 16 kHz mono int16 PCM after wake phrase
    has_trailing_speech: bool = False
    voiced_bytes: int = 0
    created_at: float = field(default_factory=time.monotonic)
    consumed: bool = False

    def append_pcm(self, chunk: bytes, is_speech: bool):
        if self.consumed or len(self.pcm) >= BYTES_PER_SEC * 6:
            return
        self.pcm.extend(chunk)
        if is_speech:
            self.voiced_bytes += len(chunk)
            # Require >= 200 ms of voiced post-wake audio so the final consonant tail of "Cynobot"
            # doesn't get mistaken for a follow-up question.
            if self.voiced_bytes >= int(BYTES_PER_SEC * 0.20):
                self.has_trailing_speech = True

    def take_speech(self) -> bytes:
        """Stop collecting. Returns what was said after the wake word, or b"" if nothing was."""
        self.consumed = True
        return bytes(self.pcm) if self.has_trailing_speech and len(self.pcm) >= BYTES_PER_SEC * 0.15 else b""


_handoff_lock = threading.Lock()
_pending_handoff: WakeHandoff | None = None


def create_handoff(phrase: str, trailing_text: str, initial_pcm: bytes, has_speech: bool) -> WakeHandoff:
    global _pending_handoff
    with _handoff_lock:
        h = WakeHandoff(
            phrase=phrase,
            trailing_text=trailing_text,
            pcm=bytearray(initial_pcm),
            has_trailing_speech=has_speech or bool(trailing_text.strip()),
        )
        _pending_handoff = h
        return h


def claim_handoff(max_age_secs: float = 8.0) -> WakeHandoff | None:
    """Called by run_voice_session when a WebRTC link connects right after a wake word.

    The standby microphone keeps adding to it until take_speech(), because the visitor may still
    be talking while the link is being set up.
    """
    global _pending_handoff
    with _handoff_lock:
        h = _pending_handoff
        _pending_handoff = None
        if h is None or (time.monotonic() - h.created_at) > max_age_secs:
            return None
        return h


def clear_handoff():
    global _pending_handoff
    with _handoff_lock:
        _pending_handoff = None


# ---- Lobby recordings, to tune the wake word with real voices ----
# Off unless staff start it in Cyno Control; stops by itself. Short clips, on this robot only.

CLIPS_DIR = DATA / "wake_clips"
CLIPS_MAX = 200
CLIPS_KEEP_DAYS = 14
_record_until = 0.0


def record_clips(minutes: float) -> float:
    """Start (or with 0, stop) saving what the listener checks. Returns when it ends."""
    global _record_until
    _record_until = time.time() + max(0.0, min(60.0, float(minutes))) * 60
    clean_clips()
    return _record_until


def recording_until() -> float | None:
    return _record_until if time.time() < _record_until else None


def clips() -> list[Path]:
    """Oldest first."""
    return sorted(CLIPS_DIR.glob("*.wav"), key=lambda p: p.stem.split("_")[-1]) if CLIPS_DIR.is_dir() else []


def clean_clips() -> None:
    oldest = time.time() - CLIPS_KEEP_DAYS * 86400
    for p in clips():
        if p.stat().st_mtime < oldest:
            p.unlink(missing_ok=True)


def _save_clip(pcm: bytes, woke: bool) -> None:
    import wave

    if recording_until() is None or len(clips()) >= CLIPS_MAX:
        return
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    CLIPS_DIR.chmod(0o700)
    with wave.open(str(CLIPS_DIR / f"{'yes' if woke else 'no'}_{int(time.time() * 10)}.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)


# ---- Standby stream listener ---------------------------------------------------------


@dataclass
class Heard:
    text: str
    tokens: list[int]
    encoded: object  # the recogniser's view of the sound, used again to find when each word was said
    frames: int
    tokenizer: object


class WakeListener:
    """Processes one standby /ws/wake 16 kHz PCM stream until a wake word triggers."""

    def __init__(self):
        self._vad = make_vad()
        self._vad_buf = bytearray()
        self._ring: deque[bytes] = deque()
        self._ring_bytes = 0
        self._max_ring_bytes = int(BYTES_PER_SEC * RING_SECS)

        self._stream_secs = 0.0
        self._speech_active = False
        self._speech_started_at = 0.0
        self._last_speech_at = 0.0
        self._last_check_at = 0.0
        self._look_secs = 0.0  # how long the last look took
        self._checking = False
        self._triggered = False
        self._handoff: WakeHandoff | None = None
        self._cooldown_until = 0.0

    def reset_for_standby(self):
        self._ring.clear()
        self._ring_bytes = 0
        self._vad_buf.clear()
        self._speech_active = False
        self._triggered = False
        self._handoff = None

    def _push_ring(self, pcm: bytes):
        self._ring.append(pcm)
        self._ring_bytes += len(pcm)
        while self._ring_bytes > self._max_ring_bytes and self._ring:
            self._ring_bytes -= len(self._ring.popleft())

    def _snapshot_ring(self, max_secs: float = 2.6) -> bytes:
        keep = int(BYTES_PER_SEC * max_secs)
        keep -= keep % 2
        if keep <= 0 or not self._ring:
            return b""
        chunks: list[bytes] = []
        total = 0
        for chunk in reversed(self._ring):
            chunks.append(chunk)
            total += len(chunk)
            if total >= keep:
                break
        chunks.reverse()
        raw = b"".join(chunks)
        return raw[-keep:] if len(raw) > keep else raw

    def _eval_vad(self, pcm: bytes, vad_conf: float) -> bool:
        self._vad_buf.extend(pcm)
        voiced = False
        buf_len = len(self._vad_buf)
        offset = 0
        mv = memoryview(self._vad_buf)
        while offset + VAD_CHUNK_BYTES <= buf_len:
            frame = bytes(mv[offset : offset + VAD_CHUNK_BYTES])
            offset += VAD_CHUNK_BYTES
            try:
                if self._vad.voice_confidence(frame) >= vad_conf:
                    voiced = True
            except Exception:
                pass
        mv.release()
        if offset:
            del self._vad_buf[:offset]
        return voiced

    async def feed(self, pcm: bytes) -> dict | None:
        """Ingest a 16 kHz mono int16 PCM chunk. Returns wake event dict when triggered."""
        if not pcm:
            return None
        cfg = load_settings()
        rms = rms_level(pcm)
        gate = cfg["mic_gate"]
        loud_enough = rms >= gate
        voiced = self._eval_vad(pcm, cfg["vad_confidence"]) if loud_enough else False
        report_mic(rms, gate, loud_enough and voiced, "standby")

        # After wake triggers, keep capturing PCM into the handoff buffer until WebRTC takes over.
        if self._triggered and self._handoff is not None:
            self._handoff.append_pcm(pcm, loud_enough and voiced)
            return None

        if not cfg["enabled"] or not _ready:
            return None

        self._stream_secs += len(pcm) / BYTES_PER_SEC
        now = self._stream_secs
        if now < self._cooldown_until:
            return None

        self._push_ring(pcm)

        if loud_enough and voiced:
            if not self._speech_active:
                self._speech_active = True
                self._speech_started_at = now
            self._last_speech_at = now
        elif self._speech_active and (now - self._last_speech_at) > 0.45:
            # Utterance just ended — do one final check before going quiet so short "Cynox!" isn't missed.
            self._speech_active = False
            if not self._checking and (now - self._speech_started_at) >= 0.25:
                return await self._check_window(now)
            return None

        # Periodic check while visitor is speaking (catches "Hey Cynox, where is..." mid-sentence!).
        if (
            self._speech_active
            and not self._checking
            and (now - self._speech_started_at) >= 0.45
            and (now - self._last_check_at) >= self._pause(now)
        ):
            return await self._check_window(now)
        return None

    def _pause(self, now: float) -> float:
        """How long to wait between looks. A wake word early in someone's speech is caught at once. In long
        chatter, look less often, and never spend more than about half the time listening on a slow
        computer. Each look covers the last 2.6 s, so nothing is skipped."""
        if now - self._speech_started_at < 2.5:
            return max(0.40, self._look_secs)
        return min(2.0, max(0.80, self._look_secs * 2))

    async def _check_window(self, now: float) -> dict | None:
        self._checking = True
        self._last_check_at = now
        pcm = self._snapshot_ring(max_secs=2.6)
        ended = not self._speech_active
        try:
            began = time.monotonic()
            result = await asyncio.to_thread(self._transcribe_and_match, pcm)
            self._look_secs = time.monotonic() - began
        finally:
            self._checking = False
        if recording_until() and (result or ended):
            await asyncio.to_thread(_save_clip, pcm, bool(result))
        if not result:
            return None

        match, post_wake_pcm = result
        has_trailing_voice = bool(match.trailing) or (len(post_wake_pcm) >= BYTES_PER_SEC * 0.25 and rms_level(post_wake_pcm) >= load_settings()["mic_gate"])
        self._triggered = True
        self._cooldown_until = self._stream_secs + 2.5
        self._handoff = create_handoff(match.phrase, match.trailing, post_wake_pcm, has_trailing_voice)
        logger.info(
            f"Wake word detected: {match.phrase!r} (heard={match.matched!r}, trailing={match.trailing!r}, "
            f"post_pcm={len(post_wake_pcm)/BYTES_PER_SEC:.2f}s)"
        )
        return {
            "type": "WAKE",
            "phrase": match.phrase,
            "trailing": match.trailing,
            "ts": int(time.time() * 1000),
        }

    @staticmethod
    def _listen(audio: np.ndarray, hint: bool = True) -> "Heard":
        """What the small recogniser hears in up to 3 s of sound.

        Called directly rather than through transcribe(), which stretches every sound to 30 s and, on
        noise, tries again up to six times. This does one pass over 10 s, for a fifth of the work.
        """
        from faster_whisper.tokenizer import Tokenizer

        whisper = get_whisper()
        tok = Tokenizer(whisper.hf_tokenizer, False)
        sound = whisper.feature_extractor(audio, padding=0)
        frames = sound.shape[1]
        sound = np.pad(sound, ((0, 0), (0, max(0, LISTEN_FRAMES - frames))))[:, :LISTEN_FRAMES].astype(np.float32)
        encoded = whisper.encode(sound)
        prompt = whisper.get_prompt(tok, tok.encode(" " + INITIAL_PROMPT) if hint else [], without_timestamps=True)
        out = whisper.model.generate(encoded, [prompt], beam_size=1, max_length=len(prompt) + 32)[0].sequences_ids[0]
        return Heard(tok.decode(out).strip(), [t for t in out if t < tok.eot], encoded, frames, tok)

    def _transcribe_and_match(self, pcm: bytes) -> tuple[WakeMatch, bytes] | None:
        if len(pcm) < BYTES_PER_SEC * 0.3:
            return None
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        heard = self._listen(audio)
        full_text = heard.text
        if not full_text:
            return None
        logger.debug(f"Wake standby heard: {full_text!r}")
        match = match_wake_phrase(full_text)
        if not match:
            return None
        if doubtful(full_text):
            plain = self._listen(audio, hint=False).text
            if ordinary_words(plain):
                logger.debug(f"Not the wake word after all: {plain!r}")
                return None

        # Find the audio slice starting right after the wake phrase so trailing question words
        # ("Hey Cynox, where is the library?") are handed straight to Gemini Live intact.
        post_pcm = b""
        if match.trailing:
            cut_sec = self._wake_end_seconds(heard)
            if cut_sec is not None:
                # Keep 120 ms of safety margin before the trailing words so the first consonant isn't clipped.
                byte_off = max(0, int((cut_sec - 0.12) * BYTES_PER_SEC))
                byte_off -= byte_off % 2
                post_pcm = pcm[byte_off:]
            else:
                # Safe fallback: hand over the full utterance so Gemini Live hears the question cleanly.
                post_pcm = pcm
        return match, post_pcm

    @staticmethod
    def _wake_end_seconds(heard: "Heard") -> float | None:
        """Where in the sound (s) the wake phrase ends."""
        words = get_whisper().find_alignment(heard.tokenizer, [heard.tokens], heard.encoded, heard.frames)[0]
        built = ""
        for w in words:  # add words until the wake word is complete: that word's end is the place
            built = f"{built} {w['word'].strip()}".strip()
            if match_wake_phrase(built):
                return float(w["end"])
        return None
