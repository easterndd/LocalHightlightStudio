#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Source tail asset extraction — V3 pipeline.

Extracts body and tail segments from source videos based on detected boundaries.
Emits a V3 source_tail_manifest.json with explicit boundary_status per source.
"""

import json
import os
from subprocess import TimeoutExpired
from typing import Dict, List, Optional, Tuple

try:
    import config as config_module
    from .media_probe import probe_media_info
    from .gpu_accel import encoder_attempts
    from .video_commands import _run_ffmpeg_command, _video_encode_args, ffmpeg_resource_args
    from .bitrate_policy import choose_bitrate_profile
except ImportError:
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import config as config_module
    from media_probe import probe_media_info
    from gpu_accel import encoder_attempts
    from video_commands import _run_ffmpeg_command, _video_encode_args, ffmpeg_resource_args
    from bitrate_policy import choose_bitrate_profile


# ---------------------------------------------------------------------------
# boundary_status values (V3)
# ---------------------------------------------------------------------------

BOUNDARY_STATUS_RELIABLE = "reliable"
BOUNDARY_STATUS_CONSERVATIVE_LOCAL = "conservative_local"
BOUNDARY_STATUS_CONFIRMED_NO_TAIL = "confirmed_no_tail"
BOUNDARY_STATUS_FALLBACK_FIXED_DURATION = "fallback_fixed_duration"
BOUNDARY_STATUS_UNRESOLVED = "unresolved"

ALLOWED_STATUSES = {
    BOUNDARY_STATUS_RELIABLE,
    BOUNDARY_STATUS_CONSERVATIVE_LOCAL,
    BOUNDARY_STATUS_CONFIRMED_NO_TAIL,
    BOUNDARY_STATUS_FALLBACK_FIXED_DURATION,
    BOUNDARY_STATUS_UNRESOLVED,
}

# A tail is only emitted as a separate asset when its duration >= this threshold.
MIN_TAIL_ASSET_DURATION = 0.5  # seconds


def _cfg(name: str, default):
    return getattr(config_module, name, default)


def _safe_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# FFmpeg segment extraction helpers
# ---------------------------------------------------------------------------


def extract_body_segment(
    input_path: str,
    output_path: str,
    end_time: float,
    use_gpu: bool = False,
) -> bool:
    """Cut the source to ``input_path[:end_time]`` as body material."""
    input_path = os.path.normpath(input_path)
    output_path = os.path.normpath(output_path)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    source_info = probe_media_info(input_path)
    has_audio = bool(source_info.get("has_audio"))
    bitrate_profile = choose_bitrate_profile(
        int(source_info.get("video_bitrate_kbps") or 4000),
        int(source_info.get("width") or 1080),
        int(source_info.get("height") or 1920),
    )
    base = [
        config_module.FFMPEG_EXE,
        "-y",
        "-loglevel",
        "error",
        *ffmpeg_resource_args(False),
        "-fflags",
        "+genpts",
        "-i",
        input_path,
        "-t",
        f"{end_time:.3f}",
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        "-reset_timestamps",
        "1",
        "-avoid_negative_ts",
        "make_zero",
        # Some source MP4s have a large PTS jump inside the video track.  A
        # simple timestamp reset only shifts that jump; frame/sample based
        # timestamps rebuild one continuous local timeline for concat.
        "-vf",
        "setpts=N/(FRAME_RATE*TB)",
    ]
    if has_audio:
        base.extend(["-af", "aresample=async=1:first_pts=0,asetpts=N/SR/TB"])
    for codec in encoder_attempts(use_gpu=use_gpu):
        try:
            os.remove(output_path)
        except OSError:
            pass
        encode = _video_encode_args(
            codec,
            bitrate_profile.target_kbps,
            quality="20",
        )
        cmd = base + encode + [
            "-c:a", "aac",
            "-b:a", "192k",
            "-ar", "48000",
            "-movflags", "+faststart",
            output_path,
        ]
        success, error = _run_ffmpeg_command(cmd, "正文片段提取")
        if success:
            try:
                if _verify_extracted(output_path, end_time, "body", body_source_has_audio=has_audio):
                    return True
                error = "输出正文时间轴验证失败"
            except (OSError, RuntimeError, ValueError, TimeoutExpired) as exc:
                error = f"输出正文探测失败: {exc}"
        print(
            f"  [正文素材] {os.path.basename(input_path)} "
            f"{codec} 提取失败: {error or '输出文件未生成或为空'}",
            flush=True,
        )
    try:
        os.remove(output_path)
    except OSError:
        pass
    return False


def extract_tail_segment(
    input_path: str,
    output_path: str,
    start_time: float,
    end_time: Optional[float] = None,
    use_gpu: bool = False,
) -> bool:
    """Cut the source tail segment ``input_path[start_time:…]."""
    input_path = os.path.normpath(input_path)
    output_path = os.path.normpath(output_path)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    if os.path.exists(output_path):
        try:
            os.remove(output_path)
        except Exception:
            pass

    source_info = probe_media_info(input_path)
    bitrate_profile = choose_bitrate_profile(
        int(source_info.get("video_bitrate_kbps") or 4000),
        int(source_info.get("width") or 1080),
        int(source_info.get("height") or 1920),
    )
    base = [
        config_module.FFMPEG_EXE,
        "-y",
        "-loglevel",
        "error",
        *ffmpeg_resource_args(False),
        "-fflags",
        "+genpts",
        "-ss",
        f"{start_time:.3f}",
        "-i",
        input_path,
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        "-reset_timestamps",
        "1",
        "-avoid_negative_ts",
        "make_zero",
        "-vf",
        "setpts=N/(FRAME_RATE*TB)",
    ]
    if source_info.get("has_audio"):
        base.extend(["-af", "aresample=async=1:first_pts=0,asetpts=N/SR/TB"])
    if end_time is not None and end_time > start_time:
        base.extend(["-t", f"{end_time - start_time:.3f}"])
    for codec in encoder_attempts(use_gpu=use_gpu):
        try:
            os.remove(output_path)
        except OSError:
            pass
        encode = _video_encode_args(
            codec,
            bitrate_profile.target_kbps,
            quality="20",
        )
        cmd = base + encode + [
            "-c:a", "aac",
            "-b:a", "192k",
            "-ar", "48000",
            "-movflags", "+faststart",
            output_path,
        ]
        success, error = _run_ffmpeg_command(cmd, "片尾片段提取")
        if success and os.path.exists(output_path) and os.path.getsize(output_path) > 0:
            return True
        print(
            f"  [片尾素材] {os.path.basename(input_path)} "
            f"{codec} 提取失败: "
            f"{error or '输出文件未生成或为空'}",
            flush=True,
        )
    return False


def _verify_extracted(
    file_path: str,
    expected_duration: float,
    tag: str,
    *,
    body_source_has_audio: bool | None = None,
) -> bool:
    """FFprobe-verify that *file_path* has playable video and ~expected duration."""
    if not os.path.exists(file_path):
        return False
    info = probe_media_info(file_path)
    has_video = bool(info.get("has_video"))
    actual_dur = _safe_float(info.get("duration"), 0.0)
    if not has_video:
        print(f"  [验证] {tag} 缺少视频流: {file_path}")
        return False
    if actual_dur <= 0:
        print(f"  [验证] {tag} 时长无效: {actual_dur}  {file_path}")
        return False
    # Allow 10% relative or 0.5s absolute drift
    drift = abs(actual_dur - expected_duration)
    if drift > max(0.5, expected_duration * 0.1):
        print(f"  [验证] {tag} 时长偏差过大: 期望~{expected_duration:.2f}s 实际{actual_dur:.2f}s  {file_path}")
        return False
    if body_source_has_audio is None:
        return True
    if body_source_has_audio and not info.get("has_audio"):
        print(f"  [验证] {tag} 缺少正文音频流: {file_path}")
        return False
    # Duration alone can look correct even when every video DTS is invalid.
    tracks = ("video", "audio") if body_source_has_audio else ("video",)
    for track in tracks:
        start = _safe_float(info.get(f"{track}_start_time"), 0.0)
        track_duration = _safe_float(info.get(f"{track}_duration"), 0.0)
        if abs(start) > 0.5 or (
            track_duration > 0.0
            and abs(track_duration - expected_duration) > max(0.5, min(2.0, expected_duration * 0.1))
        ):
            print(
                f"  [验证] {tag} {track} 时间轴异常: start={start:.3f}s "
                f"duration={track_duration:.3f}s expected={expected_duration:.3f}s {file_path}"
            )
            return False
    return True


# ---------------------------------------------------------------------------
# boundary_status helper
# ---------------------------------------------------------------------------


def _resolve_boundary_status(boundary_record: Optional[Dict], duration: float) -> str:
    """Map whatever a probe/tail-record provides to one of the four V3 statuses."""
    if not boundary_record:
        return BOUNDARY_STATUS_UNRESOLVED

    # Check for explicit boundary_status from the previous local stage.
    explicit = boundary_record.get("boundary_status", "")
    if explicit in ALLOWED_STATUSES:
        return explicit

    # If the record claims a tail exists and provides a numeric body_end.
    body_end = _safe_float(
        boundary_record.get("body_end_local_seconds", boundary_record.get("body_end_sec")),
        -1.0,
    )
    tail_type = boundary_record.get("model_tail_type", boundary_record.get("tail_type", ""))
    confidence = _safe_float(
        boundary_record.get("model_confidence", boundary_record.get("confidence", 0.0)),
        0.0,
    )
    min_conf = _safe_float(_cfg("TAIL_MODEL_MIN_CONFIDENCE", 0.65), 0.65)

    # Also check truthy string forms.
    has_tail_str = str(boundary_record.get("has_tail_ending", "")).lower()
    has_tail_truthy = has_tail_str in ("true", "1", "yes", "y", "有", "是")

    if body_end >= 0 and body_end < duration - 0.3:
        # Reliable boundary detected.
        if confidence >= min_conf or tail_type:
            return BOUNDARY_STATUS_RELIABLE
        return BOUNDARY_STATUS_CONSERVATIVE_LOCAL
    elif has_tail_truthy and tail_type:
        return BOUNDARY_STATUS_RELIABLE
    elif has_tail_truthy:
        # Claimed tail but no numeric boundary — downgrade.
        return BOUNDARY_STATUS_CONSERVATIVE_LOCAL
    elif not tail_type and confidence < min_conf and body_end < 0:
        return BOUNDARY_STATUS_UNRESOLVED
    else:
        return BOUNDARY_STATUS_UNRESOLVED


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def generate_source_tail_assets(
    video_list: List[str],
    temp_dir: str,
    tail_boundary_manifest: List[Dict],
    use_gpu: Optional[bool] = None,
    *,
    extract_source_tails: bool = True,
) -> Tuple[List[str], List[Dict], List[Dict]]:
    """Extract body assets and any requested original tails; emit a V3 manifest.

    Returns (body_segments, body_manifest, tail_manifest).

    Key V3 changes:
    - Each source gets an explicit ``boundary_status``.
    - ``unresolved`` is **not** allowed to silently feed the full original
      video into body_segments; the task stops with a clear error.
    - ``global_body_start_seconds`` / ``global_body_end_seconds`` are
      computed by cumulative body duration.
    - All extracted files are FFprobe-verified.
    """
    if use_gpu is None:
        use_gpu = bool(getattr(config_module, "USE_GPU", False))

    temp_dir = os.path.normpath(temp_dir)
    body_dir = os.path.join(temp_dir, "source_body")
    tail_dir = os.path.join(temp_dir, "source_tail")
    os.makedirs(body_dir, exist_ok=True)
    if extract_source_tails:
        os.makedirs(tail_dir, exist_ok=True)

    body_segments: List[str] = []
    body_manifest: List[Dict] = []
    tail_manifest: List[Dict] = []

    # Cumulative offset for global coordinates (only body durations count).
    global_body_offset = 0.0

    for index, video_path in enumerate(video_list):
        video_path = os.path.normpath(video_path)

        # -- Find the boundary record for this source -------------------------
        boundary_record = None
        for record in tail_boundary_manifest:
            if os.path.normpath(record.get("source", "")) == video_path:
                boundary_record = record
                break

        info = probe_media_info(video_path)
        duration = _safe_float(info.get("duration"), 0.0)
        _, ext = os.path.splitext(os.path.basename(video_path))

        # -- Determine boundary_status ----------------------------------------
        status = _resolve_boundary_status(boundary_record, duration)
        if status == BOUNDARY_STATUS_UNRESOLVED:
            raise RuntimeError(
                f"片尾边界无法确认，拒绝将完整原片作为正文: {video_path}"
            )

        # -- Derive body and tail locals --------------------------------------
        record_data = boundary_record or {}
        body_end_local = _safe_float(
            record_data.get(
                "body_end_local_seconds",
                record_data.get("body_end_sec"),
            ),
            duration,
        )
        body_end_local = max(0.0, min(body_end_local, duration))

        tail_asset_start_local = _safe_float(
            record_data.get("tail_asset_start_local_seconds"),
            body_end_local,
        )
        tail_asset_start_local = max(0.0, min(tail_asset_start_local, body_end_local))

        tail_visual_start_local = _safe_float(
            record_data.get("tail_visual_start_local_seconds"),
            body_end_local,
        )
        tail_end_local = _safe_float(
            record_data.get("tail_end_local_seconds"),
            duration,
        )
        tail_end_local = max(body_end_local, min(tail_end_local, duration))

        body_duration = body_end_local  # starts at 0
        tail_duration = max(0.0, tail_end_local - tail_asset_start_local)

        # -- Compute global coordinates ---------------------------------------
        global_body_start = global_body_offset
        global_body_end = global_body_offset + body_duration

        # -- Extract body segment ---------------------------------------------
        # A confirmed full-source body has no media to remove. Re-encoding it
        # adds one complete pass per episode; smart_concat now detects mixed
        # video time bases and rebuilds the final timeline when required.
        # Keep extraction for every real body cut, where it is needed to keep
        # the tail out of candidate highlights.
        reuse_full_source = (
            body_duration >= duration - 0.05
            and tail_duration < MIN_TAIL_ASSET_DURATION
        )
        if reuse_full_source:
            body_path = video_path
        else:
            body_path = os.path.join(body_dir, f"{index:03d}_body{ext or '.mp4'}")
            ok = extract_body_segment(video_path, body_path, body_end_local, use_gpu=use_gpu)
            if not ok:
                raise RuntimeError(f"正文素材提取失败: {video_path}")

        body_segments.append(body_path)
        global_body_offset += body_duration

        body_record = {
            "schema_version": "3.0",
            "source_video_index": index,
            "source_path": video_path,
            "source_duration_seconds": round(duration, 3),
            "boundary_status": status,
            "body_start_local_seconds": 0.0,
            "body_end_local_seconds": round(body_end_local, 3),
            "body_duration_seconds": round(body_duration, 3),
            "body_path": body_path,
            "tail_asset_start_local_seconds": round(tail_asset_start_local, 3),
            "tail_visual_start_local_seconds": round(tail_visual_start_local, 3),
            "tail_end_local_seconds": round(tail_end_local, 3),
            "tail_duration_seconds": round(tail_duration, 3),
            "tail_asset_path": "",  # filled below if tail exists
            "global_body_start_seconds": round(global_body_start, 3),
            "global_body_end_seconds": round(global_body_end, 3),
            "fallbacks": list(record_data.get("fallbacks") or []),
            "boundary_evidence": list(record_data.get("boundary_evidence") or []),
        }
        body_manifest.append(body_record)

        # Keep the boundary record even when the output mode does not need a tail file.
        if not extract_source_tails:
            continue
        if tail_duration >= MIN_TAIL_ASSET_DURATION:
            tail_path = os.path.join(tail_dir, f"{index:03d}_tail{ext or '.mp4'}")
            ok = extract_tail_segment(
                video_path, tail_path,
                tail_asset_start_local,
                end_time=tail_end_local,
                use_gpu=use_gpu,
            )
            valid_tail = ok and _verify_extracted(tail_path, tail_duration, f"tail[{index}]")
            from app.media.gpu_accel import cpu_fallback_allowed, video_accel_mode
            if not valid_tail and use_gpu:
                print(
                    f"  [片尾素材] {os.path.basename(video_path)} GPU 提取/验证失败，重试一次 GPU",
                    flush=True,
                )
                ok = extract_tail_segment(
                    video_path, tail_path,
                    tail_asset_start_local,
                    end_time=tail_end_local,
                    use_gpu=True,
                )
                valid_tail = ok and _verify_extracted(tail_path, tail_duration, f"tail[{index}]-gpu-retry")
            if not valid_tail and use_gpu and cpu_fallback_allowed(use_gpu=use_gpu):
                print(
                    f"  [片尾素材] {os.path.basename(video_path)} GPU 提取/验证失败，"
                    f"按 {video_accel_mode()} 策略改用 CPU 回退",
                    flush=True,
                )
                ok = extract_tail_segment(
                    video_path, tail_path,
                    tail_asset_start_local,
                    end_time=tail_end_local,
                    use_gpu=False,
                )
                valid_tail = ok and _verify_extracted(tail_path, tail_duration, f"tail[{index}]-cpu")
            if valid_tail:
                body_record["tail_asset_path"] = tail_path
                tail_manifest.append({
                    "schema_version": "3.0",
                    "source_video_index": index,
                    "source_path": video_path,
                    "tail_asset_path": tail_path,
                    "tail_duration_seconds": round(tail_duration, 3),
                    "tail_asset_start_local_seconds": round(tail_asset_start_local, 3),
                    "tail_visual_start_local_seconds": round(tail_visual_start_local, 3),
                    "tail_end_local_seconds": round(tail_end_local, 3),
                    "confidence": _safe_float(
                        record_data.get("model_confidence", record_data.get("confidence", 0.0)),
                        0.0,
                    ),
                    "tail_type": record_data.get("model_tail_type", "unknown"),
                })
                print(f"  [片尾素材] {os.path.basename(video_path)} 提取片尾 {tail_duration:.2f}s (status={status})")
            else:
                print(f"  [片尾素材] {os.path.basename(video_path)} 片尾提取或验证失败，跳过")
        else:
            print(f"  [片尾素材] {os.path.basename(video_path)} 无独立片尾 (tail_duration={tail_duration:.2f}s, status={status})")

    # -- Write V3 manifest --------------------------------------------------
    manifest_data = {
        "schema_version": "3.0",
        "sources": body_manifest,
        "tail_segments": tail_manifest,
    }
    manifest_path = os.path.join(temp_dir, "source_tail_manifest.json")
    os.makedirs(os.path.dirname(manifest_path), exist_ok=True)
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, ensure_ascii=False, indent=2)

    return body_segments, body_manifest, tail_manifest
