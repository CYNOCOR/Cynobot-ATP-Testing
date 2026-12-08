"""Hybrid Local + Gemini voice session pipeline for Cynobot.

Pipeline flow:
  Browser Mic (SmallWebRTC + RNNoise/DeepFilter)
    -> CrowdGateProcessor (proximity RMS gate + half-duplex + wake handoff)
    -> LobbySTTProcessor (faster-whisper distil-large-v3 INT8 + IIT/LK prompt)
    -> HybridBrainProcessor (Tier 1 FAQ -> Tier 2 Qwen2.5-3B -> Tier 3 Gemini + self-learn)
    -> LocalTTSProcessor (custom fine-tuned Sri Lankan female ONNX voice)
    -> Browser Speaker (SmallWebRTC)

Works 100% offline using Tier 1 + Tier 2 whenever Wi-Fi or Gemini quota is unavailable,
and shares the exact same StateBus, DisplayObserver, Chest cards, and Face sync.
"""

from __future__ import annotations

import asyncio
import os

from loguru import logger

from pipecat.frames.frames import (
    Frame,
    InputTextRawFrame,
    TextFrame,
    TranscriptionFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner

from cyno import assistant, knowledge, wake
from cyno.brain import HybridBrain, brain as default_brain
from cyno.bus import DEFAULT_STATE, StateBus
from cyno.stats import stats
from cyno.stt_lobby import LobbySTTProcessor, lobby_transcriber
from cyno.tts_local import LocalTTSProcessor, local_tts


class _AlwaysReadyLLMStub:
    """Satisfies CrowdGateProcessor's ready_for_audio check for local-first pipelines."""

    ready_for_audio = True


class HybridBrainProcessor(FrameProcessor):
    """Consumes TranscriptionFrames / InputTextRawFrames and emits spoken TextFrames."""

    def __init__(self, bus: StateBus, brain: HybridBrain = default_brain):
        super().__init__()
        self._bus = bus
        self._brain = brain
        self._history: list[dict] = []

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        # Direct system lines (e.g., Word Chain engine or greeting) bypass the brain.
        if isinstance(frame, InputTextRawFrame) and frame.text.strip():
            text = frame.text.strip()
            if "[SYSTEM - WORD CHAIN ENGINE]" in text and ":" in text:
                text = text.split(":", 1)[1].strip()
            await self.push_frame(TextFrame(text=text), FrameDirection.DOWNSTREAM)
            return

        if not isinstance(frame, TranscriptionFrame) or not frame.text.strip():
            await self.push_frame(frame, direction)
            return

        user_text = frame.text.strip()
        await self._bus.update(
            expression="THINKING",
            flow_step="CONVERSE",
            user_text=user_text,
        )

        reply = await self._brain.answer(user_text, history=self._history)
        if not reply.text:
            await self._bus.update(expression="IDLE")
            return

        self._history.append({"role": "user", "content": user_text})
        self._history.append({"role": "assistant", "content": reply.text})
        if len(self._history) > 10:
            self._history = self._history[-10:]

        # Show matching chest card immediately if a curated KB fact was matched.
        if reply.matched and reply.matched.kb_entry:
            await self._bus.update(card=knowledge.card(reply.matched.kb_entry))
        else:
            picked = knowledge.pick_card(
                user_text, reply.text, confirmed_only=assistant.load()["strict"]
            )
            if picked:
                await self._bus.update(card=knowledge.card(picked[1]))

        logger.info(
            f"[HybridPipeline] tier={reply.tier} learned={reply.learned} reply={reply.text!r}"
        )
        await self.push_frame(TextFrame(text=reply.text), FrameDirection.DOWNSTREAM)


async def run_hybrid_voice_session(connection: SmallWebRTCConnection, bus: StateBus):
    """Run a full bidirectional voice session using Local STT + Hybrid Brain + Local Sri Lankan TTS."""
    from cyno.voice import (
        CrowdGateProcessor,
        DisplayObserver,
        _make_noise_filter,
        _watch_idle,
        wordchain_session,
    )

    wake_cfg = wake.load_settings()
    handoff = wake.claim_handoff()
    has_wake_question = bool(
        handoff and handoff.has_trailing_speech and len(handoff.pcm) >= wake.BYTES_PER_SEC * 0.15
    )
    handoff_pcm = bytes(handoff.pcm) if has_wake_question else b""
    starting_wc = wordchain_session.active and not wordchain_session.paused

    logger.info(
        "Starting Hybrid Local Sri Lankan Voice session"
        + (f" (wake={handoff.phrase!r})" if handoff else " (manual/game tap)")
    )
    stats.session_start("HYBRID")
    await bus.update(voice_status="CONNECTING", voice_mode="HYBRID", session_end=None, wake_status="OFF")

    audio_filter = _make_noise_filter(wake_cfg["noise_suppression"])
    transport = SmallWebRTCTransport(
        webrtc_connection=connection,
        params=TransportParams(
            audio_in_enabled=True,
            audio_in_filter=audio_filter,
            audio_out_enabled=True,
        ),
    )

    observer = DisplayObserver(bus)
    gate = CrowdGateProcessor(_AlwaysReadyLLMStub(), observer, bus, handoff_pcm=handoff_pcm)
    stt = LobbySTTProcessor(transcriber=lobby_transcriber)
    brain_proc = HybridBrainProcessor(bus=bus, brain=default_brain)
    tts = LocalTTSProcessor(tts=local_tts)

    pipeline = Pipeline([transport.input(), gate, stt, brain_proc, tts, transport.output()])
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True),
        observers=[observer],
        idle_timeout_secs=None,
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    idle_watch = None

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        nonlocal idle_watch
        logger.info("Chest display connected (Hybrid mode)")
        observer.last_activity = asyncio.get_running_loop().time()
        idle_watch = asyncio.create_task(_watch_idle(observer, runner, bus))

        if starting_wc:
            say = (
                f"Let's play Word Chain! My word is {wordchain_session.bot_word.capitalize()}. "
                f"Your letter is {wordchain_session.expected_letter}."
            )
            await bus.update(
                voice_status="LIVE",
                expression="GREET",
                flow_step="CONVERSE",
                card=None,
                user_text="",
                wordchain=wordchain_session.snapshot(),
            )
            await worker.queue_frames([InputTextRawFrame(text=say)])
            return

        if has_wake_question and handoff and handoff.trailing_text:
            await bus.update(
                voice_status="LIVE",
                expression="THINKING",
                flow_step="CONVERSE",
                card=None,
                user_text=handoff.trailing_text,
                last_spoken_text="",
            )
            await worker.queue_frames(
                [TranscriptionFrame(text=handoff.trailing_text, user_id="visitor", timestamp="0")]
            )
            return

        greeting_text = os.getenv(
            "HYBRID_GREETING_TEXT",
            "Ayubowan and welcome to IIT! I'm Cynobot. How can I help you today?",
        )
        await bus.update(
            voice_status="LIVE",
            expression="GREET",
            flow_step="GREET",
            card=None,
            user_text="",
        )
        await worker.queue_frames([InputTextRawFrame(text=greeting_text)])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Chest display disconnected (Hybrid mode)")
        await runner.cancel()

    try:
        await runner.run()
    finally:
        if idle_watch:
            idle_watch.cancel()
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
        logger.info("Hybrid voice session ended")
