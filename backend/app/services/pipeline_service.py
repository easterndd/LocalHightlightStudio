"""Docstring."""
from __future__ import annotations

import json
import asyncio
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.core.database import execute, fetch_one
from app.core.logging import get_logger
from app.media.ffmpeg_utils import probe_video, smart_concat
from app.pipeline.emitter import PipelineEmitter
from app.pipeline.graph import build_video_graph
from app.pipeline.messages import format_error, format_mode_notice, stage_index, stage_message
from app.pipeline.nodes import JobCancelledError
from app.pipeline.types import PipelineRuntime
from app.services.config_service import get_app_config
from app.services.artifact_cleanup import ArtifactCleanupPolicy, cleanup_job_artifacts
from app.services.video_scan import ScanResult, build_output_root, scan_drama_folder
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

# 缂傚倸鍊搁崐鎼佸磹閹间礁纾圭憸鐗堝笚閸嬪鏌ｉ幇顔煎妺闁稿骸锕﹂幉鍛婃償閿濆洨鐓撴繝銏ｅ煐閸旀洟鎮為崹顐犱簻闁瑰搫妫楁禍楣冩⒑鐎圭媭鍤欓梺甯秮瀹曡銈ｉ崘鈺傚劒濡炪倖鍔戦崐銈吤洪鐐粹拻濞达絿鎳撻婊呯磼鐎ｎ偄鐏撮柟宕囧枛椤㈡盯鎮欓懠顒傚幀闂傚鍋勫ú锕€煤閹存績鏌︽い蹇撶墛閻撳啰鎲稿鍫濈婵﹩鍓﹂崵妤呮煕閺囥劌浜介柛姘儔閺屾盯濡烽敐鍛瀴濠?
_video_graph = build_video_graph()


def _cleanup_task_intermediates(task, config) -> dict:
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
    return result


async def _run_with_progress_heartbeat(job_id: str, video_stem: str, stage: PipelineStage, message: str, awaitable, interval: float = 5.0):
    """Docstring."""
    task = asyncio.create_task(awaitable)
    tick = 0
    status = stage_message(stage)
    try:
        while not task.done():
            percent = min(8.0, 1.0 + tick)
            await ws_hub.broadcast(
                job_id,
                WsVideoProgressEvent(
                    job_id=job_id,
                    video_stem=video_stem,
                    stage=stage,
                    percent=percent,
                    message=message or status.started,
                    stage_index=stage_index(stage),
                    stage_total=status.total,
                    stage_name=status.name,
                    overall_percent=status.overall_percent(percent),
                ),
            )
            if tick == 0:
                await ws_hub.broadcast(
                    job_id,
                    WsNoticeEvent(job_id=job_id, message=message or status.started, level="info", code=f"stage.{stage.value}.start"),
                )
            tick += 1
            await asyncio.sleep(interval)
        return await task
    finally:
        if not task.done():
            task.cancel()


