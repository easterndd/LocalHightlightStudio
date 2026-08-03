"""
SenseVoice ASR 提供者（语音识别）。
本地模型优先，若不可用则回退到在线模型。
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from app.core.logging import get_logger
from app.core.model_paths import modelscope_cache_dir, sensevoice_available, sensevoice_dir
from app.media.ffmpeg_utils import _ffmpeg_cmd
from app.media.process_utils import hidden_process_kwargs
from app.pipeline.types import AsrSegment, AsrWord

logger = get_logger(__name__)

_sensevoice_model = None

# funasr 用 repo id 加载 SenseVoiceSmall（不能用本地目录路径，会因缺远程 model.py 失败）。
# 模型需放在 <MODELSCOPE_CACHE>/models/iic/SenseVoiceSmall/ 下，funasr 离线找到。
SENSEVOICE_REPO_ID = "iic/SenseVoiceSmall"


def _ensure_modelscope_cache_env() -> None:
    """设置 MODELSCOPE_CACHE 指向随包模型，使 funasr 离线加载 SenseVoice。

    必须在 import funasr / AutoModel 之前设置，且用 OS 原生路径（Windows 下
    sentencepiece C 扩展对混合斜杠路径解析会失败）。
    """
    cache_dir = str(modelscope_cache_dir())
    if cache_dir and os.getenv("MODELSCOPE_CACHE") != cache_dir:
        os.environ["MODELSCOPE_CACHE"] = cache_dir
        logger.info("modelscope_cache_set", cache=cache_dir)


def _patch_modelscope_offline() -> None:
    """patch modelscope 的 snapshot_download 默认 local_files_only=True。

    funasr 加载 SenseVoice 时会调 modelscope.snapshot_download 校验/下载模型，
    随包已有完整模型时无需联网，强制 local_files_only 避免每次加载重新下载 893MB。
    缓存无文件时 local_files_only 会抛错，此时回退原行为（联网下载）。
    """
    try:
        import modelscope.hub.snapshot_download as _sd
        if getattr(_sd.snapshot_download, "_aiclip_patched", False):
            return
        _orig = _sd.snapshot_download

        def _patched(*args, **kwargs):
            if kwargs.get("local_files_only") is None:
                kwargs["local_files_only"] = True
            try:
                return _orig(*args, **kwargs)
            except Exception:
                # 本地缓存不完整，回退联网下载
                kwargs["local_files_only"] = False
                logger.warning("modelscope_offline_miss_fallback_online")
                return _orig(*args, **kwargs)

        _patched._aiclip_patched = True
        _sd.snapshot_download = _patched
        logger.info("modelscope_offline_patched")
    except Exception as exc:
        logger.warning("modelscope_patch_failed", error=str(exc))


def _load_model():
    """加载 SenseVoice 模型（惰性）。"""
    global _sensevoice_model
    if _sensevoice_model is not None:
        return _sensevoice_model

    import time
    t0 = time.perf_counter()
    try:
        _ensure_modelscope_cache_env()
        _patch_modelscope_offline()
        # sensevoice_dir() 会自动处理中文路径（复制到英文临时目录）+ 恢复被删小文件
        # 加载前校验关键文件完整，缺失则明确报错（而非 funasr 晦涩的 bpe Not found）
        local_dir = sensevoice_dir()
        required = ["model.pt", "chn_jpn_yue_eng_ko_spectok.bpe.model", "am.mvn", "config.yaml", "tokens.json"]
        missing = [f for f in required if not (local_dir / f).is_file()]
        if missing:
            msg = (f"SenseVoice 模型文件不完整，缺失 {missing}。"
                   f"请检查 {local_dir} 目录，或重新获取 models 目录。")
            logger.error("sensevoice_files_missing", missing=missing, path=str(local_dir))
            raise RuntimeError(msg)
        from funasr import AutoModel
        logger.info("sensevoice_loading", repo=SENSEVOICE_REPO_ID,
                    local_available=sensevoice_available(), local_path=str(local_dir))
        # A complete local repository must be loaded by path. Passing the
        # ModelScope id makes FunASR revalidate/download the 893MB artifact
        # even when every required file is already present.
        model_source = str(local_dir) if sensevoice_available() else SENSEVOICE_REPO_ID
        _sensevoice_model = AutoModel(
            model=model_source,
            trust_remote_code=False,
            # 离线/受限网络友好：禁用 FunASR 启动时对 pypi 的版本检查
            # （check_for_update 内 requests.get 无超时，会阻塞模型加载）
            disable_update=True,
            # SenseVoice 自带分段，无需外部 VAD/标点模型，避免联网拉取额外模型
            vad_model=None,
            punc_model=None,
        )
        logger.info("sensevoice_loaded", elapsed=round(time.perf_counter() - t0, 2))
        return _sensevoice_model
    except Exception as exc:
        # 不再静默回退：模型加载失败时明确报错，让用户知道环境有问题，
        # 而不是用模拟数据掩盖（模拟数据会导致高光片段质量劣化且难排查）。
        logger.error("sensevoice_load_failed", elapsed=round(time.perf_counter() - t0, 2), error=str(exc))
        raise RuntimeError(f"SenseVoice 模型加载失败: {exc}") from exc


def _seconds(value: object, *, chunk_dur: float) -> float | None:
    """Normalize FunASR seconds/milliseconds to seconds."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if seconds < 0:
        return None
    if chunk_dur > 0 and seconds > chunk_dur * 10:
        seconds /= 1000.0
    return seconds


