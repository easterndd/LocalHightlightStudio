"""Compatibility config for migrated HighLightEditor media helpers."""

from __future__ import annotations

from app.media.ffmpeg_utils import _ffmpeg_cmd, _ffprobe_cmd


def _safe_ffmpeg() -> str:
    try:
        return _ffmpeg_cmd()
    except Exception:
        return "ffmpeg"


def _safe_ffprobe() -> str:
    try:
        return _ffprobe_cmd()
    except Exception:
        return "ffprobe"


FFMPEG_EXE = _safe_ffmpeg()
FFPROBE_EXE = _safe_ffprobe()
USE_GPU = False
