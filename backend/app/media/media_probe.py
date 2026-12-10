"""Synchronous ffprobe helpers for migrated HighLightEditor media modules."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from app.media.ffmpeg_utils import _duration_candidates, _ffprobe_cmd, _select_consistent_duration
from app.media.process_utils import hidden_process_kwargs


def _ratio_to_float(value: str | None, default: float = 0.0) -> float:
    if not value:
        return default
    parts = str(value).split("/", 1)
    try:
        if len(parts) == 2:
            return float(parts[0]) / max(float(parts[1]), 1.0)
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return default


def _probe(path: str | Path) -> dict[str, Any]:
    proc = subprocess.run(
        [
            _ffprobe_cmd(),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        capture_output=True,
        timeout=60,
        **hidden_process_kwargs(),
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="ignore")
        raise RuntimeError(f"ffprobe failed for {path}: {err[:300]}")
    return json.loads(proc.stdout.decode("utf-8", errors="ignore") or "{}")


def probe_media_info(path: str | Path) -> dict[str, Any]:
    payload = _probe(path)
    streams = payload.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    fmt = payload.get("format", {})
    format_duration, video_duration, audio_duration = _duration_candidates(payload)
    duration = _select_consistent_duration(format_duration, video_duration, audio_duration, Path(path))
    return {
        "has_video": bool(video),
        "has_audio": bool(audio),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": _ratio_to_float(video.get("avg_frame_rate") or video.get("r_frame_rate"), 25.0),
        "duration": duration,
        "video_duration": video_duration,
        "audio_duration": audio_duration,
        "video_start_time": video.get("start_time"),
        "audio_start_time": audio.get("start_time"),
        "video_codec": video.get("codec_name") or "",
        "audio_codec": audio.get("codec_name") or "",
        "sample_rate": int(audio.get("sample_rate") or 48000),
        "channels": int(audio.get("channels") or 2),
        "video_bitrate_kbps": int(float(video.get("bit_rate") or fmt.get("bit_rate") or 0) / 1000),
    }


def get_video_resolution(path: str | Path) -> tuple[int, int]:
    info = probe_media_info(path)
    return int(info.get("width") or 0), int(info.get("height") or 0)


def get_video_bitrate_kbps(path: str | Path) -> int:
    return int(probe_media_info(path).get("video_bitrate_kbps") or 0)


def validate_video_bitrate(path: str | Path, target_kbps: int, max_kbps: int, tolerance: float = 0.10) -> dict:
    """Validate the final video stream against the encoding profile."""
    info = probe_media_info(path)
    actual = int(info.get("video_bitrate_kbps") or 0)
    ceiling = max(1, int(max_kbps))
    allowed = int(ceiling * (1.0 + max(0.0, tolerance)))
    return {
        "target_kbps": int(target_kbps),
        "max_kbps": ceiling,
        "actual_video_kbps": actual,
        "allowed_video_kbps": allowed,
        "status": "within_limit" if actual > 0 and actual <= allowed else "invalid",
    }


def validate_target_video_bitrate(
    path: str | Path,
    target_kbps: int,
    tolerance: float = 0.10,
) -> dict:
    """Validate the final delivery stream around one user-selected target."""
    info = probe_media_info(path)
    target = max(1, int(target_kbps))
    delta = max(0.0, float(tolerance))
    lower = int(target * (1.0 - delta))
    upper = int(target * (1.0 + delta))
    actual = int(info.get("video_bitrate_kbps") or 0)
    return {
        "target_kbps": target,
        "lower_kbps": lower,
        "upper_kbps": upper,
        "actual_video_kbps": actual,
        "status": (
            "within_target"
            if actual > 0 and lower <= actual <= upper
            else "invalid"
        ),
    }


def can_stream_copy_concat(left: dict[str, Any], right: dict[str, Any]) -> tuple[bool, str]:
    keys = ("width", "height", "video_codec", "audio_codec", "sample_rate", "channels")
    for key in keys:
        if left.get(key) and right.get(key) and left.get(key) != right.get(key):
            return False, f"{key} mismatch"
    fps_left = float(left.get("fps") or 0)
    fps_right = float(right.get("fps") or 0)
    if fps_left and fps_right and abs(fps_left - fps_right) > 0.02:
        return False, "fps mismatch"
    return True, ""
