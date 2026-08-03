"""Compatibility wrapper for the supported release builder."""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    raise SystemExit(subprocess.call([sys.executable, str(root / "tools" / "build_release.py"), "build-sidecar", "--clean-build"], cwd=root))
