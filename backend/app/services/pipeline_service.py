"""
AI 高光流水线编排（调用 LangGraph 图）。
v3.0: 拼接优先架构 — 每部剧拼接前 N 集后统一处理。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.core.database import execute, fetch_one
from app.core.logging import get_logger
from app.media.ffmpeg_utils import probe_video, smart_concat
from app.pipeline.emitter import PipelineEmitter
from app.pipeline.graph import build_video_graph
from app.pipeline.nodes import JobCancelledError
from app.pipeline.types import PipelineRuntime
from app.services.config_service import get_app_config
from app.services.video_scan import build_output_root, scan_drama_folder
from app.services.job_repository import (
    get_job,
    get_job_counters,
    increment_job_counters,
    insert_highlight,
    insert_clip_asset,
    is_cancel_requested,
    update_job_status,
    update_video_task,
)
from app.services.ws_hub import ws_hub
from shared.protocol.schemas import JobStatus, WsJobCompleteEvent, WsJobStartedEvent, WsNoticeEvent, WsVideoDoneEvent, WsVideoFailedEvent

logger = get_logger(__name__)

# 编译一次图，全局复用
_video_graph = build_video_graph()


async def ensure_concat(task, job, config) -> tuple[float, list[tuple[float, float, int]]]:
    """
    确保拼接视频存在并在 worker 内完成拼接。

    v3.1: 拼接从 HTTP 请求移到此处执行，避免多集重编码阻塞请求导致前端超时。
    - 拼接视频已存在：探测时长，复用 DB 中的 episode_time_map（缺失则按集数等分估算）。
    - 不存在：重新扫描源文件夹，取前 N 集执行 smart_concat。
    - 失败：抛出带 smart_concat 真实错误的异常，由调用方记录到 task.error。

    返回 (duration_sec, episode_time_map)。
    """
    concat_path = Path(task.video_path)
    # 新逻辑：episode_start/episode_end 控制拼接第 n~m 集（含）；兼容旧 episode_range
    ep_start = max(1, getattr(config, "episode_start", 1) or 1)
    ep_end = max(ep_start, getattr(config, "episode_end", 15) or 15)
    # 兼容旧字段：若 episode_start/episode_end 都没设，用 episode_range
    if not getattr(config, "episode_start", None) and not getattr(config, "episode_end", None):
        ep_start = 1
        ep_end = max(1, config.episode_range)

    async def _persist(duration: float, time_map: list[tuple[float, float, int]]) -> None:
        await execute(
            "UPDATE video_tasks SET duration_sec = ?, episode_time_map = ?, updated_at = ? WHERE id = ?",
            (duration, json.dumps(time_map, ensure_ascii=False), datetime.now(timezone.utc).isoformat(), task.id),
        )

    # 重新扫描源文件夹，确定实际可加工的集数
    scan_result = scan_drama_folder(Path(job.folder_path))
    drama = next((d for d in scan_result.dramas if d.name == task.video_stem), None)
    if not drama or not drama.episodes:
        raise RuntimeError(f"扫描未找到剧集源文件: {task.video_stem}")
    all_eps = drama.episodes
    # 切片第 n~m 集（1-indexed → 0-indexed）
    selected_all = all_eps[ep_start - 1 : ep_end]
    actual_episode_count = len(selected_all)

    if concat_path.exists():
        meta = await probe_video(concat_path)
        duration = meta.duration_sec

        # 优先复用 DB time_map，但校验其集数与实际拼接集数一致；不一致则按实际集数重建。
        time_map: list[tuple[float, float, int]] = []
        row = await fetch_one("SELECT episode_time_map FROM video_tasks WHERE id = ?", (task.id,))
        if row and row["episode_time_map"]:
            try:
                time_map = json.loads(row["episode_time_map"])
            except (json.JSONDecodeError, TypeError):
                time_map = []
        if len(time_map) != actual_episode_count:
            avg = duration / actual_episode_count if actual_episode_count else 0.0
            time_map = [(i * avg, (i + 1) * avg, ep_start + i) for i in range(actual_episode_count)]

        await _persist(duration, time_map)
        return duration, time_map

    # 拼接视频不存在 → 拼接第 n~m 集
    selected = selected_all
    try:
        time_map = await smart_concat([ep.path for ep in selected], concat_path)
    except Exception as exc:
        concat_path.unlink(missing_ok=True)  # 清理半成品
        raise RuntimeError(f"智能拼接失败 ({task.video_stem}): {exc}") from exc

    # 修正集号：smart_concat 返回 1,2,3...，改为 ep_start, ep_start+1, ...
    if ep_start > 1:
        time_map = [(s, e, ep_start + i) for i, (s, e, _) in enumerate(time_map)]

    meta = await probe_video(concat_path)
    duration = meta.duration_sec
    await _persist(duration, time_map)
    logger.info(
        "concat_done_in_worker",
        drama=task.video_stem,
        episodes=len(selected),
        duration=duration,
    )
    return duration, time_map


async def run_ai_job(job_id: str) -> None:
    """
    执行 AI 流水线：对每部剧的拼接视频运行 LangGraph 图。
    v3.0: 拼接优先 — 每部剧创建一个 task，video_path 指向拼接后的视频。
    """
    job = await get_job(job_id)
    if not job:
        return

    config = await get_app_config()

    # 从 jobs 表读取 user_name（v4 之前的库会缺列，aiosqlite Row 用 .get 兜底为 'name'）
    job_row = await fetch_one("SELECT user_name FROM jobs WHERE id = ?", (job_id,))
    job_user_name = "name"
    if job_row is not None:
        try:
            value = job_row["user_name"]
            if value:
                job_user_name = str(value)
        except (IndexError, KeyError):
            job_user_name = "name"

    pending_tasks = [task for task in job.video_tasks if task.status == JobStatus.PENDING]
    eta_seconds = max(len(pending_tasks) * 300, 30)  # 拼接视频处理时间更长

    await update_job_status(job_id, status=JobStatus.RUNNING)
    await ws_hub.broadcast(
        job_id,
        WsJobStartedEvent(job_id=job_id, total=job.total, skipped=job.skipped, eta_seconds=eta_seconds),
    )

    # DeepSeek 未配置 → 主动提示一次（流水线不阻断，会退化为本地规则评分）
    from app.providers.deepseek import normalize_api_key
    if not normalize_api_key(config.deepseek_api_key):
        await ws_hub.broadcast(
            job_id,
            WsNoticeEvent(
                job_id=job_id,
                message="请配置 DeepSeek 信息，否则评分精度下降。当前已退化为本地规则评分。",
                level="warning",
            ),
        )

    output_root = Path(job.output_root)
    output_root.mkdir(parents=True, exist_ok=True)

    if not pending_tasks:
        await _finalize_job(job_id, output_root)
        return

    for task in pending_tasks:
        if await is_cancel_requested(job_id):
            logger.info("job_cancelled", job_id=job_id)
            return

        await update_video_task(task.id, status=JobStatus.RUNNING, progress=0)

        # 读取 task 的 drama 关联信息
        task_row = await fetch_one("SELECT * FROM video_tasks WHERE id = ?", (task.id,))
        drama_name = task_row["drama_name"] if task_row and "drama_name" in task_row.keys() else ""
        drama_synopsis = task_row["drama_synopsis"] if task_row and "drama_synopsis" in task_row.keys() else ""
        drama_cover = task_row["drama_cover"] if task_row and "drama_cover" in task_row.keys() else ""

        # 拼接视频（在 worker 内执行，避免阻塞 HTTP 请求导致超时）
        # 失败时记录 smart_concat 的真实错误，而非泛化的 "Concatenated video not found"
        try:
            duration_sec, episode_time_map = await ensure_concat(task, job, config)
        except Exception as exc:
            logger.exception("concat_failed", job_id=job_id, video_stem=task.video_stem)
            await update_video_task(task.id, status=JobStatus.FAILED, error=str(exc))
            await increment_job_counters(job_id, failed=1)
            await ws_hub.broadcast(
                job_id,
                WsVideoFailedEvent(job_id=job_id, video_stem=task.video_stem, error=str(exc)),
            )
            continue

        await update_video_task(task.id, progress=0)

        emitter = PipelineEmitter(job_id=job_id, task_id=task.id, video_stem=task.video_stem)
        runtime = PipelineRuntime(
            job_id=job_id,
            task_id=task.id,
            video_stem=task.video_stem,
            video_path=task.video_path,
            output_dir=task.output_dir,
            duration_sec=duration_sec,
            drama_name=drama_name or "",
            drama_synopsis=drama_synopsis or "",
            drama_cover=drama_cover or "",
            episode_time_map=episode_time_map,
            user_name=job_user_name,
        )

        try:
            # 执行图
            await _video_graph.ainvoke({"runtime": runtime, "emitter": emitter})

            # 更新任务状态
            await update_video_task(task.id, status=JobStatus.DONE, progress=100)
            await increment_job_counters(job_id, done=1)

            # 存储高光记录到数据库
            for highlight in runtime.ranked_highlights:
                output_path = str(Path(task.output_dir) / highlight.output_filename) if highlight.output_filename else ""
                await insert_highlight(
                    highlight_id=str(uuid.uuid4()),
                    video_task_id=task.id,
                    start=highlight.start,
                    end=highlight.end,
                    score=highlight.score,
                    rank=highlight.rank,
                    narrative_role=highlight.narrative_role.value,
                    narrative_title=highlight.narrative_title,
                    rationale=highlight.rationale,
                    output_filename=highlight.output_filename,
                    output_path=output_path,
                )

            # 存储 clip_assets 到数据库
            for asset in runtime.clip_assets:
                await insert_clip_asset(
                    video_task_id=task.id,
                    clip_type=asset.get("clip_type", "highlight"),
                    hook_type=asset.get("hook_type", ""),
                    has_subtitle=False,
                    cover_path="",
                    output_path=asset.get("output_path", ""),
                    score=asset.get("score", 0.0),
                    status="draft",
                )

            await ws_hub.broadcast(
                job_id,
                WsVideoDoneEvent(job_id=job_id, video_stem=task.video_stem, output_dir=task.output_dir),
            )

        except JobCancelledError as exc:
            # 用户取消：标记任务已取消，停止后续片段/剧的加工
            logger.info("ai_video_task_cancelled", job_id=job_id, video_stem=task.video_stem)
            await update_video_task(task.id, status=JobStatus.CANCELLED, error=str(exc))
            await ws_hub.broadcast(
                job_id,
                WsVideoFailedEvent(job_id=job_id, video_stem=task.video_stem, error="任务已取消"),
            )
            break  # 跳出 pending_tasks 循环，不再加工剩余剧

        except Exception as exc:
            # 单剧失败不中断整个 job，跳过该剧继续下一部，确保整体任务能产出视频
            logger.exception("ai_video_task_failed_skip", job_id=job_id, video_stem=task.video_stem)
            await update_video_task(task.id, status=JobStatus.FAILED, error=str(exc))
            await increment_job_counters(job_id, failed=1)
            await ws_hub.broadcast(
                job_id,
                WsVideoFailedEvent(job_id=job_id, video_stem=task.video_stem, error=str(exc)),
            )
            # 不 break，继续加工下一部剧
            continue

    # 所有任务完成后收尾
    await _finalize_job(job_id, output_root)


async def concat_and_prepare_episodes(
    folder_path: Path,
    scan_result: "ScanResult",
    episode_range: int = 20,
) -> tuple[dict[str, list[tuple[float, float, int]]], dict[str, float]]:
    """
    对每部剧拼接前 N 集并返回 episode_time_map 和时长信息。
    返回 (episode_time_maps, concat_durations)
    """
    from app.services.video_scan import build_output_root

    output_root = build_output_root(folder_path)
    episode_time_maps: dict[str, list[tuple[float, float, int]]] = {}
    concat_durations: dict[str, float] = {}

    for drama in scan_result.dramas:
        selected_episodes = drama.episodes[:episode_range]
        if not selected_episodes:
            continue

        concat_path = output_root / drama.name / f"_concat_{drama.name}.mp4"
        concat_path.parent.mkdir(parents=True, exist_ok=True)

        # 如果拼接视频已存在，跳过拼接
        if concat_path.exists():
            try:
                meta = await probe_video(concat_path)
                concat_durations[drama.name] = meta.duration_sec
                # 如果没有 episode_time_map，按比例估算
                total_ep = len(selected_episodes)
                avg_duration = meta.duration_sec / total_ep if total_ep > 0 else 0
                time_map = []
                for i in range(total_ep):
                    time_map.append((i * avg_duration, (i + 1) * avg_duration, i + 1))
                episode_time_maps[drama.name] = time_map
                logger.info("concat_already_exists", drama=drama.name, duration=meta.duration_sec)
                continue
            except Exception:
                pass

        # 执行智能拼接
        try:
            time_map = await smart_concat(
                [ep.path for ep in selected_episodes],
                concat_path,
            )
            episode_time_maps[drama.name] = time_map

            # 获取拼接后的时长
            meta = await probe_video(concat_path)
            concat_durations[drama.name] = meta.duration_sec

            logger.info(
                "concat_done",
                drama=drama.name,
                episodes=len(selected_episodes),
                duration=meta.duration_sec,
            )
        except Exception as exc:
            import traceback
            logger.error("concat_failed", drama=drama.name, error=str(exc), traceback=traceback.format_exc())
            # 拼接失败，跳过这部剧
            continue

    return episode_time_maps, concat_durations


async def _finalize_job(job_id: str, output_root: Path) -> None:
    """生成任务汇总文件并更新任务状态。"""
    job = await get_job(job_id)
    done, failed, skipped, _total = await get_job_counters(job_id)

    failures = []
    if job:
        for task in job.video_tasks:
            if task.status == JobStatus.FAILED:
                failures.append({
                    "video_stem": task.video_stem,
                    "video_path": task.video_path,
                    "error": task.error,
                })

    outputs = _collect_output_documents(output_root)
    summary_path = output_root / "job_summary.json"
    summary_path.write_text(
        json.dumps(
            {
                "job_id": job_id,
                "output_root": str(output_root),
                "done": done,
                "failed": failed,
                "skipped": skipped,
                "pipeline": "ai",
                "failures": failures,
                "outputs": outputs,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    final_status = JobStatus.CANCELLED if await is_cancel_requested(job_id) else JobStatus.DONE
    await update_job_status(job_id, status=final_status, summary_path=str(summary_path))
    await ws_hub.broadcast(
        job_id,
        WsJobCompleteEvent(job_id=job_id, done=done, failed=failed, skipped=skipped, summary_path=str(summary_path)),
    )


def _collect_output_documents(output_root: Path) -> list[dict]:
    """Collect per-drama output docs for job_summary.json."""
    if not output_root.exists():
        return []

    result: list[dict] = []
    for drama_dir in sorted([p for p in output_root.iterdir() if p.is_dir()]):
        manifest_path = drama_dir / "manifest.json"
        manifest: dict = {}
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                manifest = {}

        description_files = [
            str(path)
            for path in sorted(drama_dir.glob("*剧情说明.txt"))
            if path.is_file()
        ]
        mp4_files = [
            str(path)
            for path in sorted(drama_dir.glob("*.mp4"))
            if path.is_file() and not path.name.startswith("_concat_")
        ]

        result.append(
            {
                "drama_name": manifest.get("drama_name") or drama_dir.name,
                "output_dir": str(drama_dir),
                "manifest_path": str(manifest_path) if manifest_path.is_file() else "",
                "description_files": description_files,
                "video_files": mp4_files,
                "clip_count": len(manifest.get("assets") or mp4_files),
                "source_tail_count": len(manifest.get("source_tail_manifest") or []),
            }
        )
    return result
