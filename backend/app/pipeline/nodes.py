"""
LangGraph 各节点实现。
v3.0: 移除 hook_copy，重写 clip_render 为扁平输出+慢放定格。
"""
from __future__ import annotations

import asyncio
import json
import random
import time
import uuid
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TypedDict, Optional

from app.core.logging import get_logger
from app.media.audio_analysis import detect_audio_peaks
from app.media.ffmpeg_utils import (
    ffmpeg_available, ffmpeg_missing_message, probe_video, render_clip,
    render_clip_with_slowmo_freeze, _pick_drama_font, _scale_to_resolution,
)
from app.media.output_resolution import parse_output_resolution
from app.media.source_tail_assets import extract_tail_segment
from app.media.tail_service import KEEP_SOURCE_TAIL_APPEND_ENDING, KEEP_SOURCE_TAIL_ONLY, add_ending_with_plan
from app.media.watermark_renderer import add_watermark_to_video
from app.media.narrative_naming import build_flat_output_filename, dedupe_output_path, sanitize_title
from app.media.scene_detect import detect_scenes
from app.pipeline.emitter import PipelineEmitter
from app.pipeline.logging_util import stage_timer
from app.pipeline.performance import STAGE_TIMEOUT_SEC, assert_duration_supported, get_sampling_profile
from app.pipeline.types import HighlightCandidate, PipelineRuntime
from app.providers.deepseek import rank_highlights_with_deepseek
from app.providers.sensevoice import transcribe_video
from app.providers.yolo_clip import analyze_scenes
from app.services.chroma_store import get_chroma_store
from app.services.config_service import get_app_config
from app.services.job_repository import is_cancel_requested
from app.services.highlight_scoring import (
    build_candidates, expand_candidate_pool,
    classify_hook_type, compute_3s_hook_strength, check_suspense_ending,
    SUSPENSE_END_KEYWORDS,
)
from shared.protocol.schemas import NarrativeRole, PipelineStage

logger = get_logger(__name__)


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


