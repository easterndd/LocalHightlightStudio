import json
import os
import shutil
import time
from typing import Any, Dict, Iterable, Optional


EVENT_PREFIX = "[PIPELINE_EVENT]"

STEP_NAMES = {
    1: "收集视频文件",
    2: "预处理视频",
    3: "上传视频",
    4: "获取时间轴",
    5: "写入时间轴",
    6: "合并长视频",
    7: "添加水印",
    8: "切割高光片段",
    9: "添加片尾",
    10: "发布并清理文件",
}

# These are cumulative start positions. Keep the single source of truth here.
STEP_BASE_PERCENT = {
    1: 0,
    2: 8,
    3: 20,
    4: 32,
    5: 47,
    6: 50,
    7: 60,
    8: 75,
    9: 90,
    10: 98,
    11: 100,
}


def overall_percent(step: int, step_percent: float) -> int:
    step = max(1, min(10, int(step)))
    percent = max(0.0, min(100.0, float(step_percent)))
    start = STEP_BASE_PERCENT[step]
    end = STEP_BASE_PERCENT[step + 1]
    return int(round(start + (end - start) * percent / 100.0))


def emit_event(event: str, **payload: Any) -> Dict[str, Any]:
    data = {
        "event": event,
        "timestamp": time.time(),
        **payload,
    }
    print(
        f"{EVENT_PREFIX} {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}",
        flush=True,
    )
    return data


def emit_step_progress(
    step: int,
    completed: int = 0,
    total: int = 0,
    percent: Optional[float] = None,
    message: str = "",
    eta_seconds: Optional[float] = None,
    **extra: Any,
) -> Dict[str, Any]:
    if percent is None:
        percent = (completed / total * 100.0) if total else 0.0
    percent = max(0.0, min(100.0, float(percent)))
    return emit_event(
        "step_progress",
        step=step,
        step_name=STEP_NAMES.get(step, f"步骤{step}"),
        completed=completed,
        total=total,
        percent=round(percent, 2),
        overall_percent=overall_percent(step, percent),
        message=message,
        eta_seconds=eta_seconds,
        **extra,
    )


def emit_step_failed(
    step: int,
    message: str,
    code: str = "STEP_FAILED",
    **extra: Any,
) -> Dict[str, Any]:
    return emit_event(
        "step_failed",
        step=step,
        step_name=STEP_NAMES.get(step, f"步骤{step}"),
        code=code,
        message=message,
        **extra,
    )


def validate_final_video(path: str, expected_resolution=None) -> Dict[str, Any]:
    result = {
        "path": os.path.abspath(path),
        "valid": False,
        "has_video": False,
        "has_audio": False,
        "duration": 0.0,
        "width": 0,
        "height": 0,
        "error": "",
    }
    if not os.path.isfile(path):
        result["error"] = "文件不存在"
        return result
    if os.path.getsize(path) <= 0:
        result["error"] = "文件为空"
        return result

    try:
        import config as config_module
        from media_probe import probe_media_info

        configured_probe = getattr(config_module, "FFPROBE_EXE", "ffprobe")
        if not os.path.isfile(configured_probe) and not shutil.which(configured_probe):
            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            candidates = (
                os.path.join(project_root, "ffmpeg-8.1-essentials_build", "bin", "ffprobe.exe"),
                os.path.join(project_root, "ffmpeg", "bin", "ffprobe.exe"),
            )
            for candidate in candidates:
                if os.path.isfile(candidate):
                    config_module.FFPROBE_EXE = candidate
                    break

        info = probe_media_info(path)
        result.update(
            has_video=bool(info.get("has_video")),
            has_audio=bool(info.get("has_audio")),
            duration=float(info.get("duration") or 0.0),
            width=int(info.get("width") or 0),
            height=int(info.get("height") or 0),
        )
        result["valid"] = (
            result["has_video"]
            and result["has_audio"]
            and result["duration"] > 0.05
        )
        if not result["valid"]:
            result["error"] = "缺少音视频流或时长无效"
        if result["valid"] and expected_resolution:
            expected_width, expected_height = expected_resolution
            if result["width"] != int(expected_width) or result["height"] != int(expected_height):
                result["valid"] = False
                result["error"] = (
                    f"输出分辨率不匹配: expected={expected_width}x{expected_height}, "
                    f"actual={result['width']}x{result['height']}"
                )
    except Exception as exc:
        result["error"] = str(exc)
    return result


def write_result_manifest(
    output_dir: str,
    drama_name: str,
    status: str,
    expected_clips: int,
    outputs: Iterable[Dict[str, Any]],
    warnings=None,
    failed_step=None,
    extra: Optional[Dict[str, Any]] = None,
) -> str:
    output_list = list(outputs)
    manifest = {
        "version": 1,
        "drama_name": drama_name,
        "status": status,
        "expected_clips": int(expected_clips),
        "actual_clips": sum(1 for item in output_list if item.get("valid")),
        "outputs": output_list,
        "warnings": list(warnings or []),
        "failed_step": failed_step,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if extra:
        manifest.update(extra)
    os.makedirs(output_dir, exist_ok=True)
    final_path = os.path.join(output_dir, "result_manifest.json")
    temp_path = final_path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
    os.replace(temp_path, final_path)
    return final_path


def parse_event_line(line: str) -> Optional[Dict[str, Any]]:
    if not line.startswith(EVENT_PREFIX):
        return None
    payload = line[len(EVENT_PREFIX):].strip()
    try:
        data = json.loads(payload)
    except (TypeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and data.get("event") else None
