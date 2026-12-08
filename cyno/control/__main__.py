"""Start Cyno Control (python -m cyno.control).

On Windows the launcher and the Desktop shortcut use pythonw.exe, and on Debian/Linux the
Desktop launcher runs without an attached terminal, so any startup failure is written to
cyno-control-error.log in the project folder and shown in a native dialog box when possible.
"""

import importlib
import os
import platform
import shutil
import subprocess
import sys
import traceback
from datetime import datetime
from pathlib import Path

# Under pythonw.exe on Windows, sys.stdout and sys.stderr are None; libraries like loguru,
# uvicorn, and pywebview crash if they try to write to None. Bind safely to devnull.
os.environ.setdefault("PYTHONUTF8", "1")
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent.parent
LOG = ROOT / "cyno-control-error.log"
SYS = platform.system()

# import name -> pip name, for what Cyno Control itself needs to open its window.
NEEDED = {
    "webview": "pywebview",
    "psutil": "psutil",
    "httpx": "httpx",
    "segno": "segno",
    "dotenv": "python-dotenv",
    "fastapi": "fastapi",
    "uvicorn": "uvicorn",
}
FIX = (
    "update-windows.bat"
    if SYS == "Windows"
    else ("update-mac.sh" if SYS == "Darwin" else "update-linux.sh")
)


def missing_packages() -> list[str]:
    out = []
    for module, pip_name in NEEDED.items():
        try:
            importlib.import_module(module)
        except Exception:  # not installed, or installed but broken
            out.append(pip_name)
    return out


def tell_user(title: str, message: str, detail: str = ""):
    """Write the full log, and show the short message where the user can see it."""
    try:
        LOG.write_text(f"{datetime.now():%Y-%m-%d %H:%M:%S}\n{title}\n\n{message}\n\n{detail}\n", encoding="utf-8")
    except OSError:
        pass
    try:
        if sys.stderr is not None:
            print(f"{title}\n{message}\n{detail}", file=sys.stderr)
    except Exception:
        pass
    if SYS == "Windows":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, f"{message}\n\nDetails: {LOG}", title, 0x10)  # 0x10 = error icon
        except Exception:
            pass
    elif SYS == "Linux" and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        body = f"{message}\n\nDetails: {LOG}"
        try:
            if shutil.which("zenity"):
                subprocess.Popen(["zenity", "--error", "--title", title, "--text", body, "--no-markup"])
            elif shutil.which("kdialog"):
                subprocess.Popen(["kdialog", "--title", title, "--error", body])
            elif shutil.which("notify-send"):
                subprocess.Popen(["notify-send", "-u", "critical", title, body])
        except Exception:
            pass


def run():
    # Frozen standalone app mode: `Cyno Control --server` launches the FastAPI voice server.
    if "--server" in sys.argv:
        import uvicorn
        from cyno.server import app

        port = int(os.getenv("PORT", "7860"))
        uvicorn.run(app, host="127.0.0.1", port=port)
        return 0

    # Frozen standalone app mode: `Cyno Control --window ...` launches the wrapped display host.
    if "--window" in sys.argv:
        from cyno import window as cyno_window

        idx = sys.argv.index("--window")
        return cyno_window.main(sys.argv[idx + 1 :])

    missing = missing_packages()
    if missing:
        tell_user(
            "Cyno Control can't start",
            f"These Python packages are missing: {', '.join(missing)}.\n"
            f"Run {FIX} in the Cyno folder to install them (it is safe to run again), then open Cyno Control.",
        )
        return 1
    try:
        from cyno.control.app import main

        main()
    except Exception:
        detail = traceback.format_exc()
        hint = ""
        if SYS == "Windows" and ("WebView2" in detail or "clr" in detail or "pythonnet" in detail):
            hint = (
                "\nWindows needs the Microsoft Edge WebView2 Runtime to draw this window. "
                f"Install it from https://go.microsoft.com/fwlink/p/?LinkId=2124703, or run {FIX}."
            )
        elif SYS == "Linux" and ("QT" in detail or "GTK" in detail or "libxcb" in detail or "WebEngine" in detail):
            hint = f"\nLinux needs the Qt6 WebEngine runtime libraries. Run: bash setup-linux.sh (or bash {FIX})."
        tell_user("Cyno Control can't start", f"{detail.strip().splitlines()[-1]}{hint}", detail)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
