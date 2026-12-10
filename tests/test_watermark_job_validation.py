"""Regression tests for validating selected watermark templates."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api.routes import jobs as job_routes
from app.media.watermark_template import default_template


def _config(template_path: str, template_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        watermark_enabled=True,
        watermark_template_path=template_path,
        watermark_template_id=template_id,
    )


def test_watermark_validation_accepts_selected_landscape_template(tmp_path):
    """A valid 16:9 template must not be checked against a portrait canvas."""
    template_path = tmp_path / "watermark_templates.json"
    template_path.write_text(json.dumps(default_template()), encoding="utf-8")

    job_routes._validate_watermark_config(
        _config(str(template_path), "default_landscape")
    )


def test_watermark_validation_rejects_unknown_template_id(tmp_path):
    template_path = tmp_path / "watermark_templates.json"
    template_path.write_text(json.dumps(default_template()), encoding="utf-8")

    with pytest.raises(HTTPException, match="水印模板不存在: not-a-template"):
        job_routes._validate_watermark_config(
            _config(str(template_path), "not-a-template")
        )
