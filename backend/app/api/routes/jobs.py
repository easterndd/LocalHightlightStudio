"""
任务管理的 REST API（创建、查询、取消、扫描预览、切片审批）。
v3.0: 拼接优先架构，新的 CreateJobRequest 参数。
"""
from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException

from app.media.ffmpeg_utils import ffmpeg_available, ffmpeg_missing_message
from app.services.config_service import get_app_config
from app.services.job_repository import (
    create_job,
    get_clip_assets_by_job,
    get_job,
    request_cancel,
    update_clip_status,
)
from app.services.queue import job_queue
from app.services.video_scan import (
    assert_valid_job_folder,
    probe_duration_sec,
    scan_drama_folder,
    ScannedDrama,
)
from shared.protocol.schemas import (
    CancelJobResponse,
    ClipAssetActionResponse,
    ClipAssetStatus,
    CreateJobRequest,
    CreateJobResponse,
    DramaPreview,
    JobDetailResponse,
    JobStatus,
    ScanPreviewRequest,
    ScanPreviewResponse,
)

router = APIRouter(prefix="/jobs", tags=["jobs"])


# 文件名非法字符（Windows + POSIX 共同的）
_USER_NAME_INVALID_RE = re.compile(r'[\\/:*?"<>|]')


def _sanitize_user_name(raw: str | None) -> str:
    """清洗用户填入的 name：去除文件名非法字符，trim，截断到 32 字，空回退 'name'。"""
    if not raw:
        return "name"
    cleaned = _USER_NAME_INVALID_RE.sub("_", str(raw)).strip()
    if not cleaned:
        return "name"
    return cleaned[:32]


def _payload_extra(payload: CreateJobRequest, key: str, default=None):
    return (getattr(payload, "model_extra", None) or {}).get(key, default)


