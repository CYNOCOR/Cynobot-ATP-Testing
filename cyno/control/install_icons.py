"""Give Cyno Control a branded launcher. Run by the setup scripts; safe to re-run.

macOS:   puts the Cynocor icon on 'Cyno Control.command' in Finder.
Windows: creates a 'Cyno Control' shortcut on the Desktop with the Cynocor icon.
Linux:   installs a branded 'Cyno Control' launcher in the App Menu and on the Desktop.

    python -m cyno.control.install_icons
"""

import os
import platform
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
ASSETS = HERE / "assets"


def mac():
    from AppKit import NSImage, NSWorkspace

    target = ROOT / "Cyno Control.command"
    image = NSImage.alloc().initWithContentsOfFile_(str(ASSETS / "cyno-control-icon.png"))
    ok = NSWorkspace.sharedWorkspace().setIcon_forFile_options_(image, str(target), 0)
    print(f"[{'ok' if ok else '!!'}] Finder icon on {target.name}")


def windows():
    # Resolve the real Desktop path (works even when Windows 11 redirects Desktop to OneDrive).
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.exists():
        pythonw = ROOT / ".venv" / "Scripts" / "python.exe"
    ps = (
        "$desk = [Environment]::GetFolderPath('Desktop'); "
        "$lnk = Join-Path $desk 'Cyno Control.lnk'; "
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk); "
        "$s.TargetPath = $env:CYNO_PYW; $s.Arguments = '-m cyno.control'; "
        "$s.WorkingDirectory = $env:CYNO_ROOT; $s.IconLocation = $env:CYNO_ICO; "
        "$s.Description = 'Cyno Control by Cynocor'; $s.Save(); "
        "Write-Output $lnk"
    )
    env = {
        **os.environ,
        "CYNO_PYW": str(pythonw),
        "CYNO_ROOT": str(ROOT),
        "CYNO_ICO": str(ASSETS / "cyno-control-icon.ico"),
    }
    res = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, check=True, capture_output=True, text=True)
    print(f"[ok] Desktop shortcut: {res.stdout.strip() or 'Cyno Control.lnk'}")


def linux():
    launcher = ROOT / "Cyno Control.sh"
    icon = ASSETS / "cyno-control-icon.png"
    q = lambda p: '"' + str(p).replace('"', '\\"') + '"'
    desktop_entry = (
        "[Desktop Entry]\n"
        "Version=1.0\n"
        "Type=Application\n"
        "Name=Cyno Control\n"
        "Comment=Run, watch and configure Cynobot\n"
        f"Exec={q(launcher)}\n"
        f"Path={ROOT}\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=Utility;AudioVideo;\n"
        "StartupNotify=true\n"
        "StartupWMClass=cyno-control\n"
    )

    apps_dir = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    app_file = apps_dir / "cyno-control.desktop"
    app_file.write_text(desktop_entry, encoding="utf-8")
    app_file.chmod(0o755)
    print(f"[ok] Application menu launcher: {app_file}")

    # Resolve XDG Desktop directory if present (standard ~/Desktop on Debian XFCE).
    desktop_dir = Path.home() / "Desktop"
    if shutil.which("xdg-user-dir"):
        try:
            out = subprocess.check_output(["xdg-user-dir", "DESKTOP"], text=True).strip()
            if out:
                desktop_dir = Path(out)
        except Exception:
            pass
    if desktop_dir.is_dir():
        import hashlib

        desk_file = desktop_dir / "Cyno Control.desktop"
        desk_file.write_text(desktop_entry, encoding="utf-8")
        desk_file.chmod(0o755)
        if shutil.which("gio"):
            digest = hashlib.sha256(desk_file.read_bytes()).hexdigest()
            subprocess.run(["gio", "set", "-t", "string", str(desk_file), "metadata::xfce-exe-checksum", digest], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["gio", "set", str(desk_file), "metadata::trusted", "true"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"[ok] Desktop shortcut: {desk_file}")


if __name__ == "__main__":
    system = platform.system()
    try:
        if system == "Darwin":
            mac()
        elif system == "Windows":
            windows()
        elif system == "Linux":
            linux()
    except Exception as e:  # cosmetic; never fail setup over an icon
        print(f"[!!] Could not set the launcher icon: {e}")
