"""Synchronous FFmpeg command helpers for migrated media modules."""

from __future__ import annotations

import subprocess


def ffmpeg_resource_args(include_filter_complex: bool = False) -> list[str]:
    args = ["-hide_banner"]
    if include_filter_complex:
        args += ["-filter_threads", "1"]
    return args


def ffmpeg_encoder_thread_args() -> list[str]:
    return ["-threads", "0"]


def _video_encode_args(codec: str = "cpu", bitrate_kbps: int = 4000, quality: str = "23") -> list[str]:
    codec_name = (codec or "cpu").lower()
    bitrate = max(800, int(bitrate_kbps or 4000))
    if codec_name in {"nvenc", "h264_nvenc"}:
        return [
            "-c:v",
            "h264_nvenc",
            "-preset",
            "p4",
            "-tune",
            "hq",
            "-b:v",
            f"{bitrate}k",
            "-maxrate",
            f"{int(bitrate * 1.35)}k",
        ]
    if codec_name in {"amf", "h264_amf"}:
        return ["-c:v", "h264_amf", "-quality", "balanced", "-b:v", f"{bitrate}k"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(quality or "23")]


def _run_ffmpeg_command(cmd: list[str], label: str = "ffmpeg", max_retries: int = 0):
    last_error = ""
    attempts = max(1, int(max_retries or 0) + 1)
    for _ in range(attempts):
        proc = subprocess.run(cmd, capture_output=True)
        if proc.returncode == 0:
            return True, ""
        last_error = proc.stderr.decode("utf-8", errors="ignore")[:1000]
    return False, f"{label} failed: {last_error}"
