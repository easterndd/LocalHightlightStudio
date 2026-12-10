"""
任务和视频子任务的持久化操作。
v3.0: 拼接优先架构 — 每部剧创建一个 video_task（拼接视频）。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.core.database import execute, executemany, fetch_all, fetch_one
from app.services.video_scan import ScannedVideo, ScannedDrama, ScanResult, build_output_root, sanitize_stem
from shared.protocol.schemas import (
    ClipAssetStatus,
    ClipAssetSummary,
    ClipType,
    JobDetailResponse,
    JobStatus,
    JobSummary,
    VideoTaskSummary,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _allocate_drama_output_dir(
    output_root: Path,
    safe_drama_name: str,
    reserved_names: set[str] | None = None,
) -> tuple[str, Path]:
    """Allocate a non-destructive output directory for one drama run.

    A date-based output root is shared by repeated jobs.  Never reuse an
    existing drama directory because it contains clips and manifests from a
    previous run.  Keep the first run's name unchanged and suffix subsequent
    runs with ``_1``, ``_2``, ... .
    """
    reserved_names = reserved_names or set()
    index = 0
    while True:
        output_name = safe_drama_name if index == 0 else f"{safe_drama_name}_{index}"
        candidate = output_root / output_name
        if output_name not in reserved_names and not candidate.exists():
            return output_name, candidate
        index += 1


def _row_to_job_summary(row) -> JobSummary:
    return JobSummary(
        id=row["id"],
        folder_path=row["folder_path"],
        output_root=row["output_root"],
        status=JobStatus(row["status"]),
        total=row["total"],
        done=row["done"],
        failed=row["failed"],
        skipped=row["skipped"],
        user_name=row["user_name"] or "name",
        final_video_bitrate_kbps=int(row["final_video_bitrate_kbps"] or 4000),
        asr_language=row["asr_language"] if "asr_language" in row.keys() else "auto",
    )


async def create_job(
    folder_path: Path,
    scan_result: ScanResult,
    episode_range: int = 20,
    episode_start: int = 1,
    episode_end: int | None = None,
    episode_time_maps: dict[str, list[tuple[float, float, int]]] | None = None,
    concat_durations: dict[str, float] | None = None,
    user_name: str = "name",
    final_video_bitrate_kbps: int = 4000,
    output_dir: str | None = None,
    output_layout_mode: str = "date_flat",
    asr_language: str = "auto",
) -> JobDetailResponse:
    """
    创建新任务记录。
    v3.0: 每部剧创建一个 video_task，video_path 指向拼接后的视频。
    episode_time_maps: {drama_name: [(start_sec, end_sec, episode_number), ...]}
    concat_durations: {drama_name: duration_sec}
    output_dir: 用户自定义输出目录；为空则在源文件夹同级生成时间戳目录。
    """
    if episode_time_maps is None:
        episode_time_maps = {}
    if concat_durations is None:
        concat_durations = {}

    job_id = str(uuid.uuid4())
    output_root = build_output_root(
        folder_path,
        custom=output_dir,
        layout_mode=output_layout_mode,
        job_id=job_id,
    )
    now = _now()
    skipped_count = 0
    video_rows = []
    task_summaries = []
    total_tasks = len(scan_result.dramas)
    used_output_names: set[str] = set()

    from app.services.video_scan import is_duration_supported
    ep_start = max(1, int(episode_start or 1))
    requested_ep_end = int(episode_end or 0)
    fallback_range_end = max(ep_start, int(episode_range or ep_start))

    def _episode_end_for(drama: ScannedDrama) -> int:
        ep_end = len(drama.episodes) if requested_ep_end <= 0 else max(ep_start, requested_ep_end)
        if requested_ep_end <= 0 and episode_range:
            ep_end = max(ep_end, fallback_range_end)
        return ep_end

    for drama in scan_result.dramas:
        # 取前 N 集
        ep_end = _episode_end_for(drama)
        selected_episodes = drama.episodes[ep_start - 1 : ep_end]
        if not selected_episodes:
            skipped_count += 1
            continue

        drama_id = str(uuid.uuid4())
        await execute(
            """
            INSERT INTO dramas (id, job_id, name, folder_path, cover_image_path, synopsis, episode_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                drama_id,
                job_id,
                drama.name,
                str(drama.folder_path),
                str(drama.cover_image_path) if drama.cover_image_path else None,
                drama.synopsis,
                len(selected_episodes),
                now,
            ),
        )

        task_id = str(uuid.uuid4())
        # 拼接视频路径
        safe_drama_name = sanitize_stem(drama.name)
        safe_drama_name, output_dir = _allocate_drama_output_dir(
            output_root,
            safe_drama_name,
            used_output_names,
        )
        used_output_names.add(safe_drama_name)
        concat_path = output_dir / f"_concat_{safe_drama_name}.mp4"

        # episode_time_map
        time_map = episode_time_maps.get(drama.name, [])
        time_map_json = json.dumps(time_map, ensure_ascii=False)

        # 拼接视频时长
        duration = concat_durations.get(drama.name, 0.0)

        if duration > 0 and not is_duration_supported(duration):
            status = JobStatus.SKIPPED
            skipped_count += 1
        else:
            status = JobStatus.PENDING

        row = (
            task_id,
            job_id,
            str(concat_path),
            drama.name,  # video_stem 使用剧名
            str(output_dir),
            duration,
            status.value,
            0.0,
            None,
            0,
            now,
            now,
        )
        video_rows.append(row)
        task_summaries.append(VideoTaskSummary(
            id=task_id,
            job_id=job_id,
            video_path=str(concat_path),
            video_stem=drama.name,
            output_dir=str(output_dir),
            duration_sec=duration,
            status=status,
            progress=0.0,
        ))

    # 创建 job 记录
    await execute(
        """
        INSERT INTO jobs (
            id, folder_path, output_root, status, total, done, failed, skipped,
            summary_path, cancel_requested, user_name, final_video_bitrate_kbps,
            asr_language, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, 0, 0, ?, NULL, 0, ?, ?, ?, ?, ?)
        """,
        (
            job_id,
            str(folder_path),
            str(output_root),
            JobStatus.PENDING.value,
            total_tasks,
            skipped_count,
            user_name,
            int(final_video_bitrate_kbps),
            asr_language,
            now,
            now,
        ),
    )

    if video_rows:
        await executemany(
            """
            INSERT INTO video_tasks (
                id, job_id, video_path, video_stem, output_dir, duration_sec, status,
                progress, error, retry_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            video_rows,
        )

    # 更新 drama 关联字段和 episode_time_map
    task_idx = 0
    for drama in scan_result.dramas:
        ep_end = _episode_end_for(drama)
        selected_episodes = drama.episodes[ep_start - 1 : ep_end]
        if not selected_episodes:
            continue
        if task_idx >= len(task_summaries):
            break

        task_id = task_summaries[task_idx].id
        drama_row = await fetch_one(
            "SELECT id FROM dramas WHERE job_id = ? AND name = ?",
            (job_id, drama.name),
        )
        drama_id_val = drama_row["id"] if drama_row else None

        time_map = episode_time_maps.get(drama.name, [])
        time_map_json = json.dumps(time_map, ensure_ascii=False)

        await execute(
            """
            UPDATE video_tasks
            SET drama_id = ?, drama_name = ?, drama_synopsis = ?,
                drama_cover = ?, episode_number = ?, episode_time_map = ?
            WHERE id = ?
            """,
            (
                drama_id_val,
                drama.name,
                drama.synopsis,
                str(drama.cover_image_path) if drama.cover_image_path else "",
                len(selected_episodes),
                time_map_json,
                task_id,
            ),
        )
        task_idx += 1

    return JobDetailResponse(
        id=job_id,
        folder_path=str(folder_path),
        output_root=str(output_root),
        status=JobStatus.PENDING,
        total=total_tasks,
        done=0,
        failed=0,
        skipped=skipped_count,
        user_name=user_name,
        final_video_bitrate_kbps=int(final_video_bitrate_kbps),
        asr_language=asr_language,
        video_tasks=task_summaries,
    )


async def get_job(job_id: str) -> Optional[JobDetailResponse]:
    """获取任务详情（含所有子任务）。"""
    row = await fetch_one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    if not row:
        return None

    tasks = await fetch_all("SELECT * FROM video_tasks WHERE job_id = ? ORDER BY created_at ASC", (job_id,))
    task_summaries = [
        VideoTaskSummary(
            id=t["id"],
            job_id=t["job_id"],
            video_path=t["video_path"],
            video_stem=t["video_stem"],
            output_dir=t["output_dir"],
            duration_sec=t["duration_sec"],
            status=JobStatus(t["status"]),
            progress=t["progress"],
            error=t["error"],
        )
        for t in tasks
    ]
    summary = _row_to_job_summary(row)
    return JobDetailResponse(
        **summary.model_dump(),
        video_tasks=task_summaries,
        summary_path=row["summary_path"],
    )


async def update_job_status(
    job_id: str,
    *,
    status: Optional[JobStatus] = None,
    done: Optional[int] = None,
    failed: Optional[int] = None,
    skipped: Optional[int] = None,
    summary_path: Optional[str] = None,
) -> None:
    """更新任务状态和计数器。"""
    fields = []
    params = []
    if status is not None:
        fields.append("status = ?")
        params.append(status.value)
    if done is not None:
        fields.append("done = ?")
        params.append(done)
    if failed is not None:
        fields.append("failed = ?")
        params.append(failed)
    if skipped is not None:
        fields.append("skipped = ?")
        params.append(skipped)
    if summary_path is not None:
        fields.append("summary_path = ?")
        params.append(summary_path)
    fields.append("updated_at = ?")
    params.append(_now())
    params.append(job_id)
    await execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?", tuple(params))


async def update_video_task(
    task_id: str,
    *,
    status: Optional[JobStatus] = None,
    progress: Optional[float] = None,
    error: Optional[str] = None,
) -> None:
    """更新子任务状态。"""
    fields = []
    params = []
    if status is not None:
        fields.append("status = ?")
        params.append(status.value)
    if progress is not None:
        fields.append("progress = ?")
        params.append(progress)
    if error is not None:
        fields.append("error = ?")
        params.append(error)
    fields.append("updated_at = ?")
    params.append(_now())
    params.append(task_id)
    await execute(f"UPDATE video_tasks SET {', '.join(fields)} WHERE id = ?", tuple(params))


async def increment_job_counters(job_id: str, *, done: int = 0, failed: int = 0, skipped: int = 0) -> None:
    """增加任务的完成/失败/跳过计数。"""
    await execute(
        """
        UPDATE jobs
        SET done = done + ?, failed = failed + ?, skipped = skipped + ?, updated_at = ?
        WHERE id = ?
        """,
        (done, failed, skipped, _now(), job_id),
    )


async def request_cancel(job_id: str) -> bool:
    """请求取消任务（仅当任务未完成时）。"""
    row = await fetch_one("SELECT status FROM jobs WHERE id = ?", (job_id,))
    if not row:
        return False
    if row["status"] in {JobStatus.DONE.value, JobStatus.CANCELLED.value}:
        return False
    await execute(
        "UPDATE jobs SET cancel_requested = 1, status = ?, updated_at = ? WHERE id = ?",
        (JobStatus.CANCELLED.value, _now(), job_id),
    )
    return True


async def is_cancel_requested(job_id: str) -> bool:
    """检查任务是否已被请求取消。"""
    row = await fetch_one("SELECT cancel_requested FROM jobs WHERE id = ?", (job_id,))
    return bool(row and row["cancel_requested"])


async def get_pending_video_tasks(job_id: str) -> list:
    """获取任务中待处理（PENDING 或 RUNNING）的子任务。"""
    return await fetch_all(
        """
        SELECT * FROM video_tasks
        WHERE job_id = ? AND status IN (?, ?)
        ORDER BY created_at ASC
        """,
        (job_id, JobStatus.PENDING.value, JobStatus.RUNNING.value),
    )


async def get_job_counters(job_id: str) -> tuple[int, int, int, int]:
    """获取任务的计数 (done, failed, skipped, total)。"""
    row = await fetch_one("SELECT done, failed, skipped, total FROM jobs WHERE id = ?", (job_id,))
    if not row:
        return (0, 0, 0, 0)
    return (row["done"], row["failed"], row["skipped"], row["total"])


async def insert_highlight(
    *,
    highlight_id: str,
    video_task_id: str,
    start: float,
    end: float,
    score: float,
    rank: int,
    narrative_role: str,
    narrative_title: str,
    rationale: str,
    output_filename: str,
    output_path: str,
) -> None:
    """插入高光记录。"""
    await execute(
        """
        INSERT INTO highlights (
            id, video_task_id, start_sec, end_sec, score, rank,
            narrative_role, narrative_title, rationale, output_filename, output_path
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            highlight_id,
            video_task_id,
            start,
            end,
            score,
            rank,
            narrative_role,
            narrative_title,
            rationale,
            output_filename,
            output_path,
        ),
    )


