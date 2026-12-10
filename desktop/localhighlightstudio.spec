# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the PyQt desktop shell."""
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

PROJECT_ROOT = Path(SPECPATH).parent  # noqa: F821
DESKTOP_DIR = PROJECT_ROOT / "desktop"
ICON = DESKTOP_DIR / "assets" / "icons" / "LocalHighlightStudio.ico"
GENERATED_VERSION = PROJECT_ROOT / "build" / "generated" / "version_info.txt"

datas = [
    (str(DESKTOP_DIR / "data"), "data"),
    (str(DESKTOP_DIR / "config.example.json"), "."),
    (str(GENERATED_VERSION if GENERATED_VERSION.is_file() else DESKTOP_DIR / "version_info.txt"), "."),
]
if ICON.is_file():
    datas.append((str(ICON), "assets"))
UPDATE_TRUST = PROJECT_ROOT / "build" / "generated" / "update_trust.json"
if UPDATE_TRUST.is_file():
    datas.append((str(UPDATE_TRUST), "."))
hiddenimports = ["pkgutil"]
for package in ("core", "ui"):
    hiddenimports += collect_submodules(package)

a = Analysis(
    [str(DESKTOP_DIR / "main.py")],
    pathex=[str(DESKTOP_DIR), str(PROJECT_ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # The desktop is a REST/WebSocket client. AI and media dependencies belong
    # exclusively to the backend sidecar and must never be duplicated here.
    excludes=[
        "torch", "torchvision", "torchaudio", "cv2", "numpy", "scipy",
        "onnxruntime", "ultralytics", "funasr", "modelscope", "open_clip",
        "chromadb", "langgraph", "llvmlite", "tensorflow", "IPython",
        "jupyter", "notebook",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LocalHighlightStudio",
    icon=str(ICON) if ICON.is_file() else None,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    a.zipfiles,
    name="LocalHighlightStudio",
)
