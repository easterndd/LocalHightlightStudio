"""Docstring."""
from __future__ import annotations

import json
import asyncio
import uuid
import shutil
import time
from app.providers.sensevoice import asr_job_language, asr_gpu_session
from datetime import datetime, timezone
from collections import Counter
from pathlib import Path

from app.core.database import execute, fetch_one
from app.core.logging import get_logger
from app.media.ffmpeg_utils import concat_progress_callback, probe_video, smart_concat
from app.media.media_probe import probe_media_info
from app.media.source_tail_assets import (
    BOUNDARY_STATUS_FALLBACK_FIXED_DURATION,
    generate_source_tail_assets,
)
from app.media.tail_boundary_fusion import detect_tail_boundary
from app.media.tail_service import SOURCE_TAIL_MODES
from app.media.bitrate_policy import set_active_bitrate_profile
from app.media import config as media_config
from app.media.gpu_accel import gpu_encode_requested
from app.pipeline.emitter import PipelineEmitter
from app.pipeline.graph import build_video_graph
from app.pipeline.messages import format_error, format_mode_notice, stage_index, stage_message
from app.pipeline.nodes import JobCancelledError
from app.pipeline.performance import get_sampling_profile
from app.pipeline.types import PipelineRuntime
from app.services.config_service import get_app_config
from app.services.artifact_cleanup import ArtifactCleanupPolicy, cleanup_job_artifacts
from app.services.temp_workspace import (
    create_task_temp_dir,
    safe_remove_tree,
    safe_remove_empty_temp_root,
    atomic_write_json,
)
from app.services.video_scan import ScanResult, build_output_root, probe_duration_sec, scan_drama_folder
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
from shared.protocol.schemas import (
    JobStatus,
    PipelineStage,
    WsJobCompleteEvent,
    WsJobStartedEvent,
    WsNoticeEvent,
    WsVideoDoneEvent,
    WsVideoFailedEvent,
    WsVideoProgressEvent,
)

logger = get_logger(__name__)


def _episode_map_duration(time_map: list[tuple[float, float, int]] | list[list]) -> float:
    """Return the trusted concat timeline duration derived from episode probes."""
    duration = 0.0
    for item in time_map or []:
        try:
            duration = max(duration, float(item[1]))
        except (IndexError, TypeError, ValueError):
            continue
    return duration


def _guard_concat_duration_metadata(
    probed_duration: float,
    time_map: list[tuple[float, float, int]] | list[list],
    *,
    drama: str,
) -> float:
    expected_duration = _episode_map_duration(time_map)
    if expected_duration <= 0.0:
        return max(float(probed_duration or 0.0), 0.0)
    if probed_duration <= 0.0:
        logger.warning(
            "concat_duration_probe_empty_using_episode_map",
            drama=drama,
            expected_duration=round(expected_duration, 3),
        )
        return expected_duration
    if probed_duration > expected_duration + 60.0 and probed_duration > expected_duration * 1.25:
        logger.warning(
            "concat_duration_metadata_mismatch_using_episode_map",
            drama=drama,
            probed_duration=round(probed_duration, 3),
            expected_duration=round(expected_duration, 3),
        )
        return expected_duration
    return probed_duration


def _remove_jobs_workspace(output_root: Path, job_id: str) -> dict:
    """Remove only the job metadata workspace below the current output root."""
    root = Path(output_root).resolve()
    jobs_root = (root / "_jobs").resolve()
    job_dir = (jobs_root / str(job_id)).resolve()
    if jobs_root.parent != root or job_dir.parent != jobs_root:
        return {"removed": False, "error": "unsafe jobs path"}
    try:
        if job_dir.exists():
            shutil.rmtree(job_dir)
        if jobs_root.exists() and not any(jobs_root.iterdir()):
            jobs_root.rmdir()
        return {"removed": True, "path": str(job_dir)}
    except Exception as exc:
        return {"removed": False, "path": str(job_dir), "error": str(exc)}


def _safe_task_temp_dir(video_path: str | None) -> Path | None:
    """Return only the exact ``_highlight_temp/<job>`` parent for cleanup."""
    if not video_path:
        return None
    path = Path(video_path)
    # Expected artifact: .../_highlight_temp/<job-id>/concat/<file>.mp4
    if path.parent.name != "concat":
        return None
    task_dir = path.parent.parent
    if task_dir.parent.name != "_highlight_temp":
        return None
    return task_dir


def _safe_temp_root(video_path: str | None) -> Path | None:
    task_dir = _safe_task_temp_dir(video_path)
    return task_dir.parent if task_dir else None


def _job_temp_roots(job) -> set[Path]:
    """Return drama-level temp roots owned by this job."""
    if not job or not getattr(job, "folder_path", ""):
        return set()
    folder = Path(job.folder_path).resolve()
    roots: set[Path] = set()
    for task in getattr(job, "video_tasks", []):
        video_stem = str(getattr(task, "video_stem", "") or "")
        if video_stem:
            roots.add(folder / video_stem / "_highlight_temp")
            if folder.name == video_stem:
                roots.add(folder / "_highlight_temp")
        persisted_root = _safe_temp_root(getattr(task, "video_path", None))
        if persisted_root is not None:
            roots.add(persisted_root)
    return {
        root for root in (candidate.resolve() for candidate in roots)
        if root.name == "_highlight_temp" and root.parent.is_dir()
        and folder in (root.parent, root.parent.parent)
    }


def _remove_job_temp_roots(job, job_id: str | None = None) -> None:
    """Remove this job's task workspaces, even when task rows are stale.

    ``video_tasks.video_path`` starts with a legacy output path and is not a
    reliable source of the disposable workspace after a restart.  The
    workspace is owned by the source drama folder and the job id, so derive
    that path from the job record as a recovery-safe fallback.
    """
    for temp_root in _job_temp_roots(job):
        if job_id:
            temp_dir = temp_root / str(job_id)
            if temp_dir.resolve().parent == temp_root:
                removed, error = safe_remove_tree(temp_dir)
                if not removed and error:
                    logger.warning("highlight_temp_cleanup_failed", path=str(temp_dir), error=error)
        removed, error = safe_remove_empty_temp_root(temp_root)
        if not removed and error != "temp root is not empty":
            logger.warning("highlight_temp_root_cleanup_failed", path=str(temp_root), error=error)