def _timestamp_bounds(raw: object, *, chunk_dur: float) -> tuple[float, float] | None:
    """Read sentence or token timestamp arrays from supported FunASR versions."""
    if not isinstance(raw, (list, tuple)) or not raw:
        return None
    values: list[float] = []
    for entry in raw:
        items = entry[:2] if isinstance(entry, (list, tuple)) else (entry,)
        for value in items:
            parsed = _seconds(value, chunk_dur=chunk_dur)
            if parsed is not None:
                values.append(parsed)
    return (min(values), max(values)) if len(values) >= 2 else None


def _item_words(item: dict, *, time_offset: float, chunk_dur: float) -> list[AsrWord]:
    """Preserve word/character timing where the ASR backend supplies it."""
    raw_words = item.get("words") or item.get("word_info") or []
    if not isinstance(raw_words, list):
        return []
    words: list[AsrWord] = []
    for raw_word in raw_words:
        if not isinstance(raw_word, dict):
            continue
        text = str(raw_word.get("text") or raw_word.get("word") or "").strip()
        start = _seconds(raw_word.get("start"), chunk_dur=chunk_dur)
        end = _seconds(raw_word.get("end"), chunk_dur=chunk_dur)
        if not text or start is None or end is None or end < start:
            continue
        try:
            confidence = max(0.0, min(float(raw_word.get("confidence", raw_word.get("score", 1.0))), 1.0))
        except (TypeError, ValueError):
            confidence = 1.0
        words.append(AsrWord(text, start + time_offset, end + time_offset, confidence))
    return words


def _asr_one_chunk(model, video_path: Path, time_offset: float, chunk_dur: float) -> list[AsrSegment]:
    """识别单个 chunk，返回带 time_offset 偏移的 AsrSegment 列表。

    内存不足时逐级降低 batch_size_s 重试；全部失败则返回该 chunk 的模拟片段（不抛错）。
    """
    result = None
    for batch_s in (60, 30, 15, 10, 5):
        try:
            result = model.generate(input=str(video_path), batch_size_s=batch_s)
            break
        except Exception as exc:
            logger.warning("asr_chunk_retry", batch_size_s=batch_s, error=str(exc)[:120])
            if batch_s == 5:
                # 不再生成伪对白；空结果会在评分阶段安全降级。
                logger.warning("asr_chunk_unavailable", time_offset=time_offset, chunk_dur=round(chunk_dur, 1))
                return []
    if result is None:
        logger.warning("asr_chunk_no_result", time_offset=time_offset)
        return []
    segments = []
    if isinstance(result, list):
        items: list[tuple[str, dict, tuple[float, float] | None]] = []
        for item in result:
            if isinstance(item, dict):
                text = str(item.get("text") or item.get("sentence") or "")
                start = _seconds(item.get("start"), chunk_dur=chunk_dur)
                end = _seconds(item.get("end"), chunk_dur=chunk_dur)
                bounds = (
                    (start, end)
                    if start is not None and end is not None and end >= start
                    else _timestamp_bounds(item.get("timestamp") or item.get("timestamps"), chunk_dur=chunk_dur)
                )
                items.append((text, item, bounds))
            else:
                items.append((str(item), {}, None))

        # 旧模型可能不给时间戳。此时仅按文本长度估算位置并显式降置信度，
        # 不再使用固定 3 秒片段制造错误的剪辑边界。
        total_chars = sum(max(len(text.strip()), 1) for text, _, bounds in items if text.strip() and bounds is None)
        estimated_cursor = 0.0
        for text, item, bounds in items:
            text = text.strip()
            if not text:
                continue
            timing_estimated = bounds is None
            if bounds is None:
                share = chunk_dur * max(len(text), 1) / max(total_chars, 1)
                start, end = estimated_cursor, min(chunk_dur, estimated_cursor + share)
                estimated_cursor = end
            else:
                start, end = bounds
            try:
                confidence = max(
                    0.0,
                    min(float(item.get("confidence", item.get("score", 0.55 if timing_estimated else 1.0))), 1.0),
                )
            except (TypeError, ValueError):
                confidence = 0.55 if timing_estimated else 1.0
            segments.append(AsrSegment(
                start=start + time_offset,
                end=end + time_offset,
                text=text,
                emotion=str(item.get("emotion") or item.get("emo") or ""),
                event=str(item.get("event") or item.get("audio_event") or ""),
                confidence=confidence,
                timing_estimated=timing_estimated,
                source="sensevoice",
                words=_item_words(item, time_offset=time_offset, chunk_dur=chunk_dur),
            ))
    if not segments:
        logger.warning("asr_chunk_empty", time_offset=time_offset, chunk_dur=round(chunk_dur, 1))
    return segments


