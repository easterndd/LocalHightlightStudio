"""
GPU 编码加速检测与编码器选择。

策略：只加速"重编码"段（libx264 → h264_nvenc / h264_amf），解码与滤镜仍走 CPU。
- 检测显卡厂商与名称（Windows 用 PowerShell Get-CimInstance，避开已废弃的 WMIC）。
- 查询当前 FFmpeg 是否编译进 h264_nvenc / h264_amf 编码器。
- 对候选编码器跑一次极小编码测试，确认驱动/硬件确实可用（防"ffmpeg 有 nvenc 但机器无 N卡驱动"）。
- 优先级：NVIDIA(nvenc) → AMD(amf) → 回退 libx264。

模块级缓存，整个进程生命周期只检测一次（与 ffmpeg_utils._resolved 同模式）。
"""
from __future__ import annotations

import asyncio
import re
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from app.core.logging import get_logger
from app.media.ffmpeg_utils import _ffmpeg_cmd, ffmpeg_available

logger = get_logger(__name__)


@dataclass
class GpuInfo:
    """显卡检测结果。"""
    vendor: str = "none"     # nvidia / amd / intel / none
    label: str = ""          # 显卡名称，如 "NVIDIA GeForce RTX 3060"
    encoder: str = "libx264" # 实际使用的视频编码器
    available: bool = False  # 是否启用了 GPU 编码


# ─────────────────────────────────────────────────────────────
#  显卡名称检测
# ─────────────────────────────────────────────────────────────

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


# ─────────────────────────────────────────────────────────────
#  FFmpeg 编码器可用性
# ─────────────────────────────────────────────────────────────

def _ffmpeg_encoders() -> set[str]:
    """查询当前 ffmpeg 编译进来的编码器集合（返回完整名 h264_nvenc 等）。"""
    try:
        proc = subprocess.run(
            [_ffmpeg_cmd(), "-hide_banner", "-encoders"],
            capture_output=True, timeout=10,
        )
        out = proc.stdout.decode("utf-8", errors="ignore")
        return {m.group(0) for m in re.finditer(r"\bh264_(?:nvenc|amf|qsv)\b", out)}
    except Exception as exc:
        logger.warning("gpu_query_encoders_failed", error=str(exc))
        return set()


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
        return GpuInfo()

    encoders = _ffmpeg_encoders()
    vendor, label = _pick_gpu(_list_video_controllers())

    # 候选编码器按厂商优先级
    candidates: list[str] = []
    if vendor == "nvidia" and "h264_nvenc" in encoders:
        candidates.append("h264_nvenc")
    if vendor == "amd" and "h264_amf" in encoders:
        candidates.append("h264_amf")
    # 兜底：厂商没识别出但 ffmpeg 有 nvenc/amf 也试一下（OEM 名字不规范时）
    if not candidates and "h264_nvenc" in encoders:
        candidates.append("h264_nvenc")
    if not candidates and "h264_amf" in encoders:
        candidates.append("h264_amf")

    chosen = ""
    for enc in candidates:
        if _test_encoder(enc):
            chosen = enc
            break

    if chosen:
        logger.info("gpu_accel_enabled", vendor=vendor, label=label, encoder=chosen)
        return GpuInfo(vendor=vendor, label=label, encoder=chosen, available=True)

    logger.info("gpu_accel_disabled", reason="no_usable_encoder", vendor=vendor, label=label)
    return GpuInfo(vendor=vendor, label=label, encoder="libx264", available=False)


def encode_args() -> list[str]:
    """返回当前应使用的视频编码参数段，可直接展开进 ffmpeg 命令列表。

    nvenc: -c:v h264_nvenc -preset p4 -tune hq -rc vbr -cq 23 -b:v 0
    amf  : -c:v h264_amf  -quality balanced -rc cqp -qp_i 23 -qp_p 23 -qp_b 23
    cpu  : -c:v libx264   -crf 23
    """
    info = _detect()
    if info.encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq",
                "-rc", "vbr", "-cq", "23", "-b:v", "0"]
    if info.encoder == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp",
                "-qp_i", "23", "-qp_p", "23", "-qp_b", "23"]
    return ["-c:v", "libx264", "-crf", "23"]


def gpu_info() -> dict:
    """供 API 返回的字典形式。"""
    info = _detect()
    return {
        "vendor": info.vendor,
        "label": info.label,
        "encoder": info.encoder,
        "available": info.available,
    }
