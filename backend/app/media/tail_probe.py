"""Extract the small, local end-of-source probe used by tail detection."""

from __future__ import annotations

import subprocess
from pathlib import Path

from .ffmpeg_utils import _ffmpeg_cmd
from .process_utils import hidden_process_kwargs
from .media_probe import probe_media_info


def extract_tail_probe(source_path: str | Path, temp_dir: str | Path, probe_seconds: float = 30.0) -> dict:
    """Create a video-only probe and, when available, a mono 16 kHz wav probe.

    The probe is deliberately limited to the final ``probe_seconds``.  It is
    not a body cut and must never be used as the concat input.
    """
    source = Path(source_path)
    root = Path(temp_dir) / "tail_probe"
    root.mkdir(parents=True, exist_ok=True)
    result = {
        "source": str(source),
        "status": "unresolved",
        "probe_seconds": float(probe_seconds),
        "probe_start_local_seconds": 0.0,
        "probe_end_local_seconds": 0.0,
        "video_path": "",
        "audio_path": "",
        "errors": [],
    }
    try:
        info = probe_media_info(source)
        duration = float(info.get("duration") or 0.0)
        if not source.is_file() or not info.get("has_video") or duration <= 0:
            result["errors"].append("source_not_readable")
            return result
        length = min(max(float(probe_seconds), 0.25), duration)
        start = max(0.0, duration - length)
        stem = source.stem.replace(" ", "_")
        video_out = root / f"{stem}_tail_probe.mp4"
        audio_out = root / f"{stem}_tail_probe.wav"
        ffmpeg = _ffmpeg_cmd()
        video_cmd = [ffmpeg, "-y", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", str(source),
                     "-t", f"{length:.3f}", "-map", "0:v:0", "-an", "-c:v", "libx264",
                     "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p", str(video_out)]
        video_proc = subprocess.run(video_cmd, capture_output=True, timeout=180, **hidden_process_kwargs())
        if video_proc.returncode != 0 or not video_out.exists() or video_out.stat().st_size == 0:
            result["errors"].append("video_probe_failed")
            return result
        result.update({"status": "ok", "probe_start_local_seconds": start,
                       "probe_end_local_seconds": duration, "video_path": str(video_out)})
        if info.get("has_audio"):
            audio_cmd = [ffmpeg, "-y", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", str(source),
                         "-t", f"{length:.3f}", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio_out)]
            audio_proc = subprocess.run(audio_cmd, capture_output=True, timeout=180, **hidden_process_kwargs())
            if audio_proc.returncode == 0 and audio_out.exists() and audio_out.stat().st_size > 44:
                result["audio_path"] = str(audio_out)
            else:
                result["errors"].append("audio_probe_unavailable")
        return result
    except Exception as exc:
        result["errors"].append(f"probe_exception:{exc}")
        return result
