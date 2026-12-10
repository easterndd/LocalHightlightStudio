"""
FFmpeg 工具集：探测视频信息、提取音频、渲染片段。
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from typing import Optional, Tuple

from app.core.logging import get_logger
from app.media.process_utils import hidden_process_kwargs

logger = get_logger(__name__)
concat_progress_callback = ContextVar("concat_progress_callback", default=None)


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _decode_process_output(data: bytes | None) -> str:
    if not data:
        return ""
    encodings = ["utf-8-sig", "utf-8"]
    if sys.platform == "win32":
        encodings.extend(["mbcs", "gbk", "cp936"])
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def encode_args(
    bitrate_kbps: int = 4000,
    max_bitrate_kbps: int | None = None,
    *,
    use_gpu: bool = True,
) -> list[str]:
    """视频编码参数段（GPU 加速代理）。延迟导入避免与 gpu_accel 的循环依赖。"""
    from app.media.gpu_accel import encode_args as _encode_args
    return _encode_args(bitrate_kbps, max_bitrate_kbps, use_gpu=use_gpu)


async def _run_video_encoders(input_args: list[str], output_args: list[str], output: Path):
    from app.media.gpu_accel import encoder_attempts
    from app.media.video_commands import _video_encode_args

    for codec in encoder_attempts():
        output.unlink(missing_ok=True)
        code, stdout, stderr = await run_cmd([*input_args, *_video_encode_args(codec), *output_args, str(output)])
        if code == 0 and output.is_file() and output.stat().st_size > 0:
            return code, stdout, stderr
    output.unlink(missing_ok=True)
    return code or 1, stdout, stderr


@dataclass
class VideoMetadata:
    """视频元数据。"""
    duration_sec: float
    width: int
    height: int
    fps: float
    codec: str
    audio_codec: str = ""
    sample_rate: int = 0
    channels: int = 0
    sample_aspect_ratio: str = "1:1"


# 全局缓存（惰性解析）
_ffmpeg_bin: Optional[str] = None
_ffprobe_bin: Optional[str] = None
_resolved: bool = False


def ffmpeg_missing_message() -> str:
    """返回 FFmpeg 未找到时的友好提示。"""
    return (
        "未检测到 FFmpeg（ffmpeg/ffprobe）。AI 高光剪辑需要 FFmpeg "
        "进行视频解析与片段导出。请安装后重启应用，例如："
        "winget install Gyan.FFmpeg，或将 ffmpeg/bin 目录加入系统 PATH。"
    )


def _executable_names() -> Tuple[str, str]:
    """返回当前平台 ffmpeg/ffprobe 的可执行文件名。"""
    if sys.platform == "win32":
        return ("ffmpeg.exe", "ffprobe.exe")
    return ("ffmpeg", "ffprobe")


def _candidate_bin_dirs() -> list[Path]:
    """收集可能包含 ffmpeg/ffprobe 的目录。"""
    ffmpeg_name, ffprobe_name = _executable_names()
    dirs: list[Path] = []
    seen = set()

    def add_dir(raw: Optional[str | Path]) -> None:
        if not raw:
            return
        d = Path(raw).expanduser().resolve()
        if not d.is_dir():
            return
        key = str(d).lower()
        if key in seen:
            return
        # 必须同时存在 ffmpeg 和 ffprobe
        if (d / ffmpeg_name).is_file() and (d / ffprobe_name).is_file():
            dirs.append(d)
            seen.add(key)

    # 1. 环境变量 FFMPEG_BIN_DIR
    env_dir = os.getenv("FFMPEG_BIN_DIR", "").strip()
    add_dir(env_dir)

    # 2. 随包 / 项目内置目录。PyInstaller onedir 会把 datas 放到 _MEIPASS。
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        mei_dir = Path(getattr(sys, "_MEIPASS", exe_dir)).resolve()
        for candidate in (
            mei_dir / "ffmpeg" / "bin",
            mei_dir / "_internal" / "ffmpeg" / "bin",
            exe_dir / "ffmpeg" / "bin",
            exe_dir / "_internal" / "ffmpeg" / "bin",
            exe_dir.parent / "ffmpeg" / "bin",
        ):
            add_dir(candidate)

    project_root = Path(__file__).resolve().parents[3]
    for candidate in (
        project_root / "tools" / "ffmpeg" / "bin",
        project_root / "ffmpeg" / "bin",
    ):
        add_dir(candidate)

    # 3. 通过 which/where 查找
    for name in (ffmpeg_name, ffprobe_name):
        # 在 Windows 上，shutil.which 会找到 .exe
        found = shutil.which(name)
        if found:
            add_dir(Path(found).parent)

    # 4. Windows 常见安装路径
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        program_files = os.environ.get("ProgramFiles", "C:\\Program Files")
        user_profile = os.environ.get("USERPROFILE", "")

        static_candidates = [
            Path("C:\\ffmpeg\\bin"),
            Path(program_files) / "ffmpeg" / "bin",
            Path(program_files) / "Gyan" / "FFmpeg" / "bin",
            Path(local_app_data) / "Microsoft" / "WinGet" / "Links",
            Path(user_profile) / "scoop" / "apps" / "ffmpeg" / "current",
            Path("C:\\ProgramData\\chocolatey\\bin"),
        ]
        for candidate in static_candidates:
            add_dir(candidate)

        # 扫描 WinGet 安装包
        winget_root = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
        if winget_root.is_dir():
            for pkg_dir in winget_root.iterdir():
                if "ffmpeg" not in pkg_dir.name.lower():
                    continue
                for bin_dir in pkg_dir.glob("**/bin"):
                    add_dir(bin_dir)

    return dirs


def _resolve_binaries() -> Tuple[Optional[str], Optional[str]]:
    """查找并缓存 ffmpeg/ffprobe 路径。"""
    global _ffmpeg_bin, _ffprobe_bin, _resolved
    if _resolved:
        return _ffmpeg_bin, _ffprobe_bin

    _resolved = True
    ffmpeg_name, ffprobe_name = _executable_names()

    for directory in _candidate_bin_dirs():
        ffmpeg_path = directory / ffmpeg_name
        ffprobe_path = directory / ffprobe_name
        if ffmpeg_path.is_file() and ffprobe_path.is_file():
            _ffmpeg_bin = str(ffmpeg_path)
            _ffprobe_bin = str(ffprobe_path)
            return _ffmpeg_bin, _ffprobe_bin

    # 最后尝试系统 PATH
    _ffmpeg_bin = shutil.which(ffmpeg_name)
    _ffprobe_bin = shutil.which(ffprobe_name)
    return _ffmpeg_bin, _ffprobe_bin


def ffmpeg_available() -> bool:
    """检查 FFmpeg 是否可用。"""
    ffmpeg, ffprobe = _resolve_binaries()
    return bool(ffmpeg and ffprobe)


def ffmpeg_bin_dir() -> Optional[str]:
    """返回 ffmpeg 所在目录（若有）。"""
    ffmpeg, _ = _resolve_binaries()
    return str(Path(ffmpeg).parent) if ffmpeg else None


def _ffmpeg_cmd() -> str:
    """获取 ffmpeg 命令路径，若不可用则抛出异常。"""
    cmd, _ = _resolve_binaries()
    if not cmd:
        raise RuntimeError(ffmpeg_missing_message())
    return cmd


def _ffprobe_cmd() -> str:
    """获取 ffprobe 命令路径，若不可用则抛出异常。"""
    _, cmd = _resolve_binaries()
    if not cmd:
        raise RuntimeError(ffmpeg_missing_message())
    return cmd


async def run_cmd(args: list[str], *, timeout: float | None = None) -> Tuple[int, str, str]:
    """
    异步执行外部命令，返回 (返回码, stdout, stderr)。
    Windows SelectorEventLoop 不支持 asyncio 子进程管道时，使用可取消的线程读取。
    """
    import subprocess as _sp
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_subprocess_env(),
            **hidden_process_kwargs(),
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            await process.communicate()
            if isinstance(exc, asyncio.TimeoutError):
                raise TimeoutExpired(args, timeout) from exc
            raise
        return (
            process.returncode or 0,
            _decode_process_output(stdout),
            _decode_process_output(stderr),
        )
    except NotImplementedError:
        # A Windows selector loop cannot watch subprocess pipes. Keep ownership
        # of the child here so cancelling the worker also terminates FFmpeg.
        child = _sp.Popen(args, stdout=_sp.PIPE, stderr=_sp.PIPE, env=_subprocess_env(), **hidden_process_kwargs())
        communication = asyncio.create_task(asyncio.to_thread(child.communicate, timeout=600 if timeout is None else timeout))
        try:
            stdout, stderr = await asyncio.shield(communication)
        except (TimeoutExpired, asyncio.CancelledError) as exc:
            if child.poll() is None:
                try:
                    child.kill()
                except ProcessLookupError:
                    pass
            await asyncio.gather(communication, return_exceptions=True)
            if isinstance(exc, TimeoutExpired):
                exc.stdout, exc.stderr = await asyncio.to_thread(child.communicate)
            raise
        return child.returncode or 0, _decode_process_output(stdout), _decode_process_output(stderr)


async def probe_video(video_path: Path) -> VideoMetadata:
    """
    使用 ffprobe 获取视频的时长、分辨率、帧率、编码格式。
    """
    code, stdout, _ = await run_cmd([
        _ffprobe_cmd(),
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ])
    if code != 0:
        raise RuntimeError(f"ffprobe failed for {video_path}")

    payload = json.loads(stdout or "{}")
    format_duration, video_duration, audio_duration = _duration_candidates(payload)
    duration = _select_consistent_duration(
        format_duration,
        video_duration,
        audio_duration,
        video_path,
    )
    video_stream = next(
        (s for s in payload.get("streams", []) if s.get("codec_type") == "video"),
        {},
    )
    audio_stream = next(
        (s for s in payload.get("streams", []) if s.get("codec_type") == "audio"),
        {},
    )
    fmt = payload.get("format", {})

    fps_parts = str(video_stream.get("avg_frame_rate", "0/1")).split("/")
    if len(fps_parts) == 2:
        fps = float(fps_parts[0]) / max(float(fps_parts[1]), 1.0)
    else:
        fps = 0.0

    return VideoMetadata(
        duration_sec=max(duration, 0.0),
        width=int(video_stream.get("width") or 0),
        height=int(video_stream.get("height") or 0),
        fps=fps,
        codec=str(video_stream.get("codec_name") or "unknown"),
        audio_codec=str(audio_stream.get("codec_name") or ""),
        sample_rate=int(audio_stream.get("sample_rate") or 0),
        channels=int(audio_stream.get("channels") or 0),
        sample_aspect_ratio=str(video_stream.get("sample_aspect_ratio") or "1:1"),
    )


def _duration_value(value: object) -> float:
    try:
        parsed = float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return parsed if parsed > 0.0 else 0.0


def _duration_candidates(payload: dict) -> tuple[float, float, float]:
    video_stream = next(
        (s for s in payload.get("streams", []) if s.get("codec_type") == "video"),
        {},
    )
    audio_stream = next(
        (s for s in payload.get("streams", []) if s.get("codec_type") == "audio"),
        {},
    )
    fmt = payload.get("format", {})
    return (
        _duration_value(fmt.get("duration")),
        _duration_value(video_stream.get("duration")),
        _duration_value(audio_stream.get("duration")),
    )


def _select_consistent_duration(
    format_duration: float,
    video_duration: float,
    audio_duration: float,
    video_path: Path | None = None,
) -> float:
    """Prefer the video timeline and reject clearly outlier track metadata."""
    stream_duration = video_duration or audio_duration
    if stream_duration <= 0.0:
        return format_duration
    if format_duration <= 0.0:
        return stream_duration

    absolute_drift = abs(format_duration - stream_duration)
    relative_drift = absolute_drift / max(stream_duration, 1.0)
    if relative_drift > 0.25 and absolute_drift > 60.0:
        logger.warning(
            "video_duration_metadata_outlier",
            video=str(video_path) if video_path else "",
            format_duration=round(format_duration, 3),
            stream_duration=round(stream_duration, 3),
        )
        return stream_duration
    if video_duration > 0.0 and audio_duration > 0.0:
        track_drift = abs(video_duration - audio_duration)
        if track_drift > 60.0 and track_drift / max(video_duration, 1.0) > 0.25:
            logger.warning(
                "video_audio_duration_metadata_mismatch",
                video=str(video_path) if video_path else "",
                video_duration=round(video_duration, 3),
                audio_duration=round(audio_duration, 3),
            )
            return video_duration
    return max(format_duration, video_duration)


async def _probe_duration_candidates(video_path: Path) -> tuple[float, float, float]:
    code, stdout, _ = await run_cmd([
        _ffprobe_cmd(),
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ])
    if code != 0:
        raise RuntimeError(f"ffprobe failed for {video_path}")
    return _duration_candidates(json.loads(stdout or "{}"))


async def extract_audio_wav(video_path: Path, output_wav: Path) -> None:
    """
    从视频中提取单声道 16kHz WAV 音频。
    """
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    code, _, stderr = await run_cmd([
        _ffmpeg_cmd(),
        "-y",
        "-i", str(video_path),
        "-vn",           # 不要视频
        "-ac", "1",      # 单声道
        "-ar", "16000",  # 16kHz
        str(output_wav),
    ])
    if code != 0:
        raise RuntimeError(f"ffmpeg audio extract failed: {stderr[:300]}")


_OVERLAY_WARNING_TEXT = "热播短剧 纯属虚构 请勿模仿"

_FONT_DIR_WIN = Path("C:/Windows/Fonts")
# 字体备选（按 Windows 默认安装）
_FONT_YAHEI_BOLD = _FONT_DIR_WIN / "msyhbd.ttc"   # 现代/都市，粗黑体
_FONT_SIMHEI = _FONT_DIR_WIN / "simhei.ttf"        # 戏剧/动作，醒目黑体
_FONT_SIMKAI = _FONT_DIR_WIN / "simkai.ttf"        # 古装/情感，楷体
_FONT_SIMFANG = _FONT_DIR_WIN / "simfang.ttf"      # 仿宋，备选
_FONT_FALLBACKS = [_FONT_SIMHEI, _FONT_YAHEI_BOLD, _FONT_SIMKAI, _FONT_SIMFANG]


def _pick_drama_font(
    drama_name: str = "",
    drama_synopsis: str = "",
    asr_text: str = "",
    hook_type: str = "",
) -> Path:
    """
    根据剧名、剧情简介、ASR 文本和钩子类型，启发式选择适合的中文字体。

    - 古装/历史/江湖关键词 → 楷体 simkai.ttf（书法感）
    - 动作/反转/悬疑关键词 → 黑体 simhei.ttf（醒目戏剧感）
    - 情感/爱情/家庭关键词 → 楷体 simkai.ttf（柔和）
    - 默认（都市现代）→ 微软雅黑粗体 msyhbd.ttc
    """
    blob = (drama_name + " " + (drama_synopsis or "") + " " + (asr_text or "")[:600]).lower()
    classical_kw = ["古代", "古装", "朝代", "将军", "王爷", "皇上", "皇后", "公主", "贵妃",
                    "宫", "江湖", "侠", "剑", "驸马", "诰命", "王朝", "侯爷", "丞相", "太子", "圣上"]
    action_kw = ["枪战", "追凶", "追杀", "卧底", "黑帮", "刑警", "悬疑", "惊悚", "复仇"]
    emotion_kw = ["爱情", "情感", "婚姻", "婆媳", "亲情", "家庭", "总裁", "豪门", "失忆", "重生"]

    if any(kw in blob for kw in classical_kw):
        font = _FONT_SIMKAI
    elif hook_type in ("action", "twist", "suspense") or any(kw in blob for kw in action_kw):
        font = _FONT_SIMHEI
    elif hook_type == "emotion" or any(kw in blob for kw in emotion_kw):
        font = _FONT_SIMKAI
    else:
        font = _FONT_YAHEI_BOLD

    # 兜底：所选字体不存在时按 fallback 列表选第一个存在的
    if not font.exists():
        for f in _FONT_FALLBACKS:
            if f.exists():
                return f
        # 极端兜底：最常见的 simhei
        return _FONT_SIMHEI
    return font


def _ffmpeg_escape_path(p: Path | str) -> str:
    r"""drawtext 的 fontfile / textfile 在 Windows 下需要将 `\` → `/` 且 `:` 转义为 `\:`。"""
    s = str(p).replace("\\", "/")
    return s.replace(":", r"\:")


# 字体名 → 系统字体文件映射（用户可选字体）
_FONT_NAME_MAP = {
    "微软雅黑": _FONT_DIR_WIN / "msyh.ttc",
    "微软雅黑粗体": _FONT_DIR_WIN / "msyhbd.ttc",
    "宋体": _FONT_DIR_WIN / "simsun.ttc",
    "黑体": _FONT_SIMHEI,
    "楷体": _FONT_SIMKAI,
    "仿宋": _FONT_SIMFANG,
    "等线": _FONT_DIR_WIN / "Deng.ttf",
    "华文楷体": _FONT_DIR_WIN / "STKAITI.TTF",
    "华文宋体": _FONT_DIR_WIN / "STSONG.TTF",
    "华文中宋": _FONT_DIR_WIN / "STZHONGS.TTF",
    "华文新魏": _FONT_DIR_WIN / "STXINWEI.TTF",
    "华文行楷": _FONT_DIR_WIN / "STXINGKAI.TTF",
    "华文细黑": _FONT_DIR_WIN / "STXIHEI.TTF",
    "华文琥珀": _FONT_DIR_WIN / "STHUPO.TTF",
    "方正姚体": _FONT_DIR_WIN / "FZYaoTi.ttf",
    "Arial": _FONT_DIR_WIN / "arial.ttf",
}


def _resolve_font_path(font_family: str | None) -> Path:
    """字体名映射到系统字体文件，找不到回退雅黑/黑体。"""
    if font_family and font_family in _FONT_NAME_MAP:
        f = _FONT_NAME_MAP[font_family]
        if f.exists():
            return f
    for fb in _FONT_FALLBACKS:
        if fb.exists():
            return fb
    return _FONT_SIMHEI


def _parse_overlay_pos(val: str, dim: str) -> str:
    """解析位置值：纯数字小数(0~1)视为比例 w*val/h*val，否则视为像素或表达式。"""
    if val is None:
        return "0"
    s = str(val).strip()
    if not s:
        return "0"
    try:
        f = float(s)
        if 0.0 <= f <= 1.0:
            return f"{dim}*{f}"
        return str(int(f))
    except ValueError:
        # 已是表达式（如 w-text_w），原样返回
        return s


# 位置预设 → ffmpeg 表达式（text_w/text_h 是 drawtext 变量，overlay_w/overlay_h 是 overlay 变量）
_PRESET_EXPRS_TEXT = {
    "左上": ("30", "30"),
    "中上": ("w/2-text_w/2", "30"),
    "右上": ("w-text_w-30", "30"),
    "左中": ("30", "h/2-text_h/2"),
    "居中": ("w/2-text_w/2", "h/2-text_h/2"),
    "右中": ("w-text_w-30", "h/2-text_h/2"),
    "左下": ("30", "h-text_h-30"),
    "中下": ("w/2-text_w/2", "h-text_h-30"),
    "右下": ("w-text_w-30", "h-text_h-30"),
}
_PRESET_EXPRS_STICKER = {
    "左上": ("30", "30"),
    "中上": ("W/2-w/2", "30"),
    "右上": ("W-w-30", "30"),
    "左中": ("30", "H/2-h/2"),
    "居中": ("W/2-w/2", "H/2-h/2"),
    "右中": ("W-w-30", "H/2-h/2"),
    "左下": ("30", "H-h-30"),
    "中下": ("W/2-w/2", "H-h-30"),
    "右下": ("W-w-30", "H-h-30"),
}


def _preset_with_offset(
    preset: str | None,
    x_offset: str | None,
    y_offset: str | None,
    is_sticker: bool = False,
) -> tuple[str, str]:
    """位置预设 + 偏移量 → ffmpeg x/y 表达式。

    preset 选预设（左上/居中/右下等），x_offset/y_offset 是在该基础上的像素偏移。
    偏移为正值时往右/下，负值往左/上。
    """
    table = _PRESET_EXPRS_STICKER if is_sticker else _PRESET_EXPRS_TEXT
    px, py = table.get((preset or "").strip(), ("30", "30"))

    def _add_offset(base: str, offset: str | None) -> str:
        s = str(offset or "").strip()
        if not s:
            return base
        try:
            n = int(float(s))
        except ValueError:
            return base
        if n == 0:
            return base
        sign = "+" if n > 0 else "-"
        return f"{base}{sign}{abs(n)}"

    return _add_offset(px, x_offset), _add_offset(py, y_offset)


def _build_text_overlay_filters(
    output_dir: Path,
    stem: str,
    text_overlays: list[dict] | None,
) -> tuple[str, list[Path]]:
    """构造用户文字叠加 drawtext 滤镜链。返回 (vf片段, 临时textfile列表)。

    text_overlays 每项: {text, font_size, x, y, font_family, color, enabled}
    """
    if not text_overlays:
        return "", []
    output_dir.mkdir(parents=True, exist_ok=True)
    parts: list[str] = []
    cleanup: list[Path] = []
    for idx, ov in enumerate(text_overlays):
        if not ov.get("enabled", True):
            continue
        text = (ov.get("text") or "").strip()
        if not text:
            continue
        font = _resolve_font_path(ov.get("font_family"))
        font_e = _ffmpeg_escape_path(font)
        # 用 textfile 避免中文/特殊字符转义
        tf = output_dir / f"_txt_{stem}_{idx}.txt"
        tf.write_text(text, encoding="utf-8")
        cleanup.append(tf)
        tf_e = _ffmpeg_escape_path(tf)
        size = int(ov.get("font_size") or 0)
        size_expr = f"{size}" if size > 0 else "h/26"
        color = (ov.get("color") or "white").strip() or "white"
        # 颜色统一小写，#RRGGBB 原样
        if not color.startswith("#"):
            color = color.lower()
        x_expr, y_expr = _preset_with_offset(ov.get("preset"), ov.get("x"), ov.get("y"))
        parts.append(
            f"drawtext=fontfile='{font_e}':textfile='{tf_e}':"
            f"fontsize={size_expr}:fontcolor={color}:"
            f"bordercolor=black@0.8:borderw=2:shadowcolor=black@0.6:shadowx=1:shadowy=1:"
            f"x={x_expr}:y={y_expr}"
        )
    return ",".join(parts), cleanup


def _build_sticker_inputs_and_filters(
    image_stickers: list[dict] | None,
) -> tuple[list[Path], str]:
    """构造贴纸 overlay 滤镜链。返回 (贴纸文件路径列表, vf片段)。

    image_stickers 每项: {folder, size, x, y, enabled}
    每个贴纸从 folder 取第一张图（轮询由调用方决定 idx，这里简化取首图）。
    贴纸作为额外输入 -i，用 overlay 叠加。
    """
    if not image_stickers:
        return [], ""
    img_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
    sticker_files: list[Path] = []
    parts: list[str] = []
    input_idx = 1  # 0 是主视频，贴纸从 1 开始
    for ov in image_stickers:
        if not ov.get("enabled", True):
            continue
        folder = ov.get("folder") or ""
        if not folder:
            continue
        fdir = Path(folder)
        if not fdir.is_dir():
            continue
        imgs = sorted([p for p in fdir.iterdir() if p.suffix.lower() in img_exts and p.is_file()])
        if not imgs:
            continue
        sticker = imgs[0]
        sticker_files.append(sticker)
        size = int(ov.get("size") or 0)
        # scale 缩放，保持比例；size=0 不缩放
        if size > 0:
            scale_part = f"[{input_idx}:v]scale={size}:-1[s{input_idx}]"
            overlay_input = f"[s{input_idx}]"
        else:
            scale_part = f"[{input_idx}:v]null[s{input_idx}]"
            overlay_input = f"[s{input_idx}]"
        x_expr, y_expr = _preset_with_offset(ov.get("preset"), ov.get("x"), ov.get("y"), is_sticker=True)
        # 第一个贴纸 overlay 到主视频 [0:v]，后续 overlay 到前一个结果
        base = "[0:v]" if not parts else "[vt]"
        parts.append(f"{scale_part};{base}{overlay_input}overlay={x_expr}:{y_expr}[vt]")
        input_idx += 1
    if not parts:
        return [], ""
    # 最后一个 [vt] 作为输出，filter_complex 串联
    return sticker_files, ";".join(parts)


def _build_drama_overlay_filters(
    output_dir: Path,
    stem: str,
    drama_name: str,
    font_path: Path | str | None = None,
    *, canvas_size: tuple[int, int] = (720, 1280),
) -> tuple[str, list[Path]]:
    """
    构造 drawtext 滤镜链，烧入底部 《剧名》+"热播短剧 纯属虚构 请勿模仿"。
    返回 (-vf 表达式, 需在渲染后清理的临时 textfile 路径列表)。

    布局（基于 9:16 竖屏样片，参考案例图字号比例）：
    - 剧名《》：白色 + 黑边/阴影，y ≈ 84% 高度，字号 = h/26（不再过大）
    - 提示语：白色 + 黑边，y ≈ 90% 高度，字号 = h/44（更小，类似案例图比例）
    """
    if not drama_name:
        return "", []

    title_text = f"《{drama_name}》"
    warn_text = _OVERLAY_WARNING_TEXT

    from app.media.watermark_template import title_drawtext_filters

    output_dir.mkdir(parents=True, exist_ok=True)
    warn_file = output_dir / f"_overlay_warn_{stem}.txt"
    warn_file.write_text(warn_text, encoding="utf-8")

    # 字体选择
    font = Path(font_path) if font_path else _pick_drama_font(drama_name=drama_name)
    if not font.exists():
        font = _FONT_SIMHEI if _FONT_SIMHEI.exists() else _FONT_YAHEI_BOLD
    # 提示语统一用雅黑粗体（识别度高），剧名用 font 选定值
    warn_font = _FONT_YAHEI_BOLD if _FONT_YAHEI_BOLD.exists() else font

    warn_font_e = _ffmpeg_escape_path(warn_font)
    warn_file_e = _ffmpeg_escape_path(warn_file)
    width, height = canvas_size
    size = max(8, height // 26)
    title_filters = title_drawtext_filters(
        {}, title_text, width // 2, round(height * 0.84 + size / 2), size, 3, str(font), width, height,
    )
    warning_filter = (
        f"drawtext=fontfile='{warn_font_e}':textfile='{warn_file_e}':"
        f"fontsize=h/44:fontcolor=white:bordercolor=black@0.85:borderw=2:"
        f"x=(w-text_w)/2:y=h*0.90"
    )
    return ",".join([*title_filters, warning_filter]), [warn_file]


async def render_clip(
    video_path: Path,
    output_path: Path,
    start_sec: float,
    end_sec: float,
    overlay_drama_name: str | None = None,
    overlay_font_path: Path | str | None = None,
    text_overlays: list[dict] | None = None,
    image_stickers: list[dict] | None = None,
    convert_to_portrait: bool = False,
    blur_strength: int = 10,
    watermark_canvas_path: str | None = None,
    final_video_bitrate_kbps: int = 4000,
) -> dict:
    """
    渲染视频片段（从 start 到 end）。

    注意：不使用 `-ss` + `-c copy` 的流拷贝方式。输入级 seek 配合流拷贝时，
    视频会跳到 start 之前最近的关键帧、而音频精确到 start，导致音画内容错位
    （画面比声音"早"一个 GOP，容器时间戳看不出但播放可感知）。
    这里用「快速输入 seek + 重编码」：先跳到 start 前的关键帧快速定位，
    再解码丢弃到 start 精确帧并重编码，音视频同步从 start 开始。

    text_overlays / image_stickers：用户自定义文字叠加 / 图片贴纸（可选）。
    convert_to_portrait：横屏转竖屏（720×1280，虚化背景），在叠加文字/贴纸前执行。
    blur_strength：虚化层度 0~30，默认10。
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    duration = max(end_sec - start_sec, 0.5)

    cleanup_paths: list[Path] = []
    # 构造滤镜链：最小分辨率保障 + 横屏转竖屏 + 剧名叠加 + 用户文字 + 贴纸
    vf_parts: list[str] = []          # 简单 -vf 滤镜（drawtext 类，无额外输入）
    filter_complex: str | None = None # 复杂滤镜（贴纸需额外输入）
    sticker_files: list[Path] = []
    extra_inputs: list[str] = []

    # 0a. 最小分辨率保障：探测输入视频分辨率，宽不足则放大
    src_meta = None
    try:
        src_meta = await probe_video(video_path)
        src_w = src_meta.width if src_meta else 0
        src_h = src_meta.height if src_meta else 0
    except Exception:
        src_w, src_h = 0, 0
    canvas_size = (src_w, src_h) if src_w > 0 and src_h > 0 else (720, 1280)
    if src_w > 0 and src_h > 0:
        is_portrait_src = src_h > src_w
        if convert_to_portrait:
            # The portrait-conversion graph below owns the entire 720x1280
            # canvas.  Prepending a generic contain+pad graph here turns a
            # landscape body into a small picture on black, then feeds that
            # already-damaged frame into the conversion graph.
            logger.info(
                "body_canvas_filter_selected",
                source=f"{src_w}x{src_h}",
                target="720x1280",
                policy="portrait_conversion",
            )
        elif is_portrait_src:
            # 竖屏：宽<720 则放大到 720×1280
            if src_w < 720:
                target_w, target_h = 720, 1280
                canvas_size = (target_w, target_h)
                from app.media.output_canvas import OutputCanvas, build_output_canvas_filter

                vf_parts.append(
                    build_output_canvas_filter(
                        src_w, src_h, OutputCanvas(target_w, target_h)
                    )
                )
                logger.info(
                    "body_canvas_filter_selected",
                    source=f"{src_w}x{src_h}",
                    target=f"{target_w}x{target_h}",
                    policy="direct_fill",
                )
                logger.info("min_resolution_upscale", src=f"{src_w}x{src_h}", target=f"{target_w}x{target_h}", mode="portrait")
        else:
            # 横屏：宽<1280 则放大到 1280×720
            if src_w < 1280:
                target_w, target_h = 1280, 720
                canvas_size = (target_w, target_h)
                from app.media.output_canvas import OutputCanvas, build_output_canvas_filter

                vf_parts.append(
                    build_output_canvas_filter(
                        src_w, src_h, OutputCanvas(target_w, target_h)
                    )
                )
                logger.info(
                    "body_canvas_filter_selected",
                    source=f"{src_w}x{src_h}",
                    target=f"{target_w}x{target_h}",
                    policy="direct_fill",
                )
                logger.info("min_resolution_upscale", src=f"{src_w}x{src_h}", target=f"{target_w}x{target_h}", mode="landscape")

    # 0b. 横屏转竖屏（虚化背景）：split → bg放大模糊 + fg等比缩小 → overlay 居中
    #    输出固定 720×1280 竖屏，后续 drawtext/overlay 都基于此分辨率
    if convert_to_portrait:
        canvas_size = (720, 1280)
        blur_r = max(0, min(int(blur_strength), 30))
        # 横屏转竖屏滤镜（作为滤镜链第一步，后续 drawtext 接在其后）
        portrait_vf = (
            f"split=2[bg][fg];"
            f"[bg]scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,"
            f"boxblur={blur_r}:{blur_r}[bgb];"
            f"[fg]scale=720:1280:force_original_aspect_ratio=decrease[fgs];"
            f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2"
        )
        vf_parts.append(portrait_vf)
        logger.info("convert_to_portrait_applied", blur=blur_r)

    # 1. 剧名叠加（drawtext，无额外输入）
    if overlay_drama_name:
        try:
            vf, cp = _build_drama_overlay_filters(
                output_dir=output_path.parent,
                stem=output_path.stem,
                drama_name=overlay_drama_name,
                font_path=overlay_font_path,
                canvas_size=canvas_size,
            )
            if vf:
                vf_parts.append(vf)
                cleanup_paths.extend(cp)
        except Exception as exc:
            logger.warning("drawtext_overlay_skipped", error=str(exc))

    # 2. 用户文字叠加（drawtext，无额外输入）
    if text_overlays:
        try:
            vf, cp = _build_text_overlay_filters(
                output_dir=output_path.parent,
                stem=output_path.stem,
                text_overlays=text_overlays,
            )
            if vf:
                vf_parts.append(vf)
                cleanup_paths.extend(cp)
        except Exception as exc:
            logger.warning("text_overlay_skipped", error=str(exc))

    # 3. 图片贴纸（overlay，需额外输入 -i，用 filter_complex）
    if image_stickers:
        try:
            sticker_files, sticker_fc = _build_sticker_inputs_and_filters(image_stickers)
            if sticker_files and sticker_fc:
                # 贴纸 overlay 用 filter_complex，与 drawtext 的 -vf 不能同时用，
                # 把 drawtext 滤镜并入 filter_complex 的 [0:v] 处理链
                drawtext_chain = ",".join(vf_parts) if vf_parts else "null"
                # 主视频先过 drawtext，再依次 overlay 贴纸
                # sticker_fc 形如 "[1:v]scale=..[s1];[0:v]...overlay..[vt];..."
                # 需把第一个 [0:v] 替换为带 drawtext 的 [0v2]
                fc = f"[0:v]{drawtext_chain}[0v2];" + sticker_fc.replace("[0:v]", "[0v2]", 1)
                # 末尾 [vt] 输出
                filter_complex = fc
                extra_inputs = [str(s) for s in sticker_files]
                vf_parts = []  # 已并入 filter_complex
        except Exception as exc:
            logger.warning("sticker_overlay_skipped", error=str(exc))

    from app.media.gpu_accel import (
        decode_input_args,
        encoder_attempts,
        encoder_name,
        render_encode_attempts,
        video_accel_mode,
    )
    from app.media.video_commands import _video_encode_args

    codecs = encoder_attempts()
    gpu_decode_args = decode_input_args(
        src_meta.codec if src_meta else "",
        use_gpu="nvenc" in codecs,
        keep_frames_on_gpu=False,
    )

    use_watermark_canvas = bool(
        watermark_canvas_path and os.path.isfile(watermark_canvas_path)
    )

    def _build_render_cmd(input_accel_args: list[str], codec: str) -> list[str]:
        cmd = [
            _ffmpeg_cmd(), "-y", "-hide_banner", "-loglevel", "error",
            *input_accel_args,
            "-ss", f"{start_sec:.3f}",
            "-i", str(video_path),
            "-t", f"{duration:.3f}",
        ]
        for extra_input in extra_inputs:
            cmd += ["-i", extra_input]
        canvas_index = 1 + len(extra_inputs)
        if use_watermark_canvas:
            cmd += ["-i", str(watermark_canvas_path)]
        if filter_complex and use_watermark_canvas:
            watermark_filter = (
                f"{filter_complex};[{canvas_index}:v]format=rgba[wm];"
                "[vt][wm]overlay=0:0:eof_action=repeat:shortest=0[vout]"
            )
            cmd += ["-filter_complex", watermark_filter, "-map", "[vout]", "-map", "0:a?"]
        elif filter_complex:
            cmd += ["-filter_complex", filter_complex, "-map", "[vt]", "-map", "0:a?"]
        elif use_watermark_canvas:
            body_filter = ",".join(vf_parts) if vf_parts else "null"
            watermark_filter = (
                f"[0:v]{body_filter}[body];[{canvas_index}:v]format=rgba[wm];"
                "[body][wm]overlay=0:0:eof_action=repeat:shortest=0[vout]"
            )
            cmd += ["-filter_complex", watermark_filter, "-map", "[vout]", "-map", "0:a?"]
        elif vf_parts:
            cmd += ["-vf", ",".join(vf_parts)]
        cmd += [
            *_video_encode_args(codec, final_video_bitrate_kbps),
            "-c:a", "aac",
            "-af", "aresample=async=1:first_pts=0",
            "-t", f"{duration:.3f}",
            "-avoid_negative_ts", "make_zero",
            "-fflags", "+genpts",
            "-movflags", "+faststart",
            str(output_path),
        ]
        return cmd

    attempts = list(render_encode_attempts(codecs, gpu_decode_args))

    code = -1
    stderr = ""
    render_result: dict | None = None
    seen_commands: set[tuple[str, ...]] = set()
    for attempt_index, (input_accel_args, codec, retry) in enumerate(attempts):
        mode = "nvdec+nvenc" if input_accel_args else ("cpu" if codec == "cpu" else f"software_decode+{codec}")
        if retry:
            mode += "_retry"
        cmd = _build_render_cmd(input_accel_args, codec)
        signature = tuple(cmd)
        # A retry is intentionally allowed to repeat an identical GPU command;
        # it covers transient NVENC session/driver failures. Other duplicate
        # command shapes remain suppressed.
        if signature in seen_commands and not mode.endswith("_retry"):
            continue
        seen_commands.add(signature)
        output_path.unlink(missing_ok=True)
        code, _, stderr = await run_cmd(cmd)
        if code == 0 and output_path.exists() and output_path.stat().st_size > 0:
            logger.info(
                "clip_render_accel_selected",
                mode=mode,
                attempt=attempt_index + 1,
                encoder=encoder_name(codec),
                accel_policy=video_accel_mode(),
                ffmpeg=_ffmpeg_cmd(),
                out=output_path.name,
            )
            render_result = {
                "encoder": encoder_name(codec),
                "decode_mode": "nvdec" if mode.startswith("nvdec+") else "software",
                "watermark_in_body": use_watermark_canvas,
            }
            break
        logger.warning(
            "clip_render_accel_fallback",
            mode=mode,
            attempt=attempt_index + 1,
            accel_policy=video_accel_mode(),
            next_action=("retry" if attempt_index + 1 < len(attempts) else "fail"),
            returncode=code,
            error=stderr.strip() or "FFmpeg produced no video",
        )

    # 渲染完成后清理临时 textfile
    for p in cleanup_paths:
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass
    if code != 0 or not output_path.exists() or output_path.stat().st_size == 0:
        detail = stderr.strip() or "FFmpeg produced no video"
        raise RuntimeError(f"ffmpeg render failed (exit {code}): {detail}")
    if render_result is None:
        raise RuntimeError("ffmpeg render finished without a selected encoder")
    return render_result


async def _scale_to_resolution(
    src: Path,
    dst: Path,
    width: int,
    height: int,
) -> None:
    """Scale to the final canvas, retrying with CPU encoding when needed."""
    from app.media.gpu_accel import encoder_attempts
    from app.media.output_canvas import OutputCanvas, build_output_canvas_filter
    from app.media.video_commands import _video_encode_args

    dst.parent.mkdir(parents=True, exist_ok=True)
    source = await probe_video(src)
    vf = build_output_canvas_filter(source.width, source.height, OutputCanvas(width, height))
    attempts = encoder_attempts()
    last_failure = ""
    with TemporaryDirectory(prefix=".scale-", dir=dst.parent) as temp_dir:
        staged = Path(temp_dir) / f"video{dst.suffix}"
        for index, encoder in enumerate(attempts):
            staged.unlink(missing_ok=True)
            cmd = [
                _ffmpeg_cmd(), "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(src), "-vf", vf,
                *_video_encode_args(encoder),
                "-c:a", "aac", "-r", "30", str(staged),
            ]
            try:
                code, _, stderr = await run_cmd(cmd)
                detail = stderr.strip() or "FFmpeg produced no video"
            except TimeoutExpired as exc:
                code = None
                stderr = _decode_process_output(exc.stderr).strip()
                detail = f"FFmpeg timed out after {exc.timeout}s"
                if stderr:
                    detail = f"{detail}\n{stderr}"
            if code == 0 and staged.is_file() and staged.stat().st_size > 0:
                staged.replace(dst)
                logger.info("output_resolution_encoded", encoder=encoder, resolution=f"{width}x{height}", out=dst.name)
                return

            last_failure = f"{encoder}, FFmpeg exit {code}: {detail}" if code is not None else f"{encoder}: {detail}"
            logger.warning(
                "output_resolution_encode_failed", encoder=encoder, returncode=code,
                next_encoder=attempts[index + 1] if index + 1 < len(attempts) else None,
                source=str(src), out=str(dst), error=detail,
            )
    raise RuntimeError(f"分辨率转换失败 ({width}x{height}): {last_failure}")


async def concat_intro_outro(
    main_path: Path,
    output_path: Path,
    intro_path: Path | None = None,
    outro_path: Path | None = None,
    width: int = 720,
    height: int = 1280,
) -> None:
    """在主视频前后拼接片头/片尾（分辨率对齐到主视频）。

    片头/片尾先 _scale_to_resolution 对齐分辨率，再用 concat demuxer 拼接。
    intro/outro 为 None 则跳过。无片头片尾则直接复制主视频到输出。
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    cleanup: list[Path] = []
    try:
        if intro_path:
            intro_scaled = output_path.parent / f"_intro_{output_path.stem}.mp4"
            await _scale_to_resolution(intro_path, intro_scaled, width, height)
            parts.append(intro_scaled)
            cleanup.append(intro_scaled)
        parts.append(main_path)
        if outro_path:
            outro_scaled = output_path.parent / f"_outro_{output_path.stem}.mp4"
            await _scale_to_resolution(outro_path, outro_scaled, width, height)
            parts.append(outro_scaled)
            cleanup.append(outro_scaled)

        if len(parts) == 1:
            # 无片头片尾，直接复制
            import shutil
            shutil.copy2(str(main_path), str(output_path))
            return
        await _concat_demuxer(parts, output_path)
    finally:
        for p in cleanup:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass


# ============================================================
# 高光视频拼接与过渡特效
# ============================================================

async def render_clip_with_fade(
    video_path: Path,
    output_path: Path,
    start_sec: float,
    end_sec: float,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
) -> None:
    """
    渲染视频片段，支持淡入淡出。
    end_sec=float('inf') 表示取到文件末尾。
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if end_sec == float("inf"):
        meta = await probe_video(video_path)
        end_sec = meta.duration_sec

    duration = max(end_sec - start_sec, 0.5)

    video_filters = []
    audio_filters = []

    if fade_in_sec > 0:
        video_filters.append(f"fade=t=in:st=0:d={fade_in_sec:.2f}")
        audio_filters.append(f"afade=t=in:st=0:d={fade_in_sec:.2f}")
    if fade_out_sec > 0:
        fade_out_start = max(duration - fade_out_sec, 0)
        video_filters.append(f"fade=t=out:st={fade_out_start:.2f}:d={fade_out_sec:.2f}")
        audio_filters.append(f"afade=t=out:st={fade_out_start:.2f}:d={fade_out_sec:.2f}")

    vf_arg = ",".join(video_filters) if video_filters else None
    af_arg = ",".join(audio_filters) if audio_filters else None

    args = [
        _ffmpeg_cmd(),
        "-y",
        "-ss", f"{start_sec:.3f}",
        "-i", str(video_path),
        "-t", f"{duration:.3f}",
    ]

    if vf_arg or af_arg:
        if vf_arg:
            args.extend(["-vf", vf_arg])
        if af_arg:
            args.extend(["-af", af_arg])
        code, _, stderr = await _run_video_encoders(
            args, ["-c:a", "aac", "-movflags", "+faststart"], output_path,
        )
    else:
        code, _, stderr = await run_cmd([*args, "-c", "copy", str(output_path)])
    if code != 0 or not output_path.exists():
        await render_clip(video_path, output_path, start_sec, end_sec)


async def concat_clips(
    clip_paths: list[Path],
    output_path: Path,
    transition_sec: float = 0.5,
) -> None:
    """
    将多个视频片段拼接为一个连贯长视频。
    若 transition_sec > 0，则在片段间添加淡入淡出过渡。
    """
    if not clip_paths:
        raise ValueError("No clips to concatenate")

    if len(clip_paths) == 1:
        import shutil
        shutil.copy2(str(clip_paths[0]), str(output_path))
        return

    output_path.parent.mkdir(parents=True, exist_ok=True)

    if transition_sec > 0:
        await _concat_with_individual_fades(clip_paths, output_path, transition_sec)
    else:
        await _concat_demuxer(clip_paths, output_path)


async def _concat_requires_timestamp_rebuild(clip_paths: list[Path]) -> bool:
    """Return whether stream-copy concat would combine mixed video time bases."""
    time_bases: set[str] = set()
    for clip_path in clip_paths:
        code, stdout, _ = await run_cmd([
            _ffprobe_cmd(),
            "-v", "error",
            "-print_format", "json",
            "-select_streams", "v:0",
            "-show_entries", "stream=time_base",
            str(clip_path),
        ])
        if code != 0:
            # Keep the existing stream-copy attempt and its post-concat repair
            # as the fallback if this small preflight probe is unavailable.
            return False
        try:
            stream = (json.loads(stdout or "{}").get("streams") or [{}])[0]
            time_base = str(stream.get("time_base") or "").strip()
        except (AttributeError, IndexError, TypeError, ValueError, json.JSONDecodeError):
            return False
        if time_base:
            time_bases.add(time_base)
            if len(time_bases) > 1:
                logger.warning(
                    "concat_mixed_video_time_base_reencode",
                    time_bases=sorted(time_bases),
                    clips=len(clip_paths),
                )
                return True
    return False


async def _concat_requires_audio_rebuild(clip_paths: list[Path]) -> bool:
    """Return whether stream-copy concat would combine unsafe audio timelines."""
    time_bases: set[str] = set()
    sample_rates: set[str] = set()
    audio_presence: set[bool] = set()

    for clip_path in clip_paths:
        code, stdout, _ = await run_cmd([
            _ffprobe_cmd(),
            "-v", "error",
            "-print_format", "json",
            "-select_streams", "a:0",
            "-show_entries", "stream=time_base,sample_rate",
            str(clip_path),
        ])
        if code != 0:
            # Keep the existing concat attempt if this optional preflight is
            # unavailable; the full filter fallback still handles a hard error.
            return False
        try:
            streams = json.loads(stdout or "{}").get("streams") or []
        except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
            return False

        has_audio = bool(streams)
        audio_presence.add(has_audio)
        if not has_audio:
            continue
        stream = streams[0]
        time_base = str(stream.get("time_base") or "").strip()
        sample_rate = str(stream.get("sample_rate") or "").strip()
        if time_base:
            time_bases.add(time_base)
        if sample_rate:
            sample_rates.add(sample_rate)

    if len(audio_presence) > 1:
        logger.warning(
            "concat_mixed_audio_presence_rebuild",
            clips=len(clip_paths),
        )
        return True
    if len(time_bases) > 1 or len(sample_rates) > 1:
        logger.warning(
            "concat_mixed_audio_timeline_rebuild",
            time_bases=sorted(time_bases),
            sample_rates=sorted(sample_rates),
            clips=len(clip_paths),
        )
        return True
    return False


async def _probe_concat_inputs(clip_paths: list[Path]) -> list[dict]:
    """Probe the streams needed by the filter-based concat fallback."""
    inputs: list[dict] = []
    for clip_path in clip_paths:
        code, stdout, _ = await run_cmd([
            _ffprobe_cmd(),
            "-v", "error",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            "-show_data_hash", "sha256",
            str(clip_path),
        ])
        if code != 0:
            raise RuntimeError(f"ffprobe failed for concat input {clip_path}")
        payload = json.loads(stdout or "{}")
        streams = payload.get("streams") or []
        video_stream = next(
            (stream for stream in streams if stream.get("codec_type") == "video"),
            {},
        )
        audio_stream = next(
            (stream for stream in streams if stream.get("codec_type") == "audio"),
            {},
        )
        format_duration, video_duration, audio_duration = _duration_candidates(payload)
        duration = _select_consistent_duration(
            format_duration,
            video_duration,
            audio_duration,
            clip_path,
        )
        if duration <= 0.0:
            duration = max(format_duration, video_duration, audio_duration)
        inputs.append({
            "has_video": bool(video_stream),
            "has_audio": bool(audio_stream),
            "duration": max(duration, 0.0),
            "format_duration": format_duration,
            "video_duration": video_duration,
            "audio_duration": audio_duration,
            "video": video_stream,
            "audio": audio_stream,
        })
    return inputs


def _concat_filter_args(clip_paths: list[Path], input_info: list[dict], *, cuda_decoding: bool = False,
                        force_audio: bool = False) -> tuple[list[str], bool, int | None]:
    has_any_audio = force_audio or any(item["has_audio"] for item in input_info)
    args: list[str] = [_ffmpeg_cmd(), "-y", "-hide_banner", "-loglevel", "warning"]
    # FFmpeg allocates decode buffers for every input, even though concat consumes
    # the episodes in order. Default per-input thread pools can exhaust memory
    # while NVENC is encoding a large batch.
    decoder_threads = 1 if len(clip_paths) >= 16 else 2 if len(clip_paths) >= 8 else None
    if cuda_decoding:
        args.extend(["-xerror", "-init_hw_device", "cuda=lhs:0"])
        decoder_threads = 1
    if decoder_threads is not None:
        args.extend(["-filter_complex_threads", "2"])
    for clip_path in clip_paths:
        if decoder_threads is not None:
            args.extend(["-threads:v", str(decoder_threads)])
        if cuda_decoding:
            args.extend(["-hwaccel", "cuda", "-hwaccel_device", "lhs", "-hwaccel_output_format", "cuda",
                         "-extra_hw_frames", "4"])
        args.extend(["-i", str(clip_path)])

    filter_parts: list[str] = []
    video_labels: list[str] = []
    audio_labels: list[str] = []
    for index, info in enumerate(input_info):
        video_label = f"v{index}"
        video_filter = f"[{index}:v]settb=AVTB,setpts=PTS-STARTPTS"
        if not cuda_decoding:
            video_filter += ",format=yuv420p"
        filter_parts.append(f"{video_filter}[{video_label}]")
        video_labels.append(f"[{video_label}]")

        if not has_any_audio:
            continue
        audio_label = f"a{index}"
        if info["has_audio"]:
            duration = info["duration"]
            fit_audio = f",apad,atrim=duration={duration:.6f}" if duration > 0 else ""
            filter_parts.append(
                f"[{index}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
                f"aresample=48000:async=1:first_pts=0{fit_audio},asetpts=PTS-STARTPTS[{audio_label}]"
            )
        else:
            filter_parts.append(
                f"anullsrc=r=48000:cl=stereo:d={info['duration']:.3f}[{audio_label}]"
            )
        audio_labels.append(f"[{audio_label}]")

    if has_any_audio:
        concat_inputs = "".join(
            video_label + audio_label
            for video_label, audio_label in zip(video_labels, audio_labels)
        )
        filter_parts.append(
            f"{concat_inputs}concat=n={len(clip_paths)}:v=1:a=1[vout][aout]"
        )
    else:
        filter_parts.append(
            f"{''.join(video_labels)}concat=n={len(clip_paths)}:v=1:a=0[vout]"
        )

    args.extend([
        "-filter_complex", ";".join(filter_parts),
        "-map", "[vout]",
    ])
    if has_any_audio:
        args.extend(["-map", "[aout]"])

    return args, has_any_audio, decoder_threads


async def _run_concat_with_progress(
    command: list[str], duration: float, timeout: int, encoder: str, *, offset: float = 0.0, total: float | None = None,
) -> Tuple[int, str, str]:
    callback = concat_progress_callback.get()
    if callback is None:
        return await run_cmd(command, timeout=timeout)
    total = duration if total is None else total
    with TemporaryDirectory(prefix="lhs-concat-progress-") as progress_dir:
        progress_path = Path(progress_dir) / "ffmpeg.txt"
        worker = asyncio.create_task(run_cmd(
            [command[0], "-progress", str(progress_path), *command[1:]], timeout=timeout,
        ))
        last = 0.0
        started = time.monotonic()
        try:
            while not worker.done():
                await asyncio.wait({worker}, timeout=3)
                if progress_path.is_file():
                    try:
                        with progress_path.open("rb") as stream:
                            stream.seek(max(0, progress_path.stat().st_size - 4096))
                            lines = stream.read().splitlines()
                    except OSError:
                        lines = []
                    values = [int(line[12:]) for line in lines
                              if line.startswith(b"out_time_us=") and line[12:].isdigit()]
                    if values:
                        last = max(last, max(values) / 1_000_000)
                done = min(total, offset + last)
                percent = 72 + min(27, 27 * done / max(1, total))
                await callback(percent, f"合并 {encoder} · {done:.0f}/{total:.0f} 秒 · 当前段已耗时 {time.monotonic()-started:.0f}s")
            return await worker
        finally:
            if not worker.done():
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)


def _concat_encode_output(codec: str, has_audio: bool, output_path: Path, *, decoder_threads: int | None,
                          cuda_decoding: bool = False) -> list[str]:
    from app.media.video_commands import _video_encode_args

    args = _video_encode_args(codec)
    if decoder_threads is not None and codec == "cpu":
        args.extend(["-threads:v", "4"])
    if cuda_decoding:
        # Avoid reordered DTS across independently encoded batches.
        args.extend(["-bf", "0"])
    args.extend(["-fps_mode:v", "vfr", "-enc_time_base:v", "1:90000"])
    if has_audio:
        args.extend(["-c:a", "aac", "-ar", "48000", "-ac", "2"])
    else:
        args.append("-an")
    return [*args, "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", str(output_path)]


def _concat_list(list_path: Path, paths: list[Path]) -> None:
    quoted = [p.absolute().as_posix().replace("'", "'\\''") for p in paths]
    list_path.write_text("".join(f"file '{path}'\n" for path in quoted), encoding="utf-8")


def _check_nvdec_timestamps(stderr: str) -> None:
    lowered = stderr.lower()
    if any(marker in lowered for marker in (
        "invalid dts", "non-monoton", "failed setup for format cuda", "error while decoding",
        "error submitting a packet", "timestamp discontinuity", "queue input is backward",
    )):
        raise RuntimeError("FFmpeg reported an unsafe media timeline or failed GPU decode: " + stderr[-2000:])


def _concat_stream_identity(info: dict) -> tuple:
    video, audio = info["video"], info["audio"]
    return (
        tuple(video.get(key) for key in ("codec_name", "width", "height", "pix_fmt", "time_base", "extradata_hash")),
        tuple(audio.get(key) for key in ("codec_name", "sample_rate", "channels", "time_base", "extradata_hash")),
    )


async def _try_nvdec_concat_batches(clip_paths: list[Path], input_info: list[dict], output_path: Path) -> bool:
    from app.media.gpu_accel import video_accel_capabilities

    video_specs = {(v.get("codec_name"), v.get("width"), v.get("height"), v.get("pix_fmt"))
                   for item in input_info for v in [item.get("video", {})]}
    if len(video_specs) != 1:
        return False
    codec, width, height, pixel_format = video_specs.pop()
    if codec != "h264" or pixel_format != "yuv420p" or not width or not height or width * height > 2_100_000:
        return False
    caps = video_accel_capabilities()
    if not (caps.nvdec_h264 and caps.nvenc_h264):
        return False

    total = sum(item["duration"] for item in input_info)
    if total <= 0.0 or any(item["duration"] <= 0.0 for item in input_info):
        return False
    has_audio = any(item["has_audio"] for item in input_info)
    started = time.monotonic()
    batch_size = 8
    logger.info("concat_nvdec_batches_start", inputs=len(clip_paths), batch_size=batch_size, expected_duration_sec=round(total, 3))
    try:
        with TemporaryDirectory(dir=output_path.parent, prefix=".concat-nvdec-") as work_dir:
            work = Path(work_dir)
            batches: list[Path] = []
            stream_identity = None
            expected_elapsed = actual_elapsed = 0.0
            total_frames = 0
            for index in range(0, len(clip_paths), batch_size):
                batch_paths = clip_paths[index:index + batch_size]
                batch_inputs = input_info[index:index + batch_size]
                batch_file = work / f"batch-{index // batch_size:03d}.mp4"
                duration = sum(item["duration"] for item in batch_inputs)
                args, _, threads = _concat_filter_args(batch_paths, batch_inputs, cuda_decoding=True, force_audio=has_audio)
                args.extend(_concat_encode_output("nvenc", has_audio, batch_file,
                                                  decoder_threads=threads, cuda_decoding=True))
                code, _, stderr = await _run_concat_with_progress(
                    args, duration, max(120, int(duration * 2)), "NVDEC + NVENC", offset=expected_elapsed, total=total,
                )
                if code != 0 or not batch_file.is_file():
                    raise RuntimeError("GPU batch failed: " + stderr[-2500:])
                _check_nvdec_timestamps(stderr)
                info = (await _probe_concat_inputs([batch_file]))[0]
                signature = _concat_stream_identity(info)
                if not info["video"].get("extradata_hash") or (has_audio and not info["audio"].get("extradata_hash")):
                    raise RuntimeError("GPU batch has no codec headers for safe stream-copy")
                if stream_identity is not None and signature != stream_identity:
                    raise RuntimeError("GPU batches have different stream configurations")
                stream_identity = signature
                input_frames = [int(item["video"].get("nb_frames") or 0) for item in batch_inputs]
                output_frames = int(info["video"].get("nb_frames") or 0)
                if not output_frames or (all(input_frames) and output_frames != sum(input_frames)):
                    raise RuntimeError(f"GPU batch frame count differs: {sum(input_frames)} -> {output_frames}")
                total_frames += output_frames
                expected_elapsed += duration
                actual_elapsed += info["format_duration"]
                if (abs(actual_elapsed - expected_elapsed) > 0.25
                        or abs(info["video_duration"] - duration) > 0.25
                        or (has_audio and abs(info["audio_duration"] - duration) > 0.25)):
                    raise RuntimeError(f"GPU batch duration differs: {expected_elapsed:.3f}s vs {actual_elapsed:.3f}s")
                batches.append(batch_file)
                logger.info("concat_nvdec_batch_done", batch=len(batches), episodes=index + len(batch_paths),
                            frames=output_frames, expected_duration_sec=round(duration, 3))

            list_path = work / "batches.ffconcat"
            _concat_list(list_path, batches)
            combined = work / "joined.mp4"
            code, _, stderr = await run_cmd([
                _ffmpeg_cmd(), "-y", "-hide_banner", "-loglevel", "warning", "-xerror", "-f", "concat", "-safe", "0",
                "-i", str(list_path), "-c", "copy", "-movflags", "+faststart", str(combined),
            ], timeout=max(120, int(total / 4)))
            if code != 0 or not combined.is_file():
                raise RuntimeError("GPU batch join failed: " + stderr[-2500:])
            _check_nvdec_timestamps(stderr)
            joined = (await _probe_concat_inputs([combined]))[0]
            if (int(joined["video"].get("nb_frames") or 0) != total_frames
                    or abs(joined["video_duration"] - total) > 0.25
                    or (has_audio and abs(joined["audio_duration"] - total) > 0.25)):
                raise RuntimeError("Combined GPU batches have an inconsistent frame count or duration")
            combined.replace(output_path)
            logger.info("concat_nvdec_batches_done", inputs=len(clip_paths), batches=len(batches), frames=total_frames,
                        elapsed_sec=round(time.monotonic() - started, 2), encoder="h264_nvenc", decoder="nvdec")
            return True
    except (OSError, RuntimeError, ValueError, TimeoutExpired) as exc:
        logger.warning("concat_nvdec_batches_fallback", inputs=len(clip_paths), reason=str(exc)[:2500])
        return False


async def _concat_filter_reencode(clip_paths: list[Path], output_path: Path) -> None:
    """Rebuild independent audio/video timelines before joining mixed inputs."""
    from app.media.gpu_accel import encoder_attempts, encoder_name

    input_info = await _probe_concat_inputs(clip_paths)
    if not input_info or not all(item["has_video"] for item in input_info):
        raise RuntimeError("concat inputs must all contain a video stream")
    codecs = encoder_attempts()
    if len(clip_paths) >= 8 and "nvenc" in codecs and await _try_nvdec_concat_batches(clip_paths, input_info, output_path):
        return

    args, has_audio, decoder_threads = _concat_filter_args(clip_paths, input_info)
    duration = sum(item["duration"] for item in input_info)
    timeout = max(180, min(3600, int(duration * 2)))
    last_error = ""
    for attempt, codec in enumerate(codecs, 1):
        output_path.unlink(missing_ok=True)
        command = [*args, *_concat_encode_output(codec, has_audio, output_path, decoder_threads=decoder_threads)]
        started = time.monotonic()
        fields = dict(output=str(output_path), encoder=encoder_name(codec), inputs=len(clip_paths),
                      attempt=attempt, expected_duration_sec=round(duration, 3), fps_mode="vfr",
                      decoder_threads_per_input=decoder_threads)
        logger.info("concat_filter_reencode_start", **fields, timeout_sec=timeout)
        try:
            code, _, stderr = await _run_concat_with_progress(command, duration, timeout, fields["encoder"])
        except TimeoutExpired as exc:
            output_path.unlink(missing_ok=True)
            code = None
            stderr = f"FFmpeg concat timed out after {timeout}s\n{_decode_process_output(exc.stderr)[-3500:]}"
        elapsed = round(time.monotonic() - started, 2)
        if code == 0 and output_path.exists() and output_path.stat().st_size > 0:
            logger.info("concat_filter_reencode_done", **fields, elapsed_sec=elapsed)
            return
        last_error = (stderr or "ffmpeg concat filter produced no usable output")[-4000:]
        logger.warning("concat_filter_reencode_failed", **fields, elapsed_sec=elapsed, returncode=code,
                       next_encoder=encoder_name(codecs[attempt]) if attempt < len(codecs) else None, error=last_error)

    output_path.unlink(missing_ok=True)
    raise RuntimeError(f"ffmpeg concat filter failed: {last_error}")


async def _concat_demuxer(
    clip_paths: list[Path],
    output_path: Path,
    *,
    force_reencode: bool = False,
) -> None:
    """使用 FFmpeg concat demuxer 拼接（要求片段编码一致）。"""
    rebuild_timestamps = force_reencode or await _concat_requires_timestamp_rebuild(clip_paths)
    if not rebuild_timestamps:
        rebuild_timestamps = await _concat_requires_audio_rebuild(clip_paths)
    if rebuild_timestamps:
        await _concat_filter_reencode(clip_paths, output_path)
        return

    with TemporaryDirectory(dir=output_path.parent, prefix=".concat-list-") as work:
        list_path = Path(work) / "sources.ffconcat"
        _concat_list(list_path, clip_paths)
        code, _, _ = await run_cmd([
            _ffmpeg_cmd(), "-y", "-f", "concat", "-safe", "0", "-i", str(list_path),
            "-c", "copy", "-movflags", "+faststart", str(output_path),
        ])
    if code != 0 or not output_path.exists() or output_path.stat().st_size == 0:
        # Rebuild each input timeline if stream-copy did not produce a usable file.
        await _concat_filter_reencode(clip_paths, output_path)


async def _repair_concat_timeline(
    clip_paths: list[Path],
    output_path: Path,
    expected_duration: float,
) -> None:
    """Repair a concat whose container timeline is clearly inconsistent."""
    if expected_duration <= 0.0 or not output_path.exists():
        return

    try:
        format_duration, video_duration, audio_duration = await _probe_duration_candidates(output_path)
    except Exception as exc:
        logger.warning("concat_duration_probe_failed", output=str(output_path), error=str(exc)[:300])
        return

    actual_duration = _select_consistent_duration(
        format_duration,
        video_duration,
        audio_duration,
        output_path,
    )
    tolerance = max(3.0, expected_duration * 0.01)
    raw_durations = [value for value in (format_duration, video_duration, audio_duration) if value > 0.0]
    raw_duration_mismatch = any(abs(value - expected_duration) > tolerance for value in raw_durations)
    if abs(actual_duration - expected_duration) <= tolerance and not raw_duration_mismatch:
        return

    logger.warning(
        "concat_duration_mismatch_repairing_timeline",
        output=str(output_path),
        expected_duration=round(expected_duration, 3),
        actual_duration=round(actual_duration, 3),
    )
    repaired_path = output_path.with_name(f"_{output_path.stem}_timeline_repaired.mp4")
    repaired_path.unlink(missing_ok=True)
    try:
        await _concat_demuxer(clip_paths, repaired_path, force_reencode=True)
        repaired_duration = (await probe_video(repaired_path)).duration_sec
        if abs(repaired_duration - expected_duration) > tolerance:
            raise RuntimeError(
                "repaired concat duration mismatch: "
                f"expected={expected_duration:.3f}s actual={repaired_duration:.3f}s"
            )
        output_path.unlink(missing_ok=True)
        repaired_path.replace(output_path)
        logger.info(
            "concat_duration_repair_done",
            output=str(output_path),
            duration=round(repaired_duration, 3),
        )
    finally:
        repaired_path.unlink(missing_ok=True)


async def _concat_with_individual_fades(
    clip_paths: list[Path],
    output_path: Path,
    transition_sec: float,
) -> None:
    """为每个片段添加首尾淡入淡出，然后拼接。"""
    faded_paths: list[Path] = []
    fade_dir = output_path.parent / "_faded_tmp"
    fade_dir.mkdir(parents=True, exist_ok=True)

    try:
        for idx, clip_path in enumerate(clip_paths):
            faded_path = fade_dir / f"faded_{idx:03d}.mp4"

            # 第一段只淡出，最后一段只淡入，中间段淡入+淡出
            fade_in = transition_sec if idx > 0 else 0.0
            fade_out = transition_sec if idx < len(clip_paths) - 1 else 0.0

            await render_clip_with_fade(
                clip_path, faded_path,
                0.0,
                float("inf"),
                fade_in_sec=fade_in,
                fade_out_sec=fade_out,
            )
            faded_paths.append(faded_path)

        # 拼接带淡入淡出的片段
        await _concat_demuxer(faded_paths, output_path)
    finally:
        for p in faded_paths:
            if p.exists():
                p.unlink()
        try:
            fade_dir.rmdir()
        except OSError:
            pass


# ============================================================
# v2.0 多时长切片渲染
# ============================================================

async def render_clip_with_duration(
    video_path: Path,
    output_path: Path,
    start_sec: float,
    end_sec: float,
    target_duration_sec: float,
) -> tuple[float, float]:
    """
    渲染指定目标时长的片段。

    策略：从 start_sec 开始，截取 target_duration_sec 秒。
    若原片段不够长，取到视频末尾。
    返回 (actual_start, actual_end)。
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)

    actual_duration = min(target_duration_sec, end_sec - start_sec)
    actual_start = start_sec
    actual_end = actual_start + actual_duration

    if actual_duration < 0.5:
        # 片段太短，直接用原始起止时间
        actual_start = start_sec
        actual_end = end_sec
        actual_duration = actual_end - actual_start

    # 尝试流拷贝（快速）
    code, _, stderr = await run_cmd([
        _ffmpeg_cmd(),
        "-y",
        "-ss", f"{actual_start:.3f}",
        "-i", str(video_path),
        "-t", f"{actual_duration:.3f}",
        "-c", "copy",
        str(output_path),
    ])
    if code == 0 and output_path.exists() and output_path.stat().st_size > 0:
        return (actual_start, actual_end)

    # 回退到重新编码
    code, _, stderr = await _run_video_encoders([
        _ffmpeg_cmd(),
        "-y",
        "-ss", f"{actual_start:.3f}",
        "-i", str(video_path),
        "-t", f"{actual_duration:.3f}",
    ], ["-c:a", "aac", "-movflags", "+faststart"], output_path)
    if code != 0 or not output_path.exists():
        raise RuntimeError(f"ffmpeg render_with_duration failed: {stderr[:300]}")

    return (actual_start, actual_end)


# ============================================================
# v3.0 智能拼接（多集合并 + 去重 + 去定格）
# ============================================================

async def _extract_pcm_audio(video_path: Path, start_sec: float, duration_sec: float, output_pcm: Path) -> None:
    """从视频中提取一段 PCM 原始音频（16kHz 单声道 s16le）。"""
    output_pcm.parent.mkdir(parents=True, exist_ok=True)
    code, _, stderr = await run_cmd([
        _ffmpeg_cmd(),
        "-y",
        "-ss", f"{start_sec:.3f}",
        "-i", str(video_path),
        "-t", f"{duration_sec:.3f}",
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        "-f", "s16le",
        str(output_pcm),
    ])
    if code != 0:
        raise RuntimeError(f"ffmpeg PCM extract failed: {stderr[:300]}")


async def _detect_audio_overlap(
    ep_prev: Path, ep_next: Path, buffer_sec: float = 10.0, prev_duration: float | None = None,
) -> float:
    """
    检测相邻两集之间的音频重叠（片尾重复）。
    返回重叠的秒数（即 ep_next 开头需要裁剪的量）。0.0 表示无重叠。
    """
    import tempfile

    if buffer_sec <= 0:
        return 0.0
    tmp_dir = Path(tempfile.mkdtemp(prefix="ai_clipper_overlap_"))
    try:
        prev_pcm = tmp_dir / "prev_tail.pcm"
        next_pcm = tmp_dir / "next_head.pcm"

        # 提取前集末尾 buffer_sec 秒
        if prev_duration is None:
            prev_duration = (await probe_video(ep_prev)).duration_sec
        prev_start = max(0.0, prev_duration - buffer_sec)
        await _extract_pcm_audio(ep_prev, prev_start, buffer_sec, prev_pcm)

        # 提取后集开头 buffer_sec 秒
        await _extract_pcm_audio(ep_next, 0.0, buffer_sec, next_pcm)

        # 使用 numpy 互相关检测重叠
        try:
            import numpy as np

            prev_data = np.frombuffer(prev_pcm.read_bytes(), dtype=np.int16).astype(np.float32)
            next_data = np.frombuffer(next_pcm.read_bytes(), dtype=np.int16).astype(np.float32)

            if len(prev_data) < 16000 or len(next_data) < 16000:
                return 0.0  # 数据太短，无法判断

            # 归一化
            prev_data = prev_data / (np.max(np.abs(prev_data)) + 1e-8)
            next_data = next_data / (np.max(np.abs(next_data)) + 1e-8)

            # 在前集尾部取最后 5 秒作为模板
            template_len = min(int(5.0 * 16000), len(prev_data))
            template = prev_data[-template_len:]

            # 在后集开头做互相关
            corr_len = min(int(buffer_sec * 16000), len(next_data))
            search_region = next_data[:corr_len]

            if len(search_region) < template_len:
                return 0.0
            template_energy = np.sum(template ** 2)
            if template_energy < 1e-8:
                return 0.0
            denominator = np.sqrt(template_energy * np.sum(search_region[:template_len] ** 2) + 1e-8)
            fft_size = 1 << (len(search_region) + template_len - 2).bit_length()
            correlation = np.fft.irfft(
                np.fft.rfft(search_region, fft_size) * np.conj(np.fft.rfft(template, fft_size)), fft_size,
            )[: len(search_region) - template_len + 1]
            peaks = np.abs(correlation)
            max_corr = peaks.max()
            normalized_corr = max_corr / denominator
            # Borderline thresholds and tied peaks keep the direct calculation's result.
            if abs(normalized_corr - 0.7) < 1e-4 or (normalized_corr > 0.7
                    and np.count_nonzero(peaks >= max_corr * (1 - 1e-6)) > 1):
                peaks = np.abs(np.correlate(search_region, template, mode="valid"))
                normalized_corr = peaks.max() / denominator

            if normalized_corr > 0.7:
                peak_idx = peaks.argmax()
                # peak_idx 对应后集中模板开始的位置
                # 重叠时间 = (template_len - peak_idx) / sample_rate
                # 但更合理的理解：后集从 peak_idx 开始与前集末尾 template_len 匹配
                # 重叠 = template_len / sample_rate 如果 peak_idx=0（完全匹配）
                overlap_samples = template_len - peak_idx
                overlap_sec = max(0.0, overlap_samples / 16000.0)
                # 只返回合理的重叠范围（1-15秒）
                if 1.0 <= overlap_sec <= 15.0:
                    return overlap_sec

        except ImportError:
            logger.warning("numpy not available, skipping audio overlap detection")
            return 0.0

    finally:
        import shutil
        shutil.rmtree(str(tmp_dir), ignore_errors=True)

    return 0.0


async def _detect_freeze_at_end(
    ep_path: Path, tail_sec: float = 5.0, *, duration_sec: float | None = None,
) -> float:
    """
    检测视频末尾的定格画面（慢放/静止）。
    返回定格的秒数。0.0 表示无定格。
    """
    import tempfile

    tmp_dir = Path(tempfile.mkdtemp(prefix="ai_clipper_freeze_"))
    try:
        if duration_sec is None:
            duration_sec = (await probe_video(ep_path)).duration_sec
        if duration_sec < tail_sec + 1.0:
            return 0.0

        # 提取末尾 tail_sec 秒的帧（1fps）
        start_sec = duration_sec - tail_sec
        code, _, stderr = await run_cmd([
            _ffmpeg_cmd(),
            "-y",
            "-ss", f"{start_sec:.3f}",
            "-i", str(ep_path),
            "-vframes", str(int(tail_sec) + 1),
            "-vf", "fps=1",
            "-compression_level", "1",
            str(tmp_dir / "frame_%03d.png"),
        ])
        if code != 0:
            return 0.0

        # 读取帧图像并计算相邻帧 MSE
        try:
            import numpy as np
            from PIL import Image

            frames = sorted(tmp_dir.glob("frame_*.png"))
            if len(frames) < 3:
                return 0.0

            mse_values = []
            prev_arr = None
            for frame_path in frames:
                img = Image.open(frame_path).convert("L").resize((160, 90))  # 缩小加速
                arr = np.array(img, dtype=np.float32)
                if prev_arr is not None:
                    mse = np.mean((arr - prev_arr) ** 2)
                    mse_values.append(mse)
                prev_arr = arr

            # 从末尾向前找连续低 MSE 的帧
            freeze_threshold = 5.0
            freeze_count = 0
            for mse in reversed(mse_values):
                if mse < freeze_threshold:
                    freeze_count += 1
                else:
                    break

            # 至少 3 帧连续定格才认为是定格画面
            if freeze_count >= 3:
                freeze_sec = freeze_count * 1.0  # 1fps，每帧1秒
                return min(freeze_sec, tail_sec)

        except ImportError:
            # 无 PIL/numpy，跳过检测
            return 0.0

    finally:
        import shutil
        shutil.rmtree(str(tmp_dir), ignore_errors=True)

    return 0.0


async def smart_concat(
    episode_paths: list[Path],
    output_path: Path,
    overlap_buffer_sec: float = 10.0,
) -> list[tuple[float, float, int]]:
    """
    智能拼接多集视频：自动去除集间重复和片尾定格。
    返回 episode_time_map: [(start_sec, end_sec, episode_number), ...]
    """
    if not episode_paths:
        raise ValueError("No episodes to concatenate")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    if len(episode_paths) == 1:
        import shutil
        shutil.copy2(str(episode_paths[0]), str(output_path))
        meta = await probe_video(episode_paths[0])
        return [(0.0, meta.duration_sec, 1)]

    # Step 1: 探测每集时长
    metadata = [await probe_video(path) for path in episode_paths]
    durations = [item.duration_sec for item in metadata]
    logger.info(
        "smart_concat_source_durations",
        episodes=len(episode_paths),
        total_sec=round(sum(durations), 3),
        max_sec=round(max(durations, default=0.0), 3),
        durations_sec=[round(duration, 3) for duration in durations],
    )

    # Step 2: 检测重叠和定格
    trim_starts = [0.0] * len(episode_paths)   # 每集开头裁剪秒数
    trim_ends = [0.0] * len(episode_paths)      # 每集末尾裁剪秒数

    async def inspect_join(index: int) -> tuple[float, float]:
        overlap = 0.0
        if metadata[index].audio_codec and metadata[index + 1].audio_codec:
            overlap = await _detect_audio_overlap(episode_paths[index], episode_paths[index + 1],
                                                  overlap_buffer_sec, durations[index])
        freeze = await _detect_freeze_at_end(episode_paths[index], tail_sec=5.0, duration_sec=durations[index])
        return overlap, freeze

    for first in range(0, len(episode_paths) - 1, 2):
        tasks = [asyncio.create_task(inspect_join(index))
                 for index in range(first, min(first + 2, len(episode_paths) - 1))]
        try:
            joins = await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        for index, (overlap, freeze) in enumerate(joins, first):
            if overlap > 0:
                trim_starts[index + 1] = overlap
                logger.info("smart_concat_overlap", ep=index + 1, ep_next=index + 2, overlap_sec=overlap)
            if freeze > 0:
                trim_ends[index] = freeze
                logger.info("smart_concat_freeze", ep=index + 1, freeze_sec=freeze)

    # Fast path: when the smart probes did not request any trimming, concat
    # the original episodes directly.  The previous implementation first
    # copied every full episode to a temporary file and then concatenated the
    # copies, doubling NAS/disk I/O for no media benefit.
    if not any(start > 0.1 or end > 0.1 for start, end in zip(trim_starts, trim_ends)):
        await _concat_demuxer(episode_paths, output_path)
        current_offset = 0.0
        episode_time_map: list[tuple[float, float, int]] = []
        for index, duration in enumerate(durations):
            episode_time_map.append((current_offset, current_offset + duration, index + 1))
            current_offset += duration
        await _repair_concat_timeline(episode_paths, output_path, current_offset)
        logger.info(
            "smart_concat_done",
            episodes=len(episode_paths),
            total_sec=current_offset,
            map=episode_time_map,
            fast_path=True,
        )
        return episode_time_map

    # Step 3: 裁剪每集并拼接
    import tempfile
    tmp_dir = Path(tempfile.mkdtemp(prefix="ai_clipper_concat_"))
    try:
        trimmed_paths: list[Path] = []
        trimmed_expected_duration = 0.0
        for i, ep_path in enumerate(episode_paths):
            trimmed = tmp_dir / f"trimmed_{i:03d}.mp4"
            ts = trim_starts[i]
            te = trim_ends[i]
            effective_duration = durations[i] - ts - te

            if effective_duration <= 0.5:
                logger.warning("smart_concat_skip_short", ep=i + 1)
                continue

            # 优先流拷贝（无裁剪时直接 copy，极快且零内存开销）
            # 只有需要裁剪重叠/定格（ts>0 或 te>0）时才重编码
            needs_reencode = ts > 0.1 or te > 0.1
            if not needs_reencode:
                # 无需裁剪，直接流拷贝（秒级完成，不占编码内存）
                code, _, stderr = await run_cmd([
                    _ffmpeg_cmd(),
                    "-y",
                    "-i", str(ep_path),
                    "-c", "copy",
                    "-movflags", "+faststart",
                    str(trimmed),
                ])
            else:
                # 需要裁剪，优先硬件重编码。
                code, _, stderr = await _run_video_encoders([
                    _ffmpeg_cmd(),
                    "-y",
                    "-ss", f"{ts:.3f}",
                    "-i", str(ep_path),
                    "-t", f"{effective_duration:.3f}",
                ], [
                    "-c:a", "aac",
                    "-movflags", "+faststart",
                    "-avoid_negative_ts", "make_zero",
                ], trimmed)
            if code != 0:
                # 回退：尝试流拷贝
                code, _, stderr = await run_cmd([
                    _ffmpeg_cmd(),
                    "-y",
                    "-ss", f"{ts:.3f}",
                    "-i", str(ep_path),
                    "-t", f"{effective_duration:.3f}",
                    "-c", "copy",
                    "-avoid_negative_ts", "make_zero",
                    str(trimmed),
                ])
            if code != 0 or not trimmed.is_file() or trimmed.stat().st_size == 0:
                raise RuntimeError(f"episode {i + 1} could not be trimmed: {stderr[-1200:]}")

            trimmed_paths.append(trimmed)
            trimmed_expected_duration += effective_duration

        if not trimmed_paths:
            raise RuntimeError("All episodes failed to trim, cannot concatenate")

        # 拼接裁剪后的视频
        await _concat_demuxer(trimmed_paths, output_path)
        await _repair_concat_timeline(
            trimmed_paths,
            output_path,
            trimmed_expected_duration,
        )

    finally:
        import shutil
        shutil.rmtree(str(tmp_dir), ignore_errors=True)

    # Step 4: 构建 episode_time_map
    episode_time_map: list[tuple[float, float, int]] = []
    current_offset = 0.0
    for i, ep_path in enumerate(episode_paths):
        ts = trim_starts[i]
        te = trim_ends[i]
        effective_duration = durations[i] - ts - te
        if effective_duration <= 0.5:
            continue
        ep_start = current_offset
        ep_end = current_offset + effective_duration
        episode_time_map.append((ep_start, ep_end, i + 1))  # 集号从1开始
        current_offset = ep_end

    logger.info(
        "smart_concat_done",
        episodes=len(episode_paths),
        total_sec=current_offset,
        map=episode_time_map,
    )
    return episode_time_map


# ============================================================
# v3.0 慢放定格结尾渲染
# ============================================================

async def render_clip_with_slowmo_freeze(
    video_path: Path,
    output_path: Path,
    start_sec: float,
    end_sec: float,
    slowmo_sec: float = 1.5,
    overlay_drama_name: str | None = None,
    overlay_font_path: Path | str | None = None,
    text_overlays: list[dict] | None = None,
    image_stickers: list[dict] | None = None,
    intro_path: Path | None = None,
    outro_path: Path | None = None,
    convert_to_portrait: bool = False,
    blur_strength: int = 10,
    watermark_canvas_path: str | None = None,
    final_video_bitrate_kbps: int = 4000,
) -> dict:
    """
    渲染视频片段，末尾添加定格+光划过效果。
    策略：
    1. 正常渲染完整片段（含顶部"热播短剧 纯属虚构 请勿模仿" + 《剧名》叠加 + 用户文字 + 贴纸）
    2. 截取最后一帧（已含叠加），生成1秒定格画面+光划过特效
    3. 拼接主体+定格结尾
    4. 如有片头/片尾，再拼接到前后（分辨率对齐主视频）
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    clip_duration = max(end_sec - start_sec, 0.5)

    # 直接渲染片段（不再做片尾定格，避免 concat 导致音画不同步）
    temp_base = output_path.parent / f"_temp_base_{output_path.stem}.mp4"
    has_intro_outro = intro_path is not None or outro_path is not None
    render_target = temp_base if has_intro_outro else output_path
    try:
        render_result = await render_clip(
            video_path, render_target, start_sec, end_sec,
            overlay_drama_name=overlay_drama_name,
            overlay_font_path=overlay_font_path,
            text_overlays=text_overlays,
            image_stickers=image_stickers,
            convert_to_portrait=convert_to_portrait,
            blur_strength=blur_strength,
            watermark_canvas_path=watermark_canvas_path,
            final_video_bitrate_kbps=final_video_bitrate_kbps,
        )

        # 如有片头/片尾，拼接到前后；无片头片尾时已直接原子目标渲染。
        if has_intro_outro:
            try:
                main_meta = await probe_video(temp_base)
                vid_w = main_meta.width if main_meta else 720
                vid_h = main_meta.height if main_meta else 1280
            except Exception:
                vid_w, vid_h = 720, 1280
            await concat_intro_outro(
                temp_base, output_path,
                intro_path=intro_path, outro_path=outro_path,
                width=vid_w, height=vid_h,
            )
        # 验证输出
        if not output_path.exists() or output_path.stat().st_size == 0:
            if has_intro_outro and temp_base.exists():
                import shutil
                shutil.copy2(str(temp_base), str(output_path))
        return render_result

    finally:
        # 清理临时文件
        try:
            if has_intro_outro and temp_base.exists():
                temp_base.unlink()
        except OSError:
            pass
        except OSError:
            pass
