"""Crash recovery and the words spoken right after "Hey Cynox". Run: PYTHONPATH=. python tests/test_recovery.py"""

import asyncio
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from cyno import kiosk, voice, wake

# Stands in for the Qt window program: same messages, no screen needed.
FAKE_WINDOWS = """
import json, sys
print(json.dumps({"event": "ready", "screens": []}), flush=True)
for line in sys.stdin:
    m = json.loads(line)
    if m["cmd"] == "quit": break
    if m["cmd"] in ("open", "close"):
        print(json.dumps({"event": "opened" if m["cmd"] == "open" else "closed", "id": m["id"], "kiosk": m.get("kiosk"), "screen": 0, "seq": m["seq"]}), flush=True)
"""


def until(check, secs=30.0):  # a busy computer can take a while to start a program
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def test_windows_come_back():
    kiosk.OPEN_WINDOWS = Path(tempfile.mkdtemp()) / "open_windows.json"
    kiosk.native_available = lambda: True
    kiosk._NativeHost._cmd_argv = lambda self: [sys.executable, "-c", FAKE_WINDOWS]
    host = kiosk._host = kiosk._NativeHost()
    is_open = lambda w: host.windows_snapshot()[w]["open"]

    assert host.open_window("chest", "http://x/chest/?kiosk=1", kiosk=True, fullscreen=True)
    assert host.open_window("face", "http://x/face/")
    first = host._proc.pid
    os.kill(first, signal.SIGKILL)
    assert until(lambda: host._proc and host._proc.pid != first and is_open("chest") and is_open("face")), "windows did not come back"
    assert host.is_kiosk_open(), "the chest must come back locked"

    host.close_window("face")
    second = host._proc.pid
    os.kill(second, signal.SIGKILL)
    assert until(lambda: host._proc and host._proc.pid != second and is_open("chest"))
    time.sleep(0.5)
    assert not is_open("face"), "a window closed on purpose must stay closed"

    # The server itself crashed: the next one reopens them, but only if told it was a crash.
    saved = kiosk.OPEN_WINDOWS.read_text()
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
        host.shutdown()
        assert not kiosk.OPEN_WINDOWS.exists(), "a normal stop forgets the windows"
        host = kiosk._host = kiosk._NativeHost()
        kiosk.OPEN_WINDOWS.write_text(saved)
        kiosk.restore_windows(port, after_crash=False)
        assert not host.windows_snapshot()["chest"]["open"] and not kiosk.OPEN_WINDOWS.exists()
        kiosk.OPEN_WINDOWS.write_text(saved)
        kiosk.restore_windows(port, after_crash=True)
        assert host.is_kiosk_open()
    host.shutdown()


def test_words_after_the_wake_word():
    second = wake.BYTES_PER_SEC
    wake.create_handoff("Hey Cynox", "", b"", False)
    h = wake.claim_handoff()
    for _ in range(10):  # still talking while the link is being made
        h.append_pcm(b"\1\0" * (second // 20), True)
    assert len(h.take_speech()) == second, "speech after the claim was lost"
    h.append_pcm(b"\1\0" * 800, True)
    assert len(h.pcm) == second, "nothing is added once the link carries the voice"
    wake.create_handoff("Hey Cynox", "", b"", False)
    quiet = wake.claim_handoff()
    quiet.append_pcm(bytes(second), False)
    assert quiet.take_speech() == b"", "silence is not a question"


def test_early_speech_waits_for_gemini():
    from pipecat.frames.frames import InputAudioRawFrame
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    class Llm:
        ready_for_audio = False

    class Observer:
        bot_speaking, last_bot_stopped_at = False, 0.0

    sent = []

    async def run():
        gate = voice.CrowdGateProcessor(Llm(), Observer(), None)

        async def keep(frame, direction=None):
            sent.append(frame.audio)

        async def nothing(self, frame, direction):
            pass

        FrameProcessor.process_frame, saved = nothing, FrameProcessor.process_frame
        gate.push_frame = keep
        loud = lambda n: InputAudioRawFrame(audio=bytes([n, 64]) * 320, sample_rate=16000, num_channels=1)
        try:
            await gate.process_frame(loud(1), FrameDirection.DOWNSTREAM)
            await gate.process_frame(loud(2), FrameDirection.DOWNSTREAM)
            assert not sent, "sent before Gemini could hear it"
            assert gate.set_handoff(bytes([9, 64]) * 320)
            gate._llm.ready_for_audio = True
            await gate.process_frame(loud(3), FrameDirection.DOWNSTREAM)
        finally:
            FrameProcessor.process_frame = saved
        assert not gate.set_handoff(b"late")

    asyncio.run(run())
    assert [a[0] for a in sent] == [9, 1, 2, 3], [a[0] for a in sent]


def test_supervisor():
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    env = {**os.environ, "PORT": str(port), "CYNO_CHECK_SECS": "1"}
    sup = subprocess.Popen([sys.executable, "-m", "cyno.supervise"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def up():
        try:
            return urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2).status == 200
        except OSError:
            return False

    def server():
        import psutil

        kids = psutil.Process(sup.pid).children()
        return kids[0].pid if kids else None

    try:
        assert until(up, 60), "server did not start"
        first = server()
        os.kill(first, signal.SIGKILL)
        assert until(lambda: server() not in (None, first) and up(), 60), "not restarted after a crash"
        second = server()
        sup.send_signal(signal.SIGTERM)
        assert sup.wait(timeout=20) == 0
        assert until(lambda: not up(), 5), "the server kept running after a stop"
        import psutil

        assert not psutil.pid_exists(second)
    finally:
        if sup.poll() is None:
            sup.terminate()
            sup.wait(timeout=20)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print("ok ", name)
