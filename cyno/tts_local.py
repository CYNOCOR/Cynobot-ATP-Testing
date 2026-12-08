"""Local Sri Lankan female TTS engine for Cynobot (zero API cost, CPU-friendly).

Supports two ONNX backends configured via environment variables:
  - ``LOCAL_TTS_BACKEND=piper`` (default): loads your custom fine-tuned Sri Lankan
    female Piper model from ``data/voices/cynobot_lk.onnx`` (~150 MB RAM, <80 ms latency).
  - ``LOCAL_TTS_BACKEND=matcha``: loads a fine-tuned Matcha-TTS ONNX + HiFi-GAN vocoder
    (via ``sherpa-onnx`` OfflineTts) for maximum warm, non-robotic female prosody (~400 MB RAM).

Exposes:
  - ``LocalSriLankanTTS.synthesize_pcm(text)`` -> ``(pcm16_bytes, sample_rate)``
  - ``LocalTTSProcessor`` (Pipecat ``FrameProcessor``) that streams sentence-by-sentence
    into ``SpeechOutputAudioRawFrame`` with ``BotStartedSpeakingFrame`` /
    ``BotStoppedSpeakingFrame`` / ``TTSTextFrame`` so DisplayObserver & Face stay in sync.
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
from pathlib import Path

import numpy as np
from loguru import logger

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InterruptionFrame,
    SpeechOutputAudioRawFrame,
    TextFrame,
    TTSTextFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

VOICES_DIR = Path(__file__).resolve().parent.parent / "data" / "voices"
DEFAULT_PIPER_MODEL = VOICES_DIR / "cynobot_lk.onnx"

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def split_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return []
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(cleaned) if p.strip()]
    return parts or [cleaned]


class LocalSriLankanTTS:
    """Thread-safe lazy loader for custom fine-tuned Sri Lankan female ONNX voice models."""

    def __init__(
        self,
        backend: str | None = None,
        model_path: str | Path | None = None,
        vocoder_path: str | Path | None = None,
        tokens_path: str | Path | None = None,
        num_threads: int = 4,
    ):
        self.backend = (backend or os.getenv("LOCAL_TTS_BACKEND", "piper")).strip().lower()
        self.model_path = Path(model_path or os.getenv("LOCAL_TTS_MODEL", str(DEFAULT_PIPER_MODEL)))
        self.vocoder_path = Path(vocoder_path or os.getenv("LOCAL_TTS_VOCODER", str(VOICES_DIR / "vocos-22khz-univ.onnx")))
        self.tokens_path = Path(tokens_path or os.getenv("LOCAL_TTS_TOKENS", str(VOICES_DIR / "tokens.txt")))
        self.num_threads = int(os.getenv("LOCAL_TTS_THREADS", str(num_threads)))
        self._engine = None
        self._sample_rate = 22050
        self._lock = threading.Lock()

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    def is_model_available(self) -> bool:
        return self.model_path.is_file()

    def unload(self):
        with self._lock:
            self._engine = None

    def _ensure_loaded(self):
        if self._engine is not None:
            return
        with self._lock:
            if self._engine is not None:
                return
            if not self.model_path.is_file():
                raise FileNotFoundError(
                    f"Local Sri Lankan TTS model not found at {self.model_path}. "
                    "Drop your fine-tuned .onnx (and .onnx.json for Piper) into data/voices/ "
                    "or set LOCAL_TTS_MODEL in .env."
                )

            if self.backend == "matcha":
                self._load_matcha()
            else:
                self._load_piper()

    def _load_piper(self):
        from piper import PiperVoice

        config_path = Path(f"{self.model_path}.json")
        self._engine = PiperVoice.load(
            str(self.model_path),
            config_path=str(config_path) if config_path.is_file() else None,
            use_cuda=False,
        )
        self._sample_rate = int(getattr(self._engine.config, "sample_rate", 22050))
        logger.info(
            f"Loaded Piper Sri Lankan TTS model: {self.model_path.name} ({self._sample_rate} Hz)"
        )

    def _load_matcha(self):
        import sherpa_onnx

        data_dir = os.getenv("ESPEAK_DATA_DIR", "/usr/share/espeak-ng-data")
        cfg = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                matcha=sherpa_onnx.OfflineTtsMatchaModelConfig(
                    acoustic_model=str(self.model_path),
                    vocoder=str(self.vocoder_path),
                    tokens=str(self.tokens_path),
                    data_dir=data_dir,
                ),
                num_threads=self.num_threads,
                provider="cpu",
            )
        )
        self._engine = sherpa_onnx.OfflineTts(cfg)
        self._sample_rate = int(self._engine.sample_rate)
        logger.info(
            f"Loaded Matcha-TTS Sri Lankan ONNX model: {self.model_path.name} ({self._sample_rate} Hz)"
        )

    def synthesize_pcm(self, text: str) -> tuple[bytes, int]:
        """Synthesize text into 16-bit mono PCM bytes and return (pcm_bytes, sample_rate)."""
        text = (text or "").strip()
        if not text:
            return b"", self._sample_rate
        self._ensure_loaded()

        if self.backend == "matcha":
            audio = self._engine.generate(text, sid=0, speed=1.0)
            samples = np.asarray(audio.samples, dtype=np.float32)
            samples = np.clip(samples, -1.0, 1.0)
            pcm = (samples * 32767.0).astype(np.int16).tobytes()
            return pcm, int(audio.sample_rate)

        # Piper backend (supports both piper-tts 1.2+ AudioChunk API and legacy synthesize_stream_raw)
        if hasattr(self._engine, "synthesize_stream_raw"):
            chunks = list(self._engine.synthesize_stream_raw(text))
            return b"".join(chunks), self._sample_rate

        chunks = []
        for chunk in self._engine.synthesize(text):
            if hasattr(chunk, "audio_int16_bytes"):
                chunks.append(chunk.audio_int16_bytes)
            elif hasattr(chunk, "audio_float_array"):
                arr = np.clip(chunk.audio_float_array, -1.0, 1.0)
                chunks.append((arr * 32767.0).astype(np.int16).tobytes())
        return b"".join(chunks), self._sample_rate


class LocalTTSProcessor(FrameProcessor):
    """Pipecat processor that speaks incoming TextFrames using LocalSriLankanTTS."""

    def __init__(self, tts: LocalSriLankanTTS | None = None):
        super().__init__()
        self._tts = tts or LocalSriLankanTTS()
        self._interrupted = False

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, InterruptionFrame):
            self._interrupted = True
            await self.push_frame(frame, direction)
            return

        if not isinstance(frame, TextFrame) or not frame.text.strip():
            await self.push_frame(frame, direction)
            return

        self._interrupted = False
        sentences = split_sentences(frame.text)
        if not sentences:
            return

        await self.push_frame(BotStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)
        try:
            for sentence in sentences:
                if self._interrupted:
                    break
                try:
                    pcm, sr = await asyncio.to_thread(self._tts.synthesize_pcm, sentence)
                except FileNotFoundError as e:
                    logger.error(str(e))
                    await self.push_frame(TTSTextFrame(text=sentence), FrameDirection.DOWNSTREAM)
                    break
                except Exception as e:
                    logger.error(f"Local TTS synthesis error: {e}")
                    continue

                if not pcm:
                    continue

                await self.push_frame(TTSTextFrame(text=sentence), FrameDirection.DOWNSTREAM)
                # Stream 40 ms chunks for smooth WebRTC playback and responsive interruption.
                step = (sr * 2) // 25
                for i in range(0, len(pcm), step):
                    if self._interrupted:
                        break
                    await self.push_frame(
                        SpeechOutputAudioRawFrame(
                            audio=pcm[i : i + step],
                            sample_rate=sr,
                            num_channels=1,
                        ),
                        FrameDirection.DOWNSTREAM,
                    )
        finally:
            await self.push_frame(BotStoppedSpeakingFrame(), FrameDirection.DOWNSTREAM)


# Shared singleton
local_tts = LocalSriLankanTTS()
