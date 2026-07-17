# -*- mode: python ; coding: utf-8 -*-
"""Standalone one-click bridge distributed beside component update archives."""
from pathlib import Path


PROJECT_ROOT = Path(SPECPATH).parent  # noqa: F821
TOOLS_DIR = PROJECT_ROOT / "tools"
ICON = PROJECT_ROOT / "desktop" / "assets" / "icons" / "LocalHighlightStudio-Updater.ico"

a = Analysis(
    [str(TOOLS_DIR / "update_launcher.py")],
    pathex=[str(TOOLS_DIR), str(PROJECT_ROOT)],
    binaries=[],
    datas=[(str(ICON), "assets")] if ICON.is_file() else [],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PyQt6", "torch", "numpy", "cv2"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="LocalHighlightStudio-Update",
    icon=str(ICON) if ICON.is_file() else None,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