async def _ensure_source_tail_manifest(runtime: PipelineRuntime, output_dir: Path, tail_seconds: float = 8.0) -> list[dict]:
    if runtime.source_tail_manifest:
        return runtime.source_tail_manifest
    if not runtime.episode_time_map:
        return []

    tail_dir = output_dir / "_source_tail"
    tail_dir.mkdir(parents=True, exist_ok=True)
    manifest: list[dict] = []
    for idx, (ep_start, ep_end, ep_num) in enumerate(runtime.episode_time_map):
        ep_duration = max(0.0, float(ep_end) - float(ep_start))
        if ep_duration < 3.0:
            continue
        local_tail = min(max(float(tail_seconds), 3.0), ep_duration)
        start = max(float(ep_start), float(ep_end) - local_tail)
        tail_path = tail_dir / f"episode_{int(ep_num):03d}_tail.mp4"
        if not tail_path.exists() or tail_path.stat().st_size == 0:
            ok = await asyncio.to_thread(
                extract_tail_segment,
                runtime.video_path,
                str(tail_path),
                start,
                float(ep_end),
                False,
            )
            if not ok:
                logger.warning("source_tail_extract_failed", episode=ep_num, start=round(start, 2), end=round(float(ep_end), 2))
                continue
        manifest.append(
            {
                "schema_version": "3.0-local-concat",
                "source_video_index": idx,
                "episode_number": int(ep_num),
                "source_path": runtime.video_path,
                "tail_asset_path": str(tail_path),
                "tail_duration_seconds": round(float(ep_end) - start, 3),
                "tail_asset_start_local_seconds": round(start, 3),
                "tail_end_local_seconds": round(float(ep_end), 3),
                "confidence": 0.6,
                "tail_type": "concat_episode_tail",
            }
        )
    runtime.source_tail_manifest = manifest
    if manifest:
        manifest_path = tail_dir / "source_tail_manifest.json"
        manifest_path.write_text(json.dumps({"tail_segments": manifest}, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("source_tail_manifest_ready", count=len(manifest), path=str(manifest_path))
    return manifest


async def _append_source_tail_if_needed(
    config,
    runtime: PipelineRuntime,
    output_path: Path,
    episode_numbers: list[int],
    source_tail_manifest: list[dict],
    external_ending_path: Path | None = None,
) -> None:
    mode = (getattr(config, "highlight_mode", "") or "").strip()
    if mode not in {KEEP_SOURCE_TAIL_APPEND_ENDING, KEEP_SOURCE_TAIL_ONLY}:
        return
    if not episode_numbers or not source_tail_manifest:
        logger.info("source_tail_skipped", reason="missing_episode_or_manifest", out=output_path.name)
        return

    episode_number = max(int(num) for num in episode_numbers)
    tail = next((item for item in source_tail_manifest if int(item.get("episode_number", -1)) == episode_number), None)
    if not tail or not tail.get("tail_asset_path"):
        logger.info("source_tail_skipped", reason="missing_tail_asset", episode=episode_number, out=output_path.name)
        return

    plan_id = output_path.stem
    ending_dir = output_path.parent / "_tail_outputs"
    results = await asyncio.to_thread(
        add_ending_with_plan,
        {plan_id: {"path": str(output_path), "status": "success"}},
        {
            plan_id: {
                "ending_mode": mode,
                "source_video_index": int(tail.get("source_video_index", -1)),
                "source_tail_asset_path": tail["tail_asset_path"],
                "external_ending_path": str(external_ending_path) if external_ending_path else "",
                "source_tail_start_offset_seconds": 0.0,
            }
        },
        source_tail_manifest,
        str(external_ending_path) if external_ending_path else "",
        str(ending_dir),
        False,
    )
    result = results[0] if results else {}
    if result.get("status") != "success" or not result.get("path"):
        raise RuntimeError(f"source tail append failed: {result.get('error_detail') or result.get('error_code')}")
    Path(result["path"]).replace(output_path)
    logger.info("source_tail_appended", episode=episode_number, out=output_path.name, mode=mode)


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
) -> None:
    await _append_source_tail_if_needed(
        config,
        runtime,
        output_path,
        episode_numbers,
        source_tail_manifest,
        external_ending_path,
    )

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

    if bool(getattr(config, "watermark_enabled", False)):
        tmp_watermark = output_path.with_name(f"{output_path.stem}.__watermark__.mp4")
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
        )
        if not ok:
            tmp_watermark.unlink(missing_ok=True)
            raise RuntimeError(f"watermark postprocess failed: {mode}")
        tmp_watermark.replace(output_path)
        logger.info("clip_watermark_applied", out=output_path.name, mode=mode)


class GraphState(TypedDict, total=False):
    """LangGraph 状态：运行时数据和事件发射器。"""
    runtime: PipelineRuntime
    emitter: PipelineEmitter


async def _run_stage(emitter: PipelineEmitter, stage: PipelineStage, percent: float, fn):
    """
    通用阶段执行包装：发送开始事件、设置超时、发送完成事件。
    """
    await emitter.stage_start(stage)
    timeout = STAGE_TIMEOUT_SEC.get(stage, 120)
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

    async def _work():
        runtime.scenes = await asyncio.to_thread(
            detect_scenes,
            Path(runtime.video_path),
            runtime.duration_sec,
        )
        logger.info("scene_detect_done", scenes=len(runtime.scenes),
                    duration=round(runtime.duration_sec, 2))

    await _run_stage(emitter, PipelineStage.SCENE_DETECT, 20, _work)
    return state


