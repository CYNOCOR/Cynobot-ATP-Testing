"""Low-resource native wrapped window host for Cynobot displays (Chest & Face).

Replaces launching a full external browser (Chrome / Edge / Firefox) with our own
lightweight Chromium-engine window powered by PyQt6-WebEngine:
  - Hosts BOTH Chest (/chest/) and Face (/face/) inside ONE shared process, sharing a
    single GPU & network process instead of two heavy browser instances.
  - Applies strict low-memory Chromium flags (capped V8 heap, 16 MB RAM-only HTTP cache,
    no extensions, no sync, no background networking, no spellcheck/PDF/print bloat).
  - Retains 100% of display functionality:
      * WebRTC (RTCPeerConnection) + Chromium Acoustic Echo Cancellation (AEC) & NS
      * Per-app speaker selection (HTMLMediaElement.setSinkId) & device enumeration
      * Auto-granted mic/camera permissions for localhost (zero pop-ups)
      * Instant autoplay (wake chime & Gemini audio work without a user click)
      * Hardware WebGL (particles.js), 2D canvas (brain.js, runner.js), glassmorphism
      * True locked Kiosk mode (frameless, always-on-top, blocks Alt+F4 / close until
        unlocked via the staff PIN pad or Cyno Control)
      * Multi-monitor placement (e.g. Chest on touchscreen, Face on head display)
      * Native Face controls popup window (controls.html) sharing localStorage

Usage:
  Managed IPC host (used automatically by cyno.kiosk / cyno.server):
      python -m cyno.window --host

  Direct standalone robot boot (opens both screens in one shared process):
      python -m cyno.window --chest --face --port 7860
      python -m cyno.window --chest --kiosk --face --face-fullscreen --port 7860
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import signal
import sys
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
PROFILE_DIR = DATA_DIR / "display_profile"
ASSETS_DIR = ROOT / "cyno" / "control" / "assets"
ICON_PATH = ASSETS_DIR / ("cyno-control-icon.ico" if platform.system() == "Windows" else "cyno-control-icon.png")

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def is_available() -> bool:
    """True when PyQt6 + PyQt6-WebEngine are installed in the active Python environment."""
    return (
        importlib.util.find_spec("PyQt6") is not None
        and importlib.util.find_spec("PyQt6.QtWebEngineWidgets") is not None
    )


def _needs_no_sandbox() -> bool:
    """Detect Linux environments where Chromium's userns sandbox would fail to start."""
    if os.getenv("CYNO_WEBENGINE_NO_SANDBOX") == "1":
        return True
    if platform.system() != "Linux":
        return False
    try:
        if os.geteuid() == 0:
            return True
    except AttributeError:
        pass
    for sysctl, bad_val in (
        ("/proc/sys/kernel/apparmor_restrict_unprivileged_userns", "1"),
        ("/proc/sys/kernel/unprivileged_userns_clone", "0"),
    ):
        try:
            if Path(sysctl).read_text(encoding="utf-8").strip() == bad_val:
                return True
        except OSError:
            pass
    return False


def build_chromium_flags(role: str = "display") -> list[str]:
    """Low-resource Chromium flags for QtWebEngine (safe for 8 GB laptops & touchscreens)."""
    heap_mb = "192" if role == "control" else "256"
    flags = [
        "--autoplay-policy=no-user-gesture-required",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-extensions",
        "--disable-sync",
        "--disable-translate",
        "--disable-features=Translate,MediaRouter,AutofillServerCommunication,OptimizationHints",
        "--disable-pinch",
        "--overscroll-history-navigation=0",
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
        f"--js-flags=--max-old-space-size={heap_mb}",
        "--renderer-process-limit=2",
    ]
    if os.getenv("CYNO_NO_GPU") == "1":
        flags.extend(["--disable-gpu", "--disable-gpu-compositing"])
    if _needs_no_sandbox():
        flags.append("--no-sandbox")
    return flags


def configure_qt_env(role: str = "display") -> None:
    """Apply low-resource QtWebEngine environment flags BEFORE QApplication is created."""
    existing = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").split()
    merged = list(existing)
    for flag in build_chromium_flags(role=role):
        if flag not in merged:
            merged.append(flag)
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(merged)
    # Suppress harmless Qt style override warnings on Debian/XFCE.
    os.environ.setdefault("QT_STYLE_OVERRIDE", "")
    # Prefer X11/xcb on Linux when DISPLAY is set for rock-solid multi-monitor placement.
    if platform.system() == "Linux" and os.environ.get("DISPLAY") and "QT_QPA_PLATFORM" not in os.environ:
        os.environ["QT_QPA_PLATFORM"] = "xcb"


