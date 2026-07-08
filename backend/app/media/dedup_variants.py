"""
去重变体（伪原创）模块。
对同一高光片段生成差异化版本，避免平台判定重复素材。

差异化手段：
- 随机微调起止时间（±0.5秒偏移）
- 镜像翻转（水平翻转画面）
- 亮度/对比度微调
- 滤镜叠加（暖色/冷色/电影感/复古）
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from app.core.logging import get_logger
from app.media.ffmpeg_utils import _ffmpeg_cmd, run_cmd

logger = get_logger(__name__)


@dataclass
class DedupConfig:
    """去重变体配置。"""
    time_offset_range: float = 0.5      # 起止时间偏移范围（秒）
    enable_mirror: bool = True          # 镜像翻转
    enable_brightness: bool = True      # 亮度微调
    enable_filter: bool = True          # 滤镜叠加
    filter_options: list[str] = field(default_factory=lambda: [
        "warm", "cool", "cinematic", "vintage",
    ])


# FFmpeg 滤镜映射
FILTER_FFMPEG: dict[str, str] = {
    "warm": "colorbalance=rs=0.05:gs=0.02:bs=-0.03",
    "cool": "colorbalance=rs=-0.03:gs=0.02:bs=0.05",
    "cinematic": "eq=contrast=1.1:brightness=0.01:saturation=1.05",
    "vintage": "colorbalance=rs=0.08:gs=-0.02:bs=-0.05,eq=contrast=1.05",
}

# 确定性的变体参数组合
# 变体1: 时间偏移 + 镜像
# 变体2: 时间偏移 + 暖色滤镜
# 变体3: 时间偏移 + 亮度微调 + 冷色滤镜
# 变体4+: 循环组合
VARIANT_PRESETS: list[dict] = [
    {"mirror": True, "filter": None, "brightness_offset": 0.0},
    {"mirror": False, "filter": "warm", "brightness_offset": 0.0},
    {"mirror": False, "filter": "cool", "brightness_offset": 0.02},
    {"mirror": True, "filter": "cinematic", "brightness_offset": 0.0},
    {"mirror": False, "filter": "vintage", "brightness_offset": 0.01},
    {"mirror": True, "filter": "cool", "brightness_offset": 0.02},
]


def generate_variant_params(variant_index: int, config: DedupConfig | None = None) -> dict:
    """
    根据 variant_index 确定性生成差异化参数。
    variant_index 从 1 开始（0 是原版）。

    返回:
        {
            "time_offset": float,          # 时间偏移（秒）
            "mirror": bool,                # 是否镜像翻转
            "filter": str | None,          # 滤镜名称
            "filter_ffmpeg": str | None,   # FFmpeg 滤镜表达式
            "brightness_offset": float,     # 亮度偏移
        }
    """
    if config is None:
        config = DedupConfig()

    if variant_index < 1:
        return {
            "time_offset": 0.0,
            "mirror": False,
            "filter": None,
            "filter_ffmpeg": None,
            "brightness_offset": 0.0,
        }

    # 确定性偏移：交替正负
    offset_sign = 1.0 if variant_index % 2 == 1 else -1.0
    time_offset = offset_sign * min(config.time_offset_range * (0.5 + 0.1 * (variant_index % 5)), config.time_offset_range)

    # 选择预设
    preset_idx = (variant_index - 1) % len(VARIANT_PRESETS)
    preset = VARIANT_PRESETS[preset_idx].copy()

    # 根据配置调整
    if not config.enable_mirror:
        preset["mirror"] = False
    if not config.enable_filter:
        preset["filter"] = None
    if not config.enable_brightness:
        preset["brightness_offset"] = 0.0

    # 解析滤镜
    filter_name = preset.get("filter")
    filter_ffmpeg = FILTER_FFMPEG.get(filter_name) if filter_name and config.enable_filter else None

    return {
        "time_offset": time_offset,
        "mirror": preset["mirror"],
        "filter": filter_name,
        "filter_ffmpeg": filter_ffmpeg,
        "brightness_offset": preset["brightness_offset"],
    }


async def render_dedup_variant(
    source_clip_path: Path,
    output_path: Path,
    variant_params: dict,
) -> None:
    """
    根据差异化参数渲染去重变体。
    使用 FFmpeg 滤镜链实现镜像/滤镜/亮度调整。
    """
    if not source_clip_path.exists():
        raise FileNotFoundError(f"Source clip not found: {source_clip_path}")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    # 构建 FFmpeg 视频滤镜链
    vf_filters = []

    # 亮度调整
    brightness = variant_params.get("brightness_offset", 0.0)
    if brightness != 0.0:
        vf_filters.append(f"eq=brightness={brightness:.3f}")

    # 滤镜
    filter_ffmpeg = variant_params.get("filter_ffmpeg")
    if filter_ffmpeg:
        vf_filters.append(filter_ffmpeg)

    # 镜像翻转（放在最后，效果最明显）
    if variant_params.get("mirror", False):
        vf_filters.append("hflip")

    if not vf_filters:
        # 无滤镜，直接复制
        import shutil
        shutil.copy2(str(source_clip_path), str(output_path))
        return

    vf_arg = ",".join(vf_filters)

    # 先尝试仅处理视频流（音频直接复制）
    code, _, stderr = await run_cmd([
        _ffmpeg_cmd(),
        "-y",
        "-i", str(source_clip_path),
        "-vf", vf_arg,
        "-c:v", "libx264",
        "-crf", "23",
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(output_path),
    ])

    if code != 0 or not output_path.exists() or output_path.stat().st_size == 0:
        # 回退：全部重新编码
        code, _, stderr = await run_cmd([
            _ffmpeg_cmd(),
            "-y",
            "-i", str(source_clip_path),
            "-vf", vf_arg,
            "-c:v", "libx264",
            "-crf", "23",
            "-c:a", "aac",
            "-movflags", "+faststart",
            str(output_path),
        ])
        if code != 0 or not output_path.exists():
            raise RuntimeError(f"ffmpeg dedup variant failed: {stderr[:300]}")

    logger.info(
        "dedup_variant_rendered",
        source=str(source_clip_path),
        output=str(output_path),
        mirror=variant_params.get("mirror", False),
        filter=variant_params.get("filter"),
    )
