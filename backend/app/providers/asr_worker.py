"""Crash-isolated local faster-whisper worker.

This module is launched by the backend in a separate Python process.  Native
ASR libraries can block or terminate in ways that asyncio cannot interrupt;
process isolation makes the timeout enforceable and keeps the desktop backend
alive.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from app.providers.asr_cuda_diagnostics import cuda_diagnostics


_CUDA_DLL_HANDLES: list[Any] = []
_CUDA_DLL_PATHS: list[str] = []
_CPU_DEVICE_VALUES = {"cpu", "0", "false", "off", "no"}


def _int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _registered_python_sites() -> list[Path]:
    """Read 64-bit CPython's PEP 514 registrations without running Python."""
    import winreg

    sites = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Python\PythonCore") as versions:
                for index in range(winreg.QueryInfoKey(versions)[0]):
                    version = winreg.EnumKey(versions, index)
                    try:
                        with winreg.OpenKey(versions, rf"{version}\InstallPath") as key:
                            install_path = winreg.QueryValue(key, None)
                        if install_path:
                            sites.append(Path(install_path) / "Lib" / "site-packages")
                    except OSError:
                        continue
        except OSError:
            continue
    return sites


def _python_runtime_sites() -> list[Path]:
    return [*(Path(entry) for entry in sys.path if entry), *_registered_python_sites()]


def _windows_cuda_runtime_dirs(*, require_cudnn: bool = True) -> list[Path]:
    """Prefer a complete set from one source to mixing installed CUDA releases."""
    required = ("cublas64_12.dll", "cublasLt64_12.dll")
    if require_cudnn:
        required += ("cudnn64_9.dll",)
    groups: list[list[Path]] = []
    configured = os.environ.get("LHS_CUDA_RUNTIME_DIR", "").strip().strip('"')
    if configured:
        groups.append([Path(configured), Path(configured) / "bin"])
    if getattr(sys, "frozen", False):
        sidecar = Path(sys.executable).resolve().parent
        groups.append([sidecar / "cuda" / "bin"])
        groups.append([sidecar.parent / "cuda" / "bin"])

    system_dirs = [Path(entry.strip('"')) for entry in os.get_exec_path() if entry]
    cuda_home = os.environ.get("CUDA_PATH", "").strip().strip('"')
    if cuda_home:
        system_dirs.insert(0, Path(cuda_home) / "bin")
    groups.append(system_dirs)

    for site in _python_runtime_sites():
        groups.append([
            site / "nvidia" / package / "bin"
            for package in ("cublas", "cudnn", "cuda_runtime", "cuda_nvrtc")
        ])

    companions = (*required, "cudart64_12.dll", "nvrtc64_120_0.dll")
    for group in groups:
        directories = list(dict.fromkeys(path for path in group if path.is_absolute() and path.is_dir()))
        if all(any((path / name).is_file() for path in directories) for name in required):
            return [path for path in directories if any((path / name).is_file() for name in companions)]
    return []


def _register_cuda_runtime_dlls(directories: list[Path]) -> None:
    additions = []
    for directory in directories:
        path = str(directory.resolve())
        if path not in _CUDA_DLL_PATHS:
            _CUDA_DLL_HANDLES.append(os.add_dll_directory(path))
            _CUDA_DLL_PATHS.append(path)
            additions.append(path)
    if additions:
        os.environ["PATH"] = os.pathsep.join([*additions, os.environ.get("PATH", "")])


def _cuda_compute() -> tuple[str, str]:
    import ctranslate2  # type: ignore

    if os.name == "nt":
        version = re.match(r"(\d+)\.(\d+)", getattr(ctranslate2, "__version__", ""))
        native_cuda_conv = bool(version and tuple(map(int, version.groups())) >= (4, 9))
        runtime_dirs = _windows_cuda_runtime_dirs(require_cudnn=not native_cuda_conv)
        if not runtime_dirs:
            required = "cublas64_12.dll, cublasLt64_12.dll"
            if not native_cuda_conv:
                required += ", cudnn64_9.dll"
            raise RuntimeError(f"未找到完整的 NVIDIA 推理运行库（{required}），请检查安装包的 sidecar/cuda/bin")
        _register_cuda_runtime_dlls(runtime_dirs)
    return "cuda", _gpu_compute_type(ctranslate2)


def _device() -> tuple[str, str]:
    if os.environ.get("LHS_ASR_DEVICE", "auto").strip().lower() in _CPU_DEVICE_VALUES:
        return "cpu", "int8"
    try:
        return _cuda_compute()
    except Exception:
        pass
    return "cpu", "int8"