def _run_ffmpeg_chunk(src: Path, dst: Path, start: float, end: float) -> tuple:
    """用 ffmpeg 提取视频片段（流拷贝，极快）。同步调用。"""
    import subprocess
    duration = max(end - start, 0.5)
    cmd = [
        _ffmpeg_cmd(), "-y",
        "-ss", f"{start:.3f}",
        "-i", str(src),
        "-t", f"{duration:.3f}",
        "-c", "copy",
        "-movflags", "+faststart",
        str(dst),
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=60, **hidden_process_kwargs())
    return proc.returncode, "", proc.stderr.decode("utf-8", "replace") if proc.stderr else ""


async def transcribe_video(video_path: Path, duration_sec: float, enabled: bool = True) -> list[AsrSegment]:
    """异步语音识别。enabled=False 时返回空结果，不伪造对白。"""
    return await asyncio.to_thread(transcribe_video_sync, video_path, duration_sec, enabled)


def transcribe_video_sync(video_path: Path, duration_sec: float, enabled: bool = True) -> list[AsrSegment]:
    """同步语音识别（在线程池中执行）。

    enabled=False 时走模拟片段（合法关闭）；enabled=True 时模型加载/推理失败直接抛错。
    长视频（>10分钟）先按 chunk 切分音频再逐段识别，降低单次内存峰值。
    """
    import time
    if not enabled:
        logger.info("asr_disabled", duration=round(duration_sec, 2))
        return []

    model = _load_model()

    logger.info("asr_generate_start", video=str(video_path), duration=round(duration_sec, 2))
    t0 = time.perf_counter()

    # 长视频分段策略：>10分钟先切成 10 分钟 chunk 逐段识别，避免一次性载入大音频爆内存
    CHUNK_SEC = 600  # 10分钟/chunk
    all_segments: list[AsrSegment] = []

    if duration_sec <= CHUNK_SEC * 1.5:
        # 短视频直接整体识别
        all_segments = _asr_one_chunk(model, video_path, 0.0, duration_sec)
    else:
        # 长视频分段识别
        import tempfile
        tmp_dir = Path(tempfile.mkdtemp(prefix="aiclip_asr_chunk_"))
        try:
            num_chunks = int(duration_sec // CHUNK_SEC) + 1
            logger.info("asr_chunking", duration=round(duration_sec, 2), chunks=num_chunks, chunk_sec=CHUNK_SEC)
            for ci in range(num_chunks):
                chunk_start = ci * CHUNK_SEC
                chunk_end = min((ci + 1) * CHUNK_SEC, duration_sec)
                if chunk_start >= duration_sec:
                    break
                # 提取 chunk 音频+视频片段到临时文件
                chunk_path = tmp_dir / f"chunk_{ci:03d}.mp4"
                code, _, _ = _run_ffmpeg_chunk(video_path, chunk_path, chunk_start, chunk_end)
                if code != 0 or not chunk_path.exists():
                    logger.warning("asr_chunk_extract_failed", chunk=ci, start=chunk_start, end=chunk_end)
                    continue
                # 逐 chunk 识别
                chunk_segs = _asr_one_chunk(model, chunk_path, chunk_start, chunk_end - chunk_start)
                all_segments.extend(chunk_segs)
                # 识别完立即删除 chunk 文件释放磁盘
                try:
                    chunk_path.unlink()
                except Exception:
                    pass
        finally:
            import shutil
            shutil.rmtree(str(tmp_dir), ignore_errors=True)

    gen_elapsed = time.perf_counter() - t0
    logger.info("asr_generate_done", elapsed=round(gen_elapsed, 2),
                segments=len(all_segments),
                text_len=sum(len(s.text) for s in all_segments))
    if not all_segments:
        logger.warning("asr_all_chunks_empty", duration=round(duration_sec, 2))
    return all_segments


def _fallback_segments(duration_sec: float, time_offset: float = 0.0) -> list[AsrSegment]:
    """兼容旧调用的模拟片段；评分阶段会明确忽略它们。"""
    window = 8.0
    segments = []
    start = 0.0
    idx = 0
    while start < duration_sec and idx < 12:
        end = min(start + window, duration_sec)
        segments.append(AsrSegment(
            start=start + time_offset,
            end=end + time_offset,
            text=f"对话片段{idx + 1}",
            emotion="neutral",
            event="speech",
            confidence=0.0,
            is_fallback=True,
            source="fallback",
        ))
        start = end
        idx += 1
    return segments