# ============================================================
# clip_assets 操作
# ============================================================

async def insert_clip_asset(
    *,
    video_task_id: str,
    clip_type: str,
    hook_type: str = "",
    has_subtitle: bool = False,
    cover_path: str = "",
    output_path: str,
    score: float = 0.0,
    status: str = "draft",
) -> str:
    """插入切片素材记录，返回 ID。"""
    clip_id = str(uuid.uuid4())
    await execute(
        """
        INSERT INTO clip_assets (
            id, video_task_id, clip_type, hook_type, has_subtitle,
            dedup_variant, title_text, desc_text, hook_phrase,
            cover_path, output_path, score, status, created_at
        ) VALUES (?, ?, ?, ?, ?, 0, '', '', '', ?, ?, ?, ?, ?)
        """,
        (
            clip_id,
            video_task_id,
            clip_type,
            hook_type,
            int(has_subtitle),
            cover_path,
            output_path,
            score,
            status,
            _now(),
        ),
    )
    return clip_id


async def get_clip_assets_by_job(job_id: str) -> list[ClipAssetSummary]:
    """获取任务的所有切片素材。"""
    rows = await fetch_all(
        """
        SELECT ca.* FROM clip_assets ca
        JOIN video_tasks vt ON ca.video_task_id = vt.id
        WHERE vt.job_id = ?
        ORDER BY ca.created_at ASC
        """,
        (job_id,),
    )
    result = []
    for row in rows:
        hook_type_val = row["hook_type"] if row["hook_type"] else None
        result.append(ClipAssetSummary(
            id=row["id"],
            video_task_id=row["video_task_id"],
            clip_type=ClipType(row["clip_type"]),
            hook_type=hook_type_val,
            has_subtitle=bool(row["has_subtitle"]),
            cover_path=row["cover_path"] or "",
            output_path=row["output_path"],
            score=row["score"],
            status=ClipAssetStatus(row["status"]),
        ))
    return result


async def update_clip_status(clip_id: str, status: str) -> None:
    """更新切片素材的审批状态。"""
    await execute(
        "UPDATE clip_assets SET status = ? WHERE id = ?",
        (status, clip_id),
    )