@router.post("/scan", response_model=ScanPreviewResponse)
async def scan_folder_endpoint(payload: ScanPreviewRequest) -> ScanPreviewResponse:
    """
    扫描文件夹，返回识别到的剧集列表（不创建任务）。
    """
    folder_path = Path(payload.folder_path)

    try:
        assert_valid_job_folder(folder_path)
        scan_result = scan_drama_folder(folder_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    dramas = []
    for drama in scan_result.dramas:
        dramas.append(DramaPreview(
            name=drama.name,
            folder_path=str(drama.folder_path),
            cover_image_path=str(drama.cover_image_path) if drama.cover_image_path else None,
            synopsis=drama.synopsis[:200] if drama.synopsis else "",
            episode_count=len(drama.episodes),
            episodes=[v.path.name for v in drama.episodes],
        ))

    return ScanPreviewResponse(
        dramas=dramas,
        total_episodes=scan_result.total_episodes,
        total_videos=scan_result.total_videos,
    )


@router.post("", response_model=CreateJobResponse)
async def create_job_endpoint(payload: CreateJobRequest) -> CreateJobResponse:
    """
    创建新任务：扫描文件夹、拼接前 N 集、生成任务并推入队列。
    v3.0: 拼接优先架构。
    """
    config = await get_app_config()
    if config.pipeline_mode == "ai" and not ffmpeg_available():
        raise HTTPException(status_code=400, detail=ffmpeg_missing_message())

    folder_path = Path(payload.folder_path)

    try:
        assert_valid_job_folder(folder_path)
        scan_result = scan_drama_folder(folder_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not scan_result.dramas or scan_result.total_videos == 0:
        raise HTTPException(status_code=400, detail="No supported video files found in folder")

    # 更新配置参数
    config_updates = {}
    # episode_range：前端未传（默认20）时用 config 中加工配置面板设置的值
    episode_range = payload.episode_range
    if episode_range == 20 and getattr(config, "episode_range", None):
        episode_range = config.episode_range
    a = max(0, min(int(payload.clip_count_a), 50))
    b = max(0, min(int(payload.clip_count_b), 50))
    c = max(0, min(int(payload.clip_count_c), 50))
    # 总和裁剪到 50（c→b→a 顺序，与 config_service._clamp_abc 保持一致）
    over = a + b + c - 50
    if over > 0:
        cut_c = min(c, over); c -= cut_c; over -= cut_c
        if over > 0:
            cut_b = min(b, over); b -= cut_b; over -= cut_b
        if over > 0:
            cut_a = min(a, over); a -= cut_a
    if a + b + c == 0:
        a = 1

    if episode_range != config.episode_range:
        config_updates["episode_range"] = max(1, min(episode_range, 50))
    episode_start = int(_payload_extra(payload, "episode_start", getattr(config, "episode_start", 1)) or 1)
    episode_end = int(_payload_extra(payload, "episode_end", getattr(config, "episode_end", episode_range)) or episode_range)
    episode_start = max(1, min(episode_start, 50))
    episode_end = max(episode_start, min(episode_end, 50))
    if episode_start != getattr(config, "episode_start", 1):
        config_updates["episode_start"] = episode_start
    if episode_end != getattr(config, "episode_end", 15):
        config_updates["episode_end"] = episode_end
    if a != config.clip_count_a:
        config_updates["clip_count_a"] = a
    if b != config.clip_count_b:
        config_updates["clip_count_b"] = b
    if c != config.clip_count_c:
        config_updates["clip_count_c"] = c
    # H 同步（含随机标志）
    fec = max(0, min(int(payload.first_episode_clips), a + b + c))
    if fec != config.first_episode_clips:
        config_updates["first_episode_clips"] = fec
    if bool(payload.first_episode_random) != bool(config.first_episode_random):
        config_updates["first_episode_random"] = bool(payload.first_episode_random)
    for key in (
        "watermark_enabled",
        "watermark_template_id",
        "watermark_template_path",
        "highlight_mode",
        "output_resolution_mode",
        "output_resolution_preset",
        "output_width",
        "output_height",
    ):
        value = _payload_extra(payload, key, None)
        if value is not None and value != getattr(config, key, None):
            config_updates[key] = value

    if config_updates:
        from app.services.config_service import update_app_config
        config = config.model_copy(update=config_updates)
        await update_app_config(config)

    # 创建任务记录（拼接在后台 worker 内执行，避免多集重编码阻塞请求导致超时）
    # user_name：前端未传（默认 name）时用 config 中加工配置面板设置的值
    raw_name = payload.user_name
    if (not raw_name or raw_name == "name") and getattr(config, "user_name", None):
        raw_name = config.user_name
    user_name = _sanitize_user_name(raw_name)
    # 输出目录：优先请求参数，其次用 config 中保存的（前端加工配置面板设置），都空则默认时间戳目录
    output_dir = payload.output_dir or getattr(config, "output_dir", None)
    job = await create_job(
        folder_path,
        scan_result,
        episode_range=episode_range,
        episode_start=episode_start,
        episode_end=episode_end,
        user_name=user_name,
        output_dir=output_dir,
    )
    await job_queue.enqueue(job.id)

    return CreateJobResponse(job_id=job.id, total=job.total, skipped=job.skipped)


@router.get("/{job_id}", response_model=JobDetailResponse)
async def get_job_endpoint(job_id: str) -> JobDetailResponse:
    """获取任务详情（含所有视频子任务）。"""
    job = await get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.post("/{job_id}/cancel", response_model=CancelJobResponse)
async def cancel_job_endpoint(job_id: str) -> CancelJobResponse:
    """请求取消任务（仅当任务未完成时）。"""
    job = await get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    cancelled = await request_cancel(job_id)
    if not cancelled:
        raise HTTPException(status_code=409, detail="Job cannot be cancelled")
    return CancelJobResponse(job_id=job_id, status=JobStatus.CANCELLED)


@router.get("/{job_id}/clips")
async def get_job_clips_endpoint(job_id: str):
    """获取任务的所有切片素材。"""
    job = await get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    clips = await get_clip_assets_by_job(job_id)
    return clips


@router.put("/clips/{clip_id}/approve", response_model=ClipAssetActionResponse)
async def approve_clip_endpoint(clip_id: str) -> ClipAssetActionResponse:
    """审批通过切片。"""
    await update_clip_status(clip_id, ClipAssetStatus.APPROVED.value)
    return ClipAssetActionResponse(clip_id=clip_id, status=ClipAssetStatus.APPROVED)


@router.put("/clips/{clip_id}/reject", response_model=ClipAssetActionResponse)
async def reject_clip_endpoint(clip_id: str) -> ClipAssetActionResponse:
    """驳回切片。"""
    await update_clip_status(clip_id, ClipAssetStatus.REJECTED.value)
    return ClipAssetActionResponse(clip_id=clip_id, status=ClipAssetStatus.REJECTED)