async def ensure_concat(task, job, config) -> tuple[float, list[tuple[float, float, int]]]:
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
        if len(time_map) != actual_episode_count:
            avg = duration / actual_episode_count if actual_episode_count else 0.0
            time_map = [(i * avg, (i + 1) * avg, ep_start + i) for i in range(actual_episode_count)]
        await _persist(duration, time_map)
        return duration, time_map

    try:
        time_map = await smart_concat([ep.path for ep in selected], concat_path)
    except Exception as exc:
        concat_path.unlink(missing_ok=True)
        raise RuntimeError(f"concat failed for drama {task.video_stem}: {exc}") from exc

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
            return

        await update_video_task(task.id, status=JobStatus.RUNNING, progress=0)

        # 闂傚倷娴囧畷鍨叏閺夋嚚娲煛閸滀焦鏅悷婊勫灴婵?task 闂?drama 闂傚倸鍊烽懗鍫曗€﹂崼銏″床闁规壆澧楅崑顏堟煕閵夛絽濡挎い鈺冨厴閺屾盯顢曢妶鍛亖闂佸磭鎳撶粔褰掑蓟瀹ュ鐓涘ù锝呮啞濞堛劎绱?
        task_row = await fetch_one("SELECT * FROM video_tasks WHERE id = ?", (task.id,))
        drama_name = task_row["drama_name"] if task_row and "drama_name" in task_row.keys() else ""
        drama_synopsis = task_row["drama_synopsis"] if task_row and "drama_synopsis" in task_row.keys() else ""
        drama_cover = task_row["drama_cover"] if task_row and "drama_cover" in task_row.keys() else ""

        # 闂傚倸鍊烽懗鍫曞箠閹捐搴婇柡灞诲劚鐟欙箓鎮楅敐搴″闁哄棙绮撻幃妤呮濞戞瑥鏆堥梺鍝ュТ濡繈寮诲☉銏犵労闁告剬鍛畳闂備礁鎼Λ搴ㄥ磿閻㈢钃熼柕濞垮劗濡插牊淇婇婊冨付妞わ絽鎼埞鎴︽偐椤愵澀澹?worker 闂傚倸鍊风粈渚€骞夐敓鐘茬闁哄洢鍨圭粻鐘荤叓閸ャ劍鈷愭繛鍛█閺岋綁鏁愰崨顔芥嫳闂佺顑嗛…鍥焵椤掆偓閸樻粓宕戦幘缁樺€甸柨婵嗛婢х増銇勯敂璇叉珝婵﹦绮粭鐔煎炊瑜嶉～鈺呮⒑鐠囪尙绠茬紒璇茬墕閻ｇ兘濮€閵堝憘褍顭跨捄渚剬闁圭硶鍋撻梻浣藉吹婵潙煤閵堝憘鐔哥節閸パ勭€?HTTP 闂傚倷娴囧畷鍨叏閺夋嚚娲敇閵忕姷鍝楅梻渚囧墮缁夌敻宕曢幋锔界厵婵炲牆鐏濋弸鎾绘煕鐎ｎ偅灏伴柟宄版嚇瀹曟﹢鈥﹂幋鐑嗘闂傚倷鐒﹂幃鑸靛閸ヮ剙宸濇い鏃囨閸旀岸姊绘担鍛婂暈濞撴碍顨婂畷鏉课旈崥钘夋穿椤﹀綊鏌?        # 濠电姷鏁告慨浼村垂濞差亜纾块柤娴嬫櫅閸ㄦ繈鏌涢幘妤€瀚弸鍌炴⒑閹稿孩绀€闁稿﹤鎽滈悮鎯ь吋婢跺鍘靛銈嗙墱閸嬫稒绂嶆导瀛樼厱闁绘劖褰冮。鎶芥煙?smart_concat 闂傚倸鍊烽悞锕傛儑瑜版帒绀夌€光偓閳ь剟鍩€椤掍礁鍤柛鐘崇墵閺佸啴濮€閵堝棙娅栭梺鍛婃磸閸斿本绂嶆ィ鍐╃厱闁挎棁顕ч獮鏍归悩璁虫喚闁哄备鍓濋幏鍛存閳轰礁顫犻梻浣哥秺椤ユ挻绻涢埀顒併亜閵忥紕娲村┑鈥崇埣瀹曞爼鍩℃繝鍐冦儵姊婚崒娆戭槮闁告艾顑呴…鍨潨閳ь剟骞嗗畝鍕＜婵鍋愰崝宄邦渻閵堝懐绠伴悗姘€鍥у嚑闁哄秲鍔庣粻楣冩煙鐎甸晲绱虫い蹇撶墱閺佸鎲搁弮鍫濊摕?"Concatenated video not found"
        try:
            duration_sec, episode_time_map = await _run_with_progress_heartbeat(
                job_id,
                task.video_stem,
                PipelineStage.CONCAT,
                f"Concatenating drama episodes: {task.video_stem}",
                ensure_concat(task, job, config),
            )
            await ws_hub.broadcast(
                job_id,
                WsVideoProgressEvent(
                    job_id=job_id,
                    video_stem=task.video_stem,
                    stage=PipelineStage.CONCAT,
                    percent=9,
                    stage_index=stage_index(PipelineStage.CONCAT),
                    stage_total=stage_message(PipelineStage.CONCAT).total,
                    stage_name=stage_message(PipelineStage.CONCAT).name,
                    overall_percent=stage_message(PipelineStage.CONCAT).overall_percent(9),
                ),
            )
        except Exception as exc:
            logger.exception("concat_failed", job_id=job_id, video_stem=task.video_stem)
            _cleanup_task_intermediates(task, config)
            await update_video_task(task.id, status=JobStatus.FAILED, error=str(exc))
            await increment_job_counters(job_id, failed=1)
            await ws_hub.broadcast(
                job_id,
                WsVideoFailedEvent(job_id=job_id, video_stem=task.video_stem, error="job cancelled"),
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
            # Run the LangGraph pipeline for this drama.
            await _video_graph.ainvoke({"runtime": runtime, "emitter": emitter})

            planned_clips = int(runtime.planned_clip_count or len(runtime.ranked_highlights) or 0)
            rendered_clips = len(runtime.rendered_files or [])
            failed_clips = len(runtime.clip_failures or [])
            if planned_clips > 0 and rendered_clips <= 0:
                error_msg = (
                    f"no valid output clips rendered; planned={planned_clips}, "
                    f"failed={failed_clips}"
                )
                await update_video_task(task.id, status=JobStatus.FAILED, progress=100, error=error_msg)
                await increment_job_counters(job_id, failed=1)
                await ws_hub.broadcast(
                    job_id,
                    WsVideoFailedEvent(
                        job_id=job_id,
                        video_stem=task.video_stem,
                        error=format_error("NO_VALID_OUTPUT", error_msg),
                    ),
                )
                _cleanup_task_intermediates(task, config)
                continue

            task_status = (
                JobStatus.PARTIAL
                if failed_clips > 0 or (planned_clips > 0 and rendered_clips < planned_clips)
                else JobStatus.DONE
            )
            await update_video_task(task.id, status=task_status, progress=100)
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
                WsVideoDoneEvent(job_id=job_id, video_stem=task.video_stem, output_dir=task.output_dir),
            )
            _cleanup_task_intermediates(task, config)

        except JobCancelledError as exc:
            # 闂傚倸鍊烽悞锕€顪冮崹顕呯劷闁秆勵殔缁€澶屸偓骞垮劚椤︻垶寮伴妷锔剧闁瑰瓨鐟ラ悘鈺呮煟椤撶噥娈滈柡灞糕偓鎰佸悑闁告劑鍔岄‖瀣煕閻斿憡鍊愭慨濠冩そ楠炴劖鎯旈敐鍌氼潓缂備胶鍋撳妯肩矓瑜版帒绠栭柕澶嗘櫆閺呮煡鏌涢妷锝呭妞ゅ孩绋掓穱濠囶敃閿旂粯娈ラ梺缁樺釜缁犳垿鎮鹃悜钘夎摕闁靛濡囬崢閬嶆⒑閸濆嫬鈧粙濡撮埀顒勬煕鐎ｎ偅宕岀€规洘锕㈤獮鎾诲箳閹垮啫鎮戦梻鍌氬€风粈渚€骞夐敓鐘冲仭闁挎洖鍊归崑瀣繆閵堝懎鏆熼柣顓熸崌閺岋綁骞嬮敐鍛呮捇鏌￠崪浣稿⒋闁诡喗锕㈤幃娆撳级閹寸姳鍠婄紓鍌欑贰閸犳氨鍒掗鐐茬疄闁靛鍎弨浠嬫煕閺囥劌浜炲ù鐘层偢濮婅櫣鎷犻垾铏亶濡炪們鍔岄悧蹇撐ｉ幇鏉跨婵°倕锕ラ弲锝夋⒑缂佹◤顏勎熸繝鍥ф辈妞ゆ巻鍋撻柍?闂傚倸鍊风粈渚€骞夐敓鐘茬闁糕剝绋戝婵囥亜閺冨倸浜炬繛鍫熸倐濮婄粯鎷呴崨濠傛殘濠殿喖锕︾划顖炲箞閵娧€鍋撳☉娅亪顢?
            logger.info("ai_video_task_cancelled", job_id=job_id, video_stem=task.video_stem)
            await update_video_task(task.id, status=JobStatus.CANCELLED, error=str(exc))
            await ws_hub.broadcast(
                job_id,
                WsVideoFailedEvent(job_id=job_id, video_stem=task.video_stem, error="job cancelled"),
            )
            break  # 闂傚倷娴囧畷鍨叏閹绢喖绠规い鎰剁畱閻ゎ噣鏌涜椤ㄥ懘宕?pending_tasks 闂備浇顕уù鐑藉极婵犳艾纾诲┑鐘插暟椤╂煡鏌ｉ幇顖涱仩鐎规挷绶氶弻娑㈠焺閸愵亖濮囬梺鍝勬媼閸撶喖骞冨鈧幃娆戞崉鏉炵増鐫忛梻浣藉吹閸犳劗鎹㈤崼銉ヨ摕婵炴垯鍨圭粻娑欍亜閹烘垵鈧劙濮€閻橆偅鏂€濡炪倖姊归崕铏濠婂嫨浜滈柡鍌濇硶缁犺鈹戦敍鍕幋濠碉紕鍏樻俊鐑藉閳ュ磭妯佸┑鐘垫暩閸嬬娀骞撻鍡楃筏濡わ絽鍟崑锟犳煏婢舵盯妾繛?

        except Exception as exc:
            # 闂傚倸鍊风粈渚€骞夐敓鐘偓鍐幢濡炴洘妞藉浠嬪Ω閿旂晫褰块梻浣稿悑娴滀粙宕曟潏鈺傤偨闁绘劕鎼痪褔鏌涢顐簻濞存粠鍨抽幃顔尖攽閸モ晝顔曢梺鐟邦嚟閸嬬偟浜搁鐘电＜濠㈣泛顑呴埢鏇㈡煙閾忣偆鎳囨鐐差儔閺佸啴鍩€椤掆偓铻炴俊顖涚湽娴滄粓鏌熼幑鎰【闁哄鍨剁换娑㈠醇閿濆骸娈梺?job闂傚倸鍊烽悞锔锯偓绗涘懐鐭欓柟杈鹃檮閸庢銆掑锝呬壕闂佽鍠楃划鎾诲极閸岀偞鍤嶉柕澶堝€栭崬澶愭⒒娴ｈ鍋犻柛搴ｅ劋缁傚秹宕奸弴鐐叉優婵犮垼鍩栭崝鏍偂閺囥垺鐓欓柣鎰靛墻濞堟棃鏌熼崘鑼鐎规洖鎼埥澶婎潩鏉堚晪绱冲┑鐐存尰閼规儳煤閵堝宓侀柟鐑樻⒒绾惧吋淇婇妶鍌氫壕闂佺懓鍟跨换鎺斿垝濞嗘劕绶為柟閭﹀墰閸旓箑顪冮妶鍡楃瑨閻庢凹鍙冮幃鐐烘倷椤戝彞绨诲銈嗘尵閸犲海绮缁辨帡鍩€椤掍礁绶炵€光偓閳ь剙螞椤栨稏浜滈柟鐐殔閸燁垶鎮橀崱娆戠＝濞达綀娅ｇ敮娑氣偓鍏夊亾缂佸顑欓崵鏇熴亜閹扳晛鈧绮堥崟顖涚厽婵☆垰鍚嬮弳鈺侇潰閸パ€鏀介柣鎰▕閸ょ喎鈹戦鈧粻鏍€佸鎰佹Ъ闂侀€涚┒閸旀垿骞冮姀銈呯闁绘挸瀛╅悾閬嶆⒒娴ｇ儤鍤€闁宦板妿閺侇噣鏁撻悩鍐蹭粧闂佺懓澧界划顖炴偂閺囥垺鐓欓弶鍫熷劤椤╊剛绱掓潏鈺侇暭闁靛洤瀚伴、鏇㈠閳轰礁澹夐梻?            logger.exception("ai_video_task_failed_skip", job_id=job_id, video_stem=task.video_stem)
            await update_video_task(task.id, status=JobStatus.FAILED, error=str(exc))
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

    outputs = _collect_output_documents(output_root)
    output_metrics = _summarize_output_documents(outputs)
    planned_clips = output_metrics["planned_clips"]
    rendered_clips = output_metrics["rendered_clips"]
    failed_clips = output_metrics["failed_clips"]

    if await is_cancel_requested(job_id):
        final_status = JobStatus.CANCELLED
    elif rendered_clips <= 0 and (failed > 0 or planned_clips > 0):
        final_status = JobStatus.FAILED
    elif failed > 0 or failed_clips > 0 or (planned_clips > 0 and rendered_clips < planned_clips):
        final_status = JobStatus.PARTIAL
    else:
        final_status = JobStatus.DONE

    config = await get_app_config()
    cleanup_result = {
        "scheduled": True,
        "metadata_removed_after_summary": True,
    }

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
                "pipeline": "ai",
                "final_status": final_status.value,
                "planned_clips": planned_clips,
                "rendered_clips": rendered_clips,
                "failed_clips": failed_clips,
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

    # Summary and per-drama manifests are only temporary bookkeeping for the
    # current run. Delete them after output aggregation has completed.
    final_cleanup = cleanup_job_artifacts(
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
    if final_cleanup.get("warnings"):
        logger.warning("final_artifact_cleanup_failed", warnings=final_cleanup["warnings"])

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


def _collect_output_documents(output_root: Path) -> list[dict]:
    """Collect per-drama output docs for job_summary.json."""
    if not output_root.exists():
        return []

    result: list[dict] = []
    for drama_dir in sorted([p for p in output_root.iterdir() if p.is_dir() and p.name != "_jobs"]):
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

        result.append(
            {
                "drama_name": manifest.get("drama_name") or drama_dir.name,
                "output_dir": str(drama_dir),
                "manifest_path": str(manifest_path) if manifest_path.is_file() else "",
                "description_files": description_files,
                "video_files": mp4_files,
                "planned_clip_count": int(manifest.get("planned_clip_count") or 0),
                "rendered_clip_count": int(manifest.get("rendered_clip_count") or len(assets) or len(mp4_files)),
                "failed_clip_count": int(manifest.get("failed_clip_count") or 0),
                "clip_count": len(assets) or len(mp4_files),
                "clip_failures": manifest.get("clip_failures") or [],
                "source_tail_count": len(manifest.get("source_tail_manifest") or []),
            }
        )
    return result


def _summarize_output_documents(outputs: list[dict]) -> dict[str, int]:
    """Summarize clip counts from collected output documents."""
    planned = 0
    rendered = 0
    failed = 0
    for item in outputs:
        item_planned = int(item.get("planned_clip_count") or 0)
        item_rendered = int(item.get("rendered_clip_count") or item.get("clip_count") or 0)
        item_failed = int(item.get("failed_clip_count") or 0)
        planned += item_planned or item_rendered
        rendered += item_rendered
        failed += item_failed
    return {
        "planned_clips": planned,
        "rendered_clips": rendered,
        "failed_clips": failed,
    }
