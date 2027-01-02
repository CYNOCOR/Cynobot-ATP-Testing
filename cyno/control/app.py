"""Cyno Control: a desktop app to run, watch and configure the robot brain.

    python -m cyno.control

A native window (pywebview: WebKit on macOS, Edge WebView2 on Windows) showing ui.html.
The methods of `Api` are callable from the page as window.pywebview.api.<name>().
"""

import base64
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from pathlib import Path

import httpx
import psutil
import webview

from cyno.control import envfile

ROOT = envfile.ROOT
UI = Path(__file__).resolve().parent / "ui.html"
PREFS = ROOT / ".cyno-control.json"
SYS = platform.system()
IS_WIN = SYS == "Windows"
IS_MAC = SYS == "Darwin"
IS_LINUX = SYS == "Linux"
SETUP_SCRIPT = "setup-windows.bat" if IS_WIN else ("setup-mac.sh" if IS_MAC else "setup-linux.sh")
UPDATE_SCRIPT = "update-windows.bat" if IS_WIN else ("update-mac.sh" if IS_MAC else "update-linux.sh")

# All 30 Google Gemini Live HD native audio prebuilt voices (value, human label).
GEMINI_VOICES = [
    {"value": "Aoede", "label": "Aoede — Breezy, natural (Female)"},
    {"value": "Sulafat", "label": "Sulafat — Warm, welcoming (Female)"},
    {"value": "Zephyr", "label": "Zephyr — Bright, clear (Female)"},
    {"value": "Puck", "label": "Puck — Upbeat, lively (Male)"},
    {"value": "Achird", "label": "Achird — Friendly (Male)"},
    {"value": "Kore", "label": "Kore — Firm, confident (Female)"},
    {"value": "Charon", "label": "Charon — Informative (Male)"},
    {"value": "Fenrir", "label": "Fenrir — Excitable, expressive (Male)"},
    {"value": "Leda", "label": "Leda — Youthful (Female)"},
    {"value": "Orus", "label": "Orus — Firm (Male)"},
    {"value": "Callirrhoe", "label": "Callirrhoe — Easy-going (Female)"},
    {"value": "Autonoe", "label": "Autonoe — Bright (Female)"},
    {"value": "Enceladus", "label": "Enceladus — Breathy (Male)"},
    {"value": "Iapetus", "label": "Iapetus — Clear (Male)"},
    {"value": "Umbriel", "label": "Umbriel — Easy-going (Male)"},
    {"value": "Algieba", "label": "Algieba — Smooth (Male)"},
    {"value": "Despina", "label": "Despina — Smooth (Female)"},
    {"value": "Erinome", "label": "Erinome — Clear (Female)"},
    {"value": "Algenib", "label": "Algenib — Gravelly (Male)"},
    {"value": "Rasalgethi", "label": "Rasalgethi — Informative narrator (Male)"},
    {"value": "Laomedeia", "label": "Laomedeia — Upbeat (Female)"},
    {"value": "Achernar", "label": "Achernar — Soft (Female)"},
    {"value": "Alnilam", "label": "Alnilam — Confident (Male)"},
    {"value": "Schedar", "label": "Schedar — Even, steady (Male)"},
    {"value": "Gacrux", "label": "Gacrux — Mature (Female)"},
    {"value": "Pulcherrima", "label": "Pulcherrima — Forward (Male)"},
    {"value": "Zubenelgenubi", "label": "Zubenelgenubi — Casual (Male)"},
    {"value": "Vindemiatrix", "label": "Vindemiatrix — Gentle (Female)"},
    {"value": "Sadachbia", "label": "Sadachbia — Lively (Male)"},
    {"value": "Sadaltager", "label": "Sadaltager — Knowledgeable (Male)"},
]
WAKE_MODELS = ["tiny.en", "base.en"]

# (key, default) for every setting shown in the app, besides the API key.
SETTINGS = {
    "GEMINI_VOICE": "Aoede",
    "GEMINI_MODEL": "",
    "CYNO_LANGUAGES": "en-US",
    "WAKE_WHISPER_MODEL": "tiny.en",
    "PORT": "7860",
    "CYNO_IDLE_SECS": "25",
    "CYNO_DEBUG": "",
}