# 缂傚倸鍊搁崐鎼佸磹閹间礁纾圭憸鐗堝笚閸嬪鏌ｉ幇顔煎妺闁稿骸锕﹂幉鍛婃償閿濆洨鐓撴繝銏ｅ煐閸旀洟鎮為崹顐犱簻闁瑰搫妫楁禍楣冩⒑鐎圭媭鍤欓梺甯秮瀹曡銈ｉ崘鈺傚劒濡炪倖鍔戦崐銈吤洪鐐粹拻濞达絿鎳撻婊呯磼鐎ｎ偄鐏撮柟宕囧枛椤㈡盯鎮欓懠顒傚幀闂傚鍋勫ú锕€煤閹存績鏌︽い蹇撶墛閻撳啰鎲稿鍫濈婵﹩鍓﹂崵妤呮煕閺囥劌浜介柛姘儔閺屾盯濡烽敐鍛瀴濠?
_video_graph = build_video_graph()


def _cleanup_task_intermediates(task, config, temp_dir: Path | None = None) -> dict:
    """Remove task-local intermediate media after success, failure, or cancel.

    Metadata and final mp4 files are retained. `_concat_*.mp4` is removed by
    default unless the user explicitly enables keep_concat_cache.
    """
    result = cleanup_job_artifacts(
        Path(task.output_dir),
        ArtifactCleanupPolicy(
            cleanup_intermediate_files=bool(getattr(config, "cleanup_intermediate_files", True)),
            keep_concat_cache=bool(getattr(config, "keep_concat_cache", False)),
            keep_source_tail_cache=bool(getattr(config, "keep_source_tail_cache", False)),
            keep_watermark_cache=bool(getattr(config, "keep_watermark_cache", False)),
            keep_generated_metadata=True,
            keep_job_summary=True,
        ),
    )
    if result.get("removed"):
        logger.info(
            "concat_cleanup_done",
            task_id=getattr(task, "id", ""),
            removed_count=len(result["removed"]),
            removed_mb=result.get("removed_mb", 0),
        )
    for warning in result.get("warnings", []):
        logger.warning("concat_cleanup_failed", task_id=getattr(task, "id", ""), **warning)
    if temp_dir:
        ok, error = safe_remove_tree(temp_dir)
        result["temp_removed"] = ok
        if not ok:
            result.setdefault("warnings", []).append({"path": str(temp_dir), "error": error})
    return result


async def _run_with_progress_heartbeat(job_id: str, video_stem: str, stage: PipelineStage, message: str, awaitable, interval: float = 5.0):
    """Docstring."""
    task = asyncio.create_task(awaitable)
    try:
        await ws_hub.broadcast(job_id, WsNoticeEvent(
            job_id=job_id, message=message, level="info", code=f"stage.{stage.value}.start",
        ))
        return await task
    finally:
        if not task.done():
            task.cancel()


async def _with_asr_language(language: str, awaitable):
    token = asr_job_language.set(language)
    try:
        return await awaitable
    finally:
        asr_job_language.reset(token)


def _fallback_unresolved_tail_boundary(detection: dict, episode_path: Path) -> dict:
    """Convert an inconclusive tail-boundary probe into a safe body fallback.

    A boundary detector can be inconclusive because an optional model or its
    short tail probe is unavailable.  That must not abort an otherwise
    playable drama.  Keep the whole source as body material here; C/A mode
    later creates its conservative fixed-duration source tail from the
    concatenated timeline before a clip is rendered.

    A source that cannot be probed as playable is deliberately *not* hidden by
    this fallback: concatenating or extracting a tail from it is unsafe.
    """
    info = probe_media_info(str(episode_path))
    duration = float(info.get("duration") or 0.0)
    if not info.get("has_video") or duration < 3.0:
        raise RuntimeError(
            "片尾边界无法确认且源视频不可用于保守兜底: "
            f"{episode_path} (has_video={bool(info.get('has_video'))}, "
            f"duration={duration:.3f}s)"
        )

    fallback = dict(detection)
    reason = str(detection.get("reason") or "unknown")
    fallbacks = list(detection.get("fallbacks") or [])
    fallbacks.append(
        {
            "type": "unresolved_boundary_fixed_duration_source_tail",
            "reason": reason,
            "tail_seconds": 5.5,
        }
    )
    fallback.update(
        {
            "source": str(episode_path),
            "boundary_status": BOUNDARY_STATUS_FALLBACK_FIXED_DURATION,
            "body_end_local_seconds": round(duration, 3),
            "tail_asset_start_local_seconds": round(duration, 3),
            "tail_visual_start_local_seconds": round(duration, 3),
            "tail_end_local_seconds": round(duration, 3),
            "has_tail_ending": False,
            "tail_type": "",
            "confidence": 0.0,
            "reason": f"unresolved_boundary_fallback:{reason}",
            "fallbacks": fallbacks,
        }
    )
    return fallback


