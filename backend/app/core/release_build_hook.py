"""PyInstaller runtime hook included only by official release builds."""
from app.core import build_info

build_info.BUILD_FLAVOR = "release"
