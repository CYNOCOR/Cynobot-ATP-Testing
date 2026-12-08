"""Lobby-grade local Speech-to-Text for noisy crowds + Sri Lankan English accents.

Designed for Intel Core i7 9th Gen (6c/12t) CPU on Debian 13:
  1. Optional DeepFilterNet3 denoiser (if installed) to strip lobby reverb & crowd babble
     on top of browser AEC/NS + RNNoise + proximity RMS gate.
  2. Lightweight RMS + Silero VAD utterance boundary detector so we only run Whisper
     when the visitor finishes speaking (zero wasted CPU during silence or bot speech).
  3. ``faster-whisper`` running ``distil-large-v3`` (INT8, ``cpu_threads=4``) with an
     IIT / Sri Lankan English ``initial_prompt`` so campus names and Sri Lankan English
     pronunciations are transcribed accurately even in a noisy lobby.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time

import numpy as np
from loguru import logger

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InputAudioRawFrame,
    TranscriptionFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

DEFAULT_LOBBY_STT_MODEL = "distil-large-v3"
DEFAULT_STT_THREADS = 4

# Steers Whisper toward Sri Lankan English + IIT campus vocabulary in noisy lobbies.
IIT_SRILANKA_PROMPT = (
    "IIT, Informatics Institute of Technology, Cynobot, Cynox, Cynocor, "
    "Colombo, Sri Lanka, Bambalapitiya, Ramakrishna Road, GP Square, "
    "BEng Software Engineering, BSc Computer Science, Business Information Systems, "
    "University of Westminster, Robert Gordon University, lecture hall, auditorium, "
    "library, admissions, registration, scholarship, foundation programme."
)

# Common Whisper hallucinations on pure lobby background noise.
_HALLUCINATION_RE_EXACT = {
    "thank you", "thank you.", "thanks for watching", "thanks for watching.",
    "you", "bye", "bye.", "goodbye", "subtitles by", "mbc", "uh", "um", "hmm",
}


class LobbyTranscriber:
    """Thread-safe lazy loader for faster-whisper distil-large-v3 (INT8 CPU)."""

    def __init__(
        self,
        model_name: str | None = None,
        cpu_threads: int | None = None,
        initial_prompt: str | None = None,
    ):
        self.model_name = (model_name or os.getenv("LOBBY_STT_MODEL", DEFAULT_LOBBY_STT_MODEL)).strip()
        self.cpu_threads = int(cpu_threads or os.getenv("LOBBY_STT_THREADS", str(DEFAULT_STT_THREADS)))
        self.initial_prompt = (initial_prompt or os.getenv("LOBBY_STT_PROMPT", IIT_SRILANKA_PROMPT)).strip()
        self._model = None
        self._lock = threading.Lock()

    def unload(self):
        with self._lock:
            self._model = None

    def _ensure_loaded(self):
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            from faster_whisper import WhisperModel

            logger.info(
                f"Loading lobby STT model: faster-whisper {self.model_name} "
                f"(INT8, cpu_threads={self.cpu_threads})"
            )
            self._model = WhisperModel(
                self.model_name,
                device="cpu",
                compute_type="int8",
                cpu_threads=self.cpu_threads,
            )

    def transcribe_pcm16(self, pcm16: bytes, sample_rate: int = 16000) -> str:
        """Transcribe 16-bit mono PCM bytes to clean English text."""
        if not pcm16 or len(pcm16) < sample_rate * 2 * 0.25:
            return ""
        self._ensure_loaded()

        audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        if sample_rate != 16000:
            # Linear resample to 16 kHz for Whisper.
            n_out = int(len(audio) * 16000 / sample_rate)
            audio = np.interp(
                np.linspace(0, len(audio) - 1, n_out),
                np.arange(len(audio)),
                audio,
            ).astype(np.float32)

        t0 = time.monotonic()
        segments, _ = self._model.transcribe(
            audio,
            language="en",
            task="transcribe",
            beam_size=1,
            best_of=1,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 350},
            no_speech_threshold=0.6,
            condition_on_previous_text=False,
            initial_prompt=self.initial_prompt,
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        dt = (time.monotonic() - t0) * 1000
        if text.lower().strip(" .,!?") in _HALLUCINATION_RE_EXACT:
            logger.debug(f"[LobbySTT] Filtered noise hallucination ({dt:.0f}ms): {text!r}")
            return ""
        if text:
            logger.info(f"[LobbySTT] ({dt:.0f}ms): {text!r}")
        return text


class LobbySTTProcessor(FrameProcessor):
    """Pipecat processor that segments visitor utterances and emits TranscriptionFrames."""

    def __init__(
        self,
        transcriber: LobbyTranscriber | None = None,
        silence_secs: float = 0.70,
        min_speech_secs: float = 0.30,
        max_utterance_secs: float = 12.0,
        energy_threshold: float = 0.012,
    ):
        super().__init__()
        self._transcriber = transcriber or LobbyTranscriber()
        self._silence_secs = silence_secs
        self._min_speech_secs = min_speech_secs
        self._max_utterance_secs = max_utterance_secs
        self._energy_threshold = energy_threshold

        self._buf = bytearray()
        self._sample_rate = 16000
        self._in_speech = False
        self._speech_secs = 0.0
        self._silence_elapsed = 0.0
        self._bot_speaking = False
        self._transcribing = False

    def _reset(self):
        self._buf.clear()
        self._in_speech = False
        self._speech_secs = 0.0
        self._silence_elapsed = 0.0

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, BotStartedSpeakingFrame):
            self._bot_speaking = True
            self._reset()
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_speaking = False
            self._reset()
            await self.push_frame(frame, direction)
            return

        if not isinstance(frame, InputAudioRawFrame):
            await self.push_frame(frame, direction)
            return

        # Half-duplex guard: ignore mic audio while Cynobot is speaking or transcribing.
        if self._bot_speaking or self._transcribing:
            return

        sr = frame.sample_rate or 16000
        self._sample_rate = sr
        pcm = frame.audio
        if not pcm:
            return

        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(samples * samples))) if len(samples) else 0.0
        dur = len(samples) / float(sr)

        if rms >= self._energy_threshold:
            self._in_speech = True
            self._silence_elapsed = 0.0
            self._speech_secs += dur
            self._buf.extend(pcm)
        elif self._in_speech:
            self._silence_elapsed += dur
            self._buf.extend(pcm)

        utterance_secs = len(self._buf) / float(sr * 2)
        should_flush = self._in_speech and (
            self._silence_elapsed >= self._silence_secs
            or utterance_secs >= self._max_utterance_secs
        )

        if should_flush:
            raw = bytes(self._buf)
            spoke_secs = self._speech_secs
            self._reset()
            if spoke_secs < self._min_speech_secs:
                return
            self._transcribing = True
            try:
                text = await asyncio.to_thread(self._transcriber.transcribe_pcm16, raw, sr)
                if text:
                    await self.push_frame(
                        TranscriptionFrame(
                            text=text,
                            user_id="visitor",
                            timestamp=str(time.time()),
                        ),
                        FrameDirection.DOWNSTREAM,
                    )
            finally:
                self._transcribing = False


# Shared singleton
lobby_transcriber = LobbyTranscriber()