def _gpu_compute_type(ctranslate2) -> str:
    supported = ctranslate2.get_supported_compute_types("cuda")
    preferred = os.environ.get("LHS_ASR_COMPUTE_TYPE", "int8_float16").strip()
    if os.environ.get("LHS_ASR_GPU_ATTEMPT") and os.environ.get("LHS_ASR_COMPUTE_TYPE"):
        if preferred not in supported:
            raise RuntimeError(f"GPU 不支持指定计算类型 {preferred}，支持 {sorted(supported)}")
        return preferred
    for candidate in (preferred, "int8_float16", "float16", "int8"):
        if candidate in supported:
            return candidate
    raise RuntimeError("GPU 不支持当前 Whisper 模型的计算类型")


def _transcribe_gpu_only(media: Path, backend: str, gpu_marker: Path | None) -> dict[str, Any]:
    """Use one GPU provider so the parent can retry in a clean worker."""
    if gpu_marker is not None:
        gpu_marker.write_text(backend, encoding="ascii")
    compute = None
    try:
        if backend == "rocm":
            from app.providers.asr_rocm import load_ctranslate2

            compute = ("cuda", _gpu_compute_type(load_ctranslate2()))
        else:
            compute = _cuda_compute()
        payload = _transcribe_once(media, compute)
        if payload["status"] == "empty" or _has_usable_text(payload):
            payload["gpu_backend"] = backend
            return payload
        raise RuntimeError("Whisper 返回了无效字幕")
    except Exception as exc:
        return {
            "schema_version": 1, "status": "retry", "error": f"{type(exc).__name__}: {exc}",
            "compute_type": compute[1] if compute else os.getenv("LHS_ASR_COMPUTE_TYPE", ""),
            "diagnostics": cuda_diagnostics(_CUDA_DLL_PATHS) if backend == "cuda" else {},
        }


def _model_path() -> str:
    configured = os.environ.get("LHS_FASTER_WHISPER_MODEL", "").strip()
    if configured:
        return configured
    for candidate in _candidate_model_paths():
        if (candidate / "model.bin").is_file() and (candidate / "config.json").is_file():
            return str(candidate)
    return "turbo"


def _candidate_model_paths() -> list[Path]:
    roots: list[Path] = []
    bundled = os.environ.get("AICLIP_MODELS_DIR", "").strip()
    if bundled:
        roots.append(Path(bundled))
    roots.append(Path(__file__).resolve().parents[3] / "models")
    # Development convenience for this workstation: the user already has a
    # complete faster-whisper-turbo model in the adjacent AI video project.
    roots.append(Path("D:/my project/AI video/ai-prepend-editor/resources/models"))
    return [root / "faster-whisper-turbo" for root in roots]


