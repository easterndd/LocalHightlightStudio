"""
Mock 流水线：用于演示和 API 测试（不依赖 AI 模型）。
"""
from __future__ import annotations

import asyncio
import json
import random
import shutil
from datetime import datetime, timezone
from pathlib import Path

from app.core.logging import get_logger
from app.core.settings import settings
from app.media.ffmpeg_utils import ffmpeg_available, render_clip
from app.pipeline.messages import stage_message
from app.services.config_service import get_app_config
from app.services.job_repository import (
    get_job,
    get_job_counters,
    increment_job_counters,
    is_cancel_requested,
    update_job_status,
    update_video_task,
)
from app.services.artifact_cleanup import ArtifactCleanupPolicy, cleanup_job_artifacts
from app.services.pipeline_service import _collect_output_documents, ensure_concat
from app.services.ws_hub import ws_hub
from shared.protocol.schemas import (
    JobStatus,
    NarrativeRole,
    PipelineStage,
    WsErrorEvent,
    WsHighlightScoredEvent,
    WsJobCompleteEvent,
    WsJobStartedEvent,
    WsStageCompleteEvent,
    WsVideoDoneEvent,
    WsVideoFailedEvent,
    WsVideoProgressEvent,
)

logger = get_logger(__name__)

PIPELINE_STAGES: list[PipelineStage] = [
    PipelineStage.INGEST,
    PipelineStage.SCENE_DETECT,
    PipelineStage.ASR,
    PipelineStage.VISION,
    PipelineStage.AUDIO_PEAK,
    PipelineStage.EMBED,
    PipelineStage.SCORE,
    PipelineStage.LLM_RANK,
    PipelineStage.NARRATIVE_NAMING,
    PipelineStage.CLIP_RENDER,
]

SAMPLE_NARRATIVES = [
    ("hook", "开场快攻破门"),
    ("climax", "禁区混战绝杀"),
    ("transition", "中场组织传球"),
    ("outro", "赛后庆祝致谢"),
]
MOCK_CLIP_SEC = 5.0


