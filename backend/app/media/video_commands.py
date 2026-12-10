"""Synchronous FFmpeg command helpers for migrated media modules."""

from __future__ import annotations

import os
import subprocess
import sys

from app.media.process_utils import hidden_process_kwargs


# The bundled FFmpeg/NVENC path can write invalid MP4 composition offsets
# for reordered frames when it inherits a source time base such as 1/370659.
NVENC_H264_ARGS = ("-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq", "-bf", "0")


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _decode_process_output(data: bytes | None) -> str:
    if not data:
        return ""
    encodings = ["utf-8-sig", "utf-8"]
    if sys.platform == "win32":
        encodings.extend(["mbcs", "gbk", "cp936"])
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def ffmpeg_resource_args(include_filter_complex: bool = False) -> list[str]:
    args = ["-hide_banner"]
    if include_filter_complex:
        args += ["-filter_threads", "1"]
    return args


def ffmpeg_encoder_thread_args() -> list[str]:
    return ["-threads", "0"]


def _video_encode_args(codec: str = "h264_nvenc", bitrate_kbps: int = 4000, quality: str = "23", max_bitrate_kbps: int | None = None) -> list[str]:
    target = max(800, int(bitrate_kbps or 4000))
    from app.media.bitrate_policy import get_active_bitrate_profile
    active = get_active_bitrate_profile()
    if active is not None:
        target = active.target_kbps
        maximum = active.max_kbps
    else:
        maximum = max(target, int(max_bitrate_kbps or 5400))
    bufsize = max(maximum * 2, target * 2)
    if codec in {"nvenc", "h264_nvenc"}:
        return [
            *NVENC_H264_ARGS,
            "-rc", "vbr", "-b:v", f"{target}k", "-maxrate", f"{maximum}k",
            "-bufsize", f"{bufsize}k",
        ]
    if codec in {"amf", "h264_amf"}:
        return [
            "-c:v", "h264_amf", "-quality", "quality", "-rc", "vbr_peak",
            "-b:v", f"{target}k", "-maxrate", f"{maximum}k", "-bufsize", f"{bufsize}k",
        ]
    return [
        "-c:v", "libx264", "-preset", "medium",
        "-b:v", f"{target}k", "-maxrate", f"{maximum}k", "-bufsize", f"{bufsize}k",
    ]


def _run_ffmpeg_command(cmd: list[str], label: str = "ffmpeg", max_retries: int = 0):
    last_error = ""
    attempts = max(1, int(max_retries or 0) + 1)
    for _ in range(attempts):
        proc = subprocess.run(cmd, capture_output=True, env=_subprocess_env(), **hidden_process_kwargs())
        if proc.returncode == 0:
            return True, ""
        last_error = _decode_process_output(proc.stderr)[:1000]
    return False, f"{label} failed: {last_error}"
