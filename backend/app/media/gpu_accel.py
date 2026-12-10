"""GPU 视频编解码能力检测与 FFmpeg 参数选择。

编码使用项目自带 FFmpeg 和 NVIDIA 或 AMD 驱动。
检测结果使用进程级缓存；实际输入仍允许在调用处按文件降级。
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from app.core.logging import get_logger
from app.media.ffmpeg_utils import _ffmpeg_cmd, ffmpeg_available
from app.media.process_utils import hidden_process_kwargs

logger = get_logger(__name__)


VIDEO_ACCEL_MODE_AUTO = "auto"
VIDEO_ACCEL_MODE_REQUIRE_GPU = "require_gpu"
VIDEO_ACCEL_MODE_CPU = "cpu"
_VIDEO_ACCEL_MODES = {
    VIDEO_ACCEL_MODE_AUTO,
    VIDEO_ACCEL_MODE_REQUIRE_GPU,
    VIDEO_ACCEL_MODE_CPU,
}


@dataclass
class GpuInfo:
    """显卡检测结果。"""
    vendor: str = "none"     # nvidia / amd / intel / none
    label: str = ""          # 显卡名称，如 "NVIDIA GeForce RTX 3060"
    encoder: str = "h264_nvenc" # 实际使用的视频编码器
    available: bool = False  # 是否启用了 GPU 编码


@dataclass(frozen=True)
class VideoAccelCapabilities:
    """当前 FFmpeg/驱动组合可用的视频加速能力。"""

    cuda: bool = False
    nvenc_h264: bool = False
    nvdec_h264: bool = False
    nvdec_hevc: bool = False
    nvdec_av1: bool = False
    scale_cuda: bool = False
    overlay_cuda: bool = False


def video_accel_mode(mode: str | None = None) -> str:
    """Return the normalized video-encoding policy for this process.

    ``auto`` keeps delivery reliable: a real NVENC render is attempted before a
    CPU fallback. ``require_gpu`` gives NVENC one additional retry before the
    same CPU fallback, which is useful for transient driver/session failures.
    ``cpu`` is the explicit opt-out.
    """
    value = (mode or os.getenv("LHS_VIDEO_ACCEL_MODE", VIDEO_ACCEL_MODE_AUTO)).strip().lower()
    if value not in _VIDEO_ACCEL_MODES:
        logger.warning("video_accel_mode_invalid", requested=value, fallback=VIDEO_ACCEL_MODE_AUTO)
        return VIDEO_ACCEL_MODE_AUTO
    return value


def gpu_encode_requested(*, use_gpu: bool = True, mode: str | None = None) -> bool:
    """Whether a production render should try hardware encoding.

    Do not gate this on the cached probe. The old pipeline successfully used
    NVENC even when a startup probe was transiently unavailable; only the real
    FFmpeg command can decide whether this specific render is usable.
    """
    return bool(use_gpu) and video_accel_mode(mode) != VIDEO_ACCEL_MODE_CPU


def cpu_fallback_allowed(*, use_gpu: bool = True, mode: str | None = None) -> bool:
    """Return whether this policy may retry a failed GPU encode on CPU.

    Delivery stability takes precedence over a strict hardware-only mode. The
    ``require_gpu`` policy changes *attempt order* (two GPU attempts first),
    not whether a job may finish on CPU after both real GPU commands fail.
    """
    del mode
    return True


def encoder_attempts(*, use_gpu: bool = True, mode: str | None = None) -> tuple[str, ...]:
    """Try the installed GPU encoders before x264, even after a failed probe."""
    if not gpu_encode_requested(use_gpu=use_gpu, mode=mode):
        return ("cpu",)
    retries = 2 if video_accel_mode(mode) == VIDEO_ACCEL_MODE_REQUIRE_GPU else 1
    return (*(_gpu_encoders() * retries), "cpu")


def encoder_name(codec: str) -> str:
    return {"nvenc": "h264_nvenc", "amf": "h264_amf", "cpu": "libx264"}[codec]


def render_encode_attempts(codecs: tuple[str, ...], nvdec_args: list[str]):
    """Use NVDEC only with NVENC, then retry encoding with software frames."""
    codecs = list(codecs)
    if nvdec_args and "nvenc" in codecs:
        yield nvdec_args, "nvenc", False
        if codecs.count("nvenc") > 1:
            codecs.remove("nvenc")
    seen = set()
    for codec in codecs:
        yield [], codec, codec in seen
        seen.add(codec)


# ─────────────────────────────────────────────────────────────
#  显卡名称检测
# ─────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _list_video_controllers() -> list[str]:
    """返回显卡名称列表。Windows 用 PowerShell Get-CimInstance。"""
    if sys.platform != "win32":
        return []
    try:
        # -Property Name 减少回包；UTF-8 输出避免中文机名乱码
        ps = (
            "Get-CimInstance Win32_VideoController -Property Name "
            "| Select-Object -ExpandProperty Name"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "$OutputEncoding=[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + ps],
            capture_output=True, timeout=8,
            **hidden_process_kwargs(),
        )
        out = proc.stdout.decode("utf-8", errors="ignore")
        names = [ln.strip() for ln in out.splitlines() if ln.strip()]
        return names
    except Exception as exc:
        logger.warning("gpu_detect_video_controllers_failed", error=str(exc))
        return []


def _classify(name: str) -> str:
    """按显卡名称关键词归类厂商。"""
    n = name.lower()
    # AMD 关键词要在 nvidia/intel 之前判断，避免名字里同时出现误判
    if any(k in n for k in ("amd", "radeon", "ati ", "ati mobility")):
        return "amd"
    if any(k in n for k in ("nvidia", "geforce", "quadro", "rtx", "gtx", "tesla")):
        return "nvidia"
    if any(k in n for k in ("intel", "arc", "iris", "uhd graphics", "hd graphics")):
        return "intel"
    return ""


def _pick_gpu(names: list[str]) -> tuple[str, str]:
    """从显卡名称列表里挑出主独显。返回 (vendor, label)。"""
    if not names:
        return ("none", "")
    # 优先选独显（nvidia/amd），其次才接受 intel 集显
    for name in names:
        v = _classify(name)
        if v in ("nvidia", "amd"):
            return (v, name)
    for name in names:
        v = _classify(name)
        if v:
            return (v, name)
    return ("none", names[0])


def _gpu_encoders() -> tuple[str, ...]:
    vendors = {_classify(name) for name in _list_video_controllers()}
    # A missing inventory can occur in remote sessions. Retain real probes
    # and let FFmpeg determine whether an encoder can open the hardware.
    candidates = tuple(codec for vendor, codec in (("nvidia", "nvenc"), ("amd", "amf")) if vendor in vendors)
    return candidates or ("nvenc", "amf")


# ─────────────────────────────────────────────────────────────
#  FFmpeg 编码器可用性
# ─────────────────────────────────────────────────────────────

def _ffmpeg_output(*args: str, timeout: int = 10) -> str:
    """运行只读 FFmpeg 能力查询并返回合并后的文本。"""
    try:
        proc = subprocess.run(
            [_ffmpeg_cmd(), "-hide_banner", *args],
            capture_output=True,
            timeout=timeout,
            **hidden_process_kwargs(),
        )
        return "\n".join(
            (
                proc.stdout.decode("utf-8", errors="ignore"),
                proc.stderr.decode("utf-8", errors="ignore"),
            )
        )
    except Exception as exc:
        logger.warning("gpu_query_ffmpeg_capability_failed", args=list(args), error=str(exc))
        return ""


def _ffmpeg_encoders() -> set[str]:
    """查询当前 ffmpeg 编译进来的编码器集合（返回完整名 h264_nvenc 等）。"""
    out = _ffmpeg_output("-encoders")
    return {m.group(0) for m in re.finditer(r"\b(?:h264|hevc|av1)_(?:nvenc|amf|qsv)\b", out)}


@lru_cache(maxsize=1)
def video_accel_capabilities() -> VideoAccelCapabilities:
    """返回当前 FFmpeg 支持的 CUDA/NVDEC/NVENC 能力。"""
    if not ffmpeg_available():
        return VideoAccelCapabilities()

    hwaccels = _ffmpeg_output("-hwaccels")
    encoders = _ffmpeg_output("-encoders")
    decoders = _ffmpeg_output("-decoders")
    filters = _ffmpeg_output("-filters")
    cuda = bool(re.search(r"(?m)^cuda\s*$", hwaccels))
    return VideoAccelCapabilities(
        cuda=cuda,
        nvenc_h264=cuda and "h264_nvenc" in encoders,
        nvdec_h264=cuda and "h264_cuvid" in decoders,
        nvdec_hevc=cuda and "hevc_cuvid" in decoders,
        nvdec_av1=cuda and "av1_cuvid" in decoders,
        scale_cuda="scale_cuda" in filters,
        overlay_cuda="overlay_cuda" in filters,
    )


def decode_input_args(
    codec: str,
    *,
    use_gpu: bool = True,
    keep_frames_on_gpu: bool = False,
    gpu_index: int = 0,
) -> list[str]:
    """构建某个 FFmpeg 输入之前使用的 NVDEC 参数。

    ``keep_frames_on_gpu`` 只适用于后续全部为 CUDA 滤镜的链路。包含
    drawtext 等 CPU 滤镜时必须为 False，让 FFmpeg 输出系统内存帧。
    """
    if not use_gpu:
        return []
    caps = video_accel_capabilities()
    normalized = (codec or "").strip().lower()
    supported = {
        "h264": caps.nvdec_h264,
        "avc": caps.nvdec_h264,
        "hevc": caps.nvdec_hevc,
        "h265": caps.nvdec_hevc,
        "av1": caps.nvdec_av1,
    }.get(normalized, False)
    if not caps.cuda or not supported:
        return []

    args = ["-hwaccel", "cuda", "-hwaccel_device", str(max(0, int(gpu_index)))]
    if keep_frames_on_gpu:
        args.extend(["-hwaccel_output_format", "cuda"])
    return args


def _test_encoder(encoder: str) -> bool:
    """对编码器跑一次极小编码，确认硬件/驱动确实可用。

    注意：帧尺寸不能太小（如 64x64），NVENC/AMF 有最小尺寸限制
    （NVENC 约 145x49），过小会以 "Frame Dimension less than the minimum"
    失败，从而误判编码器不可用。这里用 320x320（偶数、远大于下限）。
    """
    try:
        proc = subprocess.run(
            [_ffmpeg_cmd(), "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "color=c=black:s=320x320:d=1",
             "-t", "1", "-c:v", encoder, "-f", "null", "-"],
            capture_output=True, timeout=20,
            **hidden_process_kwargs(),
        )
        return proc.returncode == 0
    except Exception:
        return False


# ─────────────────────────────────────────────────────────────
#  统一检测（带缓存）
# ─────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _detect() -> GpuInfo:
    if not ffmpeg_available():
        logger.info("gpu_accel_disabled", reason="ffmpeg_unavailable")
        return GpuInfo(encoder="h264_nvenc", available=False)

    encoders = _ffmpeg_encoders()
    names = _list_video_controllers()
    for candidate in _gpu_encoders():
        encoder = encoder_name(candidate)
        if encoder in encoders and _test_encoder(encoder):
            vendor = "nvidia" if candidate == "nvenc" else "amd"
            label = next((name for name in names if _classify(name) == vendor), "")
            logger.info("gpu_accel_enabled", vendor=vendor, label=label, encoder=encoder)
            return GpuInfo(vendor=vendor, label=label, encoder=encoder, available=True)
    vendor, label = _pick_gpu(names)
    logger.warning("gpu_accel_forced_unavailable", reason="hardware_encoder_unusable", vendor=vendor, label=label)
    return GpuInfo(vendor=vendor, label=label, encoder="libx264", available=False)


def nvenc_encode_args(
    bitrate_kbps: int = 4000,
    max_bitrate_kbps: int | None = None,
) -> list[str]:
    """返回当前应使用的视频编码参数段，可直接展开进 ffmpeg 命令列表。

    NVENC uses target/max VBR. Do not use ``-b:v 0`` or CQ-only mode here:
    those settings ignore the user's bitrate ceiling.
    """
    from app.media.video_commands import _video_encode_args
    return _video_encode_args("nvenc", bitrate_kbps, max_bitrate_kbps=max_bitrate_kbps)


def cpu_encode_args(
    bitrate_kbps: int = 4000,
    max_bitrate_kbps: int | None = None,
) -> list[str]:
    """返回与 NVENC 相同码率边界的 libx264 参数。"""
    from app.media.video_commands import _video_encode_args

    return _video_encode_args(
        "cpu",
        bitrate_kbps,
        max_bitrate_kbps=max_bitrate_kbps,
    )


def encode_args(
    bitrate_kbps: int = 4000,
    max_bitrate_kbps: int | None = None,
    *,
    use_gpu: bool = True,
) -> list[str]:
    """Build encoder arguments using the explicit video acceleration policy.

    A cached capability probe is diagnostic only. Returning libx264 solely
    because that probe failed caused the update regression this module now
    prevents; call sites run the real NVENC command first and decide any
    fallback from its result.
    """
    from app.media.video_commands import _video_encode_args
    return _video_encode_args(
        encoder_attempts(use_gpu=use_gpu)[0], bitrate_kbps, max_bitrate_kbps=max_bitrate_kbps,
    )


def gpu_info() -> dict:
    """供 API 返回的字典形式。"""
    info = _detect()
    caps = video_accel_capabilities()
    return {
        "vendor": info.vendor,
        "label": info.label,
        "encoder": info.encoder,
        "available": info.available,
        "cuda": caps.cuda,
        "nvdec_h264": caps.nvdec_h264,
        "nvdec_hevc": caps.nvdec_hevc,
        "nvdec_av1": caps.nvdec_av1,
        "scale_cuda": caps.scale_cuda,
        "overlay_cuda": caps.overlay_cuda,
        "ffmpeg_path": _ffmpeg_cmd() if ffmpeg_available() else None,
        "active_mode": video_accel_mode(),
    }
