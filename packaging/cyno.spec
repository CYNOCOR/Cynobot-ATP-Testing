# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building standalone Cyno Control apps (Windows .exe and macOS .app).

Build locally or via GitHub Actions (.github/workflows/release.yml):
    pyinstaller --clean --noconfirm packaging/cyno.spec
"""

import platform
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
IS_MAC = platform.system() == "Darwin"
IS_WIN = platform.system() == "Windows"

datas = [
    (str(ROOT / "cyno" / "web"), "cyno/web"),
    (str(ROOT / "cyno" / "control" / "ui.html"), "cyno/control"),
    (str(ROOT / "cyno" / "control" / "assets"), "cyno/control/assets"),
    (str(ROOT / "data" / "knowledge.json"), "data"),
    (str(ROOT / "data" / "assistant.json"), "data"),
    (str(ROOT / "data" / "game_content.json"), "data"),
    (str(ROOT / "data" / "words_en.txt.gz"), "data"),
    (str(ROOT / "data" / "media"), "data/media"),
    (str(ROOT / ".env.example"), "."),
]
binaries = []
hiddenimports = [
    "cyno.server",
    "cyno.voice",
    "cyno.wake",
    "cyno.wordchain",
    "cyno.keys",
    "cyno.games",
    "cyno.greeting",
    "cyno.knowledge",
    "cyno.assistant",
    "cyno.bus",
    "cyno.devices",
    "cyno.display",
    "cyno.kiosk",
    "cyno.sync",
    "cyno.window",
    "cyno.stats",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
]

pkgs = ["pipecat", "faster_whisper", "ctranslate2", "onnxruntime", "pyrnnoise", "av", "aiortc", "segno", "webview", "google.genai", "PyQt6"]
if platform.system() == "Linux":
    pkgs.append("qtpy")

for pkg in pkgs:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

a = Analysis(
    [str(ROOT / "cyno" / "control" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

icon_path = str(ROOT / "cyno" / "control" / "assets" / ("cyno-control-icon.ico" if IS_WIN else "cyno-control-icon.png"))

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Cyno Control",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=icon_path,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Cyno Control",
)

if IS_MAC:
    app = BUNDLE(
        coll,
        name="Cyno Control.app",
        icon=icon_path,
        bundle_identifier="com.cynocor.cynocontrol",
        info_plist={
            "CFBundleDisplayName": "Cyno Control",
            "CFBundleShortVersionString": "1.0.0",
            "NSMicrophoneUsageDescription": "Cynobot uses the microphone for wake-word detection and voice conversations.",
            "NSCameraUsageDescription": "Cynobot uses the camera for Selfie with Cynobot.",
            "NSHighResolutionCapable": True,
        },
    )
