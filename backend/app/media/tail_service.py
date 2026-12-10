#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""片尾规格归一化、缓存与安全拼接 — V3 pipeline.

V3 changes:
    - add_ending_with_plan accepts clip_results: Dict[str, Dict] keyed by plan_id.
    - Strict mode matrix: no borrowing from adjacent episodes.
    - Duration verification before and after normalization.
"""

import hashlib
import os
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional

try:
    import config as config_module
    from .media_probe import probe_media_info, can_stream_copy_concat, get_video_bitrate_kbps
    from .video_commands import _run_ffmpeg_command, _video_encode_args, ffmpeg_resource_args, ffmpeg_encoder_thread_args
    from .bitrate_policy import choose_bitrate_profile
    from .gpu_accel import encoder_attempts
except ImportError:
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import config as config_module
    from media_probe import probe_media_info, can_stream_copy_concat, get_video_bitrate_kbps
    from video_commands import _run_ffmpeg_command, _video_encode_args, ffmpeg_resource_args, ffmpeg_encoder_thread_args
    from bitrate_policy import choose_bitrate_profile
    from gpu_accel import encoder_attempts


def _safe_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Mode matrix constants
# ---------------------------------------------------------------------------

KEEP_SOURCE_TAIL_APPEND_ENDING = "keep_source_tail_append_ending"
TRIM_SOURCE_TAIL_APPEND_ENDING = "trim_source_tail_append_ending"
KEEP_SOURCE_TAIL_ONLY = "keep_source_tail_only"
BODY_ONLY_TO_SOURCE_END = "body_only_to_source_end"

SOURCE_TAIL_MODES = {KEEP_SOURCE_TAIL_APPEND_ENDING, KEEP_SOURCE_TAIL_ONLY}
EXTERNAL_MODES = {KEEP_SOURCE_TAIL_APPEND_ENDING, TRIM_SOURCE_TAIL_APPEND_ENDING}


# ---------------------------------------------------------------------------
# Profile helpers
# ---------------------------------------------------------------------------


def _profile_from_clip(info: dict) -> dict:
    width = int(info.get("width") or 1080)
    height = int(info.get("height") or 1920)
    bitrate = choose_bitrate_profile(
        int(info.get("video_bitrate_kbps") or 4000), width, height
    )
    return {
        "has_video": True,
        "has_audio": True,
        "width": width,
        "height": height,
        "fps": float(info.get("fps") or 25.0),
        "video_codec": info.get("video_codec") or "h264",
        "audio_codec": info.get("audio_codec") or "aac",
        "sample_rate": int(info.get("sample_rate") or 48000),
        "channels": int(info.get("channels") or 2),
        "bitrate_kbps": bitrate.target_kbps,
        "max_bitrate_kbps": bitrate.max_kbps,
    }


def _scale_pad_filter(width: int, height: int, fps: float) -> str:
    return (
        f"scale=w={width}:h={height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
        f"setsar=1,fps={fps:.6f},format=yuv420p"
    )


def _ending_cache_path(ending_video: str, profile: dict) -> str:
    stat = os.stat(ending_video)
    identity = "|".join([
        os.path.abspath(ending_video),
        str(stat.st_size),
        str(stat.st_mtime_ns),
        str(profile["width"]),
        str(profile["height"]),
        f"{profile['fps']:.6f}",
        str(profile["sample_rate"]),
        str(profile["channels"]),
        str(profile.get("bitrate_kbps") or 0),
        str(profile.get("max_bitrate_kbps") or 0),
    ])
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    stem, _ = os.path.splitext(ending_video)
    return f"{stem}_normalized_{digest}.mp4"


def _validate_media(path: str, expected_duration: float = 0.0, require_audio: bool = True):
    if not os.path.isfile(path) or os.path.getsize(path) <= 0:
        return False, "输出文件不存在或为空"
    info = probe_media_info(path)
    if not info.get("has_video"):
        return False, "输出缺少视频流"
    if require_audio and not info.get("has_audio"):
        return False, "输出缺少音频流"
    if expected_duration > 0:
        actual = float(info.get("duration") or 0.0)
        tolerance = max(0.25, expected_duration * 0.01)
        if abs(actual - expected_duration) > tolerance:
            return False, f"时长异常: 期望={expected_duration:.3f}s 实际={actual:.3f}s"
    return True, ""


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------


def _build_normalize_ending_cmd(
    ending_video: str,
    output_path: str,
    profile: dict,
    codec: str,
    source_info: Optional[dict] = None,
) -> list:
    cmd = [
        config_module.FFMPEG_EXE, "-y", "-loglevel", "error",
        *ffmpeg_resource_args(False),
        "-i", ending_video,
        "-map", "0:v:0",
    ]
    if source_info is not None and not source_info.get("has_audio"):
        duration = max(0.04, float(source_info.get("duration") or 0.0))
        cmd += [
            "-f", "lavfi",
            "-i", f"anullsrc=channel_layout=stereo:sample_rate={profile['sample_rate']}:d={duration}",
            "-map", "1:a:0",
        ]
    else:
        cmd += ["-map", "0:a?"]
    cmd += ["-vf", _scale_pad_filter(profile["width"], profile["height"], profile["fps"])]
    cmd += _video_encode_args(
        codec,
        int(profile.get("bitrate_kbps") or 4000),
        quality="21",
    )
    cmd += ["-g", "25"]
    cmd += [
        "-c:a", "aac", "-b:a", "192k",
        "-ar", str(profile["sample_rate"]),
        "-ac", str(profile["channels"]),
        "-movflags", "+faststart",
        output_path,
    ]
    return cmd


def _preprocess_ending_for_concat(ending_video, target_profile=25.0, use_gpu=True):
    ending_video = os.path.normpath(ending_video)
    ending_info = probe_media_info(ending_video)
    if isinstance(target_profile, (int, float)):
        target_profile = {
            **_profile_from_clip(ending_info),
            "fps": float(target_profile),
        }
    else:
        target_profile = dict(target_profile)

    compatible, _ = can_stream_copy_concat(target_profile, ending_info)
    if compatible:
        print("[信息] 片尾已符合目标完整规格，无需转换")
        return ending_video

    output_path = _ending_cache_path(ending_video, target_profile)
    if os.path.exists(output_path):
        cached_info = probe_media_info(output_path)
        cache_ok, _ = can_stream_copy_concat(target_profile, cached_info)
        valid, _ = _validate_media(
            output_path,
            float(ending_info.get("duration") or 0.0),
            require_audio=True,
        )
        if cache_ok and valid:
            print(f"[信息] 复用已归一片尾: {os.path.basename(output_path)}")
            return output_path
        try:
            os.remove(output_path)
        except OSError:
            pass

    print(
        "[信息] 归一片尾规格: "
        f"{ending_info.get('width')}x{ending_info.get('height')}@{ending_info.get('fps', 0):.2f} "
        f"→ {target_profile['width']}x{target_profile['height']}@{target_profile['fps']:.2f}"
    )
    for codec in encoder_attempts(use_gpu=use_gpu):
        cmd = _build_normalize_ending_cmd(
            ending_video, output_path, target_profile, codec, ending_info
        )
        success, error = _run_ffmpeg_command(cmd, f"片尾完整规格转换 ({codec})")
        if success:
            valid, error = _validate_media(
                output_path, float(ending_info.get("duration") or 0.0), require_audio=True,
            )
            if valid:
                return output_path
    print(f"[警告] 片尾归一失败，将逐个片段稳定拼接: {error}")
    return ending_video


# ---------------------------------------------------------------------------
# Concat helpers
# ---------------------------------------------------------------------------


def _stream_copy_concat(clip: str, ending_video: str, output_path: str, lst: str):
    with open(lst, "w", encoding="utf-8") as handle:
        safe_clip = os.path.abspath(clip).replace("\\", "/").replace("'", "'\\''")
        safe_ending = os.path.abspath(ending_video).replace("\\", "/").replace("'", "'\\''")
        handle.write(f"file '{safe_clip}'\n")
        handle.write(f"file '{safe_ending}'\n")
    cmd = [
        config_module.FFMPEG_EXE, "-y", "-loglevel", "error",
        "-f", "concat", "-safe", "0",
        "-i", lst,
        "-c", "copy",
        "-movflags", "+faststart",
        output_path,
    ]
    return _run_ffmpeg_command(cmd, "片尾快速拼接", max_retries=1)


def _safe_concat_with_fallback(
    clip_info,
    ending_info,
    clip,
    ending_video,
    output_path,
    plan_id,
    use_gpu,
    video_codec,
    preset,
):
    """对单个失败文件做等比缩放重编码，绝不拉伸画面。"""
    width = int(clip_info.get("width") or ending_info.get("width") or 1080)
    height = int(clip_info.get("height") or ending_info.get("height") or 1920)
    fps = float(clip_info.get("fps") or 25.0)
    clip_duration = max(0.04, float(clip_info.get("duration") or 0.0))
    ending_duration = max(0.04, float(ending_info.get("duration") or 0.0))
    scale_filter = _scale_pad_filter(width, height, fps)
    filters = []

    if clip_info.get("has_video"):
        filters.append(f"[0:v:0]{scale_filter}[clip_v]")
    else:
        filters.append(f"color=c=black:s={width}x{height}:r={fps}:d={clip_duration}[clip_v]")
    if clip_info.get("has_audio"):
        filters.append("[0:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[clip_a]")
    else:
        filters.append(
            f"anullsrc=channel_layout=stereo:sample_rate=48000,"
            f"atrim=duration={clip_duration}[clip_a]"
        )
    if ending_info.get("has_video"):
        filters.append(f"[1:v:0]{scale_filter}[end_v]")
    else:
        filters.append(f"color=c=black:s={width}x{height}:r={fps}:d={ending_duration}[end_v]")
    if ending_info.get("has_audio"):
        filters.append("[1:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[end_a]")
    else:
        filters.append(
            f"anullsrc=channel_layout=stereo:sample_rate=48000,"
            f"atrim=duration={ending_duration}[end_a]"
        )
    filters.append("[clip_v][clip_a][end_v][end_a]concat=n=2:v=1:a=1[v][a]")

    raw_bitrate = int(
        clip_info.get("video_bitrate_kbps") or get_video_bitrate_kbps(clip)
    )
    bitrate_profile = choose_bitrate_profile(raw_bitrate, width, height)
    bitrate = bitrate_profile.target_kbps
    cmd = [
        config_module.FFMPEG_EXE, "-y", "-loglevel", "error",
        *ffmpeg_resource_args(include_filter_complex=True),
        "-i", clip,
        "-i", ending_video,
        "-filter_complex", ";".join(filters),
        "-map", "[v]", "-map", "[a]",
    ]
    output_args = [
        "-g", "25",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        output_path,
    ]
    for codec in encoder_attempts(use_gpu=use_gpu):
        success, error = _run_ffmpeg_command(
            [*cmd, *_video_encode_args(codec, bitrate, quality="23"), *output_args],
            f"{plan_id}_stable_concat_{codec}",
        )
        if success:
            valid, error = _validate_media(
                output_path, clip_duration + ending_duration, require_audio=True,
            )
            if valid:
                return True, output_path
    return False, error


def _concat_clip_with_ending(clip, ending_video, output_path, tmp, lst, use_gpu=None, plan_id=""):
    clip = os.path.normpath(clip)
    ending_video = os.path.normpath(ending_video)
    output_path = os.path.normpath(output_path)

    use_gpu = config_module.USE_GPU if use_gpu is None else bool(use_gpu)

    try:
        clip_info = probe_media_info(clip)
        ending_info = probe_media_info(ending_video)
        can_copy, reason = can_stream_copy_concat(clip_info, ending_info)
        if can_copy:
            success, error = _stream_copy_concat(clip, ending_video, output_path, lst)
            if success:
                expected = float(clip_info.get("duration") or 0.0) + float(
                    ending_info.get("duration") or 0.0
                )
                valid, validation_error = _validate_media(
                    output_path, expected, require_audio=True
                )
                if valid:
                    print(
                        f"[DELIVERY] concat_strategy=stream_copy plan={plan_id} "
                        f"body={os.path.basename(clip)} ending={os.path.basename(ending_video)}"
                    )
                    return True, output_path, "stream_copy", ""
                error = validation_error
            print(f"[警告] {plan_id} 快速拼接失败，单文件回退: {error}")
        else:
            print(f"[信息] {plan_id} 需要稳定拼接: {reason}")
        ok, final_path = _safe_concat_with_fallback(
            clip_info, ending_info, clip, ending_video,
            output_path, plan_id, use_gpu, None, None,
        )
        if ok:
            print(
                f"[DELIVERY] concat_strategy=normalized_reencode plan={plan_id} "
                f"reason={reason or 'stream_copy_validation_failed'}"
            )
            return True, final_path, "normalized_reencode", reason or "stream_copy_validation_failed"
        return False, "", "failed", reason or "concat_failed"
    except Exception as exc:
        return False, "", "failed", f"片尾拼接异常: {exc}"
    finally:
        for path in (tmp, lst):
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass


def _trim_ending_leading_seconds(
    input_path,
    output_path,
    offset_seconds,
    target_profile,
    use_gpu,
):
    info = probe_media_info(input_path)
    duration = float(info.get("duration") or 0.0)
    remaining = duration - offset_seconds
    if remaining <= 0.04:
        return False
    cmd = [
        config_module.FFMPEG_EXE, "-y", "-loglevel", "error",
        *ffmpeg_resource_args(False),
        "-ss", f"{offset_seconds:.3f}",
        "-i", input_path,
        "-t", f"{remaining:.3f}",
        "-map", "0:v:0", "-map", "0:a?",
        "-vf", _scale_pad_filter(
            target_profile["width"], target_profile["height"], target_profile["fps"]
        ),
    ]
    output_args = [
        "-c:a", "aac", "-b:a", "192k",
        "-ar", str(target_profile["sample_rate"]),
        "-ac", str(target_profile["channels"]),
        "-movflags", "+faststart",
        output_path,
    ]
    for codec in encoder_attempts(use_gpu=use_gpu):
        encode = _video_encode_args(codec, int(target_profile.get("bitrate_kbps") or 4000), quality="21")
        success, _ = _run_ffmpeg_command([*cmd, *encode, *output_args], f"片尾重叠去除 ({codec})")
        if success:
            valid, _ = _validate_media(output_path, remaining, require_audio=bool(info.get("has_audio")))
            if valid:
                return True
    return False


# ---------------------------------------------------------------------------
# V3 add_ending_with_plan — strict mode matrix
# ---------------------------------------------------------------------------


def add_ending_with_plan(
    clip_results: Dict[str, Dict],  # plan_id → {"path": ..., "status": ...}
    plans_by_id: Dict[str, Dict],  # plan_id → plan dict
    tail_manifest: List[Dict],
    external_ending_path: str = "",
    output_dir: str = "",
    use_gpu: Optional[bool] = None,
    progress_callback=None,
) -> List[Dict]:
    """Apply the mode-specific ending matrix to each plan.

    Parameters
    ----------
    clip_results : plan_id → {"path": clip_path, "status": "success"/"failed", ...}
    plans_by_id : plan_id → plan dict (with ending_mode, source_tail_asset_path, etc.)
    tail_manifest : list of tail asset dicts
    external_ending_path : default external ending (overridden by plan fields)
    output_dir : output directory
    use_gpu : GPU flag
    progress_callback : callback(completed, total)

    Returns
    -------
    list of result dicts: {plan_id, status, path, error_code, error_detail}
    """
    if use_gpu is None:
        use_gpu = config_module.USE_GPU

    output_dir = os.path.normpath(output_dir) if output_dir else "."
    os.makedirs(output_dir, exist_ok=True)

    # Build source-tail lookup by source_video_index.
    tail_by_source: Dict[int, Dict] = {}
    for item in (tail_manifest or []):
        si = int(item.get("source_video_index", item.get("source_index", -1)))
        if si >= 0:
            tail_by_source[si] = item

    results: List[Dict] = []
    all_plan_ids = list(clip_results.keys())
    failed = 0
    external_normalized = ""
    external_requested = any(
        plans_by_id.get(plan_id, {}).get("ending_mode")
        in {KEEP_SOURCE_TAIL_APPEND_ENDING, TRIM_SOURCE_TAIL_APPEND_ENDING}
        for plan_id in all_plan_ids
    )
    if external_requested and external_ending_path and os.path.isfile(external_ending_path):
        reference_clip = next(
            (
                item.get("path", "")
                for item in clip_results.values()
                if item.get("status") == "success"
                and item.get("path")
                and os.path.isfile(item["path"])
            ),
            "",
        )
        if reference_clip:
            episode_profile = _profile_from_clip(probe_media_info(reference_clip))
            external_normalized = _preprocess_ending_for_concat(
                external_ending_path,
                episode_profile,
                use_gpu,
            )
            print(
                "  [片尾标准化] 外部片尾标准化一次，"
                f"后续 {sum(1 for plan_id in all_plan_ids if plans_by_id.get(plan_id, {}).get('ending_mode') in {KEEP_SOURCE_TAIL_APPEND_ENDING, TRIM_SOURCE_TAIL_APPEND_ENDING})} 个输出复用"
            )

    for plan_id in all_plan_ids:
        clip_res = clip_results.get(plan_id, {})
        plan = plans_by_id.get(plan_id, {})
        clip_path = clip_res.get("path", "")
        clip_status = clip_res.get("status", "failed")

        # If clip was already failed, propagate.
        if clip_status != "success" or not clip_path or not os.path.isfile(clip_path):
            results.append({
                "plan_id": plan_id,
                "status": "failed",
                "path": "",
                "error_code": clip_res.get("error_code", "clip_missing"),
                "error_detail": clip_res.get("error_detail", "clip file missing or cut failed"),
            })
            failed += 1
            continue

        mode = plan.get("ending_mode", "")
        source_idx = int(plan.get("source_video_index", -1))
        output_path = os.path.join(output_dir, f"{plan_id}.mp4")

        # --- Strict mode matrix ---
        assets_to_concat: List[tuple] = []  # list of (label, path)

        has_source_tail = bool(plan.get("source_tail_asset_path") or "")
        has_external = bool(plan.get("external_ending_path") or external_ending_path)

        if mode == KEEP_SOURCE_TAIL_APPEND_ENDING:
            # A: body + source-tail + external
            if not has_source_tail:
                results.append({
                    "plan_id": plan_id,
                    "status": "failed",
                    "path": "",
                    "error_code": "missing_source_tail",
                    "error_detail": f"mode A requires source tail for source_video_index={source_idx}, but none found",
                })
                failed += 1
                continue
            if not has_external:
                results.append({
                    "plan_id": plan_id,
                    "status": "failed",
                    "path": "",
                    "error_code": "missing_external_ending",
                    "error_detail": "mode A requires external ending",
                })
                failed += 1
                continue
            assets_to_concat = [
                ("原集片尾", plan["source_tail_asset_path"]),
                ("外部片尾", plan.get("external_ending_path") or external_ending_path or ""),
            ]

        elif mode == TRIM_SOURCE_TAIL_APPEND_ENDING:
            # B: body + external only
            if not has_external:
                results.append({
                    "plan_id": plan_id,
                    "status": "failed",
                    "path": "",
                    "error_code": "missing_external_ending",
                    "error_detail": "mode B requires external ending",
                })
                failed += 1
                continue
            assets_to_concat = [
                ("外部片尾", plan.get("external_ending_path") or external_ending_path or ""),
            ]

        elif mode == KEEP_SOURCE_TAIL_ONLY:
            # C: body + source-tail only
            if not has_source_tail:
                results.append({
                    "plan_id": plan_id,
                    "status": "failed",
                    "path": "",
                    "error_code": "missing_source_tail",
                    "error_detail": f"mode C requires source tail for source_video_index={source_idx}, but none found",
                })
                failed += 1
                continue
            assets_to_concat = [
                ("原集片尾", plan["source_tail_asset_path"]),
            ]

        elif mode == BODY_ONLY_TO_SOURCE_END:
            # D: body only, no endings
            assets_to_concat = []

        else:
            results.append({
                "plan_id": plan_id,
                "status": "failed",
                "path": "",
                "error_code": "unknown_mode",
                "error_detail": f"unknown ending_mode: {mode}",
            })
            failed += 1
            continue

        # --- Concatenate assets ---
        current_path = clip_path
        intermediate_paths = []
        concat_steps = []
        success = True
        error = ""
        target_profile = _profile_from_clip(probe_media_info(clip_path))

        for asset_number, (label, asset_path) in enumerate(assets_to_concat, 1):
            if not asset_path or not os.path.isfile(asset_path):
                success = False
                error = f"{label}不存在: {asset_path}"
                break

            source_tail_asset = (
                asset_number == 1
                and mode in {KEEP_SOURCE_TAIL_APPEND_ENDING, KEEP_SOURCE_TAIL_ONLY}
            )
            overlap = (
                float(plan.get("source_tail_start_offset_seconds") or 0.0)
                if source_tail_asset
                else 0.0
            )
            asset_for_concat = asset_path
            if label == "外部片尾" and external_normalized:
                asset_for_concat = external_normalized
            if overlap > 0.01:
                trimmed_tail = os.path.join(
                    output_dir, f"_tail_trim_{plan_id}_{asset_number:02d}.mp4"
                )
                if not _trim_ending_leading_seconds(
                    asset_path,
                    trimmed_tail,
                    overlap,
                    target_profile,
                    use_gpu,
                ):
                    success = False
                    error = f"{label} overlap trim failed"
                    break
                asset_for_concat = trimmed_tail
                intermediate_paths.append(trimmed_tail)

            norm_asset = (
                asset_for_concat
                if label == "外部片尾" and external_normalized
                else _preprocess_ending_for_concat(
                    asset_for_concat, target_profile, use_gpu
                )
            )

            is_last = asset_number == len(assets_to_concat)
            next_path = output_path if is_last else os.path.join(
                output_dir, f"_plan_{plan_id}_{asset_number:02d}.mp4"
            )
            tmp = os.path.join(output_dir, f"_tmp_{plan_id}_{asset_number:02d}.mp4")
            lst = os.path.join(output_dir, f"_lst_{plan_id}_{asset_number:02d}.txt")

            step_started = time.perf_counter()
            concat_result = _concat_clip_with_ending(
                current_path, norm_asset, next_path, tmp, lst, use_gpu, plan_id
            )
            # Keep the public extension seam compatible with older integrations
            # that return the original ``(ok, path)`` pair. Production returns
            # the richer four-field result so manifests can expose the actual
            # concat path and fallback reason.
            if len(concat_result) == 2:
                ok, final_path = concat_result
                strategy = "legacy_unknown"
                strategy_reason = "legacy_concat_result"
            else:
                ok, final_path, strategy, strategy_reason = concat_result
            concat_steps.append({
                "label": label,
                "strategy": strategy,
                "reason": strategy_reason,
                "elapsed_sec": round(time.perf_counter() - step_started, 3),
                "use_gpu": bool(use_gpu),
            })
            if not ok:
                success = False
                error = f"{label} concat failed"
                break
            if current_path != clip_path:
                intermediate_paths.append(current_path)
            current_path = final_path

        if success and not assets_to_concat:
            # D mode: just copy.
            try:
                shutil.copy2(clip_path, output_path)
                current_path = output_path
            except OSError as exc:
                success = False
                error = str(exc)

        if success:
            results.append({
                "plan_id": plan_id,
                "status": "success",
                "path": current_path,
                "error_code": "",
                "error_detail": "",
                "concat_steps": concat_steps,
            })
        else:
            results.append({
                "plan_id": plan_id,
                "status": "failed",
                "path": "",
                "error_code": "ending_concat_failed",
                "error_detail": error,
                "concat_steps": concat_steps,
            })
            failed += 1

        for path in intermediate_paths:
            if path and path != current_path and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass

        if progress_callback:
            progress_callback(len(results), len(all_plan_ids))

    print(f"  [完成] 片尾渲染成功 {len(results) - failed} 个，失败 {failed} 个")
    return results


# Backward-compatible alias for tests that import add_ending_to_clips.
add_ending_to_clips = add_ending_with_plan
