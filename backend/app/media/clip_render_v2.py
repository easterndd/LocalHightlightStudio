"""
v2.0 多版本切片渲染模块。
为每个高光候选渲染多个时长版本（15s/30s/60s/full），
并生成去重变体。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.logging import get_logger
from app.media.dedup_variants import DedupConfig, generate_variant_params, render_dedup_variant
from app.media.ffmpeg_utils import render_clip, render_clip_with_duration
from app.media.narrative_naming import sanitize_title
from app.pipeline.types import HighlightCandidate
from shared.protocol.schemas import AppConfig, ClipType, HookType

logger = get_logger(__name__)

# 钩子类型中文标签
HOOK_TYPE_LABELS: dict[str, str] = {
    "conflict": "冲突",
    "suspense": "悬念",
    "twist": "反转",
    "emotion": "情感",
    "action": "动作",
}

# 时长版本定义
DURATION_PRESETS: dict[ClipType, float] = {
    ClipType.HOOK_15S: 15.0,
    ClipType.HOOK_30S: 30.0,
    ClipType.HOOK_60S: 60.0,
}


@dataclass
class RenderPlan:
    """单个切片的渲染计划。"""
    source_path: Path
    output_dir: Path
    start_sec: float
    end_sec: float
    clip_type: ClipType
    hook_type: str = ""
    dedup_variant: int = 0          # 0=原版, 1..N=去重变体
    asr_segments: list = field(default_factory=list)


async def render_clip_plan(plan: RenderPlan) -> Path:
    """根据渲染计划输出单个切片文件。"""
    plan.output_dir.mkdir(parents=True, exist_ok=True)

    # 生成文件名
    hook_label = HOOK_TYPE_LABELS.get(plan.hook_type, "片段")
    variant_suffix = f"_变体{plan.dedup_variant}" if plan.dedup_variant > 0 else ""

    if plan.clip_type == ClipType.NARRATIVE_FULL:
        duration_label = "完整版"
        filename = f"{duration_label}{variant_suffix}.mp4"
    else:
        duration_label = plan.clip_type.value.replace("hook_", "").replace("s", "秒")
        filename = f"{duration_label}{variant_suffix}.mp4"

    output_path = plan.output_dir / filename

    # 去重变体：先渲染原版到临时文件，再施加滤镜生成变体
    if plan.dedup_variant > 0:
        # 渲染原版片段到临时文件
        temp_path = plan.output_dir / f"_temp_original_{plan.clip_type.value}_{plan.dedup_variant}.mp4"

        # 应用时间偏移调整起止时间
        variant_params = generate_variant_params(plan.dedup_variant)
        offset = variant_params["time_offset"]
        adjusted_start = max(0.0, plan.start_sec + offset)
        adjusted_end = plan.end_sec if offset >= 0 else min(plan.end_sec + abs(offset), plan.end_sec)

        if plan.clip_type == ClipType.NARRATIVE_FULL:
            await render_clip(plan.source_path, temp_path, adjusted_start, adjusted_end)
        else:
            target_duration = DURATION_PRESETS.get(plan.clip_type, 30.0)
            await render_clip_with_duration(
                plan.source_path, temp_path,
                adjusted_start, adjusted_end,
                target_duration,
            )

        # 施加滤镜/镜像/亮度生成变体
        await render_dedup_variant(temp_path, output_path, variant_params)

        # 清理临时文件
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass

    elif plan.clip_type == ClipType.NARRATIVE_FULL:
        # 完整叙事版：使用原始起止时间
        await render_clip(plan.source_path, output_path, plan.start_sec, plan.end_sec)
    else:
        target_duration = DURATION_PRESETS.get(plan.clip_type, 30.0)
        await render_clip_with_duration(
            plan.source_path, output_path,
            plan.start_sec, plan.end_sec,
            target_duration,
        )

    return output_path


async def render_all_variants(
    video_path: Path,
    output_dir: Path,
    candidate: HighlightCandidate,
    asr_segments: list,
    config: AppConfig,
    video_duration: float = 0.0,
) -> list[dict[str, Any]]:
    """
    为单个高光候选渲染所有变体版本。

    变体维度：时长(15s/30s/60s/full) × 去重变体(0..N)
    返回 [{clip_type, hook_type, dedup_variant, output_path, title_text, desc_text, hook_phrase, score}]
    """
    hook_type = candidate.hook_type or "suspense"
    hook_label = HOOK_TYPE_LABELS.get(hook_type, "片段")
    title = sanitize_title(candidate.title_text or candidate.narrative_title or "高光片段", max_len=20)

    # 每个候选一个子目录
    clip_dir_name = f"片段{candidate.rank:02d}_{hook_label}_{title}"
    clip_dir = output_dir / clip_dir_name
    clip_dir.mkdir(parents=True, exist_ok=True)

    results: list[dict[str, Any]] = []

    # 渲染各时长版本
    duration_versions = [
        (ClipType.HOOK_15S, 15.0),
        (ClipType.HOOK_30S, 30.0),
        (ClipType.HOOK_60S, 60.0),
    ]

    # 仅当片段足够长时才渲染完整版
    clip_duration = candidate.end - candidate.start
    if clip_duration > 60.0:
        duration_versions.append((ClipType.NARRATIVE_FULL, clip_duration))

    for clip_type, target_sec in duration_versions:
        # 短剧模式：即使候选片段很短，也从 start_sec 开始截取目标时长
        # 仅在视频总时长不够时跳过
        if clip_type != ClipType.NARRATIVE_FULL:
            effective_start = candidate.start
            # 从 start 开始截取 target_sec 秒
            if candidate.start + target_sec > video_duration + 1.0:
                continue
        else:
            effective_start = candidate.start

        # 原版
        plan = RenderPlan(
            source_path=video_path,
            output_dir=clip_dir,
            start_sec=effective_start,
            end_sec=candidate.end if clip_type == ClipType.NARRATIVE_FULL else effective_start + target_sec,
            clip_type=clip_type,
            hook_type=hook_type,
            dedup_variant=0,
            asr_segments=asr_segments,
        )

        try:
            output_path = await render_clip_plan(plan)
            results.append({
                "clip_type": clip_type.value,
                "hook_type": hook_type,
                "dedup_variant": 0,
                "output_path": str(output_path),
                "title_text": candidate.title_text,
                "desc_text": candidate.desc_text,
                "hook_phrase": candidate.hook_phrase,
                "score": candidate.score,
                "start_sec": effective_start,
                "end_sec": plan.end_sec,
            })
        except Exception as exc:
            logger.warning("render_clip_failed", clip_type=clip_type.value, error=str(exc))

        # 去重变体
        num_variants = min(config.dedup_variants, 10)
        for variant_idx in range(1, num_variants + 1):
            variant_plan = RenderPlan(
                source_path=video_path,
                output_dir=clip_dir,
                start_sec=effective_start,
                end_sec=candidate.end if clip_type == ClipType.NARRATIVE_FULL else effective_start + target_sec,
                clip_type=clip_type,
                hook_type=hook_type,
                dedup_variant=variant_idx,
                asr_segments=asr_segments,
            )

            try:
                output_path = await render_clip_plan(variant_plan)
                results.append({
                    "clip_type": clip_type.value,
                    "hook_type": hook_type,
                    "dedup_variant": variant_idx,
                    "output_path": str(output_path),
                    "title_text": candidate.title_text,
                    "desc_text": candidate.desc_text,
                    "hook_phrase": candidate.hook_phrase,
                    "score": candidate.score,
                    "start_sec": candidate.start,
                    "end_sec": candidate.end,
                })
            except Exception as exc:
                logger.warning("render_variant_failed", clip_type=clip_type.value, variant=variant_idx, error=str(exc))

    return results
