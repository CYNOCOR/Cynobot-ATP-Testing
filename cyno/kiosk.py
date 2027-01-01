"""Locked chest screen (kiosk + PIN) and native wrapped display window manager.

On Debian Linux (and any system with PyQt6-WebEngine installed), Cynobot opens both
the Chest touchscreen (/chest/) and Face display (/face/) inside its own lightweight
wrapped window host (cyno.window) — no external Chrome, Edge, or Firefox needed:
  - Both displays share a single Chromium GPU/network process for low RAM usage.
  - Locked Chest mode is frameless, fullscreen, always-on-top, and blocks Alt+F4 / window
    close until staff unlock it via the on-screen PIN pad or Cyno Control.

If PyQt6-WebEngine is not installed (e.g. an existing macOS/Windows dev setup), it
seamlessly falls back to Chrome/Edge kiosk mode and the system web browser.

- data/kiosk.json        the PIN (salted hash, never the PIN itself)
- data/display_profile/  lightweight profile for native wrapped windows
- data/kiosk_profile/    fallback browser kiosk profile (macOS/Windows without PyQt6)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from loguru import logger

from cyno import window as cyno_window
from cyno.files import save_json

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PATH = DATA / "kiosk.json"
OPEN_WINDOWS = DATA / "open_windows.json"
PROFILE = DATA / "kiosk_profile"

MAX_TRIES = 5  # wrong PINs before the pad locks
LOCKOUT_SECS = 60

_proc: subprocess.Popen | None = None  # fallback Chrome/Edge kiosk process
_fails = 0
_locked_until = 0.0
# Cyno Control proves it is the operator (not the chest page) with this token, read from disk.
TOKEN = secrets.token_urlsafe(24)


def _has_gui_session() -> bool:
    if platform.system() != "Linux":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def native_available() -> bool:
    """True when our low-resource wrapped window engine can open windows on this machine."""
    return cyno_window.is_available() and _has_gui_session()


class _NativeHost:
    """Manages the single shared `python -m cyno.window --host` child process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._seq = 0
        self._win_seq: dict[str, int] = {"chest": 0, "face": 0}
        self._screens: list[dict[str, Any]] = []
        self._wanted: dict[str, dict[str, Any]] = {}  # windows that should be up, and how they were opened
        self._crashes: list[float] = []
        self._windows: dict[str, dict[str, Any]] = {
            "chest": {"open": False, "kiosk": False, "screen": None},
            "face": {"open": False, "kiosk": False, "screen": None},
        }

    def _save_wanted(self) -> None:
        """Remember the open windows on disk, so a server that crashed can bring them back."""
        try:
            if self._wanted:
                DATA.mkdir(parents=True, exist_ok=True)
                save_json(OPEN_WINDOWS, self._wanted)
            else:
                OPEN_WINDOWS.unlink(missing_ok=True)
        except OSError:
            pass

    def _running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _cmd_argv(self) -> list[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, "--window", "--host"]
        return [sys.executable, "-m", "cyno.window", "--host"]

    def _reader(self, proc: subprocess.Popen) -> None:
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.strip()
                if not line.startswith("{"):
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                ev = msg.get("event")
                with self._lock:
                    if ev in ("ready", "screens") and isinstance(msg.get("screens"), list):
                        self._screens = msg["screens"]
                        if ev == "ready":
                            self._ready.set()
                    elif ev in ("opened", "closed"):
                        wid = str(msg.get("id") or "")
                        ev_seq = msg.get("seq")
                        if wid in self._windows:
                            if isinstance(ev_seq, int) and ev_seq < self._win_seq.get(wid, 0):
                                continue  # ignore stale async event superseded by a newer command
                            if ev == "opened":
                                self._windows[wid] = {
                                    "open": True,
                                    "kiosk": bool(msg.get("kiosk")),
                                    "screen": msg.get("screen"),
                                }
                            else:
                                self._windows[wid] = {"open": False, "kiosk": False, "screen": None}
                                self._wanted.pop(wid, None)  # closed on purpose
                                self._save_wanted()
        except Exception:
            pass
        finally:
            proc.wait()
            revive: dict[str, dict[str, Any]] = {}
            with self._lock:
                if proc is self._proc:   # nobody asked it to stop
                    revive = dict(self._wanted)
                    for wid in self._windows:
                        self._windows[wid] = {"open": False, "kiosk": False, "screen": None}
                    self._proc = None
                    self._ready.clear()
            if revive:
                self._revive(revive)

    def _revive(self, windows: dict[str, dict[str, Any]]) -> None:
        """The window program died. Without this, visitors would be looking at the desktop."""
        now = time.monotonic()
        self._crashes = [t for t in self._crashes if now - t < 600] + [now]
        wait = min(1.5 ** len(self._crashes), 60.0)  # quick at first, patient if it keeps happening
        logger.error(f"Display windows stopped unexpectedly ({len(self._crashes)} in 10 min). Reopening in {wait:.0f}s")
        time.sleep(wait)
        for win_id, how in windows.items():
            with self._lock:
                if self._wanted.get(win_id) != how:
                    continue  # closed or opened differently meanwhile
            self.open_window(win_id, **how)

    def ensure_started(self) -> bool:
        with self._lock:
            if self._running():
                return True
            if not native_available():
                return False
            self._ready.clear()
            kwargs: dict[str, Any] = {}
            if platform.system() == "Windows":
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            try:
                proc = subprocess.Popen(
                    self._cmd_argv(),
                    cwd=ROOT,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    bufsize=1,
                    **kwargs,
                )
            except OSError:
                return False
            self._proc = proc
            threading.Thread(target=self._reader, args=(proc,), daemon=True).start()
        self._ready.wait(timeout=15.0)
        return self._running()

    def send(self, payload: dict[str, Any]) -> bool:
        if not self.ensure_started():
            return False
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None or proc.stdin is None:
                return False
            try:
                proc.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
                proc.stdin.flush()
                return True
            except OSError:
                return False

    def open_window(
        self,
        win_id: str,
        url: str,
        kiosk: bool = False,
        fullscreen: bool = False,
        screen: Any = "auto",
    ) -> bool:
        with self._lock:
            self._seq += 1
            seq = self._seq
            self._win_seq[win_id] = seq
            self._wanted[win_id] = {"url": url, "kiosk": bool(kiosk), "fullscreen": bool(fullscreen), "screen": screen}
            self._save_wanted()
        ok = self.send({
            "cmd": "open",
            "id": win_id,
            "url": url,
            "kiosk": bool(kiosk),
            "fullscreen": bool(fullscreen),
            "screen": screen,
            "seq": seq,
        })
        if ok:
            with self._lock:
                if win_id in self._windows and self._win_seq.get(win_id) == seq:
                    self._windows[win_id]["open"] = True
                    self._windows[win_id]["kiosk"] = bool(kiosk)
        else:
            with self._lock:
                self._wanted.pop(win_id, None)
                self._save_wanted()
        return ok

    def close_window(self, win_id: str) -> None:
        with self._lock:
            running = self._running()
            self._wanted.pop(win_id, None)
            self._save_wanted()
            self._seq += 1
            seq = self._seq
            self._win_seq[win_id] = seq
            if win_id in self._windows:
                self._windows[win_id] = {"open": False, "kiosk": False, "screen": None}
        if running:
            self.send({"cmd": "close", "id": win_id, "seq": seq})

    def is_kiosk_open(self) -> bool:
        with self._lock:
            return self._running() and bool(self._windows["chest"]["open"] and self._windows["chest"]["kiosk"])

    def screens_list(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._screens)

    def windows_snapshot(self, browser_kiosk_open: bool = False) -> dict[str, dict[str, Any]]:
        with self._lock:
            snap = {k: dict(v) for k, v in self._windows.items()}
        if browser_kiosk_open and not snap["chest"]["open"]:
            snap["chest"] = {"open": True, "kiosk": True, "screen": None}
        return snap

    def shutdown(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._wanted.clear()
            self._save_wanted()
            for wid in self._windows:
                self._windows[wid] = {"open": False, "kiosk": False, "screen": None}
            self._ready.clear()
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.write('{"cmd":"quit"}\n')
                    proc.stdin.flush()
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()


_host = _NativeHost()


def restore_windows(port: int, after_crash: bool) -> None:
    """At startup. After a crash, reopen the windows that were up; otherwise forget them."""
    try:
        windows = json.loads(OPEN_WINDOWS.read_text(encoding="utf-8"))
        OPEN_WINDOWS.unlink(missing_ok=True)
    except (OSError, ValueError):
        return
    if not after_crash:
        return
    for _ in range(60):  # the pages need the server to be answering
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            break
        except OSError:
            time.sleep(0.5)
    for win_id, how in windows.items():
        if win_id in ("chest", "face") and not _host.windows_snapshot()[win_id]["open"]:
            logger.info(f"Reopening the {win_id} window after a crash")
            _host.open_window(win_id, **how)


def _read() -> dict:
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _hash(pin: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200_000).hex()


def has_pin() -> bool:
    data = _read()
    return bool(data.get("pin_hash") and data.get("salt"))


def set_pin(pin: str):
    pin = str(pin).strip()
    if not (pin.isdigit() and 4 <= len(pin) <= 8):
        raise ValueError("The PIN must be 4 to 8 digits.")
    salt = secrets.token_hex(16)
    data = _read()
    data.update(salt=salt, pin_hash=_hash(pin, salt))
    DATA.mkdir(parents=True, exist_ok=True)
    save_json(PATH, data, private=True)


def publish_token():
    """Called when the server starts: lets Cyno Control (same computer) open and close displays."""
    data = _read()
    data["token"] = TOKEN
    DATA.mkdir(parents=True, exist_ok=True)
    save_json(PATH, data, private=True)


def read_token() -> str:
    return _read().get("token", "")


def token_ok(token: str) -> bool:
    return bool(token) and hmac.compare_digest(str(token), TOKEN)


def check_pin(pin: str) -> dict:
    """{"ok": bool, "wait": seconds the pad is locked, "left": tries left}."""
    global _fails, _locked_until
    now = time.time()
    if now < _locked_until:
        return {"ok": False, "wait": int(_locked_until - now) + 1, "left": 0}
    data = _read()
    good = has_pin() and hmac.compare_digest(_hash(str(pin), data["salt"]), data["pin_hash"])
    if good:
        _fails = 0
        return {"ok": True, "wait": 0, "left": MAX_TRIES}
    _fails += 1
    if _fails >= MAX_TRIES:
        _fails, _locked_until = 0, now + LOCKOUT_SECS
        return {"ok": False, "wait": LOCKOUT_SECS, "left": 0}
    return {"ok": False, "wait": 0, "left": MAX_TRIES - _fails}


def find_browser() -> str | None:
    """Fallback external browser (Chrome/Chromium/Edge) when PyQt6-WebEngine isn't installed."""
    system = platform.system()
    if system == "Darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ]
    elif system == "Windows":
        roots = [os.environ.get(v, "") for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        candidates = [str(Path(r) / sub) for r in roots if r for sub in (
            r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe")]
    else:
        candidates = []
    for name in ("google-chrome", "google-chrome-stable", "chrome", "chromium", "chromium-browser", "microsoft-edge", "msedge"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    return next((c for c in candidates if c and Path(c).is_file()), None)


def _browser_is_open() -> bool:
    return _proc is not None and _proc.poll() is None


def is_open() -> bool:
    """True when the locked kiosk chest window is currently open."""
    return _host.is_kiosk_open() or _browser_is_open()


def open_locked(url: str, screen: Any = "auto"):
    """Open the chest screen in a locked kiosk window. Needs a PIN first, or nobody could get out."""
    global _proc
    if not has_pin():
        raise ValueError("Set a PIN first.")
    if is_open():
        return
    if native_available():
        if _host.open_window("chest", url=url, kiosk=True, fullscreen=True, screen=screen):
            return
    browser = find_browser()
    if not browser:
        raise ValueError("Install PyQt6-WebEngine (run setup-linux.sh) or Google Chrome for the locked screen.")
    PROFILE.mkdir(parents=True, exist_ok=True)
    args = [
        browser,
        "--kiosk",
        f"--user-data-dir={PROFILE}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-pinch",
        "--overscroll-history-navigation=0",
        "--disable-features=Translate,TouchpadOverscrollHistoryNavigation",
        "--disable-session-crashed-bubble",
        "--noerrdialogs",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-extensions",
        "--disable-sync",
        "--metrics-recording-only",
        "--use-fake-ui-for-media-stream",
        "--autoplay-policy=no-user-gesture-required",
        url,
    ]
    _proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_display(page: str, url: str, fullscreen: bool = False, screen: Any = "auto") -> dict:
    """Open Chest or Face inside our low-resource wrapped window (falls back to browser if unavailable)."""
    win_id = "face" if page == "face" else "chest"
    if win_id == "chest" and _host.is_kiosk_open():
        # Never downgrade an active locked kiosk window without unlocking first.
        return status()
    if native_available() and _host.open_window(win_id, url=url, kiosk=False, fullscreen=fullscreen, screen=screen):
        return status()
    webbrowser.open(url)
    return status()


def close_display(page: str) -> dict:
    """Close Chest or Face wrapped window (without closing the other display)."""
    win_id = "face" if page == "face" else "chest"
    if win_id == "chest":
        close()
    else:
        _host.close_window("face")
    return status()


def close():
    """Unlock and close the locked chest kiosk window (leaves the Face display running)."""
    global _proc
    _host.close_window("chest")
    if _proc is not None and _proc.poll() is None:
        children = []
        try:
            import psutil

            children = psutil.Process(_proc.pid).children(recursive=True)
            for child in children:
                try:
                    child.terminate()
                except psutil.Error:
                    pass
        except Exception:
            pass
        _proc.terminate()
        try:
            _proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            for child in children:
                try:
                    child.kill()
                except Exception:
                    pass
            _proc.kill()
    _proc = None


def shutdown_all():
    """Close all wrapped display windows and fallback kiosk browser when the server stops."""
    close()
    _host.shutdown()


def query_screens() -> list[dict[str, Any]]:
    """Return connected monitor info from the wrapped window host (starts host briefly if needed)."""
    if native_available():
        _host.ensure_started()
    return _host.screens_list()


def status() -> dict:
    native_ok = native_available()
    b_open = _browser_is_open()
    return {
        "has_pin": has_pin(),
        "open": _host.is_kiosk_open() or b_open,
        "browser": bool(native_ok or find_browser()),
        "native": native_ok,
        "engine": "native" if native_ok else ("browser" if find_browser() else "none"),
        "screens": _host.screens_list(),
        "windows": _host.windows_snapshot(browser_kiosk_open=b_open),
    }