async def ensure_concat(task, job, config) -> tuple[float, list[tuple[float, float, int]], list[dict]]:
    """Prepare or reuse the concat video for a drama task."""
    concat_path = Path(task.video_path)
    ep_start = max(1, getattr(config, "episode_start", 1) or 1)
    ep_end = int(getattr(config, "episode_end", 0) or 0)
    if not getattr(config, "episode_start", None) and not getattr(config, "episode_end", None):
        ep_start = 1
        ep_end = max(1, config.episode_range)

    async def _persist(duration: float, time_map: list[tuple[float, float, int]]) -> None:
        await execute(
            "UPDATE video_tasks SET duration_sec = ?, episode_time_map = ?, updated_at = ? WHERE id = ?",
            (duration, json.dumps(time_map, ensure_ascii=False), datetime.now(timezone.utc).isoformat(), task.id),
        )

    scan_result = scan_drama_folder(Path(job.folder_path))
    drama = next((d for d in scan_result.dramas if d.name == task.video_stem), None)
    if not drama or not drama.episodes:
        raise RuntimeError(f"未找到剧集或剧集为空: {task.video_stem}")

    all_eps = drama.episodes
    ep_end = len(all_eps) if ep_end <= 0 else max(ep_start, ep_end)
    selected = all_eps[ep_start - 1 : ep_end]
    actual_episode_count = len(selected)
    if actual_episode_count <= 0:
        raise RuntimeError(f"所选集数范围内没有可处理的视频: {task.video_stem}")

    # The concat video is a task artifact, never a deliverable. Keep it beside
    # the drama input under one disposable workspace so a previous run cannot
    # silently poison this run.
    temp_dir = create_task_temp_dir(drama.folder_path, job.id)
    concat_path = temp_dir / "concat" / f"_concat_{task.video_stem}.mp4"
    task.video_path = str(concat_path)

    if concat_path.exists():
        meta = await probe_video(concat_path)
        duration = meta.duration_sec
        time_map: list[tuple[float, float, int]] = []
        row = await fetch_one("SELECT episode_time_map FROM video_tasks WHERE id = ?", (task.id,))
        if row and row["episode_time_map"]:
            try:
                time_map = json.loads(row["episode_time_map"])
            except (json.JSONDecodeError, TypeError):
                time_map = []
        manifest_path = temp_dir / "manifest" / "source_tail_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")).get("sources", []) if manifest_path.exists() else []
        if len(time_map) != actual_episode_count:
            time_map = []
            offset = 0.0
            for index, episode in enumerate(selected):
                record = next((item for item in manifest if int(item.get("episode_number", -1)) == ep_start + index), {})
                body_duration = float(record.get("body_duration_seconds") or 0.0)
                if body_duration <= 0.0:
                    info = await asyncio.to_thread(probe_media_info, str(episode.path))
                    body_duration = float(info.get("duration") or episode.duration_sec or 0.0)
                time_map.append((offset, offset + body_duration, ep_start + index))
                offset += body_duration
            if time_map and abs(offset - duration) > 1.0:
                guarded_duration = _guard_concat_duration_metadata(duration, time_map, drama=task.video_stem)
                if abs(offset - guarded_duration) > 1.0:
                    raise RuntimeError("temp concat manifest 与 concat 时长不一致，拒绝复用旧中间文件")
                duration = guarded_duration
        else:
            duration = _guard_concat_duration_metadata(duration, time_map, drama=task.video_stem)
        await _persist(duration, time_map)
        return duration, time_map, manifest

    try:
        # The probe is only an observation window. It is never used as a fixed
        # body cut: the local detector returns the actual boundary or the
        # explicit confirmed_no_tail full-source fallback.
        probe_seconds = max(5.0, min(45.0, float(getattr(config, "tail_probe_seconds", 30.0) or 30.0)))
        tail_vision = bool(getattr(config, "enable_yolo", True) and getattr(config, "enable_clip", True))
        if tail_vision:
            source_duration = 0.0
            for episode in selected:
                source_duration += episode.duration_sec or await probe_duration_sec(episode.path)
                if not get_sampling_profile(source_duration).enable_clip:
                    tail_vision = False
                    break
        logger.info("tail_detection_profile", episodes=actual_episode_count, use_yolo=tail_vision, use_clip=tail_vision)
        boundary_manifest = []
        language = asr_job_language.get()
        language_votes: Counter[str] = Counter()

        async def concat_progress(percent: float, message: str):
            stage = PipelineStage.CONCAT
            status = stage_message(stage)
            await ws_hub.broadcast(job.id, WsVideoProgressEvent(
                job_id=job.id, video_stem=task.video_stem, stage=stage, percent=percent,
                message=message, stage_index=stage_index(stage), stage_total=status.total,
                stage_name=status.name, overall_percent=status.overall_percent(percent),
            ))

        for index, episode in enumerate(selected):
            episode_started = time.monotonic()
            context = dict(job_id=job.id, drama=task.video_stem, episode=ep_start + index,
                           position=index + 1, episodes=actual_episode_count)
            logger.info("concat_episode_tail_start", **context, source=str(episode.path), probe_sec=probe_seconds)
            await concat_progress(2 + 58 * index / actual_episode_count,
                                  f"片尾探测 {index + 1}/{actual_episode_count} · {Path(episode.path).name}")
            detection = await _with_asr_language(language, asyncio.to_thread(
                detect_tail_boundary,
                str(episode.path), str(temp_dir), probe_seconds,
                bool(getattr(config, "enable_sensevoice", True)),
                tail_vision,
                tail_vision,
            ))
            detection.update({"source_video_index": index, "episode_number": ep_start + index})
            if detection.get("boundary_status") == "unresolved":
                logger.warning("concat_episode_tail_retry", **context)
                # A technical failure is distinct from a normal no-tail result.
                # Retry once, then fail clearly; this never expands the scan.
                detection = await _with_asr_language(language, asyncio.to_thread(
                    detect_tail_boundary,
                    str(episode.path), str(temp_dir), probe_seconds,
                    bool(getattr(config, "enable_sensevoice", True)),
                    tail_vision,
                    tail_vision,
                ))
                detection.update({"source_video_index": index, "episode_number": ep_start + index})
            if detection.get("boundary_status") == "unresolved":
                detection = await asyncio.to_thread(
                    _fallback_unresolved_tail_boundary,
                    detection,
                    Path(episode.path),
                )
                logger.warning(
                    "tail_boundary_fallback_used",
                    episode=ep_start + index,
                    source=str(episode.path),
                    reason=detection["reason"],
                )
            boundary_manifest.append(detection)
            speech = detection.get("sensevoice") or {}
            observed = speech.get("language")
            if (language == "auto" and observed and speech.get("language_probability", 0.0) >= 0.85):
                language_votes[observed] += 1
                if language_votes[observed] >= 3 and len(language_votes) == 1:
                    language = observed
                    logger.info("concat_asr_language_selected", job_id=job.id, language=language,
                                sample_count=language_votes[observed])
            logger.info("concat_episode_tail_done", **context, status=detection.get("boundary_status"),
                        elapsed_sec=round(time.monotonic() - episode_started, 2))

        extract_source_tails = (getattr(config, "highlight_mode", "") or "").strip() in SOURCE_TAIL_MODES
        logger.info(
            "concat_body_assets_start", job_id=job.id, drama=task.video_stem,
            episodes=actual_episode_count, extract_source_tails=extract_source_tails,
        )
        await concat_progress(60, "正在生成各集正文素材")
        body_paths, body_manifest, _tail_manifest = await asyncio.to_thread(
            generate_source_tail_assets,
            [str(ep.path) for ep in selected],
            str(temp_dir),
            boundary_manifest,
            # Honour the explicit runtime acceleration mode for source-body and
            # source-tail extraction as well as final delivery rendering.
            gpu_encode_requested(
                use_gpu=bool(getattr(config, "use_gpu", getattr(media_config, "USE_GPU", False)))
            ),
            extract_source_tails=extract_source_tails,
        )
        for index, record in enumerate(body_manifest):
            record["episode_number"] = ep_start + index
            record["asr_language"] = language
        # Keep no-tail records too: they are the audit trail proving that the
        # complete original was intentionally used as body material.
        source_manifest = body_manifest
        atomic_write_json(temp_dir / "manifest" / "source_tail_manifest.json", {
            "schema_version": "3.0",
            "sources": source_manifest,
            "tail_segments": _tail_manifest,
        })
        logger.info("concat_join_start", job_id=job.id, drama=task.video_stem, inputs=len(body_paths),
                    output=str(concat_path))
        await concat_progress(72, "正在合并正文素材")
        token = concat_progress_callback.set(concat_progress)
        try:
            time_map = await smart_concat([Path(path) for path in body_paths], concat_path)
        finally:
            concat_progress_callback.reset(token)
    except Exception as exc:
        concat_path.unlink(missing_ok=True)
        logger.exception("concat_job_failed", job_id=job.id, drama=task.video_stem, output=str(concat_path))
        raise RuntimeError(f"concat failed for drama {task.video_stem}: {exc}") from exc

    if ep_start > 1:
        time_map = [(s, e, ep_start + i) for i, (s, e, _) in enumerate(time_map)]

    meta = await probe_video(concat_path)
    duration = _guard_concat_duration_metadata(meta.duration_sec, time_map, drama=task.video_stem)
    await _persist(duration, time_map)
    logger.info(
        "concat_done_in_worker",
        drama=task.video_stem,
        episodes=len(selected),
        duration=duration,
    )
    return duration, time_map, source_manifest


