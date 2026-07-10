#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Output resolution parsing and validation helpers."""

from typing import Optional, Tuple


OUTPUT_RESOLUTION_SOURCE = "source"
OUTPUT_RESOLUTION_PRESETS = {
    "360p": (360, 640),
    "540p": (540, 960),
    "720p": (720, 1280),
    "1080p": (1080, 1920),
    "portrait_360p": (360, 640),
    "portrait_540p": (540, 960),
    "portrait_720p": (720, 1280),
    "portrait_1080p": (1080, 1920),
    "landscape_360p": (640, 360),
    "landscape_540p": (960, 540),
    "landscape_720p": (1280, 720),
    "landscape_1080p": (1920, 1080),
}
MIN_OUTPUT_WIDTH = 180
MAX_OUTPUT_WIDTH = 2160
MIN_OUTPUT_HEIGHT = 320
MAX_OUTPUT_HEIGHT = 3840


def validate_supported_aspect_ratio(width: int, height: int) -> Tuple[bool, str]:
    if width <= 0 or height <= 0:
        return False, "输出分辨率宽高必须大于 0"
    if width % 2 or height % 2:
        return False, "输出分辨率宽高必须是偶数"
    if width < MIN_OUTPUT_WIDTH or width > MAX_OUTPUT_WIDTH:
        return False, f"输出宽度必须在 {MIN_OUTPUT_WIDTH}-{MAX_OUTPUT_WIDTH} 之间"
    if height < MIN_OUTPUT_HEIGHT or height > MAX_OUTPUT_HEIGHT:
        return False, f"输出高度必须在 {MIN_OUTPUT_HEIGHT}-{MAX_OUTPUT_HEIGHT} 之间"
    if width * 16 != height * 9 and width * 9 != height * 16:
        return False, "输出分辨率必须是 9:16 或 16:9，例如 1080x1920、1920x1080"
    return True, ""


def parse_output_resolution(value: str) -> Optional[Tuple[int, int]]:
    raw = (value or OUTPUT_RESOLUTION_SOURCE).strip().lower()
    if raw in {"", OUTPUT_RESOLUTION_SOURCE, "auto", "none"}:
        return None
    if raw in OUTPUT_RESOLUTION_PRESETS:
        return OUTPUT_RESOLUTION_PRESETS[raw]
    if "x" not in raw:
        raise ValueError("输出分辨率格式必须是 source 或 WIDTHxHEIGHT")
    left, right = raw.split("x", 1)
    try:
        width = int(left.strip())
        height = int(right.strip())
    except ValueError as exc:
        raise ValueError("输出分辨率宽高必须是整数") from exc
    valid, message = validate_supported_aspect_ratio(width, height)
    if not valid:
        raise ValueError(message)
    return width, height


def resolution_label(resolution: Optional[Tuple[int, int]]) -> str:
    if resolution is None:
        return "跟随源视频"
    return f"{resolution[0]}x{resolution[1]}"