async def _write_mock_clip_files(
    *, source_path: Path, output_dir: Path, duration_sec: float, clips: list[dict]
) -> list[dict]:
    """
    生成模拟剪辑文件（若有 FFmpeg 则截取真实片段，否则复制源文件）。
    用于确保 UI 能预览输出。
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    clip_duration = min(MOCK_CLIP_SEC, max(duration_sec * 0.05, 1.0), duration_sec or MOCK_CLIP_SEC)
    updated = []

    for clip in clips:
        filename = str(clip.get("filename") or "01_开场_演示片段.mp4")
        target = output_dir / filename
        render_mode = "source_copy"

        if ffmpeg_available():
            try:
                await render_clip(source_path, target, 0.0, clip_duration)
                render_mode = "ffmpeg_clip"
            except Exception as exc:
                logger.warning("mock_ffmpeg_clip_failed", error=str(exc), target=str(target))
                shutil.copy2(source_path, target)
                render_mode = "source_copy_fallback"
        else:
            shutil.copy2(source_path, target)
            render_mode = "source_copy"

        updated.append({**clip, "mock_render": render_mode, "duration_sec": clip_duration})

    return updated


async def run_mock_job(job_id: str) -> None:
    """
    执行 Mock 流水线：模拟每个阶段，最终生成演示片段。
    """
    job = await get_job(job_id)
    if not job:
        return

    pending_tasks = [task for task in job.video_tasks if task.status == JobStatus.PENDING]
    eta_seconds = max(len(pending_tasks) * len(PIPELINE_STAGES) * int(settings.pipeline_stage_delay_sec * 10), 5)

    await update_job_status(job_id, status=JobStatus.RUNNING)
    await ws_hub.broadcast(
        job_id,
        WsJobStartedEvent(job_id=job_id, total=job.total, skipped=job.skipped, eta_seconds=eta_seconds),
    )

    if not pending_tasks:
        # 没有待处理任务，直接完成
        done, failed, skipped, _total = await get_job_counters(job_id)
        output_root = Path(job.output_root)
        output_root.mkdir(parents=True, exist_ok=True)
        config = await get_app_config()
        outputs = _collect_output_documents(output_root)
        cleanup_result = cleanup_job_artifacts(
            output_root,
            ArtifactCleanupPolicy(
                cleanup_intermediate_files=bool(getattr(config, "cleanup_intermediate_files", True)),
                keep_concat_cache=bool(getattr(config, "keep_concat_cache", False)),
                keep_source_tail_cache=bool(getattr(config, "keep_source_tail_cache", False)),
                keep_watermark_cache=bool(getattr(config, "keep_watermark_cache", False)),
                keep_generated_metadata=bool(getattr(config, "keep_generated_metadata", False)),
                keep_job_summary=False,
            ),
        )
        summary_dir = output_root / "_jobs" / job_id
        summary_dir.mkdir(parents=True, exist_ok=True)
        summary_path = summary_dir / "job_summary.json"
        summary_path.write_text(
            json.dumps(
                {
                    "job_id": job_id,
                    "output_root": str(output_root),
                    "done": done,
                    "failed": failed,
                    "skipped": skipped,
                    "pipeline": "mock",
                    "outputs": outputs,
                    "cleanup": cleanup_result,
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        cleanup_job_artifacts(
            output_root,
            ArtifactCleanupPolicy(
                cleanup_intermediate_files=bool(getattr(config, "cleanup_intermediate_files", True)),
                keep_concat_cache=bool(getattr(config, "keep_concat_cache", False)),
                keep_source_tail_cache=bool(getattr(config, "keep_source_tail_cache", False)),
                keep_watermark_cache=bool(getattr(config, "keep_watermark_cache", False)),
                keep_generated_metadata=False,
                keep_job_summary=False,
            ),
        )
        await update_job_status(job_id, status=JobStatus.DONE, summary_path=str(summary_path))
        await ws_hub.broadcast(
            job_id,
            WsJobCompleteEvent(job_id=job_id, done=done, failed=failed, skipped=skipped, summary_path=str(summary_path)),
        )
        return

    config = await get_app_config()
    output_root = Path(job.output_root)
    output_root.mkdir(parents=True, exist_ok=True)

    done_count = job.done
    failed_count = job.failed

    for idx, task in enumerate(pending_tasks):
        # 检查取消请求
        if await is_cancel_requested(job_id):
            logger.info("job_cancelled", job_id=job_id)
            return

        video_stem = task.video_stem
        await update_video_task(task.id, status=JobStatus.RUNNING, progress=0)

        # 拼接源视频（worker 内执行，与 AI 流水线共用）
        try:
            duration_sec, _ = await ensure_concat(task, job, config)
            task.duration_sec = duration_sec  # 供后续 mock 剪辑使用
        except Exception as exc:
            logger.exception("mock_concat_failed", job_id=job_id, video_stem=video_stem)
            await update_video_task(task.id, status=JobStatus.FAILED, error=str(exc))
            await increment_job_counters(job_id, failed=1)
            failed_count += 1
            await ws_hub.broadcast(
                job_id,
                WsVideoFailedEvent(job_id=job_id, video_stem=video_stem, error=str(exc)),
            )
            continue

        # 模拟随机失败（最后一个任务有一定概率失败）
        should_fail = (
            len(pending_tasks) > 1
            and idx == len(pending_tasks) - 1
            and random.random() < config.mock_fail_rate
        )

        if should_fail:
            # 模拟失败
            error_msg = "Mock pipeline simulated failure"
            await update_video_task(task.id, status=JobStatus.FAILED, error=error_msg)
            await increment_job_counters(job_id, failed=1)
            failed_count += 1
            await ws_hub.broadcast(
                job_id,
                WsVideoFailedEvent(job_id=job_id, video_stem=video_stem, error=error_msg),
            )
            continue

        try:
            # 模拟各阶段
            for stage_index, stage in enumerate(PIPELINE_STAGES):
                if await is_cancel_requested(job_id):
                    return

                percent = round((stage_index + 1) / len(PIPELINE_STAGES) * 100, 1)
                await update_video_task(task.id, progress=percent)
                stage_status = stage_message(stage)
                await ws_hub.broadcast(
                    job_id,
                    WsVideoProgressEvent(
                        job_id=job_id,
                        video_stem=video_stem,
                        stage=stage,
                        percent=percent,
                        stage_index=stage_status.step,
                        stage_total=stage_status.total,
                        stage_name=stage_status.name,
                        overall_percent=stage_status.overall_percent(percent),
                    ),
                )

                # 模拟处理耗时
                await asyncio.sleep(settings.pipeline_stage_delay_sec)

                await ws_hub.broadcast(
                    job_id,
                    WsStageCompleteEvent(
                        job_id=job_id,
                        video_stem=video_stem,
                        stage=stage,
                        duration_ms=int(settings.pipeline_stage_delay_sec * 1000),
                        stage_index=stage_status.step,
                        stage_total=stage_status.total,
                        stage_name=stage_status.name,
                        overall_percent=stage_status.overall_percent(100),
                    ),
                )

                # 在 SCORE 和 LLM_RANK 阶段发送高光评分事件
                if stage in {PipelineStage.SCORE, PipelineStage.LLM_RANK}:
                    role, title = SAMPLE_NARRATIVES[stage_index % len(SAMPLE_NARRATIVES)]
                    await ws_hub.broadcast(
                        job_id,
                        WsHighlightScoredEvent(
                            job_id=job_id,
                            video_stem=video_stem,
                            narrative_title=title,
                            narrative_role=NarrativeRole(role),
                            score=round(random.uniform(72, 98), 1),
                        ),
                    )

            # 生成输出文件
            output_dir = Path(task.output_dir)
            clip_filename = f"01_开场_{SAMPLE_NARRATIVES[0][1]}.mp4"
            manifest = {
                "pipeline": "mock",
                "video_stem": video_stem,
                "source": task.video_path,
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "note": "Mock 模式：生成演示片段（有 ffmpeg 时截取前几秒，否则复制源文件）。真实高光请切换 AI 流水线。",
                "clips": [{"filename": clip_filename, "narrative_role": "hook", "score": 91.2}],
            }

            # 写入实际剪辑文件
            manifest["clips"] = await _write_mock_clip_files(
                source_path=Path(task.video_path),
                output_dir=output_dir,
                duration_sec=task.duration_sec,
                clips=manifest["clips"],
            )

            (output_dir / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            await update_video_task(task.id, status=JobStatus.DONE, progress=100)
            await increment_job_counters(job_id, done=1)
            done_count += 1

            await ws_hub.broadcast(
                job_id,
                WsVideoDoneEvent(job_id=job_id, video_stem=video_stem, output_dir=str(output_dir)),
            )

        except Exception as exc:
            logger.exception("video_task_failed", job_id=job_id, video_stem=video_stem)
            await update_video_task(task.id, status=JobStatus.FAILED, error=str(exc))
            await increment_job_counters(job_id, failed=1)
            failed_count += 1
            await ws_hub.broadcast(
                job_id,
                WsVideoFailedEvent(job_id=job_id, video_stem=video_stem, error=str(exc)),
            )

    # 所有任务处理完毕，生成最终汇总
    done, failed, skipped, _total = await get_job_counters(job_id)
    outputs = _collect_output_documents(output_root)
    cleanup_result = cleanup_job_artifacts(
        output_root,
        ArtifactCleanupPolicy(
            cleanup_intermediate_files=bool(getattr(config, "cleanup_intermediate_files", True)),
            keep_concat_cache=bool(getattr(config, "keep_concat_cache", False)),
            keep_source_tail_cache=bool(getattr(config, "keep_source_tail_cache", False)),
            keep_watermark_cache=bool(getattr(config, "keep_watermark_cache", False)),
            keep_generated_metadata=bool(getattr(config, "keep_generated_metadata", False)),
            keep_job_summary=False,
        ),
    )
    summary_dir = output_root / "_jobs" / job_id
    summary_dir.mkdir(parents=True, exist_ok=True)
    summary_path = summary_dir / "job_summary.json"
    summary_path.write_text(
        json.dumps(
            {
                "job_id": job_id,
                "output_root": str(output_root),
                "done": done,
                "failed": failed,
                "skipped": skipped,
                "pipeline": "mock",
                "outputs": outputs,
                "cleanup": cleanup_result,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    cleanup_job_artifacts(
        output_root,
        ArtifactCleanupPolicy(
            cleanup_intermediate_files=bool(getattr(config, "cleanup_intermediate_files", True)),
            keep_concat_cache=bool(getattr(config, "keep_concat_cache", False)),
            keep_source_tail_cache=bool(getattr(config, "keep_source_tail_cache", False)),
            keep_watermark_cache=bool(getattr(config, "keep_watermark_cache", False)),
            keep_generated_metadata=False,
            keep_job_summary=False,
        ),
    )

    final_status = JobStatus.CANCELLED if await is_cancel_requested(job_id) else JobStatus.DONE
    await update_job_status(job_id, status=final_status, summary_path=str(summary_path))
    await ws_hub.broadcast(
        job_id,
        WsJobCompleteEvent(job_id=job_id, done=done, failed=failed, skipped=skipped, summary_path=str(summary_path)),
    )


async def emit_job_error(job_id: str, message: str, detail: str | None = None) -> None:
    """发送任务错误事件并更新状态为 FAILED。"""
    await ws_hub.broadcast(job_id, WsErrorEvent(job_id=job_id, message=message, detail=detail))
    await update_job_status(job_id, status=JobStatus.FAILED)