async def run_ai_job(job_id: str) -> None:
    token = asr_gpu_session.set({})
    try:
        await _run_ai_job(job_id)
    finally:
        asr_gpu_session.reset(token)


async def _run_ai_job(job_id: str) -> None:
    """Docstring."""
    job = await get_job(job_id)
    if not job:
        return

    config = await get_app_config()

    job_user_name = job.user_name or "name"

    pending_tasks = [task for task in job.video_tasks if task.status == JobStatus.PENDING]
    eta_seconds = max(len(pending_tasks) * 300, 30)  # 闂傚倸鍊烽懗鍫曞箠閹捐搴婇柡灞诲劚鐟欙箓鎮楅敐搴″闁哄棙绮撻幃妤呮濞戞瑥鏆堥梺鍝ュТ濡繈寮诲☉銏犵労闁告剬鍛畳闂備礁鎼Λ搴ㄥ磿闁秮鈧妇鎹勯妸锕€纾梺鍛婄箓鐎氶攱瀵奸埀顒勬⒒娴ｇ瓔鍤冮柛鐘崇墵閺佸啴顢旈崟闈涙濡炪倖娲嶉崑鎾垛偓瑙勬礀閵堢顕ｉ幘顔藉亞闁稿本绮岄幆鐐烘⒒閸屾瑧顦﹂柟纰卞亜鐓ら柨鏇炲€哥粻浼存煙閹増顥夋慨?

    await update_job_status(job_id, status=JobStatus.RUNNING)
    await ws_hub.broadcast(
        job_id,
        WsJobStartedEvent(job_id=job_id, total=job.total, skipped=job.skipped, eta_seconds=eta_seconds),
    )

    from app.providers.deepseek import normalize_api_key
    if not normalize_api_key(config.deepseek_api_key):
        await ws_hub.broadcast(
            job_id,
            WsNoticeEvent(
                job_id=job_id,
                message="DeepSeek is not configured; using local scoring fallback.",
                level="warning",
            ),
        )

    await ws_hub.broadcast(
        job_id,
        WsNoticeEvent(
            job_id=job_id,
            message=format_mode_notice(getattr(config, "highlight_mode", "")),
            level="info",
            code="highlight_mode",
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
            cleanup_job_artifacts(
                output_root,
                ArtifactCleanupPolicy(
                    cleanup_intermediate_files=bool(getattr(config, "cleanup_intermediate_files", True)),
                    keep_concat_cache=bool(getattr(config, "keep_concat_cache", False)),
                    keep_generated_metadata=False,
                    keep_job_summary=False,
                ),
            )
            await _finalize_job(job_id, output_root)
            return

        await update_video_task(task.id, status=JobStatus.RUNNING, progress=0)

        # 闂傚倷娴囧畷鍨叏閺夋嚚娲煛閸滀焦鏅悷婊勫灴婵?task 闂?drama 闂傚倸鍊烽懗鍫曗€﹂崼銏″床闁规壆澧楅崑顏堟煕閵夛絽濡挎い鈺冨厴閺屾盯顢曢妶鍛亖闂佸磭鎳撶粔褰掑蓟瀹ュ鐓涘ù锝呮啞濞堛劎绱?
        task_row = await fetch_one("SELECT * FROM video_tasks WHERE id = ?", (task.id,))
        drama_name = task_row["drama_name"] if task_row and "drama_name" in task_row.keys() else ""
        drama_synopsis = task_row["drama_synopsis"] if task_row and "drama_synopsis" in task_row.keys() else ""
        drama_cover = task_row["drama_cover"] if task_row and "drama_cover" in task_row.keys() else ""

        # 闂傚倸鍊烽懗鍫曞箠閹捐搴婇柡灞诲劚鐟欙箓鎮楅敐搴″闁哄棙绮撻幃妤呮濞戞瑥鏆堥梺鍝ュТ濡繈寮诲☉銏犵労闁告剬鍛畳闂備礁鎼Λ搴ㄥ磿閻㈢钃熼柕濞垮劗濡插牊淇婇婊冨付妞わ絽鎼埞鎴︽偐椤愵澀澹?worker 闂傚倸鍊风粈渚€骞夐敓鐘茬闁哄洢鍨圭粻鐘荤叓閸ャ劍鈷愭繛鍛█閺岋綁鏁愰崨顔芥嫳闂佺顑嗛…鍥焵椤掆偓閸樻粓宕戦幘缁樺€甸柨婵嗛婢х増銇勯敂璇叉珝婵﹦绮粭鐔煎炊瑜嶉～鈺呮⒑鐠囪尙绠茬紒璇茬墕閻ｇ兘濮€閵堝憘褍顭跨捄渚剬闁圭硶鍋撻梻浣藉吹婵潙煤閵堝憘鐔哥節閸パ勭€?HTTP 闂傚倷娴囧畷鍨叏閺夋嚚娲敇閵忕姷鍝楅梻渚囧墮缁夌敻宕曢幋锔界厵婵炲牆鐏濋弸鎾绘煕鐎ｎ偅灏伴柟宄版嚇瀹曟﹢鈥﹂幋鐑嗘闂傚倷鐒﹂幃鑸靛閸ヮ剙宸濇い鏃囨閸旀岸姊绘担鍛婂暈濞撴碍顨婂畷鏉课旈崥钘夋穿椤﹀綊鏌?        # 濠电姷鏁告慨浼村垂濞差亜纾块柤娴嬫櫅閸ㄦ繈鏌涢幘妤€瀚弸鍌炴⒑閹稿孩绀€闁稿﹤鎽滈悮鎯ь吋婢跺鍘靛銈嗙墱閸嬫稒绂嶆导瀛樼厱闁绘劖褰冮。鎶芥煙?smart_concat 闂傚倸鍊烽悞锕傛儑瑜版帒绀夌€光偓閳ь剟鍩€椤掍礁鍤柛鐘崇墵閺佸啴濮€閵堝棙娅栭梺鍛婃磸閸斿本绂嶆ィ鍐╃厱闁挎棁顕ч獮鏍归悩璁虫喚闁哄备鍓濋幏鍛存閳轰礁顫犻梻浣哥秺椤ユ挻绻涢埀顒併亜閵忥紕娲村┑鈥崇埣瀹曞爼鍩℃繝鍐冦儵姊婚崒娆戭槮闁告艾顑呴…鍨潨閳ь剟骞嗗畝鍕＜婵鍋愰崝宄邦渻閵堝懐绠伴悗姘€鍥у嚑闁哄秲鍔庣粻楣冩煙鐎甸晲绱虫い蹇撶墱閺佸鎲搁弮鍫濊摕?"Concatenated video not found"
        try:
            duration_sec, episode_time_map, source_tail_manifest = await _run_with_progress_heartbeat(
                job_id,
                task.video_stem,
                PipelineStage.CONCAT,
                f"Concatenating drama episodes: {task.video_stem}",
                _with_asr_language(job.asr_language, ensure_concat(task, job, config)),
            )
            await ws_hub.broadcast(
                job_id,
                WsVideoProgressEvent(
                    job_id=job_id,
                    video_stem=task.video_stem,
                    stage=PipelineStage.CONCAT,
                    percent=100,
                    stage_index=stage_index(PipelineStage.CONCAT),
                    stage_total=stage_message(PipelineStage.CONCAT).total,
                    stage_name=stage_message(PipelineStage.CONCAT).name,
                    overall_percent=stage_message(PipelineStage.CONCAT).overall_percent(100),
                ),
            )
        except Exception as exc:
            logger.exception("concat_failed", job_id=job_id, video_stem=task.video_stem)
            _cleanup_task_intermediates(task, config, temp_dir=_safe_task_temp_dir(task.video_path))
            await update_video_task(task.id, status=JobStatus.FAILED, error=str(exc))
            await increment_job_counters(job_id, failed=1)
            await ws_hub.broadcast(
                job_id,
                WsVideoFailedEvent(
                    job_id=job_id,
                    video_stem=task.video_stem,
                    error=format_error("CONCAT_FAILED", str(exc)),
                ),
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
            source_tail_manifest=source_tail_manifest,
            user_name=job_user_name,
            final_video_bitrate_kbps=job.final_video_bitrate_kbps,
        )

        try:
            # Run the LangGraph pipeline for this drama.
            language = job.asr_language
            if language == "auto" and source_tail_manifest:
                language = source_tail_manifest[0].get("asr_language", "auto")
            await _with_asr_language(language, _video_graph.ainvoke({"runtime": runtime, "emitter": emitter}))

            planned_clips = int(runtime.planned_clip_count or len(runtime.ranked_highlights) or 0)
            rendered_clips = len(runtime.rendered_files or [])
            shortfall_clips = max(0, planned_clips - rendered_clips)
            shortfall_warning = ""
            if shortfall_clips:
                shortfall_warning = (
                    f"设置准确输出 {planned_clips} 个，实际产出 {rendered_clips} 个，"
                    f"少 {shortfall_clips} 个。原因："
                    f"{runtime.output_shortfall_reason or '备用候选和重试次数已用完'}"
                )
                logger.warning(
                    "output_count_shortfall",
                    job_id=job_id,
                    video_stem=task.video_stem,
                    requested=planned_clips,
                    rendered=rendered_clips,
                    shortfall=shortfall_clips,
                    reason=runtime.output_shortfall_reason,
                )

            if rendered_clips == 0:
                raise RuntimeError(shortfall_warning or "实际产出 0 个，未生成可交付视频")

            await update_video_task(task.id, status=JobStatus.DONE, progress=100)
            await increment_job_counters(job_id, done=1)

            # 闂傚倷娴囬褏鈧稈鏅濈划娆撳箳濡や焦娅旈梻鍌欒兌椤牓顢栭崨顖滅煋闁汇垺鎮堕埀顒€鍟村畷鍫曗€栭鍌氭灈鐎规洦鍋婂畷鐔碱敃閵壯咁€€闂傚倷娴囧畷鍨叏閹惰姤鍊块柨鏇楀亾妞ゎ厼鐏濊灒闁兼祴鏅濋ˇ顖炴倵楠炲灝鍔氭い锔诲灣缁牓宕卞☉娆戝幗濠德板€愰崑鎾绘煟濡も偓閿曘倝鍩㈤幘璇查唶闁哄洨鍠撻崢鐢告煟閻樺弶绀岄柍褜鍓濆▍鏇㈡倶閸垻纾?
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

            # 闂傚倷娴囬褏鈧稈鏅濈划娆撳箳濡や焦娅旈梻?clip_assets 闂傚倸鍊风粈渚€骞夐敍鍕殰闁绘劕鐡ㄥ▍鐘充繆閵堝懏鍣规慨瑙勭叀閺岋綁寮崒姘粯缂備胶濮村鍫曞Φ閸曨垰绫嶉柛銉戝倹鐫忔繝?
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
                WsVideoDoneEvent(
                    job_id=job_id,
                    video_stem=task.video_stem,
                    output_dir=task.output_dir,
                    requested_clip_count=planned_clips,
                    rendered_clip_count=rendered_clips,
                    output_shortfall_count=shortfall_clips,
                    warning=shortfall_warning,
                ),
            )
            _cleanup_task_intermediates(task, config, temp_dir=_safe_task_temp_dir(task.video_path))

        except JobCancelledError as exc:
            # 闂傚倸鍊烽悞锕€顪冮崹顕呯劷闁秆勵殔缁€澶屸偓骞垮劚椤︻垶寮伴妷锔剧闁瑰瓨鐟ラ悘鈺呮煟椤撶噥娈滈柡灞糕偓鎰佸悑闁告劑鍔岄‖瀣煕閻斿憡鍊愭慨濠冩そ楠炴劖鎯旈敐鍌氼潓缂備胶鍋撳妯肩矓瑜版帒绠栭柕澶嗘櫆閺呮煡鏌涢妷锝呭妞ゅ孩绋掓穱濠囶敃閿旂粯娈ラ梺缁樺釜缁犳垿鎮鹃悜钘夎摕闁靛濡囬崢閬嶆⒑閸濆嫬鈧粙濡撮埀顒勬煕鐎ｎ偅宕岀€规洘锕㈤獮鎾诲箳閹垮啫鎮戦梻鍌氬€风粈渚€骞夐敓鐘冲仭闁挎洖鍊归崑瀣繆閵堝懎鏆熼柣顓熸崌閺岋綁骞嬮敐鍛呮捇鏌￠崪浣稿⒋闁诡喗锕㈤幃娆撳级閹寸姳鍠婄紓鍌欑贰閸犳氨鍒掗鐐茬疄闁靛鍎弨浠嬫煕閺囥劌浜炲ù鐘层偢濮婅櫣鎷犻垾铏亶濡炪們鍔岄悧蹇撐ｉ幇鏉跨婵°倕锕ラ弲锝夋⒑缂佹◤顏勎熸繝鍥ф辈妞ゆ巻鍋撻柍?闂傚倸鍊风粈渚€骞夐敓鐘茬闁糕剝绋戝婵囥亜閺冨倸浜炬繛鍫熸倐濮婄粯鎷呴崨濠傛殘濠殿喖锕︾划顖炲箞閵娧€鍋撳☉娅亪顢?
            logger.info("ai_video_task_cancelled", job_id=job_id, video_stem=task.video_stem)
            await update_video_task(task.id, status=JobStatus.CANCELLED, error=str(exc))
            _cleanup_task_intermediates(task, config, temp_dir=_safe_task_temp_dir(task.video_path))
            await ws_hub.broadcast(
                job_id,
                WsVideoFailedEvent(job_id=job_id, video_stem=task.video_stem, error="job cancelled"),
            )
            break  # 闂傚倷娴囧畷鍨叏閹绢喖绠规い鎰剁畱閻ゎ噣鏌涜椤ㄥ懘宕?pending_tasks 闂備浇顕уù鐑藉极婵犳艾纾诲┑鐘插暟椤╂煡鏌ｉ幇顖涱仩鐎规挷绶氶弻娑㈠焺閸愵亖濮囬梺鍝勬媼閸撶喖骞冨鈧幃娆戞崉鏉炵増鐫忛梻浣藉吹閸犳劗鎹㈤崼銉ヨ摕婵炴垯鍨圭粻娑欍亜閹烘垵鈧劙濮€閻橆偅鏂€濡炪倖姊归崕铏濠婂嫨浜滈柡鍌濇硶缁犺鈹戦敍鍕幋濠碉紕鍏樻俊鐑藉閳ュ磭妯佸┑鐘垫暩閸嬬娀骞撻鍡楃筏濡わ絽鍟崑锟犳煏婢舵盯妾繛?

        except Exception as exc:
            # 闂傚倸鍊风粈渚€骞夐敓鐘偓鍐幢濡炴洘妞藉浠嬪Ω閿旂晫褰块梻浣稿悑娴滀粙宕曟潏鈺傤偨闁绘劕鎼痪褔鏌涢顐簻濞存粠鍨抽幃顔尖攽閸モ晝顔曢梺鐟邦嚟閸嬬偟浜搁鐘电＜濠㈣泛顑呴埢鏇㈡煙閾忣偆鎳囨鐐差儔閺佸啴鍩€椤掆偓铻炴俊顖涚湽娴滄粓鏌熼幑鎰【闁哄鍨剁换娑㈠醇閿濆骸娈梺?job闂傚倸鍊烽悞锔锯偓绗涘懐鐭欓柟杈鹃檮閸庢銆掑锝呬壕闂佽鍠楃划鎾诲极閸岀偞鍤嶉柕澶堝€栭崬澶愭⒒娴ｈ鍋犻柛搴ｅ劋缁傚秹宕奸弴鐐叉優婵犮垼鍩栭崝鏍偂閺囥垺鐓欓柣鎰靛墻濞堟棃鏌熼崘鑼鐎规洖鎼埥澶婎潩鏉堚晪绱冲┑鐐存尰閼规儳煤閵堝宓侀柟鐑樻⒒绾惧吋淇婇妶鍌氫壕闂佺懓鍟跨换鎺斿垝濞嗘劕绶為柟閭﹀墰閸旓箑顪冮妶鍡楃瑨閻庢凹鍙冮幃鐐烘倷椤戝彞绨诲銈嗘尵閸犲海绮缁辨帡鍩€椤掍礁绶炵€光偓閳ь剙螞椤栨稏浜滈柟鐐殔閸燁垶鎮橀崱娆戠＝濞达綀娅ｇ敮娑氣偓鍏夊亾缂佸顑欓崵鏇熴亜閹扳晛鈧绮堥崟顖涚厽婵☆垰鍚嬮弳鈺侇潰閸パ€鏀介柣鎰▕閸ょ喎鈹戦鈧粻鏍€佸鎰佹Ъ闂侀€涚┒閸旀垿骞冮姀銈呯闁绘挸瀛╅悾閬嶆⒒娴ｇ儤鍤€闁宦板妿閺侇噣鏁撻悩鍐蹭粧闂佺懓澧界划顖炴偂閺囥垺鐓欓弶鍫熷劤椤╊剛绱掓潏鈺侇暭闁靛洤瀚伴、鏇㈠閳轰礁澹夐梻?            logger.exception("ai_video_task_failed_skip", job_id=job_id, video_stem=task.video_stem)
            await update_video_task(task.id, status=JobStatus.FAILED, error=str(exc))
            _cleanup_task_intermediates(task, config, temp_dir=_safe_task_temp_dir(task.video_path))
            await increment_job_counters(job_id, failed=1)
            await ws_hub.broadcast(
                job_id,
                WsVideoFailedEvent(job_id=job_id, video_stem=task.video_stem, error=format_error("CLIP_RENDER_FAILED", str(exc))),
            )
            # 濠?break闂傚倸鍊烽悞锔锯偓绗涘懐鐭欓柟杈鹃檮閸庢柨鈹戦崒婊庣劸缂佺媴绲介—鍐偓锝庝簼閹癸絿鐥幆褍鎮戦柕鍥у楠炴鎹勬潪鎵崟婵＄偑鍊ら崑鎾跺緤閸ф鐒垫い鎺戝枤濞兼劙鏌熼鑲╁煟鐎规洘娲熼獮宥夘敊閸撗呮殽闂備礁鎲℃笟妤呭窗濮樿泛鐓濋柡鍐ㄧ墛閻撳啰鎲稿鍫濈闁绘梻鍘ч拑鐔兼煕椤愮姴鍔氶幆鐔兼⒑闂堟侗妲堕柛搴櫍楠?
            continue

    # 闂傚倸鍊风粈浣革耿闁秲鈧倹绂掔€ｎ亞锛涢梺鐟板⒔缁垶鎮″☉銏＄厱妞ゆ劧绲跨粻銉︿繆閼碱剙鍘撮柡宀€鍠栭悰顕€宕归鍙ョ礄闁诲氦顫夊ú妯兼崲閸儱鍨傞柟顖嗗懏娈鹃梺鎼炲劘閸斿秹顢欓崨瀛樷拻濞达絿鍎ら崵鈧梺瀹︽澘濮傜€规洘绻堝鎾閻樼數鏆繝寰锋澘鈧洟骞婃惔锝囩＜闁冲搫鎳忛崑锝呂旈敂钘夘嚋妞ゅ繒濞€閺?
    await _finalize_job(job_id, output_root)


async def concat_and_prepare_episodes(
    folder_path: Path,
    scan_result: "ScanResult",
    episode_range: int = 20,
) -> tuple[dict[str, list[tuple[float, float, int]]], dict[str, float]]:
    """Docstring."""
    # Preflight only: actual body-only media is created by ensure_concat()
    # inside the per-job temp workspace. Never create _concat files here.
    episode_time_maps: dict[str, list[tuple[float, float, int]]] = {}
    concat_durations: dict[str, float] = {}
    for drama in scan_result.dramas:
        selected = drama.episodes[:episode_range]
        offset = 0.0
        time_map: list[tuple[float, float, int]] = []
        for index, episode in enumerate(selected):
            info = await asyncio.to_thread(probe_media_info, str(episode.path))
            duration = float(info.get("duration") or episode.duration_sec or 0.0)
            body_duration = duration
            time_map.append((offset, offset + body_duration, index + 1))
            offset += body_duration
        if selected:
            episode_time_maps[drama.name] = time_map
            concat_durations[drama.name] = offset
    return episode_time_maps, concat_durations

    # Legacy implementation intentionally retained below for source-level
    # compatibility, but is unreachable and must not create deliverables.
    output_root = build_output_root(folder_path)
    episode_time_maps: dict[str, list[tuple[float, float, int]]] = {}
    concat_durations: dict[str, float] = {}

    for drama in scan_result.dramas:
        selected_episodes = drama.episodes[:episode_range]
        if not selected_episodes:
            continue

        concat_path = output_root / drama.name / f"_concat_{drama.name}.mp4"
        concat_path.parent.mkdir(parents=True, exist_ok=True)

        # 濠电姷鏁告慨鐑姐€傛禒瀣劦妞ゆ巻鍋撻柛鐔锋健閸┾偓妞ゆ巻鍋撶紓宥咃躬楠炲啫螣鐠囪尙绐為梺褰掑亰閸撴盯顢欓崱娑欌拺缂佸娉曠粻鎶芥煕濡姴瀚欢鐐碘偓骞垮劚椤︿即宕戦埄鍐闁糕剝顨堢粻鍙夈亜閵夛絽鐏柕鍥у閺佹劙宕奸悢鎭掆偓鎰渻閵堝棙鐓ョ紒缁橈耿閻涱噣骞樼拠鑼唺闂佸搫鍟犻崑鎾绘煙閹绘帇鍋㈡慨濠冩そ濡啴鍩℃担鐑樞掗梻浣虹帛閹告悂藝閸楃倣锝夊箛椤戣姤鏂€闂佸壊鍋嗛崰搴ｅ椤栫偞鐓熼幖绮瑰墲鐠愨€斥攽椤曗偓椤ユ挾鍒掓繝姘唨妞ゆ挾鍠撻崢鐢告倵閻熸澘顏繝銏★耿楠炲啴骞嬮敂钘変缓?
        if concat_path.exists():
            try:
                meta = await probe_video(concat_path)
                concat_durations[drama.name] = meta.duration_sec
                # 濠电姷鏁告慨鐑姐€傛禒瀣劦妞ゆ巻鍋撻柛鐔锋健閸┾偓妞ゆ巻鍋撶紓宥咃躬楠炲啫螣鐠囪尙绐炴繝鐢靛仧閸嬫捇鎮￠姀銈嗏拺闁哄倶鍎插▍鍛存煕閻曚礁鐏ｇ紒?episode_time_map闂傚倸鍊烽悞锔锯偓绗涘懐鐭欓柟杈剧畱鐎氬銇勯幒鎴濃偓鐢稿磻閹捐鍨傛い鎰╁€楅悡鈧柣鐐寸閻熲晠寮婚敓鐘茬＜婵﹩鍏橀幐鍐╃箾閺夋垵鎮戦柛鏃€娲熷﹢渚€姊虹粙璺ㄧ闁告鍥佸鈧綆鍠楅悡?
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

        # 闂傚倸鍊风粈浣革耿闁秵鍋￠柟鎯版楠炪垽鏌嶉崫鍕偓褰掑级閹间焦鈷掑ù锝呮啞閹牓鏌熼搹顐劷缂佽鲸鎸搁～婵堟崉閾忚妲繝娈垮枟閵囨盯宕戦幘鎼闁绘劘灏欑粻鑽も偓瑙勬礃椤ㄥ﹪骞冮埄鍐╁劅闁宠棄妫欎簺
        try:
            time_map = await smart_concat(
                [ep.path for ep in selected_episodes],
                concat_path,
            )
            episode_time_maps[drama.name] = time_map

            # 闂傚倸鍊风粈渚€宕ョ€ｎ喖纾块柟鎯版鎼村﹪鏌ら懝鎵牚濞存粌缍婇弻娑㈠Ψ椤旂厧顫╃紓浣哄閸ㄥ爼寮诲☉婊呯杸闁哄洨鍋涙禒妯荤節閵忥絾纭剧紒澶婄秺瀵鈽夊鍡樺兊濡炪倖甯婇悞锕€鐣烽崘娴嬫斀闁绘劘灏欐晶娑㈡煕閵娿儳浠㈡い鏇秮椤㈡岸鍩€椤掆偓閻ｉ攱绺界粙鍨祮闂佺粯鏌ㄩ幗婊兾?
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
            # 闂傚倸鍊烽懗鍫曞箠閹捐搴婇柡灞诲劚鐟欙箓鎮楅敐搴″闁哄棙绮撻幃妤€鈽夊▍顓т簽濞嗐垽鎮欓崫鍕獓闂佸壊鍋掗崑鍕椤栨粍鍋栨繝闈涱儐閳锋垿鏌熺粙鎸庢崳闁宠棄顦甸弻锝夘敇濠靛牏鐛㈤梺璇″枟缁捇寮崒鐐村殟闁靛鍊栭崬澶愭⒒娴ｈ鍋犻柛搴ｅ劋缁傚秹鎮欓悽鍏哥瑝閻熸粎澧楃敮妤呭煕閹寸偑浜滈柡鍌涘閹牆鈹戦敍鍕付妞?
            continue

    return episode_time_maps, concat_durations


async def _finalize_job(job_id: str, output_root: Path) -> None:
    """Write final summary, persist final status, and notify clients."""
    job = await get_job(job_id)
    done, failed, skipped, _total = await get_job_counters(job_id)

    failures = []
    if job:
        for task in job.video_tasks:
            if task.status == JobStatus.FAILED:
                failures.append(
                    {
                        "video_stem": task.video_stem,
                        "video_path": task.video_path,
                        "error": task.error,
                    }
                )

    task_output_dirs = [Path(task.output_dir) for task in (job.video_tasks if job else [])]
    outputs = _collect_output_documents(output_root, output_dirs=task_output_dirs or None)
    output_metrics = _summarize_output_documents(outputs)
    planned_clips = output_metrics["planned_clips"]
    rendered_clips = output_metrics["rendered_clips"]
    failed_clips = output_metrics["failed_clips"]

    if await is_cancel_requested(job_id):
        final_status = JobStatus.CANCELLED
    elif rendered_clips == 0 or failed > 0 or failed_clips > 0:
        final_status = JobStatus.FAILED
    else:
        final_status = JobStatus.DONE

    config = await get_app_config()
    bitrate_profile = set_active_bitrate_profile(
        getattr(config, "video_bitrate_target_kbps", 4000),
        getattr(config, "video_bitrate_max_kbps", 5400),
        getattr(config, "video_bitrate_min_kbps", 3000),
    )
    logger.info(
        "job_bitrate_profile",
        job_id=job_id,
        target_kbps=bitrate_profile.target_kbps,
        max_kbps=bitrate_profile.max_kbps,
    )
    cleanup_result = {
        "scheduled": True,
        "metadata_removed_after_summary": True,
    }

    summary_path = output_root / f"job_summary_{job_id}.json"
    summary_path.write_text(
        json.dumps(
            {
                "job_id": job_id,
                "output_root": str(output_root),
                "user_name": job.user_name if job else "name",
                "final_video_bitrate_kbps": (
                    job.final_video_bitrate_kbps if job else 4000
                ),
                "done": done,
                "failed": failed,
                "skipped": skipped,
                "pipeline": "ai",
                "final_status": final_status.value,
                "planned_clips": planned_clips,
                "rendered_clips": rendered_clips,
                "failed_clips": failed_clips,
                "shortfall_clips": output_metrics["shortfall_clips"],
                "failures": failures,
                "outputs": outputs,
                "cleanup": cleanup_result,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # Keep the summary and boundary manifests: the summary points to this file
    # and the boundary manifest is the audit trail for confirmed_no_tail.
    final_cleanup = cleanup_job_artifacts(
        output_root,
        ArtifactCleanupPolicy(
            cleanup_intermediate_files=bool(getattr(config, "cleanup_intermediate_files", True)),
            keep_concat_cache=bool(getattr(config, "keep_concat_cache", False)),
            keep_source_tail_cache=bool(getattr(config, "keep_source_tail_cache", False)),
            keep_watermark_cache=bool(getattr(config, "keep_watermark_cache", False)),
            keep_generated_metadata=True,
            keep_job_summary=True,
        ),
    )
    if final_cleanup.get("warnings"):
        logger.warning("final_artifact_cleanup_failed", warnings=final_cleanup["warnings"])

    # Per-task workspaces are already removed as each task reaches a terminal
    # state. Remove the now-empty drama-level root as the final job cleanup,
    # while retaining it if another job is using the same drama folder.
    _remove_job_temp_roots(job, job_id)

    await update_job_status(job_id, status=final_status, summary_path=str(summary_path))
    await ws_hub.broadcast(
        job_id,
        WsJobCompleteEvent(
            job_id=job_id,
            done=done,
            failed=failed,
            skipped=skipped,
            summary_path=str(summary_path),
            output_root=str(output_root),
            final_status=final_status,
        ),
    )
    jobs_cleanup = _remove_jobs_workspace(output_root, job_id)
    if not jobs_cleanup.get("removed"):
        logger.warning("jobs_workspace_cleanup_failed", job_id=job_id, **jobs_cleanup)


def _collect_output_documents(
    output_root: Path,
    output_dirs: list[Path] | None = None,
) -> list[dict]:
    """Collect per-drama output docs for job_summary.json."""
    if not output_root.exists():
        return []

    result: list[dict] = []
    drama_dirs = (
        [Path(path) for path in output_dirs if Path(path).is_dir()]
        if output_dirs is not None
        else [p for p in output_root.iterdir() if p.is_dir() and p.name != "_jobs"]
    )
    for drama_dir in sorted(drama_dirs):
        manifest_path = drama_dir / "manifest.json"
        manifest: dict = {}
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                manifest = {}

        description_files = [
            str(path)
            for path in sorted(drama_dir.glob("*.txt"))
            if path.is_file()
        ]
        mp4_files = [
            str(path)
            for path in sorted(drama_dir.glob("*.mp4"))
            if path.is_file() and not path.name.startswith("_concat_")
        ]
        assets = manifest.get("assets") or []
        rendered_clips = manifest.get("rendered_clip_count")
        if rendered_clips is None:
            rendered_clips = len(assets) or len(mp4_files)
        elif int(rendered_clips) == 0:
            mp4_files = []

        result.append(
            {
                "drama_name": manifest.get("drama_name") or drama_dir.name,
                "output_dir": str(drama_dir),
                "manifest_path": str(manifest_path) if manifest_path.is_file() else "",
                "description_files": description_files,
                "video_files": mp4_files,
                "planned_clip_count": int(manifest.get("planned_clip_count") or 0),
                "rendered_clip_count": int(rendered_clips),
                "failed_clip_count": int(manifest.get("failed_clip_count") or 0),
                "output_shortfall_count": int(manifest.get("output_shortfall_count") or 0),
                "output_shortfall_reason": str(manifest.get("output_shortfall_reason") or ""),
                "clip_count": int(rendered_clips),
                "clip_failures": manifest.get("clip_failures") or [],
                "output_warnings": manifest.get("output_warnings") or [],
                "source_tail_count": len(manifest.get("source_tail_manifest") or []),
            }
        )
    return result


def _summarize_output_documents(outputs: list[dict]) -> dict[str, int]:
    """Summarize clip counts from collected output documents."""
    planned = 0
    rendered = 0
    failed = 0
    shortfall = 0
    for item in outputs:
        item_planned = int(item.get("planned_clip_count") or 0)
        rendered_count = item.get("rendered_clip_count")
        item_rendered = int(item.get("clip_count") or 0) if rendered_count is None else int(rendered_count)
        item_failed = int(item.get("failed_clip_count") or 0)
        item_shortfall = int(
            item.get("output_shortfall_count")
            or max(item_planned - item_rendered, 0)
        )
        planned += item_planned or item_rendered
        rendered += item_rendered
        failed += item_failed
        shortfall += item_shortfall
    return {
        "planned_clips": planned,
        "rendered_clips": rendered,
        "failed_clips": failed,
        "shortfall_clips": shortfall,
    }
