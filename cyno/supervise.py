"""Keeps the Cyno server running: starts it again if it crashes or stops answering.

Run by start-linux.sh and start-mac.sh:  python -m cyno.supervise
Stopping it on purpose (Ctrl+C, `remote-debian.sh stop`, logging out) really stops it.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request

CHECK_SECS = float(os.getenv("CYNO_CHECK_SECS", "10"))
MAX_MISSED = 6  # about a minute and a half without an answer: the server is stuck, not just busy
STEADY_SECS = 30  # ran at least this long: the next crash starts again from a short wait
ON_PURPOSE = {0, -signal.SIGTERM, -signal.SIGINT, 128 + signal.SIGTERM, 128 + signal.SIGINT}


def _light() -> dict[str, str]:
    """Settings that keep the maths libraries from using more of the computer than they need."""
    threads = str(min(4, max(2, (os.cpu_count() or 4) // 2)))
    want = {name: threads for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS", "ORT_NUM_THREADS")}
    want["OMP_WAIT_POLICY"] = "PASSIVE"  # a thread with nothing to do sleeps instead of spinning
    want["PYTHONUNBUFFERED"] = "1"
    if sys.platform.startswith("linux"):
        want["MALLOC_ARENA_MAX"] = "2"  # several hundred MB less memory with many threads
        want["MALLOC_TRIM_THRESHOLD_"] = "131072"  # hand freed memory back to the system
    return {k: v for k, v in want.items() if k not in os.environ}


def _say(text: str) -> None:
    print(f"[supervise] {text}", flush=True)


def _answers(port: str, timeout: float = 5.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=timeout) as r:
            return r.status == 200
    except OSError:
        return False


def _run_once(port: str, stop: threading.Event, restarted: bool) -> int:
    env = {**os.environ, **_light(), "CYNO_RESTARTED": "1" if restarted else "0"}
    # Its own session, so Ctrl+C reaches it once (from us) and it can close the windows properly.
    proc = subprocess.Popen([sys.executable, "-m", "cyno.server"], env=env, start_new_session=True)
    healthy, missed, next_check = False, 0, time.monotonic() + CHECK_SECS
    while proc.poll() is None:
        if stop.wait(0.3):
            proc.terminate()
            try:
                return proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.kill()
                return proc.wait()
        if time.monotonic() < next_check:
            continue
        if _answers(port):
            healthy, missed = True, 0
        elif healthy:  # never counts while it is still starting up
            missed += 1
            if missed >= MAX_MISSED:
                _say("The server stopped answering. Restarting it.")
                proc.kill()
                proc.wait()
                return 1
        next_check = time.monotonic() + CHECK_SECS
    return proc.returncode


def main() -> int:
    from dotenv import dotenv_values

    port = str(dotenv_values(".env").get("PORT") or os.getenv("PORT") or "7860")  # same order as the server
    if _answers(port, timeout=2):
        _say(f"Cyno is already running on port {port}.")
        return 1
    stop = threading.Event()
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop.set())
    quick_crashes, restarted = 0, False
    while True:
        began = time.monotonic()
        code = _run_once(port, stop, restarted)
        if stop.is_set() or code in ON_PURPOSE:
            return 0
        quick_crashes = 0 if time.monotonic() - began >= STEADY_SECS else quick_crashes + 1
        wait = min(2 * 2**quick_crashes, 60)
        _say(f"The server stopped by itself (code {code}). Starting it again in {wait} s.")
        if stop.wait(wait):
            return 0
        restarted = True


if __name__ == "__main__":
    raise SystemExit(main())
