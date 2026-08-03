"""Lightweight source-tree smoke checks; no model loading or signing key needed."""
from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def main() -> int:
    for path in (ROOT / "desktop" / "main.py", BACKEND / "app" / "main.py", BACKEND / "app" / "core" / "license_crypto.py"):
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    print("AST_OK")
    sys.path.insert(0, str(BACKEND))
    os.environ["LICENSE_DEV_SKIP"] = "on"
    from app.core.license_policy import can_skip_license
    from app.core.fingerprint import build_request_file
    assert can_skip_license()
    assert build_request_file()["format"] == "LHS-LICENSE-REQUEST"
    print("LICENSE_SMOKE_OK")
    print("SMOKE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