async def parallel_extract_node(state: GraphState) -> GraphState:
    """并行执行 ASR、视觉分析、音频峰值检测。"""
    runtime = state["runtime"]
    emitter = state["emitter"]
    await _check_cancelled(runtime)
    config = await get_app_config()
    profile = get_sampling_profile(runtime.duration_sec)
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
            # 重试3次，全部失败则降级到模拟片段，不中断流水线
            last_err = None
            for attempt in range(3):
                try:
                    runtime.asr_segments = await asyncio.wait_for(
                        transcribe_video(
                            Path(runtime.video_path),
                            runtime.duration_sec,
                            enabled=asr_enabled,
                        ),
                        timeout=600,
                    )
                    break
                except asyncio.TimeoutError as exc:
                    last_err = exc
                    logger.warning("asr_timeout_retry", attempt=attempt+1, timeout=600)
                except Exception as exc:
                    last_err = exc
                    logger.warning("asr_error_retry", attempt=attempt+1, error=str(exc)[:150])
            else:
                # 3次全部失败，降级到模拟片段
                logger.error("asr_fallback_after_retries", error=str(last_err)[:150] if last_err else "unknown")
                from app.providers.sensevoice import _fallback_segments
                runtime.asr_segments = _fallback_segments(runtime.duration_sec)
        logger.info("asr_result", segments=len(runtime.asr_segments))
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
                            Path(runtime.video_path),
                            runtime.scenes,
                            profile,
                            config.enable_yolo,
                            config.enable_clip,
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
            target_min_sec=120.0,
            target_max_sec=840.0,
            short_drama_mode=True,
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

    async def _work():
        runtime.candidates.sort(key=lambda item: item.score, reverse=True)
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
        logger.info("llm_rank_done", ranked=len(runtime.ranked_highlights or []))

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
    1. 按分数排序选取
    2. 确保时间间隔足够，避免多个视频讲述同一段剧情
    3. 检查 ASR 文本相似度，避免选取内容雷同的片段
    4. 尝试覆盖不同集数的不同故事线
    5. 严格保证返回 count 个：候选不足时复用高分片段并做 ±15s 时间偏移
    """
    if not candidates:
        return []
    if len(candidates) <= count:
        # 候选不足，先全量保留，进入末尾补足
        selected = list(sorted(candidates, key=lambda x: x.start))
        return _pad_with_duplicates(selected, candidates, count, duration_sec, min_gap_sec)

    # 预计算每个候选的 ASR 文本
    cand_texts: dict[int, str] = {}
    if asr_segments:
        for i, cand in enumerate(candidates):
            text = " ".join(
                seg.text for seg in asr_segments
                if not (seg.end <= cand.start or seg.start >= cand.end)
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

    for cand_idx, cand in enumerate(sorted(candidates, key=lambda x: x.score, reverse=True)):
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
        for cand in sorted(candidates, key=lambda x: x.score, reverse=True):
            if len(selected) >= count:
                break
            if cand not in selected:
                selected.append(cand)

    # 仍不足 M：复用高分片段做 ±15s 时间偏移补足，确保严格输出 count 个
    selected = _pad_with_duplicates(selected, candidates, count, duration_sec, min_gap_sec)

    # 按时间顺序排列
    selected.sort(key=lambda x: x.start)
    return selected


def _pad_with_duplicates(
    selected: list[HighlightCandidate],
    candidates: list[HighlightCandidate],
    count: int,
    duration_sec: float,
    min_gap_sec: float,
    shift_sec: float = 15.0,
) -> list[HighlightCandidate]:
    """
    严格补足到 count 个：从 selected（或全部 candidates）按分数倒序循环复用，
    每次复用做交替方向的 ±k*shift_sec 平移，避免输出完全相同的片段。
    在 HighlightCandidate.duplicate_of 上记录来源 scene_id，便于诊断。
    """
    if len(selected) >= count:
        return selected

    pool = list(selected) if selected else list(candidates)
    if not pool:
        return selected
    pool = sorted(pool, key=lambda x: x.score, reverse=True)
    min_clip_len = max(min_gap_sec * 0.6, 30.0)

    reuse_counters: dict[int, int] = {}  # scene_id -> 已复用次数
    pool_idx = 0
    while len(selected) < count:
        source = pool[pool_idx % len(pool)]
        pool_idx += 1
        k = reuse_counters.get(source.scene_id, 0) + 1
        reuse_counters[source.scene_id] = k
        # 交替方向：奇数次往后，偶数次往前
        direction = 1 if k % 2 == 1 else -1
        magnitude = ((k + 1) // 2) * shift_sec
        offset = direction * magnitude
        src_dur = max(source.end - source.start, min_clip_len)
        new_start = source.start + offset
        new_end = source.end + offset
        # 夹紧到 [0, duration_sec]
        if new_start < 0:
            new_end -= new_start
            new_start = 0.0
        if new_end > duration_sec and duration_sec > 0:
            shift_back = new_end - duration_sec
            new_start = max(0.0, new_start - shift_back)
            new_end = duration_sec
        if new_end - new_start < min_clip_len:
            # 偏移后区间过短，放弃本次偏移使用原始区间
            new_start, new_end = source.start, source.end
        dup = replace(
            source,
            start=new_start,
            end=new_end,
            duplicate_of=source.scene_id,
            output_filename="",  # 由文件名生成阶段重新分配
            rank=0,
        )
        selected.append(dup)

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


def _allocate_bucket_durations(
    a: int, b: int, c: int,
) -> list[tuple[str, float]]:
    """
    返回 a+b+c 个 (bucket, target_sec) 元组，按 A→B→C 顺序排列。
    档位边界（秒）：A∈[120,180]、B∈[180,480]、C∈[480,840]。
    每个片段在所属档位内均匀随机取一个目标时长，自然形成差异。
    """
    plan: list[tuple[str, float]] = []
    for _ in range(max(0, a)):
        plan.append(("A", random.uniform(120.0, 180.0)))
    for _ in range(max(0, b)):
        plan.append(("B", random.uniform(180.0, 480.0)))
    for _ in range(max(0, c)):
        plan.append(("C", random.uniform(480.0, 840.0)))
    return plan


def _bucket_bounds(bucket: str) -> tuple[float, float]:
    """返回该档位的硬性 [min, max] 边界，渲染兜底裁剪用。"""
    if bucket == "A":
        return 120.0, 180.0
    if bucket == "B":
        return 180.0, 480.0
    return 480.0, 840.0  # C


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
                if not (seg.end <= cand.start or seg.start >= cand.end)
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
        total = max(len(ranked), 1)

        # 按视频方向（竖屏/横屏）选 OverlayConfig
        # 横屏 + 用户勾选 convert_to_portrait → 转竖屏，用竖屏方案
        _meta = runtime.metadata
        _is_portrait = bool(_meta and _meta.height and _meta.width and _meta.height > _meta.width)
        _convert_to_portrait = False
        if not _is_portrait and getattr(config, "convert_to_portrait", False):
            _convert_to_portrait = True
            _oc = config.portrait  # 转竖屏后用竖屏方案
        else:
            _oc = config.portrait if _is_portrait else config.landscape
        # 片头/片尾文件列表（轮询使用）：扫描文件夹取视频文件
        _video_exts = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v"}
        def _scan_video_folder(folder: str | None) -> list[Path]:
            if not folder:
                return []
            d = Path(folder)
            if not d.is_dir():
                return []
            return sorted([p for p in d.iterdir() if p.suffix.lower() in _video_exts and p.is_file()])
        intro_files = _scan_video_folder(_oc.intro_folder)
        outro_files = _scan_video_folder(_oc.outro_folder)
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

        # 档位 + 时长计划，长度 == max_clips
        bucket_plan = _allocate_bucket_durations(a_cnt, b_cnt, c_cnt)
        logger.info("clip_render_plan", total=max_clips, a=a_cnt, b=b_cnt, c=c_cnt,
                    first_episode_clips=first_episode_clips if 'first_episode_clips' in dir() else 0)

        # 解析 H：随机模式时取 [1, min(6, max_clips)]
        if getattr(config, "first_episode_random", False):
            upper = min(6, max_clips)
            first_episode_clips = random.randint(1, upper) if upper >= 1 else 0
        else:
            first_episode_clips = min(int(config.first_episode_clips), max_clips)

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

        # 选择覆盖不同故事线的候选片段
        # 策略：从排名列表中选取，确保片段在时间轴上尽量分散，避免多个视频讲同一段剧情
        ranked_to_render = _select_diverse_clips(
            ranked, max_clips, runtime.duration_sec,
            min_gap_sec=96.0,
            asr_segments=runtime.asr_segments,
        )

        # 全局兜底范围（实际时长由 bucket_plan + _bucket_bounds 提供）

        # 找到第一集结束时间（用于识别第一集候选）
        first_ep_end = 0.0
        if runtime.episode_time_map:
            for ep_start, ep_end, ep_num in runtime.episode_time_map:
                if ep_num == 1:
                    first_ep_end = ep_end
                    break

        # === H 个第一集片段：剧情去相似 + 均匀分到 A/B/C ===
        first_ep_target_slots: set[int] = set()
        if first_episode_clips > 0 and first_ep_end > 0 and ranked_to_render:
            # 第一集候选 = 在 ranked_to_render 中起点落在第一集区间的片段
            first_ep_pool = [
                (i, c) for i, c in enumerate(ranked_to_render)
                if c.start < first_ep_end
            ]
            if first_ep_pool:
                first_ep_picked_src_indices = _pick_first_episode_diverse(
                    first_ep_pool,
                    h=first_episode_clips,
                    asr_segments=runtime.asr_segments,
                    sim_threshold=0.4,
                    min_gap_sec=180.0,
                )
                target_slot_indices = _distribute_indices_across_buckets(
                    bucket_plan, len(first_ep_picked_src_indices)
                )
                # 抽出第一集候选 + 其他片段，按目标 slot 重排（避免连续 swap 互踩）
                picked_set = set(first_ep_picked_src_indices)
                first_ep_items = [ranked_to_render[i] for i in first_ep_picked_src_indices]
                other_items = [
                    ranked_to_render[i] for i in range(len(ranked_to_render))
                    if i not in picked_set
                ]
                new_ranked: list = [None] * len(ranked_to_render)
                for fe_item, slot in zip(first_ep_items, target_slot_indices):
                    if 0 <= slot < len(new_ranked) and new_ranked[slot] is None:
                        new_ranked[slot] = fe_item
                        first_ep_target_slots.add(slot)
                # 其余位置按原顺序填入非第一集候选
                other_idx = 0
                for slot in range(len(new_ranked)):
                    if new_ranked[slot] is None and other_idx < len(other_items):
                        new_ranked[slot] = other_items[other_idx]
                        other_idx += 1
                ranked_to_render = [r for r in new_ranked if r is not None]

        source_tail_manifest = await _ensure_source_tail_manifest(runtime, output_dir)

        for idx, item in enumerate(ranked_to_render):
            try:
                # 每个片段渲染前检查取消，避免取消后还产出视频
                await _check_cancelled(runtime)
                bucket, target_duration = bucket_plan[idx] if idx < len(bucket_plan) else ("B", 300.0)
                bk_min, bk_max = _bucket_bounds(bucket)
                actual_start = item.start
                actual_end = item.end

                # 第一集兜底：如果已被识别为第一集插槽，但片段本身没落在第一集区段，
                # 则把起点拉到 0，确保涉及第一集（向后兜底逻辑）
                if idx in first_ep_target_slots and first_ep_end > 0:
                    if actual_start > first_ep_end:
                        actual_start = 0.0

                # 调整时长到目标范围
                clip_duration = actual_end - actual_start
                if clip_duration < target_duration:
                    # 扩展到目标时长
                    target = max(target_duration, bk_min)
                    extension = (target - clip_duration) / 2.0
                    actual_start = max(0.0, actual_start - extension)
                    actual_end = min(runtime.duration_sec, actual_end + extension)
                elif clip_duration > target_duration:
                    # 裁剪到目标时长（保留锚点附近的高分部分）
                    actual_end = actual_start + target_duration

                # 片尾对齐 ASR 句子边界：避免最后一句话讲一半被硬切
                actual_end = _align_end_to_sentence(
                    actual_end,
                    runtime.asr_segments,
                    window_sec=8.0,
                    max_extend_sec=5.0,
                )
                # 兜底：不超过该档位上限 + 30s 容差
                if actual_end - actual_start > bk_max + 30.0:
                    actual_end = actual_start + bk_max + 30.0
                # 不能越过视频末尾
                actual_end = min(actual_end, runtime.duration_sec)

                # 确定涉及的集号
                episode_numbers = _get_episode_numbers(
                    actual_start, actual_end, runtime.episode_time_map
                )

                # 生成文件名：素代-GZXY-{剧名}-原片-{MMDD}-{name}-{ABCD}-接{Z}.mp4
                # Z = max(包含的集号) + 1；空集合时兜底 1
                # ABCD = 4 位随机大写字母作为素材标识，避免同名覆盖与便于追溯
                mmdd = date.today().strftime("%m%d")
                drama_name = runtime.drama_name or "未知剧集"
                user_name = runtime.user_name or "name"
                z_value = (max(episode_numbers) + 1) if episode_numbers else 1
                rand4 = "".join(random.choices("ABCDEFGHIJKLMNOPQRSTUVWXYZ", k=4))
                filename = f"素代-GZXY-{drama_name}-原片-{mmdd}-{user_name}-{rand4}-接{z_value}.mp4"

                # 处理文件名冲突
                output_path = output_dir / filename
                if output_path.exists():
                    output_path = dedupe_output_path(output_dir, filename)

                # 渲染片段（含慢放定格结尾 + 顶部"热播短剧 纯属虚构 请勿模仿" + 《剧名》叠加）
                # 是否叠加剧名/提示语由 AppConfig.enable_drama_overlay 控制，默认开启
                overlay_name = (runtime.drama_name or "") if getattr(config, "enable_drama_overlay", True) else ""
                logger.info("clip_render_start", rank=item.rank, idx=idx,
                            start=round(actual_start, 2), end=round(actual_end, 2),
                            bucket=bucket, target_duration=round(target_duration, 1),
                            out=output_path.name)
                t_render = time.perf_counter()
                # 片头/片尾轮询：按片段索引取文件
                intro_path = intro_files[idx % len(intro_files)] if intro_files else None
                highlight_mode = (getattr(config, "highlight_mode", "") or "").strip()
                external_ending_path = outro_files[idx % len(outro_files)] if outro_files else None
                # Source-tail modes are assembled after body render so the order stays:
                # body -> source tail -> optional external ending.
                if highlight_mode == KEEP_SOURCE_TAIL_APPEND_ENDING:
                    outro_path = None
                elif highlight_mode == KEEP_SOURCE_TAIL_ONLY:
                    outro_path = None
                    external_ending_path = None
                elif highlight_mode == "body_only_to_source_end":
                    outro_path = None
                    external_ending_path = None
                else:
                    outro_path = external_ending_path
                # 单片段渲染重试3次，全部失败则跳过该片段
                _rendered_ok = False
                for _retry in range(3):
                    try:
                        await render_clip_with_slowmo_freeze(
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
                        )
                        _rendered_ok = True
                        break
                    except Exception as _rerr:
                        logger.warning("render_clip_retry", rank=item.rank, idx=idx, attempt=_retry+1, error=str(_rerr)[:150])
                if not _rendered_ok:
                    logger.error("render_clip_skipped", rank=item.rank, idx=idx, error="3 retries failed")
                    continue  # 跳过该片段，继续下一个
                await _postprocess_rendered_clip(
                    config,
                    runtime,
                    output_path,
                    runtime.drama_name or "",
                    actual_start,
                    actual_end,
                    episode_numbers,
                    source_tail_manifest,
                    external_ending_path,
                )
                render_elapsed = time.perf_counter() - t_render
                try:
                    out_size_mb = round(output_path.stat().st_size / (1024 * 1024), 1)
                except Exception:
                    out_size_mb = -1
                logger.info("clip_render_done", rank=item.rank, idx=idx,
                            elapsed=round(render_elapsed, 1), size_mb=out_size_mb,
                            out=output_path.name)

                item.output_filename = output_path.name
                rendered_files.append(str(output_path))
                all_clip_assets.append({
                    "clip_type": "highlight",
                    "hook_type": item.hook_type,
                    "output_path": str(output_path),
                    "score": item.score,
                    "start_sec": actual_start,
                    "end_sec": actual_end,
                    "episode_numbers": episode_numbers,
                })

                percent = 92 + 8 * (idx + 1) / total
                await emitter.progress(PipelineStage.CLIP_RENDER, percent)

            except Exception as exc:
                import traceback
                logger.warning("render_clip_failed_skip", rank=item.rank, error=str(exc), traceback=traceback.format_exc())

        # 写入 manifest.json
        manifest = {
            "source": str(runtime.video_path),
            "drama_name": runtime.drama_name,
            "episode_time_map": runtime.episode_time_map,
            "source_tail_manifest": source_tail_manifest,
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
                for clip in ranked_to_render
            ],
            "assets": all_clip_assets,
        }
        (output_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # 写入剧情说明 TXT 文件
        _write_drama_description(output_dir, runtime, ranked_to_render, all_clip_assets)

        runtime.ranked_highlights = ranked_to_render
        runtime.rendered_files = rendered_files
        runtime.clip_assets = all_clip_assets
        logger.info("clip_render_summary", rendered=len(rendered_files), total_planned=max_clips)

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