def _child_env() -> dict:
    env = dict(os.environ)
    # Cyno's settings come from .env (the server loads it); don't let stale shell values override it.
    for key in [*SETTINGS, "GOOGLE_API_KEY", "GOOGLE_API_KEYS", "SUPABASE_URL", "SUPABASE_KEY", "CYNO_ROBOT_ID", "CYNO_ROBOT_TOKEN", "CYNO_SYNC_INTERVAL_SECS"]:
        env.pop(key, None)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONUTF8"] = "1"  # loguru prints non-ASCII; Windows consoles default to cp1252
    # Cap native thread pools to physical cores (max 4) so Whisper/ONNX/NumPy never starve UI or hyperthreads,
    # and stop OpenMP busy-spinning so laptops stay cool.
    phys = psutil.cpu_count(logical=False) or max(2, (os.cpu_count() or 4) // 2)
    threads = str(min(4, max(2, phys)))
    env.setdefault("OMP_NUM_THREADS", threads)
    env.setdefault("OMP_WAIT_POLICY", "PASSIVE")
    env.setdefault("OPENBLAS_NUM_THREADS", threads)
    env.setdefault("MKL_NUM_THREADS", threads)
    env.setdefault("VECLIB_MAXIMUM_THREADS", threads)
    env.setdefault("NUMEXPR_NUM_THREADS", threads)
    env.setdefault("ORT_NUM_THREADS", threads)
    env.setdefault("CT2_VERBOSE", "0")
    if sys.platform.startswith("linux"):
        # Prevents glibc multi-thread arena bloat on Debian 13 (saves ~200-500 MB RAM).
        env.setdefault("MALLOC_ARENA_MAX", "2")
    env.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    return env


def _explain_failure(code: int, tail: list[str]) -> dict:
    """Turn the end of the server's output into one plain sentence for the Overview page."""
    text = "\n".join(tail)
    fix = UPDATE_SCRIPT
    m = re.search(r"No module named '([\w\.]+)'", text)
    if m:
        detail = f"A Python package is missing ({m.group(1).split('.')[0]}). Run {fix}, then press Start Cyno."
    elif re.search(r"address already in use|Errno 48|Errno 98|WinError 10048|only one usage of each socket", text, re.I):
        detail = "Another program is using Cyno's port. Stop the other Cyno or change the port in Settings."
    elif "does not exist" in text and "Directory" in text:
        detail = "A folder the server needs is missing. Copy the whole cyno-brain folder again."
    else:
        last = next((l for l in reversed(tail) if re.search(r"Error|Exception|error:", l)), tail[-1] if tail else "")
        detail = re.sub(r"^\d{4}-\d\d-\d\d [\d:.]+ \| \w+\s+\| ", "", last).strip()[:160] or f"It exited with code {code}."
    return {"title": "Cyno stopped with an error", "detail": detail, "code": code}


def _open_path(path: Path):
    if IS_WIN:
        os.startfile(path)  # noqa: S606
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class Api:
    def __init__(self):
        self._proc: subprocess.Popen | None = None
        self._started_at: float | None = None
        self._logs: deque[tuple[int, str]] = deque(maxlen=3000)
        self._log_seq = 0
        self._gemini_ok: bool | None = None
        self._lock = threading.Lock()
        self._stopping = False  # we asked the server to stop, so its exit is not a failure
        self._tuning: str | None = None  # result of the last wake word check
        self._failure: dict | None = None  # why the server last stopped by itself
        self._http = httpx.Client(timeout=1.5)  # persistent keep-alive pool (avoids socket churn on Windows)
        psutil.cpu_percent(None)  # prime the CPU meter
        threading.Thread(target=self._watch_gemini, daemon=True).start()

    # ---------- helpers ----------

    def _port(self) -> int:
        return int(envfile.read().get("PORT") or 7860)

    def _base(self) -> str:
        return f"http://localhost:{self._port()}"

    def _get(self, url: str, timeout=1.0):
        try:
            return self._http.get(url, timeout=timeout).json()
        except Exception:
            return None

    def _log(self, line: str):
        with self._lock:
            self._log_seq += 1
            self._logs.append((self._log_seq, line.rstrip()))

    def _pump(self, proc: subprocess.Popen):
        tail: deque[str] = deque(maxlen=40)
        for line in proc.stdout:
            self._log(line)
            if line.strip():
                tail.append(line.rstrip())
        code = proc.wait()
        self._log(f"--- server exited (code {code}) ---")
        if code != 0 and not self._stopping and proc is self._proc:
            self._failure = _explain_failure(code, list(tail))
            # It was running well and crashed: bring it back. One that fails at once has a problem to show instead.
            if time.time() - (self._started_at or time.time()) >= 30:
                time.sleep(2)
                if proc is self._proc and not self._stopping:
                    self._log("--- restarting the server after a crash ---")
                    self.start_server(after_crash=True)

    def _watch_gemini(self):
        while True:
            try:
                socket.create_connection(("generativelanguage.googleapis.com", 443), timeout=3).close()
                self._gemini_ok = True
            except OSError:
                self._gemini_ok = False
            time.sleep(15)

    def _owned_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    # ---------- status ----------

    def get_status(self):
        try:
            return self._status()
        except Exception as e:  # never leave the page on "Checking…"; say what broke
            self._log(f"[control] status check failed: {type(e).__name__}: {e}")
            return {"error": f"{type(e).__name__}: {e}"}

    def _status(self):
        from cyno import keys as keys_mod, sync as sync_mod, wake as wake_mod

        env = envfile.read()
        port = int(env.get("PORT") or 7860)
        summary = self._get(f"http://localhost:{port}/api/control-summary")
        state = summary.get("state") if summary else None
        stats = summary.get("stats") if summary else None
        wake_info = summary.get("wake") if summary else None
        keys_info = summary.get("keys") if summary else None
        sync_info = summary.get("sync") if summary else None
        if sync_info is None:
            sync_info = sync_mod.get_status()
        if wake_info is None:
            wcfg = wake_mod.load_settings()
            wake_info = {
                "settings": wcfg,
                "ready": False,
                "error": None,
                "model": env.get("WAKE_WHISPER_MODEL") or SETTINGS["WAKE_WHISPER_MODEL"],
                "mic": {"rms": 0.0, "gate": wcfg["mic_gate"], "passed": False, "source": "idle", "active": False},
            }
        if keys_info is None:
            keys_mod.reload_from_env()
            keys_info = keys_mod.status_snapshot()
        mem = psutil.virtual_memory()
        return {
            "server": {
                "running": state is not None,
                "owned": self._owned_running(),
                "starting": self._owned_running() and state is None,
                "uptime_s": round(time.time() - self._started_at) if self._owned_running() and self._started_at else None,
                "port": port,
            },
            "state": state,
            "stats": stats,
            "gemini": {"reachable": self._gemini_ok, "key_set": bool(keys_info["total"])},
            "keys": keys_info,
            "wake": wake_info,
            "sync": sync_info,
            "system": {
                "cpu": psutil.cpu_percent(None),
                "mem_used_gb": round(mem.used / 1e9, 1),
                "mem_total_gb": round(mem.total / 1e9, 1),
                "mem_percent": mem.percent,
            },
            "debug": env.get("CYNO_DEBUG") == "1",
            "failure": self._failure if state is None and not self._owned_running() else None,
        }

    # ---------- server ----------

    def _server_cmd(self) -> list[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, "--server"]
        return [sys.executable, "-m", "cyno.server"]

    def start_server(self, after_crash: bool = False):
        if self._owned_running():
            return {"ok": True}
        self._failure, self._stopping = None, False
        if self._get(f"{self._base()}/api/state"):
            return {"ok": False, "error": f"Another Cyno server is already using port {self._port()}. Stop it first."}
        kwargs = {}
        if IS_WIN:
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            self._proc = subprocess.Popen(
                self._server_cmd(),
                cwd=ROOT,
                env={**_child_env(), "CYNO_RESTARTED": "1" if after_crash else "0"},
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **kwargs,
            )
        except OSError as e:  # e.g. the Python in .venv is missing or damaged
            self._failure = {"title": "Cyno couldn't start", "detail": f"{e}. Run {SETUP_SCRIPT} again.", "code": None}
            return {"ok": False, "error": self._failure["detail"]}
        self._started_at = time.time()
        self._log("--- starting Cyno server ---")
        threading.Thread(target=self._pump, args=(self._proc,), daemon=True).start()
        return {"ok": True}

    def stop_server(self):
        self._stopping = True  # also calls off a restart that is about to happen
        if not self._owned_running():
            return {"ok": True}
        try:
            parent = psutil.Process(self._proc.pid)
            children = parent.children(recursive=True)
            for child in children:
                try:
                    child.terminate()
                except psutil.Error:
                    pass
        except psutil.Error:
            children = []
        self._proc.terminate()
        try:
            self._proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            for child in children:
                try:
                    child.kill()
                except psutil.Error:
                    pass
            self._proc.kill()
        self._proc = None
        self._started_at = None
        return {"ok": True}

    def restart_server(self):
        self.stop_server()
        time.sleep(0.5)
        return self.start_server()

    # ---------- live controls ----------

    def set_state(self, changes: dict):
        try:
            self._http.post(f"{self._base()}/api/state", json=changes, timeout=2)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def simulate_outage(self, blocked: bool):
        try:
            r = self._http.post(f"{self._base()}/api/debug/outage", json={"blocked": bool(blocked)}, timeout=3)
            if r.status_code == 404:
                return {"ok": False, "error": "Turn on Debug tools in Settings and restart the server."}
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def get_face_frame(self):
        from cyno import display

        return {"frame": display.load_frame(), "default": display.DEFAULT_FRAME}

    def set_face_frame(self, frame: dict):
        """Move the face's glow ring; live on the face display when the server is running."""
        from cyno import display

        try:
            r = self._http.post(f"{self._base()}/api/face-frame", json=frame, timeout=1.5)
            if r.status_code == 200:
                return {"ok": True, "live": True, "frame": r.json()}
        except Exception:
            pass
        return {"ok": True, "live": False, "frame": display.save_frame(frame)}  # applied on next start

    # ---------- games ----------

    def _notify(self, path: str, body: dict | None = None):
        """Tell the running server about a change; fine if it is stopped (it reads the files on start)."""
        try:
            return self._http.post(f"{self._base()}{path}", json=body or {}, timeout=1.5)
        except Exception:
            return None

    def get_games(self):
        from cyno import games

        return {
            "settings": games.load_settings(),
            "games": [{"id": g, "title": t, "about": about, "voice": voice} for g, (t, about, voice) in games.GAMES.items()],
            "pictures": games.puzzle_files(),
            "best": games.best_today(),
        }

    def save_games(self, changes: dict):
        from cyno import games, sync

        settings = games.save_settings(changes)
        sync.mark_local_dirty(config_section="games")
        self._notify("/api/games/reload")
        self._notify("/api/sync/poke")
        return {"ok": True, "settings": settings}

    def add_puzzle_pictures(self):
        from cyno import games, sync

        picked = webview.windows[0].create_file_dialog(
            webview.OPEN_DIALOG, allow_multiple=True, file_types=("Pictures (*.png;*.jpg;*.jpeg;*.webp)",)
        )
        if not picked:
            return {"ok": True, "pictures": games.puzzle_files()}
        try:
            for path in picked:
                added_name = games.add_puzzle_image(Path(path))
                sync.mark_local_dirty(media_item={"kind": "puzzle", "name": added_name})
        except Exception as e:
            return {"ok": False, "error": str(e)}
        self._notify("/api/games/reload")
        self._notify("/api/sync/poke")
        return {"ok": True, "pictures": games.puzzle_files()}

    def remove_puzzle_picture(self, name: str):
        from cyno import games

        games.remove_puzzle_image(name)
        self._notify("/api/games/reload")
        return {"ok": True, "pictures": games.puzzle_files()}

    def puzzle_picture_data(self, name: str):
        """Small preview for the list (the app window can't load files from the data folder directly)."""
        import base64
        from cyno import games

        path = games.PUZZLE_DIR / Path(name).name
        if not path.is_file() or path.stat().st_size > 12_000_000:
            return {"ok": False}
        kind = {"png": "png", "webp": "webp"}.get(path.suffix.lower().lstrip("."), "jpeg")
        return {"ok": True, "src": f"data:image/{kind};base64," + base64.b64encode(path.read_bytes()).decode()}

    def open_game_content(self):
        from cyno import games

        _open_path(games.CONTENT_PATH)
        return {"ok": True}

    # ---------- microphone, speaker, camera ----------

    def get_devices(self):
        from cyno import devices

        data = self._get(f"{self._base()}/api/devices")
        if data and "seen" in data:
            return {"running": True, **data}
        return {"running": False, "seen": {k: [] for k in devices.KINDS}, "chosen": devices.load()}

    def set_devices(self, choice: dict):
        from cyno import devices

        r = self._notify("/api/devices", choice)
        if r is not None and r.status_code == 200:
            return {"ok": True, "live": True, "chosen": r.json()}
        return {"ok": True, "live": False, "chosen": devices.save(choice)}

    def scan_devices(self):
        r = self._notify("/api/devices/scan")
        if r is None:
            return {"ok": False, "error": "Start Cyno and open the chest screen first."}
        return {"ok": True}

    # ---------- chest background (particle scene) ----------

    def get_chest_scene(self):
        from cyno import display

        live = self._get(f"{self._base()}/api/chest-stats")
        if live and "scene" in live:
            return {"running": True, **live}
        return {"running": False, "scene": display.load_scene(), "stats": {}}

    def set_chest_scene(self, value: str):
        from cyno import display

        r = self._notify("/api/chest-scene", {"value": value})
        if r is not None and r.status_code == 200:
            return {"ok": True, "live": True}
        try:
            display.save_scene(value)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "live": False}

    # ---------- face life (head screen) ----------

    def get_face_life(self):
        from cyno import display

        live = self._get(f"{self._base()}/api/face-life")
        return live if isinstance(live, dict) and "calm" in live else display.load_life()

    def set_face_life(self, life: dict):
        from cyno import display

        r = self._notify("/api/face-life", life)
        if r is not None and r.status_code == 200:
            return {"ok": True, "live": True}
        display.save_life({**display.load_life(), **life})
        return {"ok": True, "live": False}

    # ---------- native wrapped displays + locked chest screen ----------

    def kiosk_status(self, probe: bool = False):
        from cyno import display, kiosk

        url = f"{self._base()}/api/displays{'?probe=1' if probe else ''}"
        live = self._get(url, timeout=16.0 if probe else 1.5)
        if live and "open" in live:
            return {"running": True, **live}
        native_ok = kiosk.native_available()
        return {
            "running": False,
            "has_pin": kiosk.has_pin(),
            "open": False,
            "browser": bool(native_ok or kiosk.find_browser()),
            "native": native_ok,
            "engine": "native" if native_ok else ("browser" if kiosk.find_browser() else "none"),
            "screens": [],
            "saved_screens": display.load_screens(),
            "windows": {"chest": {"open": False, "kiosk": False}, "face": {"open": False, "kiosk": False}},
        }

    def set_kiosk_pin(self, pin: str):
        from cyno import kiosk

        try:
            kiosk.set_pin(pin)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True}

    def _kiosk(self, action: str):
        from cyno import kiosk

        try:
            r = self._http.post(f"{self._base()}/api/kiosk/{action}", json={"token": kiosk.read_token()}, timeout=18)
        except Exception:
            return {"ok": False, "error": "Start Cyno first."}
        if r.status_code != 200:
            return {"ok": False, "error": r.text or "Could not do that."}
        return {"ok": True, **r.json()}

    def open_kiosk(self):
        return self._kiosk("open")

    def close_kiosk(self):
        return self._kiosk("close")

    def open_display(self, page: str, fullscreen: bool = False):
        from cyno import kiosk

        which = "face" if page == "face" else "chest"
        try:
            r = httpx.post(
                f"{self._base()}/api/displays/open",
                json={"token": kiosk.read_token(), "page": which, "fullscreen": bool(fullscreen)},
                timeout=18,
            )
            if r.status_code == 200:
                return {"ok": True, **r.json()}
            if r.status_code == 403 and self._get(f"{self._base()}/api/state"):
                # Server started externally in another terminal: fall back to local open.
                webbrowser.open(f"{self._base()}/{which}/")
                return {"ok": True}
            return {"ok": False, "error": r.text or "Could not open display."}
        except Exception:
            return {"ok": False, "error": "Start Cyno first."}

    def close_display(self, page: str):
        from cyno import kiosk

        which = "face" if page == "face" else "chest"
        try:
            r = httpx.post(
                f"{self._base()}/api/displays/close",
                json={"token": kiosk.read_token(), "page": which},
                timeout=4,
            )
            if r.status_code != 200:
                return {"ok": False, "error": r.text or "Could not close display."}
            return {"ok": True, **r.json()}
        except Exception:
            return {"ok": False, "error": "Start Cyno first."}

    def set_display_screens(self, choice: dict):
        from cyno import display

        r = self._notify("/api/displays/screens", choice)
        if r is not None and r.status_code == 200:
            return {"ok": True, "live": True, **r.json()}
        return {"ok": True, "live": False, "saved_screens": display.save_screens(choice)}

    def open_url(self, url: str):
        if url.startswith("https://"):
            webbrowser.open(url)
        return {"ok": True}

    def open_knowledge(self):
        _open_path(ROOT / "data" / "knowledge.json")
        return {"ok": True}

    def knowledge_summary(self):
        from cyno import knowledge

        entries = knowledge._load()
        return {"total": len(entries), "unverified": [e["title"] for e in entries if not e.get("verified", True)]}

    # ---------- teaching Cyno (instructions + facts) ----------

    def get_knowledge(self):
        from cyno import knowledge

        return {"entries": knowledge._load(), "media": knowledge.media_files()}

    def add_picture(self):
        """Pick an image file and copy it into data/media so facts can show it on the chest."""
        from cyno import knowledge, sync

        windows = webview.windows
        if not windows:
            return {"ok": False, "error": "No window"}
        picked = windows[0].create_file_dialog(
            webview.OPEN_DIALOG, file_types=("Images (*.png;*.jpg;*.jpeg;*.webp;*.gif;*.svg)",)
        )
        if not picked:
            return {"ok": False}
        src = Path(picked[0])
        knowledge.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        name = "".join(c if c.isalnum() or c in "-_." else "-" for c in src.name)
        shutil.copyfile(src, knowledge.MEDIA_DIR / name)
        sync.mark_local_dirty(media_item={"kind": "card", "name": name})
        self._notify("/api/sync/poke")
        return {"ok": True, "name": name, "media": knowledge.media_files()}

    def save_fact(self, entry: dict):
        from cyno import knowledge, sync

        try:
            saved = knowledge.upsert(entry)
            sync.mark_local_dirty(kb=True)
            self._notify("/api/sync/poke")
            return {"ok": True, "entry": saved}
        except ValueError as e:
            return {"ok": False, "error": str(e)}

    def delete_fact(self, entry_id: str):
        from cyno import knowledge, sync

        knowledge.delete(entry_id)
        sync.mark_local_dirty(kb=True)
        self._notify("/api/sync/poke")
        return {"ok": True}

    # ---------- questions Cyno could not answer ----------

    def get_questions(self):
        from cyno import questions

        return {"questions": questions.waiting()}

    def remove_question(self, question_id: int):
        from cyno import questions

        questions.remove(question_id)
        return {"ok": True}

    def get_daily(self):
        from cyno import stats

        return {"days": stats.daily(14)}

    # ---------- events and rooms ----------

    def get_campus(self):
        from cyno import campus

        return {"events": [{**e, "when": campus.when(e)} for e in campus.events()], "rooms": campus.rooms(), "plans": campus.plans()}

    def _campus_change(self, change):
        try:
            saved = change()
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        self._notify("/api/campus/reload")
        return {"ok": True, "saved": saved}

    def save_event(self, event: dict):
        from cyno import campus

        return self._campus_change(lambda: campus.save_event(event))

    def delete_event(self, event_id: str):
        from cyno import campus

        return self._campus_change(lambda: campus.delete_event(event_id))

    def save_room(self, room: dict):
        from cyno import campus

        return self._campus_change(lambda: campus.save_room(room))

    def delete_room(self, room_id: str):
        from cyno import campus

        return self._campus_change(lambda: campus.delete_room(room_id))

    def add_plan(self):
        """Pick a floor plan picture."""
        from cyno import campus

        picked = webview.windows and webview.windows[0].create_file_dialog(webview.OPEN_DIALOG, file_types=("Images (*.png;*.jpg;*.jpeg;*.webp)",))
        if not picked:
            return {"ok": False}
        try:
            return {"ok": True, "name": campus.add_plan(Path(picked[0])), "plans": campus.plans()}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}

    def plan_picture(self, name: str):
        """The plan as data, because this window is not served by Cyno and can't open the file itself."""
        from cyno import campus

        path = campus.PLANS_DIR / Path(name).name
        return {"src": "data:image/webp;base64," + base64.b64encode(path.read_bytes()).decode()} if path.is_file() else {"src": ""}

    # ---------- lobby recordings for the wake word ----------

    def get_clips(self):
        from cyno import wake

        state = self._get(f"{self._base()}/api/state") or {}
        return {"clips": [{"name": p.name, "wake": p.name.startswith("yes")} for p in reversed(wake.clips())], "until": state.get("wake_recording"), "result": self._tuning}

    def record_clips(self, minutes: int):
        from cyno import kiosk

        r = self._notify("/api/wake/record", {"token": kiosk.read_token(), "minutes": minutes})
        return {"ok": True} if r is not None and r.status_code == 200 else {"ok": False, "error": "Start Cyno first."}

    def play_clip(self, name: str):
        from cyno import wake

        path = wake.CLIPS_DIR / Path(name).name
        return {"src": "data:audio/wav;base64," + base64.b64encode(path.read_bytes()).decode()} if path.is_file() else {"src": ""}

    def label_clip(self, name: str, is_wake: bool):
        from cyno import wake

        path = wake.CLIPS_DIR / Path(name).name
        if path.is_file():
            path.rename(path.with_name(f"{'yes' if is_wake else 'no'}_{path.name.split('_', 1)[-1]}"))
        return {"ok": True}

    def delete_clips(self):
        from cyno import wake

        for p in wake.clips():
            p.unlink(missing_ok=True)
        self._tuning = None
        return {"ok": True}

    def tune_wake(self):
        """Try the recordings against several microphone settings, in the background."""
        from cyno import wake

        if not wake.clips():
            return {"ok": False, "error": "Record some clips first."}
        if self._tuning == "running":
            return {"ok": True}
        self._tuning = "running"

        def run():
            try:
                r = subprocess.run([sys.executable, str(ROOT / "tools" / "wake_check.py"), str(wake.CLIPS_DIR), "--tune"], capture_output=True, text=True, timeout=1800, env=_child_env(), cwd=ROOT)
                self._tuning = "\n".join(x for x in r.stdout.splitlines() if not x.startswith("  ")) or "The check did not finish."
            except (OSError, subprocess.TimeoutExpired):
                self._tuning = "The check did not finish."

        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    # ---------- hybrid voice engine toggle & learned memory review ----------

    def get_voice_mode(self, check_llm: bool = True):
        from cyno import voice_mode

        return voice_mode.health_snapshot(check_llm=check_llm)

    def set_voice_mode(self, changes: dict):
        from cyno import voice_mode

        try:
            voice_mode.save(
                mode=changes.get("mode"),
                auto_rescue_to_gemini_live=changes.get("auto_rescue_to_gemini_live"),
                min_free_ram_gb=changes.get("min_free_ram_gb"),
                max_cpu_percent=changes.get("max_cpu_percent"),
            )
            self._notify("/api/voice-mode", changes)
            return {"ok": True, **voice_mode.health_snapshot(check_llm=True)}
        except ValueError as e:
            return {"ok": False, "error": str(e)}

    def get_learned_memory(self):
        from cyno.memory import memory

        return {"entries": memory.list_learned(), "stats": memory.stats()}

    def approve_learned(self, entry_id: int):
        from cyno import sync
        from cyno.memory import memory

        try:
            stored = memory.approve_to_kb(int(entry_id))
            sync.mark_local_dirty(kb=True)
            self._notify("/api/sync/poke")
            return {"ok": True, "entry": stored}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def delete_learned(self, entry_id: int):
        from cyno.memory import memory

        memory.delete_learned(int(entry_id))
        return {"ok": True}

    def suggest_keywords(self, title: str):
        from cyno import knowledge

        return {"keywords": knowledge.suggest_keywords(title)}

    def check_overlaps(self, entry: dict):
        from cyno import knowledge

        return {"titles": knowledge.overlaps(entry)}

    def test_question(self, question: str):
        """Which facts Cyno's lookup finds for a question (what online mode would answer from)."""
        from cyno import assistant, knowledge

        strict = assistant.load()["strict"]
        scored = knowledge.search_scored(question, confirmed_only=strict)
        hidden = [] if not strict else [
            e["title"] for e in knowledge.search(question) if not e.get("verified", True)
        ]
        return {
            "results": [{"title": e["title"], "answer": e["answer"]} for _, e in scored],
            "tie": len(scored) > 1 and scored[0][0] == scored[1][0],
            "hidden_unconfirmed": hidden,
        }

    def get_assistant(self):
        from cyno import assistant

        return {**assistant.load(), "default_greeting": assistant.DEFAULTS["greeting"]}

    def save_assistant(self, greeting: str, instructions: str, strict: bool = True, on_topic: bool = False,
                       social: bool | None = None):
        from cyno import assistant, sync

        assistant.save(greeting, instructions, strict, on_topic, social)
        sync.mark_local_dirty(config_section="assistant")
        self._notify("/api/sync/poke")
        try:  # record the new greeting now, so the next visitor already hears it
            self._http.post(f"{self._base()}/api/greeting/prepare", timeout=1.0)
        except Exception:
            pass  # server not running: it records the greeting when it starts
        return {"ok": True}

    # ---------- app preferences (kept outside .env: they are per computer, not per robot) ----------

    def get_prefs(self):
        try:
            return json.loads(PREFS.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {"appearance": "auto"}

    def set_prefs(self, prefs: dict):
        PREFS.write_text(json.dumps({**self.get_prefs(), **prefs}), encoding="utf-8")
        return {"ok": True}

    # ---------- wake word & crowd filter (live, no restart required) ----------

    def get_wake(self):
        from cyno import wake as wake_mod

        live = self._get(f"{self._base()}/api/wake")
        if live is not None:
            return live
        cfg = wake_mod.load_settings()
        return {
            "settings": cfg,
            "ready": False,
            "error": None,
            "model": envfile.read().get("WAKE_WHISPER_MODEL") or SETTINGS["WAKE_WHISPER_MODEL"],
            "mic": {"rms": 0.0, "gate": cfg["mic_gate"], "passed": False, "source": "idle", "active": False},
        }

    def save_wake(self, changes: dict):
        from cyno import sync, wake as wake_mod

        try:
            r = self._http.post(f"{self._base()}/api/wake", json=changes, timeout=2.0)
            if r.status_code == 200:
                sync.mark_local_dirty(config_section="wake")
                self._notify("/api/sync/poke")
                return {"ok": True, **r.json()}
        except Exception:
            pass
        cfg = wake_mod.save_settings(changes)
        sync.mark_local_dirty(config_section="wake")
        return {"ok": True, "settings": cfg}

    # ---------- logs ----------

    def get_logs(self, since: int = 0, include_debug: bool = False):
        with self._lock:
            if since >= self._log_seq:
                return {"last": self._log_seq, "lines": []}
            rows = [(i, l) for i, l in self._logs if i > since]
            last = self._log_seq
        if not include_debug:
            rows = [(i, l) for i, l in rows if "| DEBUG" not in l]
        return {"last": last, "lines": [l for _, l in rows[-500:]]}

    def clear_logs(self):
        with self._lock:
            self._logs.clear()
        return {"ok": True}

    # ---------- settings ----------

    def get_settings(self):
        env = envfile.read()
        key = env.get("GOOGLE_API_KEY", "")
        return {
            "values": {k: env.get(k, "") for k in SETTINGS},
            "defaults": SETTINGS,
            "api_key": {"set": bool(key), "hint": f"…{key[-4:]}" if len(key) >= 8 else ""},
            "options": {
                "GEMINI_VOICE": GEMINI_VOICES,
                "WAKE_WHISPER_MODEL": WAKE_MODELS,
            },
        }

    # ---------- multi-key Gemini failover pool (live, no restart required) ----------

    def _read_env_keys(self) -> list[str]:
        env = envfile.read()
        raw = []
        if env.get("GOOGLE_API_KEY", "").strip():
            raw.append(env["GOOGLE_API_KEY"].strip())
        for part in re.split(r"[\s,;]+", env.get("GOOGLE_API_KEYS", "")):
            if part.strip():
                raw.append(part.strip())
        seen, out = set(), []
        for k in raw:
            if k not in seen:
                seen.add(k)
                out.append(k)
        return out

    def _write_env_keys(self, key_list: list[str]):
        primary = key_list[0] if key_list else ""
        backups = ",".join(key_list[1:]) if len(key_list) > 1 else ""
        envfile.write({"GOOGLE_API_KEY": primary, "GOOGLE_API_KEYS": backups})
        try:
            r = self._http.post(f"{self._base()}/api/keys/reload", timeout=2.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        from cyno import keys as keys_mod

        keys_mod.reload_from_env()
        return keys_mod.status_snapshot()

    def get_keys(self):
        live = self._get(f"{self._base()}/api/keys")
        if live is not None:
            return live
        from cyno import keys as keys_mod

        keys_mod.reload_from_env()
        return keys_mod.status_snapshot()

    def add_backup_key(self, raw_keys: str):
        """Add one or more Gemini API keys (comma/newline separated) to the failover pool immediately."""
        new_parts = [p.strip() for p in re.split(r"[\s,;]+", str(raw_keys or "")) if p.strip()]
        if not new_parts:
            return {"ok": False, "error": "Paste at least one Gemini API key."}
        cur = self._read_env_keys()
        added = 0
        for k in new_parts:
            if k not in cur:
                cur.append(k)
                added += 1
        snap = self._write_env_keys(cur)
        return {"ok": True, "added": added, "pool": snap}

    def remove_api_key(self, index: int):
        cur = self._read_env_keys()
        idx = int(index)
        if not (0 <= idx < len(cur)):
            return {"ok": False, "error": "Key not found."}
        cur.pop(idx)
        snap = self._write_env_keys(cur)
        return {"ok": True, "pool": snap}

    def reset_api_keys(self):
        try:
            r = self._http.post(f"{self._base()}/api/keys/reset", timeout=2.0)
            if r.status_code == 200:
                return {"ok": True, "pool": r.json()}
        except Exception:
            pass
        from cyno import keys as keys_mod

        keys_mod.reset_cooldowns()
        return {"ok": True, "pool": keys_mod.status_snapshot()}

    def save_settings(self, values: dict, api_key: str | None = None, clear_api_key: bool = False):
        updates = {k: str(values.get(k, "")).strip() for k in SETTINGS if k in values}
        if api_key:
            updates["GOOGLE_API_KEY"] = api_key.strip()
        elif clear_api_key:
            updates["GOOGLE_API_KEY"] = ""
        envfile.write(updates)
        if api_key or clear_api_key:
            try:
                self._http.post(f"{self._base()}/api/keys/reload", timeout=1.5)
            except Exception:
                pass
        return {"ok": True, "restart_needed": self._owned_running() or bool(self._get(f"{self._base()}/api/state"))}

    # ---------- cloud sync (Supabase) ----------

    def get_cloud_sync(self):
        from cyno import sync as sync_mod

        env = envfile.read()
        live = self._get(f"{self._base()}/api/sync")
        st = live if live is not None else sync_mod.get_status()
        return {
            **st,
            "supabase_key": env.get("SUPABASE_KEY", ""),
        }

    def save_cloud_sync(self, url: str, key: str, robot_id: str, token: str | None = None, interval_secs: int = 45):
        updates = {
            "SUPABASE_URL": (url or "").strip().rstrip("/"),
            "SUPABASE_KEY": (key or "").strip(),
            "CYNO_ROBOT_ID": (robot_id or "iit-main").strip().lower(),
            "CYNO_SYNC_INTERVAL_SECS": str(max(10, min(600, int(interval_secs or 45)))),
        }
        if token is not None and token.strip():
            updates["CYNO_ROBOT_TOKEN"] = token.strip()
        envfile.write(updates)
        self._notify("/api/sync/poke")
        return {"ok": True, **self.get_cloud_sync()}

    def sync_cloud_now(self):
        import asyncio
        from cyno import sync as sync_mod

        try:
            r = httpx.post(f"{self._base()}/api/sync/now", timeout=25.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return asyncio.run(sync_mod.trigger_sync())

    # ---------- lifecycle ----------

    def shutdown(self):
        self.stop_server()
        try:
            self._http.close()
        except Exception:
            pass


ASSETS = Path(__file__).resolve().parent / "assets"


def _brand_process():
    """Show the app as 'Cyno Control' with the Cynocor icon instead of as Python."""
    try:
        if IS_WIN:
            import ctypes

            # Own taskbar group, so Windows uses our window icon rather than pythonw's.
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Cynocor.CynoControl")
        elif IS_MAC:
            from Foundation import NSBundle

            info = NSBundle.mainBundle().localizedInfoDictionary() or NSBundle.mainBundle().infoDictionary()
            info["CFBundleName"] = "Cyno Control"  # menu bar app name
        elif IS_LINUX:
            import ctypes

            libc = ctypes.CDLL("libc.so.6")
            libc.prctl(15, b"cyno-control", 0, 0, 0)  # PR_SET_NAME = 15
    except Exception:
        pass  # cosmetic only


def main():
    from cyno import window as cyno_window

    _brand_process()
    if IS_LINUX:
        cyno_window.configure_qt_env(role="control")
    webview.settings["ALLOW_FILE_URLS"] = True
    api = Api()
    window = webview.create_window(
        "Cyno Control · Cynocor",
        url=str(UI),
        js_api=api,
        width=1120,
        height=760,
        min_size=(900, 620),
        background_color="#F5F5F7",
        text_select=True,
    )
    window.events.closed += api.shutdown
    # Dock icon on macOS, window and taskbar icon on Windows/Linux (WinForms needs .ico, Qt/GTK use .png).
    icon = ASSETS / ("cyno-control-icon.ico" if IS_WIN else "cyno-control-icon.png")
    gui = os.getenv("PYWEBVIEW_GUI") or ("qt" if (IS_LINUX and cyno_window.is_available()) else None)
    webview.start(gui=gui, debug=os.getenv("CYNO_UI_DEBUG") == "1", icon=str(icon))


if __name__ == "__main__":
    main()
