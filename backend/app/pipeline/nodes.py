"""
LangGraph 各节点实现。
v3.0: 移除 hook_copy，重写 clip_render 为扁平输出+慢放定格。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import threading
import time
import uuid
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TypedDict, Optional

from app.core.logging import get_logger
from app.media.audio_analysis import detect_audio_peaks
from app.media.analysis_proxy import (
    DEFAULT_MAX_DIMENSION,
    default_analysis_cache_dir,
    ensure_analysis_proxy,
)
from app.media.delivery_renderer import render_portrait_delivery
from app.media.delivery_strategy import (
    DeliveryStrategy,
    SINGLE_PASS_DELIVERY,
    STAGED_LEGACY,
    choose_delivery_strategy,
)
from app.media.gpu_accel import gpu_info, gpu_encode_requested, video_accel_mode
from app.media.ffmpeg_utils import (
    ffmpeg_available, ffmpeg_missing_message, probe_video, render_clip,
    render_clip_with_slowmo_freeze, _pick_drama_font, _scale_to_resolution,
)
from app.media.output_resolution import parse_output_resolution
from app.media.output_quality import validate_final_output
from app.media.media_probe import validate_target_video_bitrate
from app.media.source_tail_assets import extract_tail_segment
from app.media.tail_service import (
    BODY_ONLY_TO_SOURCE_END,
    KEEP_SOURCE_TAIL_APPEND_ENDING,
    KEEP_SOURCE_TAIL_ONLY,
    TRIM_SOURCE_TAIL_APPEND_ENDING,
    add_ending_with_plan,
)
from app.media.watermark_renderer import add_watermark_to_video, prepare_watermark_for_delivery
from app.media.narrative_naming import (
    build_delivery_filename,
    dedupe_output_path,
    sanitize_title,
)
from app.media.scene_detect import SceneSegment, detect_scenes, fallback_uniform_scenes
from app.pipeline.clip_selection import DeliveryWindow, DialogueBoundaries, overlap_with_rendered
from app.pipeline.emitter import PipelineEmitter
from app.pipeline.logging_util import stage_timer
from app.pipeline.performance import (
    STAGE_TIMEOUT_SEC,
    SamplingProfile,
    analysis_proxy_timeout_seconds,
    assert_duration_supported,
    get_sampling_profile,
    scene_detect_timeout_seconds,
)
from app.pipeline.types import HighlightCandidate, PipelineRuntime
from app.providers.deepseek import rank_highlights_with_deepseek
from app.providers.sensevoice import asr_timeout_seconds, transcribe_video
from app.providers.yolo_clip import analyze_scenes
from app.services.chroma_store import get_chroma_store
from app.services.config_service import get_app_config
from app.services.job_repository import is_cancel_requested
from app.services.highlight_scoring import (
    build_candidates, expand_candidate_pool, supplement_story_candidates,
    classify_hook_type, compute_3s_hook_strength, check_suspense_ending,
    SIGNAL_WEIGHTS, SUSPENSE_END_KEYWORDS,
)
from shared.protocol.schemas import NarrativeRole, PipelineStage

logger = get_logger(__name__)


# ``asyncio.wait_for`` cannot stop a blocking decoder running in ``to_thread``.
# Keep a timed-out scan from overlapping with a user retry and saturating the
# machine; later jobs can still use the timeout fallback instead of failing.
_SCENE_DETECT_LOCK = threading.Lock()


def _episode_map_duration(episode_time_map: list[tuple[float, float, int]] | list[list]) -> float:
    duration = 0.0
    for item in episode_time_map or []:
        try:
            duration = max(duration, float(item[1]))
        except (IndexError, TypeError, ValueError):
            continue
    return duration


def _detect_scenes_serialized(
    video_path: Path,
    duration_sec: float,
    *,
    enable_transnet: bool,
) -> list[SceneSegment]:
    with _SCENE_DETECT_LOCK:
        return detect_scenes(
            video_path,
            duration_sec,
            enable_transnet=enable_transnet,
        )


class JobCancelledError(RuntimeError):
    """任务被用户取消，用于中断 LangGraph 图执行。"""
    pass


async def _check_cancelled(runtime: PipelineRuntime) -> None:
    """检查任务是否被取消，已取消则抛 JobCancelledError 中断图。

    在各节点开头及 clip_render 每个片段渲染前调用，避免取消后继续产出视频。
    """
    if await is_cancel_requested(runtime.job_id):
        logger.info("node_cancelled", job_id=runtime.job_id, task_id=runtime.task_id)
        raise JobCancelledError("任务已取消")


def _configured_output_resolution(config) -> tuple[int, int] | None:
    mode = (getattr(config, "output_resolution_mode", "source") or "source").strip().lower()
    if mode in {"", "source", "auto", "none"}:
        return None
    if mode == "custom":
        width = int(getattr(config, "output_width", 0) or 0)
        height = int(getattr(config, "output_height", 0) or 0)
        if width > 0 and height > 0:
            return parse_output_resolution(f"{width}x{height}")
        return None
    preset = getattr(config, "output_resolution_preset", "720p") or "720p"
    return parse_output_resolution(preset)


def _resolve_portrait_conversion(config, source_width: int, source_height: int) -> tuple[bool, str]:
    """Resolve conversion once, with a hard safeguard for landscape delivery."""
    if source_width <= 0 or source_height <= 0 or source_height > source_width:
        return False, "source_is_portrait_or_unknown"
    if not bool(getattr(config, "convert_to_portrait", False)):
        return False, "disabled"
    target = _configured_output_resolution(config)
    if target and target[0] >= target[1]:
        return False, "landscape_target_conflict"
    return True, "enabled"


def _scan_video_folder(folder: str | None, video_exts: set[str]) -> list[Path]:
    if not folder:
        return []
    directory = Path(folder)
    if not directory.is_dir():
        return []
    return sorted(
        path
        for path in directory.iterdir()
        if path.suffix.lower() in video_exts and path.is_file()
    )


def _external_ending_candidates(config, overlay_config, video_exts: set[str]) -> list[Path]:
    folder = (getattr(config, "ending_folder", "") or "").strip()
    if folder:
        files = _scan_video_folder(folder, video_exts)
        if files:
            return files

    overlay_files = _scan_video_folder(getattr(overlay_config, "outro_folder", None), video_exts)
    if overlay_files:
        return overlay_files

    return []


def _delivery_asset_cache_path(
    asset_path: Path,
    output_dir: Path,
    drama_name: str,
    config,
    bitrate_kbps: int,
) -> Path:
    """Return a stable cache location for a watermarked ending asset."""
    stat = asset_path.stat()
    identity = "|".join((
        str(asset_path.resolve()), str(stat.st_size), str(stat.st_mtime_ns),
        drama_name, str(getattr(config, "watermark_template_id", "") or ""),
        str(getattr(config, "watermark_template_path", "") or ""), str(bitrate_kbps),
    ))
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
    return output_dir / "_delivery_cache" / f"ending_{digest}.mp4"


async def _prepare_cached_watermarked_ending(
    asset_path: Path,
    output_dir: Path,
    drama_name: str,
    config,
    bitrate_kbps: int,
) -> tuple[Path, dict]:
    """Watermark a short ending once, then reuse it for compatible final muxes."""
    started = time.perf_counter()
    cache_path = _delivery_asset_cache_path(
        asset_path, output_dir, drama_name, config, bitrate_kbps
    )
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.is_file() and cache_path.stat().st_size > 0:
        try:
            meta = await probe_video(cache_path)
            if meta.width > 0 and meta.height > 0 and meta.audio_codec:
                return cache_path, {
                    "cache_hit": True,
                    "encoder": "cached",
                    "elapsed_sec": round(time.perf_counter() - started, 3),
                }
        except Exception:
            cache_path.unlink(missing_ok=True)

    part_path = cache_path.with_name(f"{cache_path.stem}.part.mp4")
    part_path.unlink(missing_ok=True)
    ok, watermark_mode = await asyncio.to_thread(
        add_watermark_to_video,
        str(asset_path), str(part_path), drama_name or "",
        None, None,
        getattr(config, "watermark_template_path", "") or None,
        getattr(config, "watermark_template_id", "") or None,
        drama_name or "", bitrate_kbps,
    )
    if not ok:
        part_path.unlink(missing_ok=True)
        raise RuntimeError(f"ending watermark preparation failed: {watermark_mode}")
    part_path.replace(cache_path)
    return cache_path, {
        "cache_hit": False,
        "encoder": "h264_nvenc_or_cpu_fallback",
        "watermark_mode": watermark_mode,
        "elapsed_sec": round(time.perf_counter() - started, 3),
    }


async def _ensure_source_tail_manifest(
    runtime: PipelineRuntime,
    output_dir: Path,
    tail_seconds: float = 5.5,
    *,
    require_source_tail: bool = False,
    use_gpu: bool = True,
) -> list[dict]:
    manifest = list(runtime.source_tail_manifest or [])
    if not require_source_tail or not runtime.episode_time_map:
        return manifest

    # A missing tail asset must not break a mode that requires an original
    # ending.  Whether the detector found no tail, was inconclusive, or the
    # first extraction failed, create a conservative fixed-duration tail from
    # the successfully concatenated source before append time.
    # The fallback is cut from the concat timeline before planning so the body
    # end is moved to the same boundary and the final video cannot duplicate it.
    tail_dir = output_dir / "_source_tail"
    tail_dir.mkdir(parents=True, exist_ok=True)
    changed = False
    for idx, (ep_start, ep_end, ep_num) in enumerate(runtime.episode_time_map):
        record_index = next(
            (
                item_index
                for item_index, item in enumerate(manifest)
                if (
                    item.get("episode_number") is not None
                    and int(item.get("episode_number")) == int(ep_num)
                )
                or (
                    item.get("episode_number") is None
                    and item.get("source_video_index") is not None
                    and int(item.get("source_video_index")) == idx
                )
            ),
            None,
        )
        record = dict(manifest[record_index]) if record_index is not None else {}
        existing_asset = str(record.get("tail_asset_path") or "").strip()
        if existing_asset:
            asset_path = Path(existing_asset)
            if asset_path.is_file() and asset_path.stat().st_size > 0:
                continue

        previous_status = str(record.get("boundary_status") or "missing")
        if record and previous_status not in {"confirmed_no_tail", "fallback_fixed_duration"}:
            logger.warning(
                "source_tail_detected_asset_missing_using_fallback",
                episode=ep_num,
                boundary_status=previous_status,
                asset=existing_asset,
            )

        ep_duration = max(0.0, float(ep_end) - float(ep_start))
        if ep_duration < 3.0:
            logger.warning("source_tail_fallback_source_too_short", episode=ep_num, duration=round(ep_duration, 2))
            continue
        local_tail = min(max(float(tail_seconds), 3.0), ep_duration)
        global_start = max(float(ep_start), float(ep_end) - local_tail)
        global_end = float(ep_end)
        local_start = max(0.0, ep_duration - local_tail)
        tail_path = tail_dir / f"episode_{int(ep_num):03d}_tail.mp4"
        if not tail_path.exists() or tail_path.stat().st_size == 0:
            ok = await asyncio.to_thread(
                extract_tail_segment,
                runtime.video_path,
                str(tail_path),
                global_start,
                global_end,
                use_gpu,
            )
            if not ok:
                logger.warning(
                    "source_tail_fallback_extract_failed",
                    episode=ep_num,
                    start=round(global_start, 2),
                    end=round(global_end, 2),
                )
                continue

        fallbacks = list(record.get("fallbacks") or [])
        fallbacks.append({
            "type": "fixed_duration_source_tail",
            "seconds": round(global_end - global_start, 3),
            "from_boundary_status": previous_status,
        })
        record.update(
            {
                "schema_version": "3.0-local-concat",
                "source_video_index": idx,
                "episode_number": int(ep_num),
                "source_path": record.get("source_path") or runtime.video_path,
                "tail_asset_source_path": runtime.video_path,
                "tail_asset_path": str(tail_path),
                "tail_duration_seconds": round(global_end - global_start, 3),
                "body_end_local_seconds": round(local_start, 3),
                "body_duration_seconds": round(local_start, 3),
                "tail_asset_start_local_seconds": round(local_start, 3),
                "tail_visual_start_local_seconds": round(local_start, 3),
                "tail_end_local_seconds": round(ep_duration, 3),
                "global_body_start_seconds": round(float(ep_start), 3),
                "global_body_end_seconds": round(global_start, 3),
                "tail_asset_start_global_seconds": round(global_start, 3),
                "tail_end_global_seconds": round(global_end, 3),
                "boundary_status": "fallback_fixed_duration",
                "has_tail_ending": True,
                "confidence": 0.25,
                "tail_type": "fixed_duration_source_tail",
                "fallbacks": fallbacks,
            }
        )
        if record_index is None:
            manifest.append(record)
        else:
            manifest[record_index] = record
        changed = True
        logger.info(
            "source_tail_fallback_ready",
            episode=ep_num,
            seconds=round(global_end - global_start, 2),
            from_status=previous_status,
            path=str(tail_path),
        )

    runtime.source_tail_manifest = manifest
    if changed:
        manifest_path = tail_dir / "source_tail_manifest.json"
        manifest_path.write_text(
            json.dumps({"schema_version": "3.0", "sources": manifest}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        logger.info("source_tail_manifest_ready", count=len(manifest), path=str(manifest_path))
    return manifest


async def _append_source_tail_if_needed(
    config,
    runtime: PipelineRuntime,
    output_path: Path,
    episode_numbers: list[int],
    source_tail_manifest: list[dict],
    external_ending_path: Path | None = None,
) -> dict:
    mode = (getattr(config, "highlight_mode", "") or "").strip()
    needs_source_tail = mode in {KEEP_SOURCE_TAIL_APPEND_ENDING, KEEP_SOURCE_TAIL_ONLY}
    needs_external = mode in {KEEP_SOURCE_TAIL_APPEND_ENDING, TRIM_SOURCE_TAIL_APPEND_ENDING}
    status = {
        "tail_mode": mode,
        "source_tail_status": "pending" if needs_source_tail else "not_required",
        "source_tail_fallback_used": False,
        "external_ending_status": "pending" if needs_external else "not_required",
    }
    if mode == BODY_ONLY_TO_SOURCE_END:
        return status
    if mode not in {
        KEEP_SOURCE_TAIL_APPEND_ENDING,
        TRIM_SOURCE_TAIL_APPEND_ENDING,
        KEEP_SOURCE_TAIL_ONLY,
    }:
        raise RuntimeError(f"unknown highlight mode: {mode}")
    if needs_external and (not external_ending_path or not external_ending_path.is_file()):
        raise RuntimeError(f"external ending is required but missing: {external_ending_path or ''}")

    tail = None
    episode_number = None
    if needs_source_tail:
        if not episode_numbers or not source_tail_manifest:
            raise RuntimeError(f"source tail is required but missing episode/manifest for {output_path.name}")
        episode_number = max(int(num) for num in episode_numbers)
        tail = next((item for item in source_tail_manifest if int(item.get("episode_number", -1)) == episode_number), None)
        if not tail or not tail.get("tail_asset_path"):
            raise RuntimeError(f"source tail is required but missing asset for episode {episode_number}")

    plan_id = output_path.stem
    ending_dir = output_path.parent / "_tail_outputs"
    concat_started = time.perf_counter()
    results = await asyncio.to_thread(
        add_ending_with_plan,
        {plan_id: {"path": str(output_path), "status": "success"}},
        {
            plan_id: {
                "ending_mode": mode,
                "source_video_index": int(tail.get("source_video_index", -1)) if tail else -1,
                "source_tail_asset_path": tail["tail_asset_path"] if tail else "",
                "external_ending_path": str(external_ending_path) if external_ending_path else "",
                "source_tail_start_offset_seconds": 0.0,
            }
        },
        source_tail_manifest,
        str(external_ending_path) if external_ending_path else "",
        str(ending_dir),
        bool(getattr(config, "use_gpu", True)),
    )
    result = results[0] if results else {}
    if result.get("status") != "success" or not result.get("path"):
        raise RuntimeError(f"source tail append failed: {result.get('error_detail') or result.get('error_code')}")
    Path(result["path"]).replace(output_path)
    logger.info("source_tail_appended", episode=episode_number, out=output_path.name, mode=mode)
    status["tail_concat_elapsed_sec"] = round(time.perf_counter() - concat_started, 3)
    status["tail_concat_steps"] = list(result.get("concat_steps") or [])
    status["tail_concat_encoder_policy"] = (
        "gpu_preferred" if bool(getattr(config, "use_gpu", True)) else "cpu"
    )
    if needs_source_tail:
        status["source_tail_status"] = "applied"
        status["source_tail_fallback_used"] = (
            str(tail.get("boundary_status") or "") == "fallback_fixed_duration"
        )
    if needs_external:
        status["external_ending_status"] = "applied"
    return status


async def _postprocess_rendered_clip(
    config,
    runtime: PipelineRuntime,
    output_path: Path,
    drama_name: str,
    start_sec: float,
    end_sec: float,
    episode_numbers: list[int],
    source_tail_manifest: list[dict],
    external_ending_path: Path | None = None,
    *,
    watermark_already_applied: bool = False,
    watermark_mode: str = "",
) -> dict:
    result = {
        "status": "validated",
        "tail_mode": (getattr(config, "highlight_mode", "") or "").strip(),
        "source_tail_status": "not_required",
        "external_ending_status": "not_required",
        "resolution_status": "source",
        "watermark_status": "disabled",
    }
    result.update(await _append_source_tail_if_needed(
        config,
        runtime,
        output_path,
        episode_numbers,
        source_tail_manifest,
        external_ending_path,
    ))

    resolution = _configured_output_resolution(config)
    if resolution:
        tmp_resolution = output_path.with_name(f"{output_path.stem}.__resolution__.mp4")
        await _scale_to_resolution(output_path, tmp_resolution, resolution[0], resolution[1])
        tmp_resolution.replace(output_path)
        logger.info(
            "clip_output_resolution_applied",
            out=output_path.name,
            resolution=f"{resolution[0]}x{resolution[1]}",
        )
        result["resolution_status"] = "applied"
        result["resolution"] = f"{resolution[0]}x{resolution[1]}"

    watermark_started = time.perf_counter()
    if bool(getattr(config, "watermark_enabled", False)) and watermark_already_applied:
        result["watermark_status"] = "applied"
        result["watermark_mode"] = watermark_mode or "pre_rendered"
        result["watermark_elapsed_sec"] = 0.0
    elif bool(getattr(config, "watermark_enabled", False)):
        tmp_watermark = output_path.with_name(f"{output_path.stem}.__watermark__.mp4")
        logger.info(
            "clip_watermark_start",
            out=output_path.name,
            template_id=getattr(config, "watermark_template_id", "") or "",
            template_path=getattr(config, "watermark_template_path", "") or "",
        )
        ok, mode = await asyncio.to_thread(
            add_watermark_to_video,
            str(output_path),
            str(tmp_watermark),
            drama_name or "",
            [start_sec],
            [end_sec],
            getattr(config, "watermark_template_path", "") or None,
            getattr(config, "watermark_template_id", "") or None,
            drama_name or "",
            runtime.final_video_bitrate_kbps,
        )
        if not ok:
            tmp_watermark.unlink(missing_ok=True)
            raise RuntimeError(f"watermark postprocess failed: {mode}")
        tmp_watermark.replace(output_path)
        logger.info("clip_watermark_applied", out=output_path.name, mode=mode)
        result["watermark_status"] = "applied"
        result["watermark_mode"] = mode
        result["watermark_elapsed_sec"] = round(time.perf_counter() - watermark_started, 3)
    else:
        logger.info("clip_watermark_skipped_disabled", out=output_path.name)
        result["watermark_elapsed_sec"] = 0.0
    if bool(getattr(config, "watermark_enabled", False)):
        bitrate_result = await asyncio.to_thread(
            validate_target_video_bitrate,
            output_path,
            runtime.final_video_bitrate_kbps,
        )
        if bitrate_result["status"] != "within_target":
            raise RuntimeError(
                "最终视频码率不符合用户设置: "
                f"target={bitrate_result['target_kbps']}kbps "
                f"actual={bitrate_result['actual_video_kbps']}kbps "
                f"allowed={bitrate_result['lower_kbps']}-"
                f"{bitrate_result['upper_kbps']}kbps"
            )
        result["bitrate"] = bitrate_result
        logger.info("final_bitrate_validated", out=output_path.name, **bitrate_result)
    quality_report = await validate_final_output(
        output_path,
        expected_resolution=resolution,
        source_resolution=(runtime.metadata.width, runtime.metadata.height)
        if runtime.metadata and runtime.metadata.width and runtime.metadata.height
        else None,
    )
    result["output_quality"] = quality_report.as_dict()
    logger.info("final_output_quality_validated", out=output_path.name, **quality_report.as_dict())
    return result


class GraphState(TypedDict, total=False):
    """LangGraph 状态：运行时数据和事件发射器。"""
    runtime: PipelineRuntime
    emitter: PipelineEmitter


async def _run_stage(
    emitter: PipelineEmitter,
    stage: PipelineStage,
    percent: float,
    fn,
    *,
    timeout: float | None = None,
):
    """
    通用阶段执行包装：发送开始事件、设置超时、发送完成事件。
    """
    await emitter.stage_start(stage)
    timeout = timeout if timeout is not None else STAGE_TIMEOUT_SEC.get(stage, 120)
    try:
        result = await asyncio.wait_for(fn(), timeout=timeout)
        await emitter.stage_complete(stage, percent)
        return result
    except TimeoutError as exc:
        raise RuntimeError(f"Stage {stage.value} timed out") from exc


async def ingest_node(state: GraphState) -> GraphState:
    """加载视频元数据并校验。"""
    runtime = state["runtime"]
    emitter = state["emitter"]
    video_path = Path(runtime.video_path)

    async def _work():
        if not ffmpeg_available():
            raise RuntimeError(ffmpeg_missing_message())
        metadata = await probe_video(video_path)
        expected_duration = _episode_map_duration(runtime.episode_time_map)
        if (
            expected_duration > 0.0
            and metadata.duration_sec > expected_duration + 60.0
            and metadata.duration_sec > expected_duration * 1.25
        ):
            logger.warning(
                "ingest_duration_metadata_mismatch_using_episode_map",
                video=str(video_path),
                probed_duration=round(metadata.duration_sec, 3),
                expected_duration=round(expected_duration, 3),
            )
            metadata.duration_sec = expected_duration
        assert_duration_supported(metadata.duration_sec)
        runtime.duration_sec = metadata.duration_sec
        runtime.metadata = metadata
        logger.info("ingest_done", video=str(video_path),
                    duration=round(metadata.duration_sec, 2),
                    width=metadata.width, height=metadata.height, fps=metadata.fps)

    await _run_stage(emitter, PipelineStage.INGEST, 10, _work)
    return state


async def scene_detect_node(state: GraphState) -> GraphState:
    """检测场景。"""
    runtime = state["runtime"]
    emitter = state["emitter"]
    proxy_timeout = analysis_proxy_timeout_seconds(runtime.duration_sec)
    detector_timeout = scene_detect_timeout_seconds(runtime.duration_sec)

    async def _work():
        source_path = Path(runtime.video_path)
        analysis_path = source_path
        runtime.analysis_video_path = str(source_path)
        config = await get_app_config()
        proxy_started = time.perf_counter()
        await emitter.progress(
            PipelineStage.SCENE_DETECT,
            8,
            "正在生成分析代理视频",
        )
        try:
            max_dimension = max(
                320,
                int(os.getenv("LHS_ANALYSIS_PROXY_MAX_DIMENSION", str(DEFAULT_MAX_DIMENSION))),
            )
            use_gpu = gpu_encode_requested(use_gpu=bool(getattr(config, "use_gpu", True)))
            logger.info(
                "video_accel_policy_selected",
                stage="analysis_proxy",
                policy=video_accel_mode(),
                use_gpu=use_gpu,
                gpu=gpu_info(),
            )
            proxy = await asyncio.wait_for(
                ensure_analysis_proxy(
                    source_path,
                    default_analysis_cache_dir(source_path, Path(runtime.output_dir)),
                    max_dimension=max_dimension,
                    use_gpu=use_gpu,
                ),
                timeout=proxy_timeout,
            )
            analysis_path = proxy.path
            runtime.analysis_video_path = str(proxy.path)
            runtime.analysis_proxy_used = proxy.used_proxy
            runtime.analysis_proxy_width = proxy.width
            runtime.analysis_proxy_height = proxy.height
            runtime.analysis_proxy_mode = f"{proxy.decode_mode}+{proxy.encoder}"
            logger.info(
                "analysis_proxy_stage_done",
                elapsed_sec=round(time.perf_counter() - proxy_started, 3),
                timeout_sec=round(proxy_timeout, 3),
                cache_hit=proxy.cache_hit,
                proxy_used=proxy.used_proxy,
                proxy_resolution=f"{proxy.width}x{proxy.height}",
                proxy_mode=runtime.analysis_proxy_mode,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "analysis_proxy_timeout_fallback_source",
                elapsed_sec=round(time.perf_counter() - proxy_started, 3),
                timeout_sec=round(proxy_timeout, 3),
                source=str(source_path),
            )
            runtime.analysis_video_path = str(source_path)
            runtime.analysis_proxy_used = False
            runtime.analysis_proxy_mode = "source_fallback_proxy_timeout"
        except Exception as exc:
            logger.warning(
                "analysis_proxy_fallback_source",
                elapsed_sec=round(time.perf_counter() - proxy_started, 3),
                timeout_sec=round(proxy_timeout, 3),
                error=str(exc)[:600],
            )
            runtime.analysis_video_path = str(source_path)
            runtime.analysis_proxy_used = False
            runtime.analysis_proxy_mode = "source_fallback"

        analysis_path = Path(runtime.analysis_video_path)
        detector_started = time.perf_counter()
        await emitter.progress(
            PipelineStage.SCENE_DETECT,
            45,
            "正在扫描场景切换",
        )
        try:
            runtime.scenes = await asyncio.wait_for(
                asyncio.to_thread(
                    _detect_scenes_serialized,
                    analysis_path,
                    runtime.duration_sec,
                    enable_transnet=bool(getattr(config, "enable_transnet", False)),
                ),
                timeout=detector_timeout,
            )
            fallback_reason = ""
        except asyncio.TimeoutError:
            runtime.scenes = fallback_uniform_scenes(runtime.duration_sec)
            fallback_reason = "timeout"
            logger.warning(
                "scene_detect_timeout_fallback_uniform",
                elapsed_sec=round(time.perf_counter() - detector_started, 3),
                timeout_sec=round(detector_timeout, 3),
                duration_sec=round(runtime.duration_sec, 3),
                scenes=len(runtime.scenes),
                analysis_video=str(analysis_path),
            )
        logger.info(
            "scene_detect_done",
            scenes=len(runtime.scenes),
            duration=round(runtime.duration_sec, 2),
            analysis_video=str(analysis_path),
            elapsed_sec=round(time.perf_counter() - detector_started, 3),
            timeout_sec=round(detector_timeout, 3),
            fallback_reason=fallback_reason,
            proxy_used=runtime.analysis_proxy_used,
            proxy_resolution=(
                f"{runtime.analysis_proxy_width}x{runtime.analysis_proxy_height}"
                if runtime.analysis_proxy_used
                else "source"
            ),
            proxy_mode=runtime.analysis_proxy_mode,
        )

    # Each sub-operation has its own timeout/fallback.  The outer guard only
    # protects against unexpected hangs and no longer shares a 10-minute budget.
    await _run_stage(
        emitter,
        PipelineStage.SCENE_DETECT,
        20,
        _work,
        timeout=proxy_timeout + detector_timeout + 30,
    )
    return state


async def parallel_extract_node(state: GraphState) -> GraphState:
    """并行执行 ASR、视觉分析、音频峰值检测。"""
    runtime = state["runtime"]
    emitter = state["emitter"]
    await _check_cancelled(runtime)
    config = await get_app_config()
    profile = get_sampling_profile(runtime.duration_sec)
    analysis_video_path = Path(runtime.analysis_video_path or runtime.video_path)
    logger.info("parallel_extract_start",
                duration=round(runtime.duration_sec, 2),
                scenes=len(runtime.scenes),
                frames_per_scene=profile.frames_per_scene,
                enable_yolo=profile.enable_yolo and config.enable_yolo,
                enable_clip=profile.enable_clip and config.enable_clip,
                enable_sensevoice=profile.enable_sensevoice and config.enable_sensevoice)

    async def asr_work():
        await emitter.stage_start(PipelineStage.ASR)
        asr_enabled = config.enable_sensevoice and profile.enable_sensevoice
        with stage_timer("asr", enabled=asr_enabled):
            try:
                runtime.asr_segments = await transcribe_video(
                    Path(runtime.video_path),
                    runtime.duration_sec,
                    enabled=asr_enabled,
                )
            except Exception as exc:
                # ASR 是语义增强信号，不允许拖垮整条视频流水线。
                logger.error(
                    "asr_failed_skipped",
                    timeout=asr_timeout_seconds(),
                    error=str(exc)[:500],
                )
                runtime.asr_segments = []
        logger.info("asr_result", segments=len(runtime.asr_segments))
        if runtime.asr_segments:
            sample = runtime.asr_segments[0]
            if sample.device:
                detail = f"正文转写设备 {sample.device.upper()} · 语种 {sample.language or '未知'}"
                if sample.fallback_reason:
                    detail += f" · 回退原因 {sample.fallback_reason[-300:]}"
                await emitter.notice(detail, code="asr.device")
        await emitter.stage_complete(PipelineStage.ASR, 35)

    async def vision_work():
        await emitter.stage_start(PipelineStage.VISION)
        with stage_timer("vision", scenes=len(runtime.scenes),
                         frames_per_scene=profile.frames_per_scene,
                         enable_yolo=profile.enable_yolo and config.enable_yolo,
                         enable_clip=profile.enable_clip and config.enable_clip):
            # 重试3次，全部失败则降级到空结果（跳过YOLO/CLIP），不中断流水线
            last_err = None
            for attempt in range(3):
                try:
                    events, _embeddings = await asyncio.wait_for(
                        asyncio.to_thread(
                            analyze_scenes,
                            analysis_video_path,
                            runtime.scenes,
                            profile,
                            config.enable_yolo,
                            config.enable_clip,
                            bool(getattr(config, "enable_ocr", False)),
                        ),
                        timeout=900,
                    )
                    runtime.vision_events = events
                    break
                except asyncio.TimeoutError as exc:
                    last_err = exc
                    logger.warning("vision_timeout_retry", attempt=attempt+1, timeout=900)
                except Exception as exc:
                    last_err = exc
                    logger.warning("vision_error_retry", attempt=attempt+1, error=str(exc)[:150])
            else:
                # 3次全部失败，降级到空视觉结果
                logger.error("vision_fallback_after_retries", error=str(last_err)[:150] if last_err else "unknown")
                runtime.vision_events = []
        logger.info("vision_result", events=len(runtime.vision_events))
        await emitter.stage_complete(PipelineStage.VISION, 50)

    async def audio_work():
        await emitter.stage_start(PipelineStage.AUDIO_PEAK)
        with stage_timer("audio_peak"):
            runtime.audio_peaks = await detect_audio_peaks(
                Path(runtime.video_path),
                runtime.duration_sec,
            )
        logger.info("audio_peak_result", peaks=len(runtime.audio_peaks))
        await emitter.stage_complete(PipelineStage.AUDIO_PEAK, 60)

    await asyncio.gather(asr_work(), vision_work(), audio_work())
    logger.info("parallel_extract_done",
                asr_segments=len(runtime.asr_segments),
                vision_events=len(runtime.vision_events),
                audio_peaks=len(runtime.audio_peaks))
    return state


async def embed_store_node(state: GraphState) -> GraphState:
    """将 ASR、视觉特征存入 ChromaDB，并生成候选片段。"""
    runtime = state["runtime"]
    emitter = state["emitter"]
    await _check_cancelled(runtime)
    config = await get_app_config()

    def _work_sync():
        store = get_chroma_store()
        video_id = runtime.task_id

        for seg in runtime.asr_segments:
            store.upsert_subtitle(video_id, seg.start, seg.end, seg.text, [len(seg.text), seg.start, seg.end])

        for event in runtime.vision_events:
            store.upsert_frame(video_id, event.timestamp, 0, [event.clip_score, event.confidence, event.timestamp])

        runtime.candidates = build_candidates(
            runtime.scenes,
            runtime.asr_segments,
            runtime.vision_events,
            runtime.audio_peaks,
            runtime.duration_sec,
            max_output_ratio=1.0,
            target_min_sec=max(0.5, float(getattr(config, "duration_min", 2.0) or 2.0) * 60.0),
            target_max_sec=max(
                1.0,
                float(getattr(config, "duration_max", 14.0) or 14.0) * 60.0,
            ),
            short_drama_mode=True,
        )
        runtime.candidates = supplement_story_candidates(
            runtime.candidates, runtime.asr_segments, runtime.vision_events, runtime.audio_peaks,
            runtime.episode_time_map, runtime.duration_sec,
        )
        logger.info("candidates_built", count=len(runtime.candidates))

        for idx, candidate in enumerate(runtime.candidates):
            store.upsert_highlight_candidate(
                video_id,
                str(idx),
                {"score": candidate.score, "start": candidate.start, "end": candidate.end},
                list(candidate.signals.values()),
            )

    async def _work():
        await asyncio.to_thread(_work_sync)

    await _run_stage(emitter, PipelineStage.EMBED, 70, _work)
    return state


async def score_node(state: GraphState) -> GraphState:
    """根据综合分数排序候选片段，并分类钩子类型。"""
    runtime = state["runtime"]
    emitter = state["emitter"]
    await _check_cancelled(runtime)
    config = await get_app_config()

    async def _work():
        runtime.candidates.sort(key=lambda item: item.score, reverse=True)
        if runtime.analysis_proxy_used and runtime.candidates:
            source_profile = get_sampling_profile(runtime.duration_sec)
            enable_yolo = bool(source_profile.enable_yolo and config.enable_yolo)
            enable_clip = bool(source_profile.enable_clip and config.enable_clip)
            if enable_yolo or enable_clip:
                output_count = max(
                    1,
                    int(getattr(config, "clip_count_a", 5) or 0)
                    + int(getattr(config, "clip_count_b", 15) or 0)
                    + int(getattr(config, "clip_count_c", 10) or 0),
                )
                refine_limit = max(1, int(os.getenv("LHS_PROXY_REFINE_MAX", "12")))
                refine_count = min(len(runtime.candidates), output_count * 2, refine_limit)
                selected = runtime.candidates[:refine_count]
                refine_scenes: list[SceneSegment] = []
                for index, candidate in enumerate(selected):
                    latest = max(candidate.start, candidate.end - 0.1)
                    timestamp = min(candidate.start + 1.5, latest)
                    refine_scenes.append(
                        SceneSegment(index, timestamp, min(timestamp + 0.1, runtime.duration_sec))
                    )
                refine_profile = SamplingProfile(
                    frames_per_scene=1,
                    scene_window_sec=1.0,
                    min_scene_sec=0.1,
                    enable_yolo=enable_yolo,
                    enable_clip=enable_clip,
                    enable_sensevoice=False,
                    asr_chunk_sec=source_profile.asr_chunk_sec,
                )
                try:
                    refined_events, _ = await asyncio.wait_for(
                        asyncio.to_thread(
                            analyze_scenes,
                            Path(runtime.video_path),
                            refine_scenes,
                            refine_profile,
                            enable_yolo,
                            enable_clip,
                        ),
                        timeout=90,
                    )
                    _apply_original_frame_refinement(selected, refined_events)
                    runtime.candidates.sort(key=lambda item: item.score, reverse=True)
                    logger.info(
                        "proxy_candidate_refinement_done",
                        requested=refine_count,
                        events=len(refined_events),
                        source=str(runtime.video_path),
                    )
                except Exception as exc:
                    logger.warning(
                        "proxy_candidate_refinement_skipped",
                        requested=refine_count,
                        error=str(exc)[:600],
                    )
        for candidate in runtime.candidates:
            if not candidate.hook_type:
                candidate.hook_type = classify_hook_type(candidate, runtime.asr_segments)
            candidate.hook_strength_3s = compute_3s_hook_strength(
                candidate, runtime.asr_segments, runtime.audio_peaks,
            )
            candidate.is_suspense_end = check_suspense_ending(candidate, runtime.asr_segments)
        if runtime.candidates:
            logger.info("score_done", count=len(runtime.candidates),
                        top_score=round(runtime.candidates[0].score, 3))

    await _run_stage(emitter, PipelineStage.SCORE, 78, _work)

    for candidate in runtime.candidates[:8]:
        hook_label = f"[{candidate.hook_type}]" if candidate.hook_type else ""
        await emitter.highlight_scored(
            f"候选片段{candidate.scene_id + 1}{hook_label}",
            candidate.narrative_role,
            candidate.score,
            candidate.start,
        )
    return state


def _apply_original_frame_refinement(
    candidates: list[HighlightCandidate],
    events: list,
) -> None:
    """Blend a small original-frame sample into proxy-derived visual scores."""
    if not candidates or not events:
        return
    unmatched = list(events)
    for candidate in candidates:
        if not unmatched:
            break
        expected_timestamp = min(
            candidate.start + 1.5,
            max(candidate.start, candidate.end - 0.1),
        )
        event = min(unmatched, key=lambda item: abs(float(item.timestamp) - expected_timestamp))
        unmatched.remove(event)
        old_object = float(candidate.signals.get("object_event_score", 0.0))
        old_clip = float(candidate.signals.get("clip_semantic_score", 0.0))
        candidate.signals["object_event_score"] = round(
            old_object * 0.5 + float(event.confidence or 0.0) * 0.5,
            6,
        )
        candidate.signals["clip_semantic_score"] = round(
            old_clip * 0.5 + float(event.clip_score or 0.0) * 0.5,
            6,
        )
        candidate.score = round(
            sum(
                float(candidate.signals.get(key, 0.0)) * weight
                for key, weight in SIGNAL_WEIGHTS.items()
            )
            * 100.0,
            2,
        )


async def llm_rank_node(state: GraphState) -> GraphState:
    """调用 DeepSeek 对候选片段进行精排并赋予叙事角色。"""
    runtime = state["runtime"]
    emitter = state["emitter"]
    await _check_cancelled(runtime)
    config = await get_app_config()

    async def _work():
        pool = expand_candidate_pool(
            runtime.candidates,
            runtime.duration_sec,
            runtime.asr_segments,
            runtime.vision_events,
            runtime.audio_peaks,
        )
        logger.info("llm_rank_start", pool_size=len(pool), api_key_set=bool(getattr(config, "deepseek_api_key", "")))
        with stage_timer("llm_rank", pool=len(pool)):
            runtime.ranked_highlights = await rank_highlights_with_deepseek(
                config,
                pool,
                runtime.asr_segments,
                runtime.video_stem,
                runtime.duration_sec,
                drama_synopsis=runtime.drama_synopsis,
                drama_name=runtime.drama_name,
            )
        api_key_set = bool(getattr(config, "deepseek_api_key", "").strip())
        fallback = (not api_key_set) or any(
            any(marker in (item.rationale or "").lower() for marker in ("回退", "fallback", "规则排序"))
            for item in (runtime.ranked_highlights or [])
        )
        provider = "local_rule" if fallback else "deepseek"
        logger.info(
            "llm_rank_done",
            provider=provider,
            fallback=fallback,
            candidate_count=len(pool),
            ranked=len(runtime.ranked_highlights or []),
            model=getattr(config, "deepseek_model", ""),
        )
        await emitter.notice(
            (
                f"DeepSeek 已完成语义精排，输出 {len(runtime.ranked_highlights or [])} 个候选"
                if not fallback
                else "DeepSeek 未完成远程精排，已使用本地规则排序"
            ),
            level="info" if not fallback else "warning",
            code="deepseek.rank.success" if not fallback else "deepseek.rank.fallback",
        )

    await _run_stage(emitter, PipelineStage.LLM_RANK, 86, _work)

    for item in runtime.ranked_highlights:
        hook_label = f"[{item.hook_type}]" if item.hook_type else ""
        await emitter.highlight_scored(
            f"{item.narrative_title}{hook_label}",
            item.narrative_role,
            item.score,
            item.start,
        )
    return state


async def narrative_naming_node(state: GraphState) -> GraphState:
    """为精排后的候选生成叙事标题和排名。"""
    runtime = state["runtime"]
    emitter = state["emitter"]

    async def _work():
        ordered = sorted(
            runtime.ranked_highlights or runtime.candidates,
            key=lambda x: x.rank or 999,
        )
        for idx, item in enumerate(ordered, start=1):
            item.rank = idx
            item.narrative_title = sanitize_title(item.narrative_title or "高光片段")
            if not item.hook_type:
                item.hook_type = classify_hook_type(item, runtime.asr_segments)
        logger.info("narrative_naming_done", count=len(ordered))

    await _run_stage(emitter, PipelineStage.NARRATIVE_NAMING, 92, _work)
    return state


def _get_episode_numbers(
    start_sec: float,
    end_sec: float,
    episode_time_map: list[tuple[float, float, int]],
) -> list[int]:
    """根据时间范围确定涉及的集号。"""
    episodes = set()
    for ep_start, ep_end, ep_num in episode_time_map:
        if not (end_sec <= ep_start or start_sec >= ep_end):
            episodes.add(ep_num)
    return sorted(episodes)


def _episode_range_for_start(
    start_sec: float,
    episode_time_map: list[tuple[float, float, int]],
    duration_sec: float,
) -> tuple[float, float, int | None]:
    if episode_time_map:
        for ep_start, ep_end, ep_num in episode_time_map:
            if ep_start <= start_sec < ep_end:
                return float(ep_start), float(ep_end), int(ep_num)
        ep_start, ep_end, ep_num = min(
            episode_time_map,
            key=lambda item: abs(float(item[0]) - start_sec),
        )
        return float(ep_start), float(ep_end), int(ep_num)
    return 0.0, max(float(duration_sec or 0.0), start_sec), None


def _source_body_end_for_start(
    start_sec: float,
    episode_time_map: list[tuple[float, float, int]],
    source_tail_manifest: list[dict],
    duration_sec: float,
) -> float:
    ep_start, ep_end, ep_num = _episode_range_for_start(start_sec, episode_time_map, duration_sec)
    if ep_num is not None:
        for tail in source_tail_manifest or []:
            tail_episode = tail.get("episode_number")
            tail_source_index = tail.get("source_video_index")
            # episode_number is the stable identity.  source_video_index is
            # retained as a compatibility fallback for older manifests; it
            # is relative to the selected input range, not necessarily
            # episode_number - 1 (e.g. when processing starts at episode 3).
            if (tail_episode is not None and int(tail_episode) == int(ep_num)) or (
                tail_source_index is not None and int(tail_source_index) == int(ep_num) - 1
            ):
                global_body_end = tail.get("global_body_end_seconds")
                if global_body_end is not None:
                    return min(ep_end, max(ep_start, float(global_body_end)))
                global_tail_start = tail.get("tail_asset_start_global_seconds")
                if global_tail_start is not None:
                    return min(ep_end, max(ep_start, float(global_tail_start)))
                local_tail_start = tail.get("tail_asset_start_local_seconds")
                if local_tail_start is not None:
                    value = float(local_tail_start)
                    ep_duration = max(0.0, ep_end - ep_start)
                    # Older manifests accidentally stored concat-global seconds
                    # in the local field. Treat out-of-episode values as global.
                    if value > ep_duration + 0.01:
                        return min(ep_end, max(ep_start, value))
                    return min(ep_end, ep_start + value)
    return min(ep_end, max(float(duration_sec or ep_end), ep_end))


def _cross_episode_body_end_for_start(
    start_sec: float,
    episode_time_map: list[tuple[float, float, int]],
    source_tail_manifest: list[dict],
    duration_sec: float,
) -> float:
    """Return the last usable body boundary, allowing the range to cross episodes."""
    if not episode_time_map:
        return max(float(duration_sec or 0.0), float(start_sec) + 0.3)

    current_index = 0
    for index, (ep_start, ep_end, _ep_num) in enumerate(episode_time_map):
        if float(ep_start) <= float(start_sec) < float(ep_end):
            current_index = index
            break
    else:
        current_index = min(
            range(len(episode_time_map)),
            key=lambda index: abs(float(episode_time_map[index][0]) - float(start_sec)),
        )

    final_end = 0.0
    for ep_start, ep_end, ep_num in episode_time_map[current_index:]:
        candidate_end = float(ep_end)
        for tail in source_tail_manifest or []:
            tail_episode = tail.get("episode_number")
            tail_source_index = tail.get("source_video_index")
            if (tail_episode is not None and int(tail_episode) == int(ep_num)) or (
                tail_source_index is not None and int(tail_source_index) == int(ep_num) - 1
            ):
                global_body_end = tail.get("global_body_end_seconds")
                if global_body_end is not None:
                    candidate_end = min(candidate_end, float(global_body_end))
                    break
                global_tail_start = tail.get("tail_asset_start_global_seconds")
                if global_tail_start is not None:
                    candidate_end = min(candidate_end, float(global_tail_start))
                break
        final_end = max(final_end, candidate_end)

    source_duration = float(duration_sec or 0.0)
    return min(final_end, source_duration) if source_duration > 0 else final_end


def _highlight_priority(candidate: HighlightCandidate) -> tuple[bool, int, float]:
    if candidate.rank > 0:
        return False, candidate.rank, -candidate.score
    return True, 0, -candidate.score


def _derive_start_variants(
    candidates: list[HighlightCandidate],
    count: int,
    duration_sec: float,
    episode_time_map: list[tuple[float, float, int]],
    source_tail_manifest: list[dict],
) -> list[HighlightCandidate]:
    """Return exactly ``count`` distinct openings when usable source exists.

    Try distinct original openings in rank order before deriving alternatives.
    Timeline-distributed openings fill the requested count when needed.
    """
    if not candidates or count <= 0:
        return []

    ordered = sorted(candidates, key=_highlight_priority)
    result: list[HighlightCandidate] = []
    used_starts: list[float] = []
    openings = [(cand, 0.0) for cand in ordered]
    for cand in ordered:
        if cand.score >= 70.0:
            openings.append((cand, -3.0))
        if cand.score >= 85.0:
            openings.append((cand, 3.0))

    for cand, offset in openings:
        if len(result) >= count:
            break
        ep_start, _, _ = _episode_range_for_start(cand.start, episode_time_map, duration_sec)
        body_end = _source_body_end_for_start(cand.start, episode_time_map, source_tail_manifest, duration_sec)
        max_start = max(ep_start, body_end - 0.5)
        start = max(ep_start, min(max_start, cand.start + offset))
        if any(abs(start - used) < 3.0 for used in used_starts):
            continue
        result.append(replace(
            cand,
            start=round(start, 3),
            end=round(max(body_end, start + 0.5), 3),
            duplicate_of=cand.rank or None,
        ))
        used_starts.append(start)

    if len(result) < count:
        for cand in ordered:
            if len(result) >= count:
                break
            if any(abs(cand.start - used) < 0.05 for used in used_starts):
                continue
            result.append(cand)
            used_starts.append(cand.start)

    if len(result) < count:
        intervals: list[tuple[float, float]] = []
        if episode_time_map:
            for ep_start, ep_end, _ep_num in episode_time_map:
                start = max(0.0, float(ep_start))
                body_end = _source_body_end_for_start(
                    start,
                    episode_time_map,
                    source_tail_manifest,
                    duration_sec,
                )
                end = min(float(ep_end), float(body_end), float(duration_sec or ep_end))
                if end - start >= 0.5:
                    intervals.append((start, end))
        elif duration_sec >= 0.5:
            intervals.append((0.0, float(duration_sec)))

        usable_duration = sum(end - start for start, end in intervals)
        fill_total = count - len(result)
        if usable_duration > 0 and fill_total > 0:
            # Generate more probe points than needed so an existing opening
            # never prevents the exact plan from being filled.
            probe_count = max(count * 4, fill_total * 4)
            for probe_index in range(probe_count):
                if len(result) >= count:
                    break
                position = usable_duration * (probe_index + 0.5) / probe_count
                elapsed = 0.0
                start = intervals[-1][0]
                for interval_start, interval_end in intervals:
                    interval_duration = interval_end - interval_start
                    if position <= elapsed + interval_duration:
                        start = interval_start + (position - elapsed)
                        break
                    elapsed += interval_duration
                if any(abs(start - used) < 0.05 for used in used_starts):
                    continue
                source = ordered[probe_index % len(ordered)]
                body_end = _source_body_end_for_start(
                    start,
                    episode_time_map,
                    source_tail_manifest,
                    duration_sec,
                )
                result.append(replace(
                    source,
                    start=round(start, 3),
                    end=round(max(body_end, start + 0.5), 3),
                    duplicate_of=source.rank or None,
                ))
                used_starts.append(start)
    return result


def _select_diverse_clips(
    candidates: list[HighlightCandidate],
    count: int,
    duration_sec: float,
    min_gap_sec: float = 120.0,
    asr_segments: list | None = None,
) -> list[HighlightCandidate]:
    """
    从候选列表中选择覆盖不同故事线的片段。
    策略：
    1. 优先采用精排顺序，未精排的候选按本地分数排序
    2. 确保时间间隔足够，避免多个视频讲述同一段剧情
    3. 检查 ASR 文本相似度，避免选取内容雷同的片段
    4. 尝试覆盖不同集数的不同故事线
    5. 候选不足时只返回真实候选，不复用同一段硬凑数量
    """
    if not candidates:
        return []
    if len(candidates) <= count:
        return list(sorted(candidates, key=lambda x: x.start))
    ordered = sorted(candidates, key=_highlight_priority)

    # 预计算每个候选的 ASR 文本
    cand_texts: dict[int, str] = {}
    if asr_segments:
        for i, cand in enumerate(ordered):
            text = " ".join(
                seg.text for seg in asr_segments
                if seg.usable_for_highlight and not (seg.end <= cand.start or seg.start >= cand.end)
            ).lower()
            cand_texts[i] = text

    def _text_similarity(idx_a: int, idx_b: int) -> float:
        """计算两个候选片段的 ASR 文本 Jaccard 相似度。"""
        text_a = cand_texts.get(idx_a, "")
        text_b = cand_texts.get(idx_b, "")
        if not text_a or not text_b:
            return 0.0
        words_a = set(text_a)
        words_b = set(text_b)
        if not words_a and not words_b:
            return 0.0
        intersection = len(words_a & words_b)
        union = len(words_a | words_b)
        return intersection / union if union > 0 else 0.0

    selected: list[HighlightCandidate] = []
    selected_indices: list[int] = []
    used_ranges: list[tuple[float, float]] = []

    for cand_idx, cand in enumerate(ordered):
        if len(selected) >= count:
            break

        # 检查是否与已选片段过于接近
        too_close = False
        for sel_idx, (used_start, used_end) in enumerate(used_ranges):
            # 如果候选片段与已选片段的时间重叠超过50%，认为过于相似
            overlap_start = max(cand.start, used_start)
            overlap_end = min(cand.end, used_end)
            overlap = max(0, overlap_end - overlap_start)
            cand_dur = cand.end - cand.start
            if cand_dur > 0 and overlap / cand_dur > 0.5:
                too_close = True
                break
            # 时间间隔太近也跳过
            if abs(cand.start - used_end) < min_gap_sec and abs(cand.end - used_start) < min_gap_sec:
                too_close = True
                break
            # ASR 文本相似度过高也跳过
            if asr_segments and sel_idx < len(selected_indices):
                sim = _text_similarity(cand_idx, selected_indices[sel_idx])
                if sim > 0.6:
                    too_close = True
                    break

        if too_close:
            continue

        selected.append(cand)
        selected_indices.append(cand_idx)
        used_ranges.append((cand.start, cand.end))

    # 如果分散选择不够，先回退到排名前N（不重复使用已选片段）
    if len(selected) < count:
        for cand in ordered:
            if len(selected) >= count:
                break
            if cand not in selected:
                selected.append(cand)

    # 按时间顺序排列
    selected.sort(key=lambda x: x.start)
    return selected


def _align_end_to_sentence(
    end_sec: float,
    asr_segments: list,
    window_sec: float = 8.0,
    max_extend_sec: float = 5.0,
) -> float:
    """
    将片段结束时间对齐到 ASR 句子边界，避免在句子中间硬切。

    策略：
    1. 在 end_sec ±window_sec 内收集所有 ASR 句子结束时间戳
    2. 优先选包含悬念关键词的句子结束点（end_sec 附近，落在窗口内）
    3. 否则选 end_sec 之前最近的句子结束点（保证讲完）
    4. 允许向后延伸最多 max_extend_sec 秒（避免片段过长）
    5. 窗口内无任何句子结束 → 保持原 end_sec
    """
    if not asr_segments:
        return end_sec

    lower = end_sec - window_sec
    upper = end_sec + min(window_sec, max(max_extend_sec, 0.0))

    # 收集窗口内的句子结束点 (end_time, text, has_suspense)
    candidates: list[tuple[float, bool]] = []
    for seg in asr_segments:
        seg_end = getattr(seg, "end", None)
        if seg_end is None or seg_end < lower or seg_end > upper:
            continue
        text = (getattr(seg, "text", "") or "").lower()
        has_suspense = any(kw in text for kw in SUSPENSE_END_KEYWORDS)
        candidates.append((seg_end, has_suspense))

    if not candidates:
        return end_sec

    # 优先：含悬念关键词的、且尽量靠近原 end_sec
    suspense = [c for c in candidates if c[1]]
    if suspense:
        return min(suspense, key=lambda c: abs(c[0] - end_sec))[0]

    # 否则：取 end_sec 之前最近的句子结束点（讲完为先）
    before = [c for c in candidates if c[0] <= end_sec]
    if before:
        return max(before, key=lambda c: c[0])[0]

    # 之前没有句子结束点（极少见），取窗口内最近一个（向后延伸 ≤ max_extend_sec）
    return min(candidates, key=lambda c: abs(c[0] - end_sec))[0]


def _bucket_ranges(duration_min_sec: float, duration_max_sec: float) -> dict[str, tuple[float, float]]:
    duration_min_sec = max(0.5, float(duration_min_sec or 0.5))
    duration_max_sec = max(duration_min_sec + 0.5, float(duration_max_sec or duration_min_sec + 0.5))
    span = duration_max_sec - duration_min_sec
    a_max = duration_min_sec + span / 3.0
    b_max = duration_min_sec + span * 2.0 / 3.0
    return {
        "A": (duration_min_sec, a_max),
        "B": (a_max, b_max),
        "C": (b_max, duration_max_sec),
    }


def _allocate_bucket_durations(
    a: int,
    b: int,
    c: int,
    duration_min_sec: float,
    duration_max_sec: float,
) -> list[tuple[str, float]]:
    """
    返回 a+b+c 个 (bucket, target_sec) 元组，按 A→B→C 顺序排列。
    档位边界（秒）：A∈[120,180]、B∈[180,480]、C∈[480,840]。
    每个片段在所属档位内均匀随机取一个目标时长，自然形成差异。
    """
    ranges = _bucket_ranges(duration_min_sec, duration_max_sec)
    plan: list[tuple[str, float]] = []
    for _ in range(max(0, a)):
        low, high = ranges["A"]
        plan.append(("A", random.uniform(low, high)))
    for _ in range(max(0, b)):
        low, high = ranges["B"]
        plan.append(("B", random.uniform(low, high)))
    for _ in range(max(0, c)):
        low, high = ranges["C"]
        plan.append(("C", random.uniform(low, high)))
    return plan


def _bucket_bounds(bucket: str, duration_min_sec: float, duration_max_sec: float) -> tuple[float, float]:
    """返回该档位的硬性 [min, max] 边界，渲染兜底裁剪用。"""
    return _bucket_ranges(duration_min_sec, duration_max_sec).get(bucket, (duration_min_sec, duration_max_sec))


def _build_duration_bounded_window(
    start_sec: float,
    preferred_end_sec: float,
    body_end_limit_sec: float,
    target_duration_sec: float,
    ending_duration_sec: float,
    duration_min_sec: float,
    duration_max_sec: float,
    source_body_start_sec: float = 0.0,
) -> tuple[float, float, float, str, str]:
    """Build a body window whose expected final duration obeys the contract."""
    body_start = max(float(source_body_start_sec), 0.0)
    body_end = max(body_start, float(body_end_limit_sec))
    start = max(body_start, min(float(start_sec), max(body_start, body_end - 0.3)))
    preferred = max(start + 0.3, float(preferred_end_sec or 0.0))
    end = min(body_end, max(preferred, start + max(float(target_duration_sec or 0.0), 0.5)))
    ending = max(0.0, float(ending_duration_sec or 0.0))
    minimum = max(0.5, float(duration_min_sec or 0.5))
    maximum = max(minimum, float(duration_max_sec or minimum))
    reason = ""

    final_duration = max(0.0, end - start) + ending
    if final_duration > maximum:
        allowed_body = max(0.3, maximum - ending)
        end = min(end, start + allowed_body)
        final_duration = max(0.0, end - start) + ending
        reason = "end_shrunk_to_meet_max_duration"

    if final_duration < minimum:
        required_body = max(0.3, minimum - ending)
        end = min(body_end, max(end, start + required_body))
        final_duration = max(0.0, end - start) + ending
        if final_duration < minimum:
            needed_body = max(0.3, minimum - ending)
            start = max(body_start, end - needed_body)
            final_duration = max(0.0, end - start) + ending
            reason = "start_moved_earlier_to_meet_min_duration"
        else:
            reason = "end_extended_to_meet_min_duration"

    if final_duration < minimum - 0.5:
        status = "below_minimum_unavailable"
    elif final_duration > maximum + 0.5:
        status = "above_maximum_unavailable"
    else:
        status = "within_range"
    return round(start, 3), round(end, 3), round(final_duration, 3), status, reason


def _plan_delivery_window(
    candidate: HighlightCandidate,
    runtime: PipelineRuntime,
    tails: list[dict],
    dialogue: DialogueBoundaries,
    target_sec: float,
    minimum_sec: float,
    maximum_sec: float,
    external_ending_sec: float,
    append_original_tail: bool,
) -> DeliveryWindow:
    episode_map = runtime.episode_time_map
    source_start, _, _ = _episode_range_for_start(candidate.start, episode_map, runtime.duration_sec)
    source_end = min(runtime.duration_sec, _cross_episode_body_end_for_start(
        candidate.start, episode_map, tails, runtime.duration_sec,
    ))
    start = dialogue.align_start(candidate.start, source_start)
    episode_tails = {int(tail["episode_number"]): tail for tail in tails
                     if tail.get("episode_number") is not None} if append_original_tail else {}
    tail_durations = {episode: float(tail.get("tail_duration_seconds") or 0.0)
                      for episode, tail in episode_tails.items()}
    _, _, ending_episode = _episode_range_for_start(
        max(start, min(source_end, start + target_sec) - 0.01), episode_map, runtime.duration_sec,
    )
    for _ in range(3):
        ending_sec = external_ending_sec + tail_durations.get(ending_episode, 0.0)
        wanted_body = max(0.5, target_sec - ending_sec)
        start_sec, end_sec, _, status, reason = _build_duration_bounded_window(
            start, start + wanted_body, source_end, wanted_body, ending_sec, minimum_sec, maximum_sec, source_start,
        )
        aligned_start = dialogue.align_start(start_sec, source_start)
        if end_sec - aligned_start + ending_sec <= maximum_sec:
            start_sec = aligned_start
        lower_end = max(start_sec + 0.3, start_sec + minimum_sec - ending_sec)
        upper_end = min(source_end, start_sec + maximum_sec - ending_sec)
        aligned_end = dialogue.align_end(end_sec, lower_end, upper_end)
        if aligned_end != end_sec or start_sec != candidate.start:
            reason = ",".join(filter(None, (reason, "dialogue_boundary")))
        end_sec = aligned_end
        _, _, actual_episode = _episode_range_for_start(
            max(start_sec, end_sec - 0.01), episode_map, runtime.duration_sec,
        )
        if ending_episode == actual_episode or not tail_durations:
            break
        ending_episode = actual_episode
    continues_into_source_tail = False
    if actual_episode in tail_durations:
        tail = episode_tails[actual_episode]
        tail_start = tail.get("tail_asset_start_global_seconds")
        if tail.get("boundary_status") == "fallback_fixed_duration" and tail_start is not None:
            # A fixed tail comes from the same concat timeline. Join it to its
            # adjacent dialogue when the whole transition fits the requested length.
            tail_start = float(tail_start)
            contiguous_duration = tail_start - start_sec + external_ending_sec + tail_durations[actual_episode]
            if (start_sec + 0.3 <= tail_start <= source_end and abs(tail_start - end_sec) <= 8.0
                    and minimum_sec <= contiguous_duration <= maximum_sec):
                end_sec = tail_start
                continues_into_source_tail = True
                reason = ",".join(filter(None, (reason, "contiguous_source_tail")))
    final_sec = max(0.0, end_sec - start_sec) + external_ending_sec + tail_durations.get(actual_episode, 0.0)
    if final_sec < minimum_sec - 0.5:
        status = "below_minimum_unavailable"
    elif final_sec > maximum_sec + 0.5:
        status = "above_maximum_unavailable"
    else:
        status = "within_range"
    return DeliveryWindow(
        round(start_sec, 3), round(end_sec, 3), round(final_sec, 3), status, reason, actual_episode,
        continues_into_source_tail=continues_into_source_tail,
    )


def _tail_start_limit_for_range(
    start_sec: float,
    end_sec: float,
    episode_time_map: list[tuple[float, float, int]],
    source_tail_manifest: list[dict],
) -> float | None:
    """Return the earliest source-tail start touched by a clip range."""
    if not episode_time_map or not source_tail_manifest:
        return None
    episode_numbers = _get_episode_numbers(start_sec, end_sec, episode_time_map)
    if not episode_numbers:
        return None
    episode_number = max(int(num) for num in episode_numbers)
    for tail in source_tail_manifest:
        if int(tail.get("episode_number", -1)) == episode_number:
            global_tail_start = tail.get("tail_asset_start_global_seconds")
            if global_tail_start is not None:
                return float(global_tail_start)
            tail_start = tail.get("tail_asset_start_local_seconds")
            if tail_start is None:
                return None
            value = float(tail_start)
            ep_start, ep_end, _ = _episode_range_for_start(start_sec, episode_time_map, end_sec)
            ep_duration = max(0.0, ep_end - ep_start)
            if value > ep_duration + 0.01:
                return value
            return ep_start + value
    return None


def _pick_first_episode_diverse(
    candidates_with_idx: list[tuple[int, "HighlightCandidate"]],
    h: int,
    asr_segments: list | None,
    sim_threshold: float = 0.4,
    min_gap_sec: float = 0.0,
) -> list[int]:
    """
    从已经过滤为"第一集候选"的列表中，按分数降序挑选 H 个互相剧情相似度低的片段。
    使用 ASR Jaccard 字符相似度做去重；阈值默认收紧到 0.4，时间间隔放大用 min_gap_sec。
    返回 ranked_to_render 中的索引列表（顺序不保证；调用方自行处理）。
    """
    if h <= 0 or not candidates_with_idx:
        return []
    # 预算每个候选的 ASR 文本（与 _select_diverse_clips 中的方式一致）
    text_map: dict[int, str] = {}
    if asr_segments:
        for src_idx, cand in candidates_with_idx:
            text = " ".join(
                seg.text for seg in asr_segments
                if seg.usable_for_highlight and not (seg.end <= cand.start or seg.start >= cand.end)
            ).lower()
            text_map[src_idx] = text

    def _sim(idx_a: int, idx_b: int) -> float:
        ta = text_map.get(idx_a, "")
        tb = text_map.get(idx_b, "")
        if not ta or not tb:
            return 0.0
        sa, sb = set(ta), set(tb)
        if not sa and not sb:
            return 0.0
        union = len(sa | sb)
        return (len(sa & sb) / union) if union > 0 else 0.0

    sorted_pool = sorted(
        candidates_with_idx,
        key=lambda pair: pair[1].score,
        reverse=True,
    )
    picked: list[int] = []
    for src_idx, cand in sorted_pool:
        if len(picked) >= h:
            break
        too_close = False
        for prev_idx in picked:
            # 时间间隔
            prev_cand = next(c for i, c in candidates_with_idx if i == prev_idx)
            if min_gap_sec > 0 and abs(cand.start - prev_cand.end) < min_gap_sec \
                    and abs(cand.end - prev_cand.start) < min_gap_sec:
                too_close = True
                break
            if _sim(src_idx, prev_idx) >= sim_threshold:
                too_close = True
                break
        if not too_close:
            picked.append(src_idx)

    # 如果严格阈值下凑不齐 H，放宽到只按分数补齐（保证产出数量）
    if len(picked) < h:
        for src_idx, _cand in sorted_pool:
            if len(picked) >= h:
                break
            if src_idx not in picked:
                picked.append(src_idx)
    return picked


def _distribute_indices_across_buckets(
    bucket_plan: list[tuple[str, float]],
    h: int,
) -> list[int]:
    """
    在 bucket_plan 中为前 H 个第一集片段挑选目标插槽，要求尽量平均分到 A/B/C 档。
    返回长度为 H 的索引列表（指向 bucket_plan / ranked_to_render 的位置）。
    分配顺序：从 A、B、C 各档轮询取索引；某档配额不足时按 C → B → A 顺序兜底。
    """
    by_bucket: dict[str, list[int]] = {"A": [], "B": [], "C": []}
    for i, (bk, _dur) in enumerate(bucket_plan):
        by_bucket.setdefault(bk, []).append(i)

    chosen: list[int] = []
    if h <= 0:
        return chosen
    order = ["A", "B", "C"]
    # 先轮流均分
    cursor = {"A": 0, "B": 0, "C": 0}
    while len(chosen) < h:
        progressed = False
        for bk in order:
            if len(chosen) >= h:
                break
            if cursor[bk] < len(by_bucket[bk]):
                chosen.append(by_bucket[bk][cursor[bk]])
                cursor[bk] += 1
                progressed = True
        if not progressed:
            break  # 所有档都用完了
    # 兜底：仍未凑齐 H（极端情况下 H 大于总插槽），按剩余顺序补
    if len(chosen) < h:
        for bk in ["C", "B", "A"]:
            while cursor[bk] < len(by_bucket[bk]) and len(chosen) < h:
                chosen.append(by_bucket[bk][cursor[bk]])
                cursor[bk] += 1
    return chosen


def _build_output_shortfall_reason(
    requested: int,
    rendered: int,
    attempted: int,
    attempt_failures: list[dict],
) -> str:
    """Build a user-facing explanation when the exact count cannot be filled."""
    missing = max(0, int(requested) - int(rendered))
    if missing <= 0:
        return ""

    reasons: list[str] = []
    if attempted < requested:
        reasons.append(f"可用及可衍生候选不足（共得到 {attempted} 个可尝试候选）")
    if attempt_failures:
        reasons.append(f"有 {len(attempt_failures)} 次候选渲染或后处理失败")
        last_error = str(attempt_failures[-1].get("error") or "").strip()
        if last_error:
            reasons.append(f"最后一次失败原因：{last_error[:240]}")
    if not reasons:
        reasons.append("备用候选和重试次数已用完，仍没有足够的可用片段")
    return "；".join(reasons)


async def clip_render_node(state: GraphState) -> GraphState:
    """
    v3.0 渲染高光片段：每部剧输出 M 个视频，扁平目录，慢放定格结尾。
    文件名格式：YYYYMMDD-剧名-集号串.mp4
    """
    runtime = state["runtime"]
    emitter = state["emitter"]
    await _check_cancelled(runtime)
    config = await get_app_config()
    ranked = sorted(
        runtime.ranked_highlights or runtime.candidates,
        key=lambda x: x.rank or 999,
    )

    async def _work():
        output_dir = Path(runtime.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        video_path = Path(runtime.video_path)
        all_clip_assets: list[dict] = []
        rendered_files: list[str] = []
        clip_results: list[dict] = []
        clip_failures: list[dict] = []
        total = max(len(ranked), 1)

        # 按视频方向（竖屏/横屏）选 OverlayConfig
        # 横屏 + 用户勾选 convert_to_portrait → 转竖屏，用竖屏方案
        _meta = runtime.metadata
        _is_portrait = bool(_meta and _meta.height and _meta.width and _meta.height > _meta.width)
        _source_width = int(getattr(_meta, "width", 0) or 0)
        _source_height = int(getattr(_meta, "height", 0) or 0)
        _convert_to_portrait, _portrait_conversion_reason = _resolve_portrait_conversion(
            config, _source_width, _source_height
        )
        if _convert_to_portrait:
            _oc = config.portrait  # 转竖屏后用竖屏方案
        else:
            _oc = config.portrait if _is_portrait else config.landscape
        if bool(getattr(config, "convert_to_portrait", False)) and not _convert_to_portrait:
            logger.warning(
                "portrait_conversion_suppressed",
                source=f"{_source_width}x{_source_height}",
                target=(
                    f"{_configured_output_resolution(config)[0]}x{_configured_output_resolution(config)[1]}"
                    if _configured_output_resolution(config) else "source"
                ),
                reason=_portrait_conversion_reason,
            )
        # 片头/片尾文件列表（轮询使用）：扫描文件夹取视频文件
        _video_exts = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v"}
        intro_files = _scan_video_folder(_oc.intro_folder, _video_exts)
        external_ending_files = _external_ending_candidates(config, _oc, _video_exts)
        external_ending_durations: dict[str, float] = {}
        for ending_file in external_ending_files:
            try:
                external_ending_durations[str(ending_file)] = (await probe_video(ending_file)).duration_sec
            except Exception as exc:
                logger.warning("external_ending_probe_failed", path=str(ending_file), error=str(exc))
        # 用户文字/贴纸（转 dict 透传给渲染）
        # auto_drama_name=true 的文字自动替换为《剧名》（取 runtime.drama_name）
        _drama_name = runtime.drama_name or ""
        text_overlays = []
        for t in (_oc.text_overlays or []):
            if not getattr(t, "enabled", True):
                continue
            d = t.model_dump()
            if d.get("auto_drama_name"):
                d["text"] = f"《{_drama_name}》" if _drama_name else ""
            if not (d.get("text") or "").strip():
                continue
            text_overlays.append(d)
        image_stickers = [s.model_dump() for s in (_oc.image_stickers or []) if getattr(s, "enabled", True) and (s.folder or "").strip()]

        # 三档配额（取代旧 output_clips_count）
        a_cnt = max(0, int(getattr(config, "clip_count_a", 5)))
        b_cnt = max(0, int(getattr(config, "clip_count_b", 15)))
        c_cnt = max(0, int(getattr(config, "clip_count_c", 10)))
        max_clips = a_cnt + b_cnt + c_cnt
        if max_clips <= 0:
            # 兜底：避免空产出
            a_cnt, b_cnt, c_cnt = 1, 0, 0
            max_clips = 1

        duration_min_sec = max(0.5, float(getattr(config, "duration_min", 2.0) or 2.0) * 60.0)
        duration_max_sec = max(
            duration_min_sec + 0.5,
            float(getattr(config, "duration_max", 14.0) or 14.0) * 60.0,
        )
        # 档位 + 时长计划，长度 == max_clips
        bucket_plan = _allocate_bucket_durations(a_cnt, b_cnt, c_cnt, duration_min_sec, duration_max_sec)

        # 解析 H：随机模式时取 [1, min(6, max_clips)]
        if getattr(config, "first_episode_random", False):
            upper = min(6, max_clips)
            first_episode_clips = random.randint(1, upper) if upper >= 1 else 0
        else:
            first_episode_clips = min(int(config.first_episode_clips), max_clips)
        logger.info(
            "clip_render_plan",
            total=max_clips,
            a=a_cnt,
            b=b_cnt,
            c=c_cnt,
            first_episode_clips=first_episode_clips,
            duration_min_min=round(duration_min_sec / 60.0, 2),
            duration_max_min=round(duration_max_sec / 60.0, 2),
        )

        # 根据剧情风格挑选叠加字幕字体（剧名 + 提示语用同一字体；提示语内部已固定为雅黑粗体）
        asr_blob = " ".join(seg.text for seg in (runtime.asr_segments or [])[:60])
        overlay_font = _pick_drama_font(
            drama_name=runtime.drama_name or "",
            drama_synopsis=runtime.drama_synopsis or "",
            asr_text=asr_blob,
            hook_type="",  # 整剧级字体，不按单片段 hook 切
        )
        logger.info("overlay_font_selected",
                    drama=runtime.drama_name, font=str(overlay_font.name))

        highlight_mode = (getattr(config, "highlight_mode", "") or "").strip()
        source_tail_manifest = await _ensure_source_tail_manifest(
            runtime,
            output_dir,
            require_source_tail=highlight_mode in {
                KEEP_SOURCE_TAIL_APPEND_ENDING,
                KEEP_SOURCE_TAIL_ONLY,
            },
            use_gpu=bool(getattr(config, "use_gpu", True)),
        )

        # 准确数量模式：排名候选优先，原始候选用于扩大故事线覆盖；
        # 额外准备最多 10 个备用开头，单片失败时不消耗成功槽位。
        candidate_seeds: list[HighlightCandidate] = []
        seen_seed_ranges: set[tuple[float, float]] = set()
        for candidate in [*ranked, *(runtime.candidates or [])]:
            key = (round(candidate.start, 2), round(candidate.end, 2))
            if key in seen_seed_ranges:
                continue
            candidate_seeds.append(candidate)
            seen_seed_ranges.add(key)
        ranked_to_render = sorted(candidate_seeds, key=_highlight_priority)
        if len(ranked_to_render) < max_clips * 2:
            fallback_openings = _derive_start_variants(
                ranked_to_render, max_clips * 2, runtime.duration_sec,
                runtime.episode_time_map, source_tail_manifest,
            )
            known_starts = {round(candidate.start, 2) for candidate in ranked_to_render}
            ranked_to_render.extend(item for item in fallback_openings if round(item.start, 2) not in known_starts)

        first_episode = next(((start, end) for start, end, number in runtime.episode_time_map if number == 1), None)
        first_ep_target_slots: set[int] = set()
        if first_episode and first_episode_clips > 0 and ranked_to_render:
            first_start, first_end = first_episode
            if not any(first_start <= item.start < first_end for item in ranked_to_render):
                ranked_to_render.append(HighlightCandidate(first_start, first_end, -50000))
            first_ep_target_slots = set(_distribute_indices_across_buckets(bucket_plan, first_episode_clips))

        needs_original_tail = highlight_mode in {KEEP_SOURCE_TAIL_APPEND_ENDING, KEEP_SOURCE_TAIL_ONLY}
        dialogue = DialogueBoundaries(runtime.asr_segments)
        rendered_ranges: list[tuple[float, float]] = []
        story_beats: dict[int, HighlightCandidate] = {}
        for candidate in ranked_to_render:
            if not (candidate.signals.get("dialogue_anchor") or candidate.signals.get("action_anchor")):
                continue
            time_bin = int(candidate.start // 12)
            previous = story_beats.get(time_bin)
            if previous is None or candidate.score > previous.score:
                story_beats[time_bin] = candidate
        covered_beats: set[int] = set()
        pending = list(ranked_to_render)
        attempt_cap = max_clips + min(max_clips, 10)

        runtime.planned_clip_count = max_clips
        total = max(max_clips, 1)
        successful_items: list[HighlightCandidate] = []
        attempt_failures: list[dict] = []

        for attempt_idx in range(min(attempt_cap, len(ranked_to_render))):
            if len(rendered_files) >= max_clips or not pending:
                break
            slot_idx = len(rendered_files)
            output_path: Path | None = None
            await _check_cancelled(runtime)
            bucket, target_duration = bucket_plan[slot_idx]
            bucket_min, _ = _bucket_bounds(bucket, duration_min_sec, duration_max_sec)
            external_for_slot = (
                external_ending_files[slot_idx % len(external_ending_files)]
                if external_ending_files and highlight_mode in {KEEP_SOURCE_TAIL_APPEND_ENDING, TRIM_SOURCE_TAIL_APPEND_ENDING}
                else None
            )
            external_duration = external_ending_durations.get(str(external_for_slot), 0.0)
            first_options = [
                (index, item) for index, item in enumerate(pending)
                if first_episode and first_episode[0] <= item.start < first_episode[1]
            ]
            all_options = list(enumerate(pending))
            options = first_options if slot_idx in first_ep_target_slots and first_options else all_options

            def assess_window(candidate: HighlightCandidate, window: DeliveryWindow):
                overlap, fresh = overlap_with_rendered(window.start, window.end, rendered_ranges)
                body_duration = max(window.end - window.start, 0.001)
                same_opening = any(abs(window.start - start) < 2.0 for start, _ in rendered_ranges)
                cuts = int(dialogue.cut_speech(window.start) is not None)
                if not window.continues_into_source_tail:
                    cuts += int(dialogue.cut_speech(window.end) is not None)
                rank_cost = min(candidate.rank, 16) / 16.0 if candidate.rank > 0 else 1.0
                story_gain = sum(
                    (0.6 + beat.score / 100.0) * (1.25 if beat.signals.get("dialogue_anchor") else 1.0)
                    for time_bin, beat in story_beats.items()
                    if time_bin not in covered_beats and window.start <= beat.start and beat.end <= window.end
                )
                cost = (
                    overlap * 0.35 + (1.0 - fresh / body_duration) * 0.54 + rank_cost * 0.12
                    + abs(target_duration - window.final_duration) / max(target_duration, 1.0) * 0.18
                    - max(0.0, min(candidate.score / 100.0, 1.0)) * 0.16
                    - min(fresh / 300.0, 1.0) * 0.22
                    - min(story_gain / max(3.0, target_duration / 32.0), 1.0) * 0.34
                )
                return (window.status != "within_range", same_opening, overlap >= 0.79, cuts, cost)

            evaluated = []
            for index, candidate in options:
                window = _plan_delivery_window(
                    candidate, runtime, source_tail_manifest, dialogue, target_duration,
                    duration_min_sec, duration_max_sec, external_duration, needs_original_tail,
                )
                key = assess_window(candidate, window)
                evaluated.append((key, index, window))
                if (key[1] or key[2] or key[3]) and target_duration - bucket_min > 8.0:
                    shorter = _plan_delivery_window(
                        candidate, runtime, source_tail_manifest, dialogue, bucket_min + 0.5,
                        duration_min_sec, duration_max_sec, external_duration, needs_original_tail,
                    )
                    if shorter.final_duration >= bucket_min - 0.5:
                        evaluated.append((assess_window(candidate, shorter), index, shorter))

            _, item_index, chosen = min(evaluated, key=lambda option: option[0])
            item = pending.pop(item_index)
            actual_start, actual_end = chosen.start, chosen.end
            expected_final_duration = chosen.final_duration
            duration_status, duration_reason = chosen.status, chosen.reason
            tail_item = next((tail for tail in source_tail_manifest
                              if tail.get("episode_number") == chosen.ending_episode), None) if needs_original_tail else None
            if any(abs(actual_start - start) < 0.05 and abs(actual_end - end) < 0.05
                   for start, end in rendered_ranges):
                continue

            try:
                body_end_limit = runtime.duration_sec
                if actual_end <= actual_start + 0.3:
                    logger.warning(
                        "clip_render_skip_no_body_before_tail",
                        rank=item.rank,
                        idx=slot_idx,
                        attempt_idx=attempt_idx,
                        start=round(actual_start, 2),
                        tail_start=round(body_end_limit, 2),
                    )
                    attempt_failures.append({
                        "index": slot_idx,
                        "attempt_index": attempt_idx,
                        "rank": item.rank,
                        "error_code": "no_body_before_source_tail",
                        "error": "clip starts at or after source tail boundary",
                        "start_sec": actual_start,
                        "end_sec": actual_end,
                    })
                    continue
                if duration_status != "within_range":
                    logger.warning(
                        "clip_duration_constraint_unavailable",
                        rank=item.rank,
                        idx=slot_idx,
                        attempt_idx=attempt_idx,
                        status=duration_status,
                        expected_final_duration=expected_final_duration,
                        duration_min_sec=duration_min_sec,
                        duration_max_sec=duration_max_sec,
                    )

                # 确定涉及的集号
                episode_numbers = _get_episode_numbers(
                    actual_start, actual_end, runtime.episode_time_map
                )

                filename = build_delivery_filename(
                    drama_name=runtime.drama_name or "未知剧集",
                    user_name=runtime.user_name or "name",
                    episode_numbers=episode_numbers,
                )

                # 处理文件名冲突
                output_path = output_dir / filename
                if output_path.exists():
                    output_path = dedupe_output_path(output_dir, filename)

                # 渲染片段（含慢放定格结尾 + 顶部"热播短剧 纯属虚构 请勿模仿" + 《剧名》叠加）
                # 是否叠加剧名/提示语由 AppConfig.enable_drama_overlay 控制，默认开启
                overlay_name = (runtime.drama_name or "") if getattr(config, "enable_drama_overlay", True) else ""
                logger.info("clip_render_start", rank=item.rank, idx=slot_idx, attempt_idx=attempt_idx,
                            start=round(actual_start, 2), end=round(actual_end, 2),
                            bucket=bucket, target_duration=round(target_duration, 1),
                            expected_final_duration=expected_final_duration,
                            duration_status=duration_status,
                            duration_adjustment_reason=duration_reason,
                            out=output_path.name)
                t_render = time.perf_counter()
                # 片头/片尾轮询：按片段索引取文件
                intro_path = intro_files[slot_idx % len(intro_files)] if intro_files else None
                external_ending_path = (
                    external_ending_files[slot_idx % len(external_ending_files)]
                    if external_ending_files
                    else None
                )
                # Source-tail modes are assembled after body render so the order stays:
                # body -> source tail -> optional external ending.
                if highlight_mode in {KEEP_SOURCE_TAIL_APPEND_ENDING, TRIM_SOURCE_TAIL_APPEND_ENDING}:
                    outro_path = None
                elif highlight_mode == KEEP_SOURCE_TAIL_ONLY:
                    outro_path = None
                    external_ending_path = None
                elif highlight_mode == "body_only_to_source_end":
                    outro_path = None
                    external_ending_path = None
                else:
                    outro_path = external_ending_path
                optimized_ending_paths: list[Path] = []
                if highlight_mode in {KEEP_SOURCE_TAIL_APPEND_ENDING, KEEP_SOURCE_TAIL_ONLY}:
                    tail_asset = str((tail_item or {}).get("tail_asset_path") or "")
                    if tail_asset:
                        optimized_ending_paths.append(Path(tail_asset))
                if highlight_mode in {KEEP_SOURCE_TAIL_APPEND_ENDING, TRIM_SOURCE_TAIL_APPEND_ENDING}:
                    if external_ending_path:
                        optimized_ending_paths.append(Path(external_ending_path))

                delivery_strategy = choose_delivery_strategy(
                    mode=highlight_mode,
                    watermark_enabled=bool(getattr(config, "watermark_enabled", False)),
                    ending_count=len(optimized_ending_paths),
                    convert_to_portrait=_convert_to_portrait,
                    has_drama_overlay=bool(overlay_name),
                    has_text_overlays=bool(text_overlays),
                    has_image_stickers=bool(image_stickers),
                    has_intro=intro_path is not None,
                    has_output_resolution=_configured_output_resolution(config) is not None,
                )
                use_single_pass = delivery_strategy.name == SINGLE_PASS_DELIVERY
                logger.info(
                    "delivery_strategy_selected",
                    rank=item.rank,
                    idx=slot_idx,
                    strategy=delivery_strategy.name,
                    reason=delivery_strategy.reason,
                    ending_count=len(optimized_ending_paths),
                    highlight_mode=highlight_mode,
                )

                _rendered_ok = False
                single_pass_result = None
                body_render_metrics: dict = {}
                ending_prepare_metrics: list[dict] = []
                prepared_source_tail_manifest = source_tail_manifest
                prepared_external_ending_path = external_ending_path
                watermark_in_body = False
                body_watermark_mode = ""

                # Fast delivery keeps the expensive, per-clip watermark encode
                # inside the precise body render.  Endings are short assets and
                # are watermarked once in a content-addressed cache, so all four
                # delivery modes can finish with a stream-copy mux when signatures
                # match.  Portrait/intro/resolution cases keep the conservative
                # legacy path because they still require a whole-output transform.
                can_pre_render_watermark = (
                    bool(getattr(config, "watermark_enabled", False))
                    and not use_single_pass
                    and intro_path is None
                    and outro_path is None
                    and _configured_output_resolution(config) is None
                )
                if can_pre_render_watermark:
                    try:
                        prepared_watermark = await asyncio.to_thread(
                            prepare_watermark_for_delivery,
                            str(video_path), str(output_path), runtime.drama_name or "",
                            getattr(config, "watermark_template_path", "") or None,
                            getattr(config, "watermark_template_id", "") or None,
                            runtime.drama_name or "",
                        )
                        if not prepared_watermark.canvas_path:
                            raise RuntimeError("watermark canvas unavailable")

                        if tail_item and tail_item.get("tail_asset_path"):
                            prepared_tail, tail_metric = await _prepare_cached_watermarked_ending(
                                Path(tail_item["tail_asset_path"]), output_dir,
                                runtime.drama_name or "", config,
                                runtime.final_video_bitrate_kbps,
                            )
                            tail_metric["asset_type"] = "source_tail"
                            ending_prepare_metrics.append(tail_metric)
                            prepared_source_tail_manifest = [dict(item_tail) for item_tail in source_tail_manifest]
                            for item_tail in prepared_source_tail_manifest:
                                if int(item_tail.get("episode_number", -1)) == int(tail_item.get("episode_number", -2)):
                                    item_tail["tail_asset_path"] = str(prepared_tail)
                                    break

                        if external_ending_path:
                            prepared_external, external_metric = await _prepare_cached_watermarked_ending(
                                external_ending_path, output_dir,
                                runtime.drama_name or "", config,
                                runtime.final_video_bitrate_kbps,
                            )
                            external_metric["asset_type"] = "external_ending"
                            ending_prepare_metrics.append(external_metric)
                            prepared_external_ending_path = prepared_external

                        watermark_in_body = True
                        body_watermark_mode = prepared_watermark.mode or "canvas"
                        body_watermark_canvas_path = prepared_watermark.canvas_path
                    except Exception as exc:
                        # Never trade a template/cache issue for a lost output;
                        # the existing final-watermark path remains the safe fallback.
                        logger.warning(
                            "delivery_prewatermark_fallback_legacy",
                            rank=item.rank, idx=slot_idx, error=str(exc)[:600],
                        )
                        watermark_in_body = False
                        body_watermark_canvas_path = None
                        prepared_source_tail_manifest = source_tail_manifest
                        prepared_external_ending_path = external_ending_path
                else:
                    body_watermark_canvas_path = None
                if use_single_pass:
                    try:
                        single_pass_result = await render_portrait_delivery(
                            video_path,
                            output_path,
                            actual_start, actual_end,
                            ending_paths=optimized_ending_paths,
                            title=runtime.drama_name or "",
                            template_path=getattr(config, "watermark_template_path", "") or None,
                            template_id=getattr(config, "watermark_template_id", "") or None,
                            drama_name=runtime.drama_name or "",
                            final_video_bitrate_kbps=runtime.final_video_bitrate_kbps,
                            use_gpu=bool(getattr(config, "use_gpu", True)),
                            delivery_mode=highlight_mode,
                        )
                        _rendered_ok = True
                        body_render_metrics = {
                            "encoder": single_pass_result.encoder,
                            "decode_mode": single_pass_result.decode_mode,
                            "watermark_in_body": True,
                            "render_pass_count": single_pass_result.render_pass_count,
                        }
                    except Exception as _rerr:
                        logger.warning(
                            "delivery_single_pass_fallback_legacy",
                            rank=item.rank,
                            idx=slot_idx,
                            attempt_idx=attempt_idx,
                            error=str(_rerr)[:600],
                        )
                        delivery_strategy = DeliveryStrategy(
                            STAGED_LEGACY,
                            "single_pass_failed_fallback_to_staged",
                        )

                if not _rendered_ok:
                    try:
                        body_render_metrics = await render_clip_with_slowmo_freeze(
                            video_path, output_path,
                            actual_start, actual_end,
                            slowmo_sec=1.5,
                            overlay_drama_name=overlay_name,
                            overlay_font_path=overlay_font,
                            text_overlays=text_overlays or None,
                            image_stickers=image_stickers or None,
                            intro_path=intro_path,
                            outro_path=outro_path,
                            convert_to_portrait=_convert_to_portrait,
                            blur_strength=int(getattr(config, "blur_strength", 10) or 10),
                            watermark_canvas_path=body_watermark_canvas_path,
                            final_video_bitrate_kbps=runtime.final_video_bitrate_kbps,
                        )
                        _rendered_ok = True
                    except Exception as _rerr:
                        logger.warning(
                            "render_clip_failed",
                            rank=item.rank,
                            idx=slot_idx,
                            attempt_idx=attempt_idx,
                            error=str(_rerr)[:600],
                        )
                if not _rendered_ok:
                    logger.error("render_clip_skipped", rank=item.rank, idx=slot_idx, attempt_idx=attempt_idx, error="accelerated and legacy render failed")
                    if output_path:
                        output_path.unlink(missing_ok=True)
                    attempt_failures.append({
                        "index": slot_idx,
                        "attempt_index": attempt_idx,
                        "rank": item.rank,
                        "error_code": "body_render_failed",
                        "error": "accelerated and legacy render failed",
                        "start_sec": actual_start,
                        "end_sec": actual_end,
                    })
                    continue  # 跳过该片段，继续下一个
                if single_pass_result is not None:
                    bitrate_result = await asyncio.to_thread(
                        validate_target_video_bitrate,
                        output_path,
                        runtime.final_video_bitrate_kbps,
                    )
                    if bitrate_result["status"] != "within_target":
                        raise RuntimeError(
                            "最终视频码率不符合用户设置: "
                            f"target={bitrate_result['target_kbps']}kbps "
                            f"actual={bitrate_result['actual_video_kbps']}kbps "
                            f"allowed={bitrate_result['lower_kbps']}-"
                            f"{bitrate_result['upper_kbps']}kbps"
                        )
                    postprocess_result = {
                        "status": "validated",
                        "tail_mode": highlight_mode,
                        "source_tail_status": (
                            "applied"
                            if highlight_mode in {KEEP_SOURCE_TAIL_APPEND_ENDING, KEEP_SOURCE_TAIL_ONLY}
                            else "not_required"
                        ),
                        "external_ending_status": (
                            "applied"
                            if highlight_mode in {KEEP_SOURCE_TAIL_APPEND_ENDING, TRIM_SOURCE_TAIL_APPEND_ENDING}
                            else "not_required"
                        ),
                        "resolution_status": "source",
                        "watermark_status": "applied",
                        "watermark_mode": single_pass_result.watermark_mode,
                        "delivery_mode": highlight_mode,
                        "delivery_strategy": delivery_strategy.name,
                        "delivery_strategy_reason": delivery_strategy.reason,
                        "render_mode": single_pass_result.mode,
                        "render_pass_count": single_pass_result.render_pass_count,
                        "encoder": single_pass_result.encoder,
                        "decode_mode": single_pass_result.decode_mode,
                        "bitrate": bitrate_result,
                    }
                else:
                    postprocess_result = await _postprocess_rendered_clip(
                        config,
                        runtime,
                        output_path,
                        runtime.drama_name or "",
                        actual_start,
                        actual_end,
                        episode_numbers,
                        prepared_source_tail_manifest,
                        prepared_external_ending_path,
                        watermark_already_applied=watermark_in_body,
                        watermark_mode=body_watermark_mode,
                    )
                    postprocess_result["delivery_strategy"] = delivery_strategy.name
                    postprocess_result["delivery_strategy_reason"] = delivery_strategy.reason
                if single_pass_result is not None:
                    quality_report = await validate_final_output(
                        output_path,
                        expected_resolution=_configured_output_resolution(config),
                        source_resolution=(runtime.metadata.width, runtime.metadata.height)
                        if runtime.metadata and runtime.metadata.width and runtime.metadata.height
                        else None,
                    )
                    postprocess_result["output_quality"] = quality_report.as_dict()
                    logger.info(
                        "final_output_quality_validated",
                        out=output_path.name,
                        **quality_report.as_dict(),
                    )
                postprocess_result["body_render"] = body_render_metrics
                postprocess_result["ending_prepare"] = ending_prepare_metrics
                postprocess_result["final_encode_passes"] = (
                    1 if watermark_in_body or single_pass_result is not None else 2
                )
                actual_output_duration = (await probe_video(output_path)).duration_sec
                postprocess_result.update({
                    "planned_body_duration_sec": round(actual_end - actual_start, 3),
                    "planned_final_duration_sec": expected_final_duration,
                    "actual_output_duration_sec": round(actual_output_duration, 3),
                    "duration_delta_sec": round(actual_output_duration - expected_final_duration, 3),
                    "duration_constraint_status": duration_status,
                    "duration_adjustment_reason": duration_reason,
                })
                render_elapsed = time.perf_counter() - t_render
                try:
                    out_size_mb = round(output_path.stat().st_size / (1024 * 1024), 1)
                except Exception:
                    out_size_mb = -1
                logger.info(
                    "clip_render_done",
                    rank=item.rank,
                    idx=slot_idx,
                    attempt_idx=attempt_idx,
                    elapsed=round(render_elapsed, 1),
                    size_mb=out_size_mb,
                    final_encode_passes=postprocess_result["final_encode_passes"],
                    body_encoder=body_render_metrics.get("encoder", ""),
                    tail_strategies=[
                        step.get("strategy", "")
                        for step in postprocess_result.get("tail_concat_steps", [])
                    ],
                    out=output_path.name,
                )

                if encoder := body_render_metrics.get("encoder"):
                    await emitter.notice(f"本条正文编码 {encoder} · 成片渲染 {render_elapsed:.1f}s",
                                         code="render.encoder")
                rendered_ranges.append((actual_start, actual_end))
                covered_beats.update(time_bin for time_bin, beat in story_beats.items()
                                     if actual_start <= beat.start and beat.end <= actual_end)
                item = replace(item, start=actual_start, end=actual_end, output_filename=output_path.name)
                rendered_files.append(str(output_path))
                successful_items.append(item)
                all_clip_assets.append({
                    "clip_type": "highlight",
                    "hook_type": item.hook_type,
                    "output_path": str(output_path),
                    "score": item.score,
                    "start_sec": actual_start,
                    "end_sec": actual_end,
                    "episode_numbers": episode_numbers,
                })
                clip_results.append({
                    "index": slot_idx,
                    "attempt_index": attempt_idx,
                    "rank": item.rank,
                    "status": "success",
                    "output_path": str(output_path),
                    "start_sec": actual_start,
                    "end_sec": actual_end,
                    "episode_numbers": episode_numbers,
                    **postprocess_result,
                })

                percent = 100 * len(rendered_files) / total
                await emitter.progress(PipelineStage.CLIP_RENDER, percent)

            except JobCancelledError:
                if output_path:
                    output_path.unlink(missing_ok=True)
                raise
            except Exception as exc:
                import traceback
                logger.warning("render_clip_failed_skip", rank=item.rank, error=str(exc), traceback=traceback.format_exc())
                if output_path:
                    output_path.unlink(missing_ok=True)
                attempt_failures.append({
                    "index": slot_idx,
                    "attempt_index": attempt_idx,
                    "rank": item.rank,
                    "error_code": "postprocess_or_render_failed",
                    "error": str(exc),
                    "output_path": str(output_path) if output_path else "",
                })

        missing_count = max(0, max_clips - len(rendered_files))
        attempts_used = min(
            len(ranked_to_render),
            len(rendered_files) + len(attempt_failures),
        )
        shortfall_reason = _build_output_shortfall_reason(
            max_clips,
            len(rendered_files),
            attempts_used,
            attempt_failures,
        )
        output_warnings = []
        if missing_count:
            output_warnings.append({
                "warning_code": "output_count_shortfall",
                "drama_name": runtime.drama_name or runtime.video_stem,
                "message": (
                    f"设置准确输出 {max_clips} 个，实际产出 {len(rendered_files)} 个，"
                    f"少 {missing_count} 个。原因：{shortfall_reason}"
                ),
                "requested_clip_count": max_clips,
                "rendered_clip_count": len(rendered_files),
                "shortfall_count": missing_count,
                "reason": shortfall_reason,
            })

        # 写入 manifest.json
        manifest = {
            "source": str(runtime.video_path),
            "drama_name": runtime.drama_name,
            "user_name": runtime.user_name,
            "final_video_bitrate_kbps": runtime.final_video_bitrate_kbps,
            "episode_time_map": runtime.episode_time_map,
            "source_tail_manifest": source_tail_manifest,
            "requested_clip_count": max_clips,
            "planned_clip_count": max_clips,
            "rendered_clip_count": len(rendered_files),
            "failed_clip_count": 0,
            "output_count_satisfied": missing_count == 0,
            "output_shortfall_count": missing_count,
            "output_shortfall_reason": shortfall_reason,
            "attempt_failed_count": len(attempt_failures),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "clips": [
                {
                    "rank": clip.rank,
                    "hook_type": clip.hook_type,
                    "narrative_role": clip.narrative_role.value,
                    "narrative_title": clip.narrative_title,
                    "start": clip.start,
                    "end": clip.end,
                    "score": clip.score,
                    "hook_strength_3s": clip.hook_strength_3s,
                    "is_suspense_end": clip.is_suspense_end,
                    "rationale": clip.rationale,
                }
                for clip in successful_items
            ],
            "assets": all_clip_assets,
            "clip_results": clip_results,
            "clip_failures": clip_failures,
            "output_warnings": output_warnings,
            "attempt_failures": attempt_failures,
        }
        (output_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # 写入剧情说明 TXT 文件
        _write_drama_description(output_dir, runtime, successful_items, all_clip_assets)

        runtime.ranked_highlights = successful_items
        runtime.rendered_files = rendered_files
        runtime.clip_assets = all_clip_assets
        runtime.clip_results = clip_results
        runtime.clip_failures = clip_failures
        runtime.output_shortfall_count = missing_count
        runtime.output_shortfall_reason = shortfall_reason
        logger.info(
            "clip_render_summary",
            requested=max_clips,
            rendered=len(rendered_files),
            missing=missing_count,
            attempts=attempts_used,
        )

    await _run_stage(emitter, PipelineStage.CLIP_RENDER, 100, _work)
    return state


def _write_drama_description(
    output_dir: Path,
    runtime: PipelineRuntime,
    ranked_to_render: list[HighlightCandidate],
    clip_assets: list[dict],
) -> None:
    """
    生成剧情说明 TXT 文件，描述每个输出视频包含的集数、故事逻辑和高光分析。
    """
    drama_name = runtime.drama_name or "未知剧集"
    lines: list[str] = []
    lines.append(f"{'='*60}")
    lines.append(f"  {drama_name} — 高光剪辑剧情说明")
    lines.append(f"{'='*60}")
    lines.append(f"生成日期：{date.today().strftime('%Y年%m月%d日')}")
    lines.append(f"加工集数范围：前 {len([1 for _ in runtime.episode_time_map])} 集")
    lines.append(f"产出视频数：{len(ranked_to_render)} 个")
    lines.append("")

    for idx, (item, asset) in enumerate(zip(ranked_to_render, clip_assets)):
        filename = asset.get("output_path", "")
        if filename:
            filename = Path(filename).name
        else:
            filename = f"视频{idx + 1}"

        episode_numbers = asset.get("episode_numbers", [])
        ep_str = "、".join(f"第{n}集" for n in episode_numbers) if episode_numbers else "未知"

        # 时间范围
        start_sec = asset.get("start_sec", item.start)
        end_sec = asset.get("end_sec", item.end)
        duration_sec = max(end_sec - start_sec, 0)
        duration_str = f"{int(duration_sec // 60)}分{int(duration_sec % 60)}秒"

        # 钩子类型中文映射
        hook_labels = {
            "conflict": "冲突", "suspense": "悬念", "twist": "反转",
            "emotion": "情感", "action": "动作",
        }
        hook_label = hook_labels.get(item.hook_type, item.hook_type or "片段")

        # 叙事角色中文映射
        role_labels = {
            NarrativeRole.HOOK: "开场钩子",
            NarrativeRole.CLIMAX: "高潮",
            NarrativeRole.TRANSITION: "过渡转折",
            NarrativeRole.OUTRO: "收尾",
        }
        role_label = role_labels.get(item.narrative_role, "片段")

        lines.append(f"{'─'*60}")
        lines.append(f"  视频 {idx + 1}：{filename}")
        lines.append(f"{'─'*60}")
        lines.append(f"  包含集数：{ep_str}")
        lines.append(f"  时长：{duration_str}")
        lines.append(f"  高光类型：{hook_label}")
        lines.append(f"  叙事角色：{role_label}")
        lines.append(f"  评分：{item.score:.1f}")

        # 故事逻辑说明
        if item.rationale:
            lines.append(f"  选择理由：{item.rationale}")
        else:
            lines.append(f"  选择理由：该片段在语音情感、视觉节奏和音频能量上表现突出")

        # 高光结构分析
        lines.append(f"  故事结构：")
        if item.hook_strength_3s > 0.5:
            lines.append(f"    ✓ 强力开头 — 前3秒具有高吸引力（强度 {item.hook_strength_3s:.2f}）")
        if item.is_suspense_end:
            lines.append(f"    ✓ 悬念结尾 — 片段末尾留有悬念，引发好奇")
        if item.hook_type == "conflict":
            lines.append(f"    ✓ 冲突高潮 — 角色对峙或激烈争吵，情感张力强")
        elif item.hook_type == "twist":
            lines.append(f"    ✓ 剧情反转 — 出人意料的发展，叙事方向急转")
        elif item.hook_type == "emotion":
            lines.append(f"    ✓ 情感高潮 — 感人场景，情感爆发点")
        elif item.hook_type == "action":
            lines.append(f"    ✓ 动作场面 — 紧张刺激的动作或追逐场景")
        elif item.hook_type == "suspense":
            lines.append(f"    ✓ 悬念铺垫 — 关键秘密即将揭晓，紧张感递进")

        # 3秒钩子强度提示
        if item.hook_strength_3s <= 0.3:
            lines.append(f"    △ 开头吸引力一般，建议配合标题或封面增强吸引力")

        # 跨视频故事线说明
        if len(ranked_to_render) > 1:
            lines.append(f"  故事线定位：", )
            # 计算当前视频在时间轴上与其他视频的关系
            other_eps = set()
            for j, other in enumerate(ranked_to_render):
                if j != idx:
                    other_ep_nums = _get_episode_numbers(other.start, other.end, runtime.episode_time_map)
                    other_eps.update(other_ep_nums)
            my_eps = set(episode_numbers)
            unique_eps = my_eps - other_eps
            if unique_eps:
                lines.append(f"    本视频独占第 {','.join(str(e) for e in sorted(unique_eps))} 集的故事内容")

        lines.append("")

    lines.append(f"{'='*60}")
    lines.append(f"  说明：以上内容由 AI 自动分析生成，高光评分综合了语音情感、")
    lines.append(f"  视觉节奏、音频能量和语义关键词等多个信号。每个视频尽量聚焦")
    lines.append(f"  于一条完整故事线，避免剧情过度混合。不同视频之间已做去重")
    lines.append(f"  处理，确保各视频讲述不同的高光故事。")
    lines.append(f"{'='*60}")

    txt_path = output_dir / f"{date.today().strftime('%Y%m%d')}-{drama_name}-剧情说明.txt"
    txt_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info("drama_description_written", path=str(txt_path))
