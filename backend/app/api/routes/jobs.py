"""
任务管理的 REST API（创建、查询、取消、扫描预览、切片审批）。
v3.0: 拼接优先架构，新的 CreateJobRequest 参数。
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException

from app.media.ffmpeg_utils import ffmpeg_available, ffmpeg_missing_message
from app.media.narrative_naming import sanitize_user_name
from app.media.output_resolution import parse_output_resolution
from app.media.watermark_template import load_template_data, select_template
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


def _read_json_file(path: str | Path | None) -> dict:
    if not path:
        return {}
    json_path = Path(path)
    if not json_path.is_file():
        return {}
    try:
        return json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _load_job_summary(job: JobDetailResponse) -> dict:
    summary = _read_json_file(job.summary_path)
    if summary:
        return summary
    if not job.output_root:
        return {}
    root = Path(job.output_root)
    summary = _read_json_file(root / "job_summary.json")
    if summary:
        return summary
    candidates = sorted(root.glob("job_summary_*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    return _read_json_file(candidates[0]) if candidates else {}


def _load_task_manifest(task_output_dir: str) -> dict:
    return _read_json_file(Path(task_output_dir) / "manifest.json")


def _manifest_results_by_output(outputs: list[dict]) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for output in outputs:
        manifest = _read_json_file(output.get("manifest_path") or "")
        for item in manifest.get("clip_results") or []:
            output_path = str(item.get("output_path") or "")
            if output_path:
                result[output_path] = item
                result[Path(output_path).name] = item
    return result


def _summary_metrics(summary: dict) -> dict[str, int]:
    planned = int(summary.get("planned_clips") or 0)
    rendered = int(summary.get("rendered_clips") or 0)
    return {
        "planned_clips": planned,
        "rendered_clips": rendered,
        "failed_clips": int(summary.get("failed_clips") or 0),
        "shortfall_clips": int(
            summary.get("shortfall_clips") or max(planned - rendered, 0)
        ),
    }


def _sanitize_user_name(raw: str | None) -> str:
    """Backward-compatible wrapper around the shared delivery-name sanitizer."""
    return sanitize_user_name(raw)


def _payload_extra(payload: CreateJobRequest, key: str, default=None):
    return (getattr(payload, "model_extra", None) or {}).get(key, default)


def _payload_value(payload: CreateJobRequest, key: str, default=None):
    if hasattr(payload, key):
        value = getattr(payload, key)
        return default if value is None else value
    return _payload_extra(payload, key, default)


def _validate_external_ending_config(config) -> None:
    mode = (getattr(config, "highlight_mode", "") or "").strip()
    if mode not in {"keep_source_tail_append_ending", "trim_source_tail_append_ending"}:
        return
    ending_folder = str(getattr(config, "ending_folder", "") or "").strip()
    if not ending_folder:
        raise HTTPException(status_code=400, detail="当前高光处理模式需要选择外部片尾文件夹")
    folder = Path(ending_folder)
    if not folder.is_dir():
        raise HTTPException(status_code=400, detail=f"外部片尾文件夹不存在: {ending_folder}")
    video_exts = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v"}
    if not any(path.is_file() and path.suffix.lower() in video_exts for path in folder.iterdir()):
        raise HTTPException(status_code=400, detail=f"外部片尾文件夹内没有支持的视频文件: {ending_folder}")


def _validate_output_dir_writable(output_dir: str | None) -> None:
    if not output_dir:
        return
    path = Path(output_dir)
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".lhs_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"输出目录不可写: {output_dir}") from exc


def _validate_watermark_config(config) -> None:
    if not bool(getattr(config, "watermark_enabled", False)):
        return
    template_path = str(getattr(config, "watermark_template_path", "") or "").strip()
    template_id = str(getattr(config, "watermark_template_id", "") or "").strip()
    if not template_path:
        raise HTTPException(status_code=400, detail="已启用水印，但未选择水印模板文件")
    if not Path(template_path).is_file():
        raise HTTPException(status_code=400, detail=f"水印模板文件不存在: {template_path}")
    try:
        data = load_template_data(template_path)
        # This is a configuration-time check, not a render-time template
        # selection.  Passing a fixed portrait canvas here made
        # ``select_template`` deliberately fall back from a selected
        # landscape template to the portrait default, then incorrectly report
        # that the landscape template did not exist.  The render path selects
        # an orientation using the real output video's dimensions.
        selected = select_template(data, template_id or None)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"水印模板无法读取: {template_path}") from exc
    if template_id and selected.get("id") != template_id:
        raise HTTPException(status_code=400, detail=f"水印模板不存在: {template_id}")


def _validate_output_resolution_config(config) -> None:
    mode = (getattr(config, "output_resolution_mode", "source") or "source").strip().lower()
    if mode in {"", "source", "auto", "none"}:
        return
    try:
        if mode == "custom":
            width = int(getattr(config, "output_width", 0) or 0)
            height = int(getattr(config, "output_height", 0) or 0)
            parse_output_resolution(f"{width}x{height}")
        else:
            preset = getattr(config, "output_resolution_preset", "portrait_720p") or "portrait_720p"
            parse_output_resolution(preset)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"输出分辨率配置无效: {exc}") from exc


def _validate_final_video_bitrate(value: int) -> int:
    bitrate = int(value or 0)
    if not 800 <= bitrate <= 50000:
        raise HTTPException(
            status_code=400,
            detail="最终视频码率必须在 800-50000 kbps 之间",
        )
    return bitrate


def _validate_create_job_config(config, output_dir: str | None) -> None:
    _validate_external_ending_config(config)
    _validate_output_dir_writable(output_dir)
    _validate_watermark_config(config)
    _validate_output_resolution_config(config)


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

    if episode_range > 0 and episode_range != config.episode_range:
        config_updates["episode_range"] = max(1, min(episode_range, 50))
    episode_start = int(_payload_value(payload, "episode_start", getattr(config, "episode_start", 1)) or 1)
    episode_end = int(_payload_value(payload, "episode_end", getattr(config, "episode_end", 0)) or 0)
    episode_start = max(1, min(episode_start, 50))
    episode_end = 0 if episode_end <= 0 else max(episode_start, min(episode_end, 50))
    if episode_start != getattr(config, "episode_start", 1):
        config_updates["episode_start"] = episode_start
    if episode_end != getattr(config, "episode_end", 0):
        config_updates["episode_end"] = episode_end
    duration_min = max(0.1, min(float(_payload_value(payload, "duration_min", getattr(config, "duration_min", 2.0)) or 2.0), 60.0))
    duration_max = max(duration_min + 0.1, min(float(_payload_value(payload, "duration_max", getattr(config, "duration_max", 14.0)) or 14.0), 120.0))
    output_number = max(1, min(int(_payload_value(payload, "output_number", a + b + c) or (a + b + c)), 50))
    final_video_bitrate_kbps = _validate_final_video_bitrate(
        int(
            _payload_value(
                payload,
                "final_video_bitrate_kbps",
                getattr(config, "final_video_bitrate_kbps", 4000),
            )
            or 0
        )
    )
    if a + b + c != output_number:
        a = max(0, min(50, round(output_number * 0.30)))
        b = max(0, min(50, round(output_number * 0.50)))
        c = max(0, output_number - a - b)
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
    if duration_min != getattr(config, "duration_min", 2.0):
        config_updates["duration_min"] = duration_min
    if duration_max != getattr(config, "duration_max", 14.0):
        config_updates["duration_max"] = duration_max
    if output_number != getattr(config, "output_number", 30):
        config_updates["output_number"] = output_number
    for key in (
        "watermark_enabled",
        "watermark_template_id",
        "watermark_template_path",
        "highlight_mode",
        "ending_folder",
        "convert_to_portrait",
        "blur_strength",
        "output_resolution_mode",
        "output_resolution_preset",
        "output_width",
        "output_height",
        "output_layout_mode",
        "cleanup_intermediate_files",
        "keep_concat_cache",
        "keep_source_tail_cache",
        "keep_watermark_cache",
        "deepseek_api_key",
        "deepseek_base_url",
        "deepseek_model",
        "video_bitrate_min_kbps",
        "video_bitrate_target_kbps",
        "video_bitrate_max_kbps",
        "final_video_bitrate_kbps",
    ):
        value = _payload_value(payload, key, None)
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
    output_layout_mode = payload.output_layout_mode or getattr(config, "output_layout_mode", "date_flat")
    _validate_create_job_config(config, output_dir)
    job = await create_job(
        folder_path,
        scan_result,
        episode_range=episode_range,
        episode_start=episode_start,
        episode_end=episode_end,
        user_name=user_name,
        final_video_bitrate_kbps=final_video_bitrate_kbps,
        output_dir=output_dir,
        output_layout_mode=output_layout_mode,
        asr_language=payload.asr_language or config.asr_language,
    )
    await job_queue.enqueue(job.id)

    return CreateJobResponse(job_id=job.id, total=job.total, skipped=job.skipped, output_root=job.output_root)


@router.get("/{job_id}", response_model=JobDetailResponse)
async def get_job_endpoint(job_id: str) -> JobDetailResponse:
    """获取任务详情（含所有视频子任务）。"""
    job = await get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    summary = _load_job_summary(job)
    outputs = summary.get("outputs") or []
    final_status = None
    if summary.get("final_status"):
        try:
            final_status = JobStatus(summary["final_status"])
        except ValueError:
            final_status = None
    return job.model_copy(
        update={
            "summary": summary or None,
            "outputs": outputs,
            "output_metrics": _summary_metrics(summary),
            "final_status": final_status,
            "summary_path": job.summary_path or str(Path(job.output_root) / "job_summary.json"),
        }
    )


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

    summary = _load_job_summary(job)
    outputs = summary.get("outputs") or []
    manifest_result_index = _manifest_results_by_output(outputs)
    clip_results: list[dict] = []
    clip_failures: list[dict] = []
    output_warnings: list[dict] = []

    if not outputs:
        for task in job.video_tasks:
            manifest = _load_task_manifest(task.output_dir)
            if not manifest:
                continue
            outputs.append(
                {
                    "drama_name": manifest.get("drama_name") or task.video_stem,
                    "output_dir": task.output_dir,
                    "manifest_path": str(Path(task.output_dir) / "manifest.json"),
                    "planned_clip_count": int(manifest.get("planned_clip_count") or 0),
                    "rendered_clip_count": int(manifest.get("rendered_clip_count") or 0),
                    "failed_clip_count": int(manifest.get("failed_clip_count") or 0),
                    "output_shortfall_count": int(manifest.get("output_shortfall_count") or 0),
                    "output_shortfall_reason": str(manifest.get("output_shortfall_reason") or ""),
                    "clip_failures": manifest.get("clip_failures") or [],
                    "output_warnings": manifest.get("output_warnings") or [],
                }
            )
            for item in manifest.get("clip_results") or []:
                output_path = str(item.get("output_path") or "")
                if output_path:
                    manifest_result_index[output_path] = item
                    manifest_result_index[Path(output_path).name] = item

    for output in outputs:
        manifest = _read_json_file(output.get("manifest_path") or "")
        clip_results.extend(manifest.get("clip_results") or [])
        clip_failures.extend(manifest.get("clip_failures") or output.get("clip_failures") or [])
        output_warnings.extend(manifest.get("output_warnings") or output.get("output_warnings") or [])

    clips = await get_clip_assets_by_job(job_id)
    enriched_clips = []
    for clip in clips:
        item = clip.model_dump()
        output_path = str(item.get("output_path") or "")
        postprocess = manifest_result_index.get(output_path) or manifest_result_index.get(Path(output_path).name) or {}
        item["postprocess"] = postprocess
        item["watermark_status"] = postprocess.get("watermark_status", "")
        item["tail_mode"] = postprocess.get("tail_mode", "")
        item["source_tail_status"] = postprocess.get("source_tail_status", "")
        item["external_ending_status"] = postprocess.get("external_ending_status", "")
        item["resolution_status"] = postprocess.get("resolution_status", "")
        enriched_clips.append(item)

    return {
        "job_id": job_id,
        "summary": summary or None,
        "output_metrics": _summary_metrics(summary),
        "outputs": outputs,
        "clips": enriched_clips,
        "clip_results": clip_results,
        "clip_failures": clip_failures,
        "output_warnings": output_warnings,
    }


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
