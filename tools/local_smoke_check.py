"""Local smoke checks for LocalHighlightStudio.

This script intentionally avoids creating real jobs or rendering video. It
checks the parts that should work on every developer machine after installing
the minimal backend dependencies.
"""

from __future__ import annotations

import ast
import importlib.util
import pathlib
import sys


ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def check_python_ast() -> None:
    files = list(ROOT.rglob("*.py"))
    for path in files:
        ast.parse(path.read_text(encoding="utf-8"))
    print(f"AST_OK {len(files)}")


def check_backend_imports() -> None:
    sys.path.insert(0, str(BACKEND))
    from app.main import app
    from app.core.license_crypto import verify_activation_code
    from app.media.tail_service import add_ending_with_plan
    from app.media.watermark_renderer import add_watermark_to_video
    from app.pipeline.nodes import _configured_output_resolution
    from shared.protocol.schemas import AppConfig, CreateJobRequest

    license_tool = BACKEND / "tools" / "generate_license.py"
    spec = importlib.util.spec_from_file_location("generate_license", license_tool)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    payload = CreateJobRequest(
        folder_path="E:/sample",
        episode_start=2,
        episode_end=5,
        watermark_enabled=False,
        output_resolution_mode="preset",
        output_resolution_preset="720p",
    )
    config = AppConfig().model_copy(
        update={
            "output_resolution_mode": "preset",
            "output_resolution_preset": "720p",
        }
    )

    assert app.title
    assert callable(add_ending_with_plan)
    assert callable(add_watermark_to_video)
    assert payload.model_extra["episode_start"] == 2
    assert _configured_output_resolution(config) == (720, 1280)
    activation_code = module.generate_code("1A2B-3C4D-5E6F-7890", issued_date="2026-06-30")
    assert verify_activation_code("1A2B-3C4D-5E6F-7890", activation_code)
    print("BACKEND_IMPORTS_OK")


def main() -> int:
    check_python_ast()
    check_backend_imports()
    print("SMOKE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
