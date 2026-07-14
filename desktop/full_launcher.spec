# -*- mode: python ; coding: utf-8 -*-
"""Small no-console launcher; the offline payload is appended after build."""

from pathlib import Path

ROOT = Path(SPECPATH).parent  # noqa: F821

a = Analysis(
    [str(ROOT / "tools" / "full_launcher.py")],
    pathex=[str(ROOT / "tools"), str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="LocalHighlightStudio-Full",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