def _clean_text(value: object) -> str:
    text = str(value or "")
    text = re.sub(r"<\|[^|>]+\|>", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _punctuate(segments: list[dict[str, Any]], language: str) -> None:
    terminal = "。！？.!?；;：:…"
    for index, segment in enumerate(segments):
        text = _clean_text(segment.get("text"))
        if not text or text[-1] in terminal:
            segment["text"] = text
            continue
        following = _clean_text(segments[index + 1].get("text")) if index + 1 < len(segments) else ""
        duration = max(0.0, float(segment.get("end") or 0.0) - float(segment.get("start") or 0.0))
        if language in {"zh", "yue", "ja"}:
            mark = "，" if following and len(text) <= 2 and duration <= 1.2 else "。"
        else:
            mark = "."
        segment["text"] = f"{text}{mark}"


def _split_long_segments(
    segments: list[dict[str, Any]], maximum_chars: int, language: str = "zh"
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for segment in segments:
        text = _clean_text(segment.get("text"))
        words = segment.get("words") or []
        if words:
            group: list[dict[str, Any]] = []
            groups: list[list[dict[str, Any]]] = []
            char_count = 0
            for word in words:
                size = len(word["text"])
                if group and char_count + size > maximum_chars:
                    groups.append(group)
                    group = []
                    char_count = 0
                group.append(word)
                char_count += size
            groups.append(group)
            for part_index, group in enumerate(groups, 1):
                result.append({
                    **segment,
                    "id": f"{segment.get('id') or 'asr'}_{part_index:02d}",
                    "start": group[0]["start"],
                    "end": group[-1]["end"],
                    "text": _clean_text("".join(word["text"] for word in group)),
                    "words": group,
                })
            continue
        if len(text) <= maximum_chars:
            result.append({**segment, "text": text})
            continue
        parts: list[str] = []
        remainder = text
        while len(remainder) > maximum_chars:
            window = remainder[: maximum_chars + 1]
            cut = max(window.rfind(mark) for mark in "，、。！？!?；;：:")
            cut = maximum_chars if cut < max(8, maximum_chars // 2) else cut + 1
            part = remainder[:cut].strip("，、。！？!?；;：: ")
            if part:
                parts.append(part)
            remainder = remainder[cut:].lstrip("，、。！？!?；;：: ")
        if remainder:
            parts.append(remainder.strip("，、。！？!?；;：: "))

        start = float(segment.get("start") or 0.0)
        end = max(start, float(segment.get("end") or start))
        total = sum(max(1, len(part)) for part in parts)
        cursor = start
        for part_index, part in enumerate(parts, 1):
            share = max(1, len(part)) / max(total, 1)
            next_cursor = end if part_index == len(parts) else cursor + (end - start) * share
            result.append(
                {
                    **segment,
                    "id": f"{segment.get('id') or 'asr'}_{part_index:02d}",
                    "start": round(cursor, 3),
                    "end": round(next_cursor, 3),
                    "text": part,
                    "timing_estimated": True,
                }
            )
            cursor = next_cursor
    _punctuate(result, language)
    return result


def _transcribe_once(audio: Path, compute: tuple[str, str] | None = None) -> dict[str, Any]:
    device, compute_type = compute or _device()
    from faster_whisper import WhisperModel  # type: ignore

    model_name = _model_path()
    cpu_threads = _int_env("LHS_ASR_CPU_THREADS", min(6, os.cpu_count() or 1), 1, 16)
    model = WhisperModel(model_name, device=device, compute_type=compute_type, cpu_threads=cpu_threads)
    kwargs: dict[str, Any] = {
        "vad_filter": True,
        "vad_parameters": {
            "min_silence_duration_ms": _int_env("LHS_ASR_VAD_SILENCE_MS", 500, 100, 3000),
        },
        "beam_size": _int_env("LHS_ASR_BEAM_SIZE", 3, 1, 8),
        "word_timestamps": os.environ.get("LHS_ASR_WORD_TIMESTAMPS", "1").strip().lower() not in {"0", "false", "off"},
    }
    language = os.environ.get("LHS_ASR_LANGUAGE", "auto").strip().lower()
    if language and language != "auto":
        kwargs["language"] = language

    raw_segments, info = model.transcribe(str(audio), **kwargs)
    detected_language = str(getattr(info, "language", "") or "")
    segments: list[dict[str, Any]] = []
    for index, item in enumerate(raw_segments, 1):
        text = _clean_text(getattr(item, "text", ""))
        if not text:
            continue
        avg_logprob = float(getattr(item, "avg_logprob", -0.7) or -0.7)
        segments.append(
            {
                "id": f"asr_{index:04d}",
                "start": round(float(getattr(item, "start", 0.0) or 0.0), 3),
                "end": round(float(getattr(item, "end", 0.0) or 0.0), 3),
                "text": text,
                "confidence": 0.85 if avg_logprob >= -1.0 else 0.65,
                "words": [
                    {"text": word.word, "start": round(word.start, 3), "end": round(word.end, 3),
                     "confidence": word.probability}
                    for word in (getattr(item, "words", None) or [])
                    if word.word.strip() and word.end > word.start
                ],
            }
        )

    default_maximum = 26 if detected_language in {"zh", "yue", "ja"} else 70
    maximum_chars = _int_env("LHS_ASR_MAX_SEGMENT_CHARS", default_maximum, 12, 80)
    segments = _split_long_segments(segments, maximum_chars, detected_language)
    return {
        "schema_version": 1,
        "status": "ok" if segments else "empty",
        "engine": "faster_whisper",
        "ctranslate2_version": getattr(__import__("ctranslate2"), "__version__", "unknown"),
        "model": model_name,
        "device": device,
        "compute_type": compute_type,
        "language": detected_language,
        "language_probability": getattr(info, "language_probability", None),
        "segments": segments,
        "diagnostics": cuda_diagnostics(_CUDA_DLL_PATHS) if device == "cuda" else {},
    }


def _has_usable_text(payload: dict[str, Any]) -> bool:
    text = "".join(str(item.get("text") or "") for item in payload.get("segments") or [])
    visible = re.sub(r"<\|[^|>]+\|>", "", text).strip()
    return bool(visible) and visible.count("\ufffd") < max(3, int(len(visible) * 0.01))


def _segment_to_dict(segment: Any) -> dict[str, Any]:
    return {
        "start": round(float(getattr(segment, "start", 0.0) or 0.0), 3),
        "end": round(float(getattr(segment, "end", 0.0) or 0.0), 3),
        "text": str(getattr(segment, "text", "") or ""),
        "emotion": str(getattr(segment, "emotion", "") or ""),
        "event": str(getattr(segment, "event", "") or ""),
        "confidence": float(getattr(segment, "confidence", 1.0) or 1.0),
        "timing_estimated": bool(getattr(segment, "timing_estimated", False)),
        "is_fallback": bool(getattr(segment, "is_fallback", False)),
        "source": str(getattr(segment, "source", "sensevoice") or "sensevoice"),
    }


def _sensevoice_fallback(media: Path, duration_sec: float) -> dict[str, Any]:
    from app.core.logging import setup_logging
    from app.providers.sensevoice import _transcribe_video_sensevoice_sync

    if getattr(sys, "frozen", False):
        setup_logging()
    segments = [_segment_to_dict(item) for item in _transcribe_video_sensevoice_sync(media, duration_sec, True)]
    return {
        "schema_version": 1,
        "status": "ok" if segments else "empty",
        "engine": "sensevoice_fallback",
        "segments": segments,
    }


def _transcribe(media: Path, duration_sec: float, gpu_marker: Path | None = None) -> dict[str, Any]:
    engine = os.environ.get("LHS_ASR_ENGINE", "faster_whisper").strip().lower()
    if engine in {"sensevoice", "funasr"}:
        return _sensevoice_fallback(media, duration_sec)

    backend = os.getenv("LHS_ASR_GPU_ATTEMPT", "")
    if backend in {"rocm", "cuda"}:
        return _transcribe_gpu_only(media, backend, gpu_marker)

    compute = _device()
    using_gpu = compute[0] == "cuda"
    if using_gpu and gpu_marker is not None:
        gpu_marker.touch()
    try:
        payload = _transcribe_once(media, compute)
        if payload["status"] == "empty" or _has_usable_text(payload):
            if using_gpu:
                payload["gpu_backend"] = "cuda"
            return payload
    except Exception as gpu_or_auto_error:
        # Keeping the traceback also keeps the failed model and its native
        # allocations alive while the CPU retry loads a second model.
        error_type = type(gpu_or_auto_error).__name__
        error_detail = str(gpu_or_auto_error)
    else:
        error_type = "EmptyTranscript"
        error_detail = "faster-whisper returned empty or unusable text"

    if using_gpu:
        if gpu_marker is not None:
            gpu_marker.unlink(missing_ok=True)
        try:
            payload = _transcribe_once(media, ("cpu", "int8"))
            payload["fallback_reason"] = f"faster_whisper_gpu_to_cpu:{error_type}"
            payload.setdefault("diagnostics", {})["gpu_error"] = error_detail.replace("\n", " ")[-500:]
            if payload["status"] == "empty" or _has_usable_text(payload):
                return payload
        except Exception as cpu_error:
            error_type = type(cpu_error).__name__
            error_detail = f"GPU: {error_detail[:200]}; CPU: {str(cpu_error)[:200]}"

    try:
        payload = _sensevoice_fallback(media, duration_sec)
        payload["fallback_reason"] = f"faster_whisper_unavailable:{error_type}"
        payload.setdefault("diagnostics", {})["faster_whisper_error"] = error_detail.replace("\n", " ")[-500:]
        return payload
    except Exception as fallback_error:
        return {
            "schema_version": 1,
            "status": "failed",
            "engine": "unavailable",
            "segments": [],
            "error": f"ASR unavailable: {error_detail[:400]}; SenseVoice: {str(fallback_error)[:400]}",
        }


def main(args: list[str] | None = None) -> int:
    args = sys.argv[1:] if args is None else args
    gpu_marker = None
    try:
        if not 1 <= len(args) <= 3:
            raise ValueError("用法：python -m app.providers.asr_worker <media> [duration_sec] [result_path]")
        duration = float(args[1]) if len(args) >= 2 else 0.0
        gpu_marker = Path(args[2]).with_suffix(".gpu") if len(args) == 3 else None
        payload = _transcribe(Path(args[0]), duration, gpu_marker)
    except Exception as exc:
        payload = {
            "schema_version": 1,
            "status": "failed",
            "engine": "faster_whisper",
            "segments": [],
            "error": f"{type(exc).__name__}: {exc}",
        }
    # ASCII escaping keeps IPC reliable when the child inherits a GBK stdout
    # codec. json.loads restores the original Chinese text in the parent.
    encoded = json.dumps(payload, ensure_ascii=True)
    if len(args) == 3:
        Path(args[2]).write_text(encoded, encoding="utf-8")
        if gpu_marker is not None:
            gpu_marker.unlink(missing_ok=True)
    else:
        print(encoded, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
