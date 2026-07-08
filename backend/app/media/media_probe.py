"""Synchronous ffprobe helpers for migrated HighLightEditor media modules."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from app.media.ffmpeg_utils import _ffprobe_cmd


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
    duration = float(fmt.get("duration") or video.get("duration") or audio.get("duration") or 0.0)
    return {
        "has_video": bool(video),
        "has_audio": bool(audio),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": _ratio_to_float(video.get("avg_frame_rate") or video.get("r_frame_rate"), 25.0),
        "duration": duration,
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