def _emit(payload: dict[str, Any]) -> None:
    try:
        sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    except OSError:
        pass


def _brand_display_process() -> None:
    """Brand taskbar / Dock icon & app name as Cynobot on Windows, macOS & Linux."""
    sys_name = platform.system()
    try:
        if sys_name == "Windows":
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Cynocor.CynoDisplay")
        elif sys_name == "Darwin":
            from Foundation import NSBundle

            info = NSBundle.mainBundle().localizedInfoDictionary() or NSBundle.mainBundle().infoDictionary()
            info["CFBundleName"] = "Cynobot"
        elif sys_name == "Linux":
            import ctypes

            libc = ctypes.CDLL("libc.so.6")
            libc.prctl(15, b"cyno-display", 0, 0, 0)
    except Exception:
        pass


def _run_qt(args: argparse.Namespace) -> int:
    _brand_display_process()
    configure_qt_env(role="display")

    from PyQt6.QtCore import QObject, Qt, QTimer, QUrl, pyqtSignal
    from PyQt6.QtGui import QColor, QGuiApplication, QIcon, QKeyEvent
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QApplication, QMainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Cyno Display")
    app.setOrganizationName("Cynocor")
    app.setQuitOnLastWindowClosed(not args.host)
    if platform.system() == "Linux":
        try:
            QGuiApplication.setDesktopFileName("cyno-control")
        except Exception:
            pass
    app_icon = QIcon(str(ICON_PATH)) if ICON_PATH.is_file() else QIcon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    # Single shared low-memory profile (RAM-only HTTP cache, persistent localStorage for Face).
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    profile = QWebEngineProfile("cyno-displays", app)
    profile.setPersistentStoragePath(str(PROFILE_DIR))
    profile.setCachePath(str(PROFILE_DIR / "cache"))
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setHttpCacheMaximumSize(16 * 1024 * 1024)  # 16 MB RAM cap
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    if hasattr(profile, "setSpellCheckEnabled"):
        profile.setSpellCheckEnabled(False)

    def _apply_settings(s: QWebEngineSettings) -> None:
        WA = QWebEngineSettings.WebAttribute
        pairs = (
            ("LocalStorageEnabled", True),
            ("PlaybackRequiresUserGesture", False),
            ("WebGLEnabled", True),
            ("Accelerated2dCanvasEnabled", True),
            ("FullScreenSupportEnabled", True),
            ("JavascriptCanOpenWindows", True),
            ("ScrollAnimatorEnabled", False),
            ("PluginsEnabled", False),
            ("PdfViewerEnabled", False),
            ("PrintElementBackgrounds", False),
            ("WebRTCPublicInterfacesOnly", False),  # Required for localhost WebRTC ICE
            ("AllowRunningInsecureContent", False),
        )
        for attr_name, val in pairs:
            attr = getattr(WA, attr_name, None)
            if attr is not None:
                s.setAttribute(attr, val)

    _apply_settings(profile.settings())

    def _describe_screens() -> list[dict[str, Any]]:
        primary = QGuiApplication.primaryScreen()
        out = []
        for idx, scr in enumerate(QGuiApplication.screens()):
            geo = scr.geometry()
            out.append({
                "index": idx,
                "name": scr.name() or f"Display {idx + 1}",
                "width": geo.width(),
                "height": geo.height(),
                "x": geo.x(),
                "y": geo.y(),
                "primary": scr is primary,
            })
        return out

    def _resolve_screen(win_id: str, requested: Any) -> int:
        screens = QGuiApplication.screens()
        if not screens:
            return 0
        if isinstance(requested, int) and 0 <= requested < len(screens):
            return requested
        if isinstance(requested, str) and requested.isdigit():
            idx = int(requested)
            if 0 <= idx < len(screens):
                return idx
        # Auto placement: Face prefers the secondary display when 2+ monitors exist; Chest uses primary.
        primary = QGuiApplication.primaryScreen()
        primary_idx = next((i for i, s in enumerate(screens) if s is primary), 0)
        if win_id == "face" and len(screens) > 1:
            return next((i for i in range(len(screens)) if i != primary_idx), primary_idx)
        return primary_idx

    class CynoPage(QWebEnginePage):
        """Custom page with auto-granted localhost mic/camera permissions and native popups."""

        def __init__(self, prof: QWebEngineProfile, owner: "CynoWindow"):
            super().__init__(prof, owner)
            self._owner = owner
            _apply_settings(self.settings())
            self.featurePermissionRequested.connect(self._on_feature_permission)
            # Qt 6.8+ unified permission signal (handled alongside legacy signal for full Qt 6.x support).
            if hasattr(self, "permissionRequested"):
                self.permissionRequested.connect(self._on_permission_requested)
            self.fullScreenRequested.connect(self._on_fullscreen_requested)
            self.renderProcessTerminated.connect(self._on_render_crash)

        def _on_render_crash(self, status: Any, code: int) -> None:
            """The page itself crashed (out of memory, graphics driver): load it again."""
            if status != QWebEnginePage.RenderProcessTerminationStatus.NormalTerminationStatus:
                QTimer.singleShot(1500, lambda: self.setUrl(self.url()))

        def _is_local(self, origin: QUrl) -> bool:
            return (origin.host() or "").lower() in LOCAL_HOSTS

        def _on_feature_permission(self, origin: QUrl, feature: QWebEnginePage.Feature) -> None:
            Feature = QWebEnginePage.Feature
            Policy = QWebEnginePage.PermissionPolicy
            allowed = {
                Feature.MediaAudioCapture,
                Feature.MediaVideoCapture,
                Feature.MediaAudioVideoCapture,
            }
            if self._is_local(origin) and feature in allowed:
                self.setFeaturePermission(origin, feature, Policy.PermissionGrantedByUser)
            else:
                self.setFeaturePermission(origin, feature, Policy.PermissionDeniedByUser)

        def _on_permission_requested(self, permission: Any) -> None:
            try:
                if self._is_local(permission.origin()):
                    permission.grant()
                else:
                    permission.deny()
            except Exception:
                pass

        def _on_fullscreen_requested(self, request: Any) -> None:
            request.accept()
            if self._owner.locked:
                return
            if request.toggleOn():
                self._owner.enter_fullscreen()
            else:
                self._owner.leave_fullscreen()

        def createWindow(self, win_type: QWebEnginePage.WebWindowType) -> QWebEnginePage | None:
            # Supports Face display's "Open Controls Window" (controls.html) natively.
            if self._owner.locked:
                return None
            child = CynoWindow(
                win_id=f"{self._owner.win_id}-popup",
                title="Cynobot — Controls",
                url="",
                profile=self.profile(),
                icon=app_icon,
                kiosk=False,
                fullscreen=False,
                screen_idx=None,
                width=860,
                height=680,
                bg_color="#0A0A0D",
                on_closed=lambda _wid: self._owner.drop_child(child),
            )
            self._owner.attach_child(child)
            child.show()
            return child.page

    class CynoWindow(QMainWindow):
        def __init__(
            self,
            win_id: str,
            title: str,
            url: str,
            profile: QWebEngineProfile,
            icon: QIcon,
            kiosk: bool = False,
            fullscreen: bool = False,
            screen_idx: int | None = None,
            width: int = 1120,
            height: int = 760,
            bg_color: str = "#060304",
            on_closed=None,
        ):
            super().__init__()
            self.win_id = win_id
            self.locked = bool(kiosk)
            self._fullscreen = bool(fullscreen or kiosk)
            self._screen_idx = screen_idx
            self._on_closed = on_closed
            self._children: list[CynoWindow] = []
            self._notified_close = False

            self.setWindowTitle(title)
            if not icon.isNull():
                self.setWindowIcon(icon)

            bg = QColor(bg_color)
            pal = self.palette()
            pal.setColor(self.backgroundRole(), bg)
            self.setPalette(pal)

            if self.locked:
                self.setWindowFlags(
                    Qt.WindowType.Window
                    | Qt.WindowType.FramelessWindowHint
                    | Qt.WindowType.WindowStaysOnTopHint
                )
            else:
                self.resize(width, height)

            self.view = QWebEngineView(self)
            self.page = CynoPage(profile, self)
            self.page.setBackgroundColor(bg)
            self.view.setPage(self.page)
            if self.locked or os.getenv("CYNO_UI_DEBUG") != "1":
                self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
            self.setCentralWidget(self.view)

            if url:
                self.page.setUrl(QUrl(url))

        def attach_child(self, child: "CynoWindow") -> None:
            self._children.append(child)

        def drop_child(self, child: "CynoWindow") -> None:
            if child in self._children:
                self._children.remove(child)

        def place_and_show(self) -> None:
            screens = QGuiApplication.screens()
            target_screen = None
            if screens and self._screen_idx is not None and 0 <= self._screen_idx < len(screens):
                target_screen = screens[self._screen_idx]

            if target_screen is not None:
                geo = target_screen.geometry()
                if self.locked or self._fullscreen:
                    self.setGeometry(geo)
                else:
                    x = geo.x() + max(0, (geo.width() - self.width()) // 2)
                    y = geo.y() + max(0, (geo.height() - self.height()) // 2)
                    self.move(x, y)

            if self.locked or self._fullscreen:
                self.showFullScreen()
            else:
                self.show()

            if target_screen is not None and self.windowHandle() is not None:
                try:
                    self.windowHandle().setScreen(target_screen)
                except Exception:
                    pass
                if self.locked or self._fullscreen:
                    self.setGeometry(target_screen.geometry())
                    self.showFullScreen()

            self.raise_()
            self.activateWindow()

        def enter_fullscreen(self) -> None:
            self._fullscreen = True
            self.showFullScreen()

        def leave_fullscreen(self) -> None:
            if self.locked:
                return
            self._fullscreen = False
            self.showNormal()

        def force_close(self) -> None:
            self.locked = False
            for child in list(self._children):
                child.force_close()
            self.close()

        def keyPressEvent(self, event: QKeyEvent | None) -> None:
            if event is None:
                return
            key = event.key()
            mods = event.modifiers()
            if self.locked:
                # Block common escape keys while locked in kiosk mode; only staff PIN / Cyno Control unlocks.
                if key in (Qt.Key.Key_Escape, Qt.Key.Key_F11) or (
                    key == Qt.Key.Key_F4 and bool(mods & Qt.KeyboardModifier.AltModifier)
                ):
                    event.accept()
                    return
            else:
                if key == Qt.Key.Key_F11:
                    if self.isFullScreen():
                        self.leave_fullscreen()
                    else:
                        self.enter_fullscreen()
                    event.accept()
                    return
                if key == Qt.Key.Key_Escape and self.isFullScreen():
                    self.leave_fullscreen()
                    event.accept()
                    return
            super().keyPressEvent(event)

        def closeEvent(self, event) -> None:
            if self.locked:
                event.ignore()
                return
            for child in list(self._children):
                child.force_close()
            self.page.deleteLater()
            event.accept()
            if not self._notified_close:
                self._notified_close = True
                if self._on_closed:
                    self._on_closed(self.win_id)

    class HostController(QObject):
        command_received = pyqtSignal(dict)

        def __init__(self):
            super().__init__()
            self.windows: dict[str, CynoWindow] = {}
            self._close_seq: dict[str, int | None] = {}
            self.command_received.connect(self.handle_command)

        def _on_window_closed(self, win_id: str) -> None:
            self.windows.pop(win_id, None)
            seq = self._close_seq.pop(win_id, None)
            if args.host:
                _emit({"event": "closed", "id": win_id, "seq": seq})

        def open_window(
            self,
            win_id: str,
            url: str,
            title: str | None = None,
            kiosk: bool = False,
            fullscreen: bool = False,
            screen: Any = "auto",
            seq: int | None = None,
        ) -> None:
            existing = self.windows.get(win_id)
            target_screen = _resolve_screen(win_id, screen)
            if existing is not None:
                # Re-create if switching between locked kiosk and normal mode, or different monitor.
                if existing.locked == bool(kiosk) and existing._screen_idx == target_screen:
                    if url and existing.page.url().toString() != url:
                        existing.page.setUrl(QUrl(url))
                    if fullscreen and not existing.isFullScreen():
                        existing.enter_fullscreen()
                    existing.raise_()
                    existing.activateWindow()
                    if args.host:
                        _emit({"event": "opened", "id": win_id, "kiosk": existing.locked, "screen": target_screen, "seq": seq})
                    return
                existing._notified_close = True
                existing.force_close()
                self.windows.pop(win_id, None)

            default_title = "Cynobot — Face Display" if win_id == "face" else "Cynobot — Chest Display"
            bg = "#000000" if win_id == "face" else "#060304"
            win = CynoWindow(
                win_id=win_id,
                title=title or default_title,
                url=url,
                profile=profile,
                icon=app_icon,
                kiosk=kiosk,
                fullscreen=fullscreen,
                screen_idx=target_screen,
                width=1180 if win_id == "chest" else 960,
                height=780 if win_id == "chest" else 680,
                bg_color=bg,
                on_closed=self._on_window_closed,
            )
            self.windows[win_id] = win
            win.place_and_show()
            if args.host:
                _emit({"event": "opened", "id": win_id, "kiosk": bool(kiosk), "screen": target_screen, "seq": seq})

        def close_window(self, win_id: str, seq: int | None = None) -> None:
            win = self.windows.pop(win_id, None)
            if win is not None:
                self._close_seq[win_id] = seq
                win.force_close()
            elif args.host:
                _emit({"event": "closed", "id": win_id, "seq": seq})

        def close_all_and_quit(self) -> None:
            for win_id in list(self.windows):
                self.close_window(win_id)
            app.quit()

        def handle_command(self, msg: dict) -> None:
            cmd = msg.get("cmd")
            seq = msg.get("seq")
            if cmd == "open":
                self.open_window(
                    win_id=str(msg.get("id") or "chest"),
                    url=str(msg.get("url") or ""),
                    title=msg.get("title"),
                    kiosk=bool(msg.get("kiosk")),
                    fullscreen=bool(msg.get("fullscreen")),
                    screen=msg.get("screen", "auto"),
                    seq=seq,
                )
            elif cmd == "close":
                self.close_window(str(msg.get("id") or "chest"), seq=seq)
            elif cmd == "screens":
                _emit({"event": "screens", "screens": _describe_screens()})
            elif cmd == "quit":
                self.close_all_and_quit()

    controller = HostController()

    # Allow clean SIGINT/SIGTERM shutdown while the C++ Qt event loop is running.
    signal.signal(signal.SIGINT, lambda *_: controller.close_all_and_quit())
    signal.signal(signal.SIGTERM, lambda *_: controller.close_all_and_quit())
    sig_timer = QTimer()
    sig_timer.start(300)
    sig_timer.timeout.connect(lambda: None)

    if args.host:
        def _stdin_loop() -> None:
            try:
                for raw in sys.stdin:
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(msg, dict):
                        controller.command_received.emit(msg)
            finally:
                # Parent died or closed stdin -> shut down cleanly so no locked kiosk is orphaned.
                controller.command_received.emit({"cmd": "quit"})

        threading.Thread(target=_stdin_loop, daemon=True).start()
        _emit({"event": "ready", "screens": _describe_screens()})
    else:
        base = f"http://localhost:{args.port}"
        opened_any = False
        if args.url:
            controller.open_window(
                win_id="custom",
                url=args.url,
                title=args.title or "Cynobot",
                kiosk=args.kiosk,
                fullscreen=args.fullscreen,
                screen=args.screen,
            )
            opened_any = True
        if args.chest:
            chest_url = f"{base}/chest/{'?kiosk=1' if args.kiosk else ''}"
            controller.open_window(
                win_id="chest",
                url=chest_url,
                kiosk=args.kiosk,
                fullscreen=args.fullscreen or args.kiosk,
                screen=args.chest_screen,
            )
            opened_any = True
        if args.face:
            controller.open_window(
                win_id="face",
                url=f"{base}/face/",
                kiosk=False,
                fullscreen=args.face_fullscreen or args.fullscreen,
                screen=args.face_screen,
            )
            opened_any = True
        if not opened_any:
            controller.open_window(win_id="chest", url=f"{base}/chest/", screen=args.chest_screen)

    return app.exec()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cynobot low-resource native display window host")
    parser.add_argument("--host", action="store_true", help="Run as managed stdin/stdout IPC host")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "7860")))
    parser.add_argument("--chest", action="store_true", help="Open Chest touchscreen display")
    parser.add_argument("--face", action="store_true", help="Open Face head display")
    parser.add_argument("--kiosk", action="store_true", help="Open Chest in locked fullscreen kiosk mode")
    parser.add_argument("--fullscreen", action="store_true", help="Open window(s) fullscreen")
    parser.add_argument("--face-fullscreen", action="store_true", help="Open Face display fullscreen")
    parser.add_argument("--screen", default="auto", help="Target monitor index or 'auto'")
    parser.add_argument("--chest-screen", default="auto", help="Target monitor index for Chest or 'auto'")
    parser.add_argument("--face-screen", default="auto", help="Target monitor index for Face or 'auto'")
    parser.add_argument("--url", default="", help="Open a specific URL in a wrapped window")
    parser.add_argument("--title", default="", help="Window title when using --url")
    args = parser.parse_args(argv)

    if not is_available():
        print(
            "PyQt6-WebEngine is not installed in this Python environment.\n"
            "Run: bash setup-linux.sh (or uv pip install PyQt6 PyQt6-WebEngine qtpy)",
            file=sys.stderr,
        )
        return 1
    return _run_qt(args)


if __name__ == "__main__":
    sys.exit(main())
