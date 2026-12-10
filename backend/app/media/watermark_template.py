#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Watermark template loading and FFmpeg drawtext generation."""

import json
import math
import unicodedata
import os
import copy
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

try:
    from .font_discovery import title_font_runs
    from .media_probe import get_video_resolution
    from .utils import _esc
except ImportError:
    from font_discovery import title_font_runs
    from media_probe import get_video_resolution
    from utils import _esc


DEFAULT_TEMPLATE_ID = "default_portrait"
LANDSCAPE_TEMPLATE_ID = "default_landscape"


@dataclass
class WatermarkFilterPlan:
    extra_inputs: List[str]
    filter_complex: str
    output_label: str = "[vout]"
    skipped_image_ids: List[str] = None

    def __post_init__(self):
        if self.skipped_image_ids is None:
            self.skipped_image_ids = []

    def has_extra_inputs(self) -> bool:
        return len(self.extra_inputs) > 0


def default_template() -> Dict:
    data = {
        "version": 1,
        "active_template_id": DEFAULT_TEMPLATE_ID,
        "templates": [
            {
                "id": DEFAULT_TEMPLATE_ID,
                "name": "默认模板",
                "description": "三文本竖屏水印模板",
                "design_width": 1080,
                "design_height": 1920,
                "applicable_sizes": ["9:16"],
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "layers": [
                    {
                        "id": "title",
                        "role": "drama_title",
                        "enabled": True,
                        "text": "《{drama_name}》",
                        "max_length": 30,
                        "x": 540,
                        "y": 78,
                        "width": 360,
                        "height": 70,
                        "font_family": "Microsoft YaHei",
                        "font_size": 48,
                        "font_weight": 700,
                        "italic": False,
                        "underline": False,
                        "color": "#FFFFFF",
                        "opacity": 1.0,
                        "border_color": "#000000",
                        "border_width": 3,
                        "align": "center",
                        "direction": "horizontal",
                    },
                    {
                        "id": "personal",
                        "role": "personal_mark",
                        "enabled": True,
                        "text": "NM",
                        "max_length": 30,
                        "x": 820,
                        "y": 1505,
                        "width": 120,
                        "height": 58,
                        "font_family": "Microsoft YaHei",
                        "font_size": 36,
                        "font_weight": 500,
                        "italic": False,
                        "underline": False,
                        "color": "#FFFFFF",
                        "opacity": 0.85,
                        "border_color": "#000000",
                        "border_width": 2,
                        "align": "center",
                        "direction": "horizontal",
                    },
                    {
                        "id": "disclaimer",
                        "role": "warning_text",
                        "enabled": True,
                        "text": "剧情纯属虚构 请勿模仿",
                        "max_length": 30,
                        "x": 540,
                        "y": 1780,
                        "width": 720,
                        "height": 64,
                        "font_family": "Microsoft YaHei",
                        "font_size": 42,
                        "font_weight": 700,
                        "italic": False,
                        "underline": False,
                        "color": "#FFFFFF",
                        "opacity": 1.0,
                        "border_color": "#000000",
                        "border_width": 3,
                        "align": "center",
                        "direction": "horizontal",
                    },
                ],
            }
        ],
    }
    portrait = data["templates"][0]
    landscape = copy.deepcopy(portrait)
    landscape.update({
        "id": LANDSCAPE_TEMPLATE_ID,
        "name": "默认横屏模板",
        "description": "16:9 横屏水印模板",
        "design_width": 1920,
        "design_height": 1080,
        "applicable_sizes": ["16:9"],
    })
    sx = 1920 / 1080
    sy = 1080 / 1920
    uniform_scale = min(sx, sy)
    for layer in landscape["layers"]:
        layer["x"] = round(float(layer.get("x", 540)) * sx)
        layer["y"] = round(float(layer.get("y", 960)) * sy)
        layer["width"] = max(1, round(float(layer.get("width", 100)) * uniform_scale))
        layer["height"] = max(1, round(float(layer.get("height", 100)) * uniform_scale))
        layer["font_size"] = max(8, round(float(layer.get("font_size", 42)) * uniform_scale))
        layer["border_width"] = max(0, round(float(layer.get("border_width", 2)) * uniform_scale))
    data["templates"].append(landscape)
    return data


def ensure_template_file(path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(default_template(), f, ensure_ascii=False, indent=2)
    return path


def load_template_data(path: str) -> Dict:
    if not path or not os.path.exists(path):
        return default_template()
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if "templates" not in data:
        return default_template()
    return data


def _template_orientation(template: Dict) -> str:
    width = int(template.get("design_width") or 1080)
    height = int(template.get("design_height") or 1920)
    return "landscape" if width > height else "portrait"


def select_template(
    data: Dict,
    template_id: Optional[str] = None,
    video_width: Optional[int] = None,
    video_height: Optional[int] = None,
) -> Dict:
    templates = data.get("templates") or []
    if not templates:
        return default_template()["templates"][0]
    wanted = template_id or data.get("active_template_id") or DEFAULT_TEMPLATE_ID
    desired_orientation = None
    if video_width and video_height:
        desired_orientation = "landscape" if video_width > video_height else "portrait"
    for template in templates:
        if template.get("id") == wanted and (
            desired_orientation is None or _template_orientation(template) == desired_orientation
        ):
            return template
    if desired_orientation:
        preferred_id = LANDSCAPE_TEMPLATE_ID if desired_orientation == "landscape" else DEFAULT_TEMPLATE_ID
        for template in templates:
            if template.get("id") == preferred_id:
                return template
        for template in templates:
            if _template_orientation(template) == desired_orientation:
                return template
    return templates[0]


def build_vf_from_template(
    template_path: str,
    input_path: str,
    template_id: Optional[str] = None,
    drama_name: Optional[str] = None,
) -> str:
    data = load_template_data(template_path)
    width, height = get_video_resolution(input_path) if input_path else (1080, 1920)
    template = select_template(data, template_id, width, height)
    return template_to_vf(template, width, height, drama_name=drama_name)


def template_to_vf(
    template: Dict,
    video_width: int,
    video_height: int,
    drama_name: Optional[str] = None,
) -> str:
    design_width = int(template.get("design_width") or 1080)
    design_height = int(template.get("design_height") or 1920)
    filters = []
    for layer in template.get("layers", []):
        if not layer.get("enabled", True):
            continue
        text = render_layer_text(layer, drama_name)
        if not text:
            continue
        filters.extend(layer_to_drawtext_filters(layer, text, video_width, video_height, design_width, design_height))
    return ",".join(filters)


def render_layer_text(layer: Dict, drama_name: Optional[str]) -> str:
    text = str(layer.get("text") or "")
    if "{drama_name}" in text:
        text = text.replace("{drama_name}", drama_name or "")
    max_length = int(layer.get("max_length") or 0)
    if max_length > 0 and not _is_horizontal_title(layer):
        text = text[:max_length]
    return unicodedata.normalize("NFC", text)


def _is_horizontal_title(layer: Dict) -> bool:
    return layer.get("direction") != "vertical" and (
        layer.get("role") == "drama_title" or "{drama_name}" in str(layer.get("text") or "")
    )


@lru_cache(maxsize=64)
def _title_measure(font_path: str, size: int):
    from PIL import ImageFont

    try:
        font = ImageFont.truetype(font_path, size, layout_engine=ImageFont.Layout.BASIC)
    except OSError:
        return lambda text: len(text) * size * 1.25

    def width(text: str) -> float:
        left, _, right, _ = font.getbbox(text)
        return max(right - left, font.getlength(text))

    return width


def _wrap_title(text, width, measure, max_lines=3):
    """Prefer word boundaries, with character breaks for oversized unspaced text."""
    lines = []
    remaining = " ".join(text.split())
    while remaining and len(lines) < max_lines:
        if measure(remaining) <= width:
            return [*lines, remaining]
        low, high = 0, len(remaining)
        while low + 1 < high:
            middle = (low + high) // 2
            if measure(remaining[:middle]) <= width:
                low = middle
            else:
                high = middle
        if not low:
            return []
        cut = remaining.rfind(" ", 0, low + 1)
        stop = cut if cut > 0 else low
        while stop > 0 and unicodedata.category(remaining[stop]).startswith("M"):
            stop -= 1
        if not stop:
            return []
        lines.append(remaining[:stop].rstrip())
        remaining = remaining[stop:].lstrip()
    return lines if not remaining else []


def title_drawtext_filters(
    layer: Dict, text: str, center_x: int, center_y: int, font_size: int,
    border_width: int, font_path: str, video_width: int, video_height: int,
    *, font_name: str = "",
) -> list[str]:
    """Fit a full horizontal title to the frame using the chosen font's glyph widths."""
    text = " ".join(unicodedata.normalize("NFC", text).split())
    if not text:
        return []
    runs_for = lru_cache(maxsize=256)(lambda line: title_font_runs(line, font_path))
    edge = max(2, round(min(video_width, video_height) * 0.04))
    outline_margin = edge + border_width + 1
    width = max(1, int((video_width - 2 * outline_margin) * 0.97))
    height = max(1, min(video_height - 2 * edge, video_height // 4))
    # Keep the configured size whenever the title fits within three lines.
    for size in range(min(font_size, height), 0, -1):
        def measure(line: str) -> float:
            return sum(_title_measure(path, size)(run) for run, path in runs_for(line))

        lines = [text] if measure(text) <= width else _wrap_title(text, width, measure)
        line_height = math.ceil(size * 1.25) + 2 * border_width
        block_height = line_height * len(lines)
        if lines and block_height <= height:
            break
    else:
        # A custom template can contain far more text than a folder title.
        lines = _wrap_title(text, width, measure, max_lines=max(1, height // line_height)) or ["…"]
        block_height = line_height * len(lines)

    top = max(edge, min(center_y - block_height / 2, video_height - edge - block_height))
    filters = []
    for index, line in enumerate(lines):
        half_width = math.ceil(measure(line) / 2) + outline_margin
        x = max(half_width, min(center_x, video_width - half_width))
        y = round(top + (index + 0.5) * line_height)
        runs = runs_for(line)
        if len(runs) == 1:
            run, path = runs[0]
            filters.append(_drawtext_filter(layer, run, x, y, size, border_width, path,
                                            font_name=font_name) + ":fix_bounds=1")
        else:
            left = x - measure(line) / 2
            baseline = y + round(size * 0.32)
            for run, path in runs:
                filters.append(_drawtext_filter(layer, run, round(left), baseline, size, border_width,
                                                path, baseline=True) + ":fix_bounds=1")
                left += _title_measure(path, size)(run)
    return filters


def layer_to_drawtext_filters(
    layer: Dict,
    text: str,
    video_width: int,
    video_height: int,
    design_width: int,
    design_height: int,
) -> list:
    scale, offset_x, offset_y = _layout_transform(
        video_width, video_height, design_width, design_height
    )
    center_x = round(offset_x + float(layer.get("x", design_width / 2)) * scale)
    center_y = round(offset_y + float(layer.get("y", design_height / 2)) * scale)
    font_size = max(8, round(float(layer.get("font_size", 42)) * scale))
    border_width = max(0, round(float(layer.get("border_width", 2)) * scale))
    _, font_path = resolve_font_for_text(layer.get("font_family", "Microsoft YaHei"), text)
    if _is_horizontal_title(layer):
        return title_drawtext_filters(
            layer, text, center_x, center_y, font_size, border_width, font_path, video_width, video_height,
        )
    if layer.get("direction") == "vertical":
        chars = [char for char in text if char not in ("\r", "\n")]
        if not chars:
            return []
        line_gap = max(font_size + 2, round(font_size * 1.18))
        top = round(center_y - ((len(chars) - 1) * line_gap) / 2)
        return [
            _drawtext_filter(layer, char, center_x, top + index * line_gap, font_size, border_width, font_path)
            for index, char in enumerate(chars)
        ]
    return [_drawtext_filter(layer, text, center_x, center_y, font_size, border_width, font_path)]


def layer_to_drawtext(
    layer: Dict,
    text: str,
    video_width: int,
    video_height: int,
    design_width: int,
    design_height: int,
    font_path: str = None,
) -> str:
    filters = layer_to_drawtext_filters(layer, text, video_width, video_height, design_width, design_height)
    return filters[0] if filters else ""


def _drawtext_filter(
    layer: Dict, text: str, center_x: int, center_y: int, font_size: int, border_width: int, font_path: str,
    *, font_name: str = "", baseline: bool = False,
) -> str:
    color = to_ffmpeg_color(layer.get("color", "#FFFFFF"))
    border_color = to_ffmpeg_color(layer.get("border_color", "#000000"))
    opacity = clamp_float(layer.get("opacity", 1.0), 0.0, 1.0)
    x_expr = str(center_x) if baseline else f"{center_x}-text_w/2"
    y_expr = f"{center_y}-ascent" if baseline else f"{center_y}-text_h/2"
    font_arg = f"fontfile='{_esc(font_path)}'" if font_path or not font_name else f"font='{_esc(font_name)}'"
    return (
        f"drawtext={font_arg}"
        f":text={escape_drawtext_text(text)}:expansion=none"
        f":fontsize={font_size}"
        f":fontcolor={color}@{opacity:.3f}"
        f":borderw={border_width}"
        f":bordercolor={border_color}@{opacity:.3f}"
        f":x={x_expr}:y={y_expr}"
    )


def get_font_path(font_family: str = "") -> str:
    try:
        from .font_discovery import get_font_path as _discover_path
        return _discover_path(font_family or "Microsoft YaHei")
    except ImportError:
        family = (font_family or "").lower()
        if "simhei" in family or "黑体" in family:
            return "C:/Windows/Fonts/simhei.ttf"
        elif "simsun" in family or "宋体" in family:
            return "C:/Windows/Fonts/simsun.ttc"
        return "C:/Windows/Fonts/msyh.ttc"


def resolve_font_for_text(font_family: str = "", text: str = "") -> Tuple[str, str]:
    try:
        from .font_discovery import resolve_font_for_text as _resolve_font
        return _resolve_font(font_family or "Microsoft YaHei", text or "")
    except ImportError:
        path = get_font_path(font_family or "Microsoft YaHei")
        return font_family or "Microsoft YaHei", path


def _quote_ffmpeg_token(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def escape_drawtext_text(text: str) -> str:
    """Quote literal text for both drawtext options and the filter graph."""
    value = str(text or "").replace("\n", " ")
    return _quote_ffmpeg_token(_quote_ffmpeg_token(value))


def to_ffmpeg_color(value: str) -> str:
    raw = str(value or "#FFFFFF").strip()
    if raw.startswith("#") and len(raw) == 7:
        return "0x" + raw[1:]
    if raw.startswith("0x") and len(raw) == 8:
        return raw
    return raw or "white"


def clamp_float(value, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = low
    return max(low, min(high, number))


def build_filter_plan_from_template(
    template_path: str,
    input_path: str,
    template_id: Optional[str] = None,
    drama_name: Optional[str] = None,
    skip_images: bool = False,
) -> WatermarkFilterPlan:
    data = load_template_data(template_path)
    width, height = get_video_resolution(input_path) if input_path else (1080, 1920)
    template = select_template(data, template_id, width, height)
    return template_to_filter_plan(template, width, height, drama_name=drama_name, template_path=template_path, skip_images=skip_images)


def build_text_only_filter_plan_from_template(
    template_path: str,
    input_path: str,
    template_id: Optional[str] = None,
    drama_name: Optional[str] = None,
) -> WatermarkFilterPlan:
    return build_filter_plan_from_template(template_path, input_path, template_id, drama_name, skip_images=True)


def template_to_filter_plan(
    template: Dict,
    video_width: int,
    video_height: int,
    drama_name: Optional[str] = None,
    template_path: str = "",
    skip_images: bool = False,
) -> WatermarkFilterPlan:
    design_width = int(template.get("design_width") or 1080)
    design_height = int(template.get("design_height") or 1920)

    valid_layers = []
    extra_inputs = []
    skipped_images = []

    for layer in template.get("layers", []):
        if not layer.get("enabled", True):
            continue

        layer_type = layer.get("type", "text")
        if layer_type == "image":
            if skip_images:
                skipped_images.append(layer.get("id", "unknown"))
                continue
            abs_path = resolve_image_path(layer.get("source", ""), template_path)
            if not abs_path or not os.path.isfile(abs_path):
                skipped_images.append(layer.get("id", "unknown"))
                continue
            extra_inputs.append(abs_path)
            valid_layers.append((layer, abs_path))
        else:
            text = render_layer_text(layer, drama_name)
            if not text:
                continue
            valid_layers.append((layer, text))

    if not valid_layers:
        return WatermarkFilterPlan(
            extra_inputs=[],
            filter_complex="",
            output_label="[vout]",
            skipped_image_ids=skipped_images,
        )

    filters = []
    current_label = "[0:v]"
    image_index = 1

    for idx, (layer, content) in enumerate(valid_layers):
        next_label = "[vout]" if idx == len(valid_layers) - 1 else f"[wm{idx}]"

        layer_type = layer.get("type", "text")
        if layer_type == "image":
            filter_str = layer_to_overlay_filter(
                layer,
                image_index,
                current_label,
                next_label,
                video_width,
                video_height,
                design_width,
                design_height,
            )
            if filter_str:
                filters.append(filter_str)
            image_index += 1
        else:
            text_filters = layer_to_drawtext_filters(layer, content, video_width, video_height, design_width, design_height)
            if text_filters:
                chain = ",".join(text_filters)
                filters.append(f"{current_label}{chain}{next_label}")

        current_label = next_label

    return WatermarkFilterPlan(
        extra_inputs=extra_inputs,
        filter_complex=";".join(filters),
        output_label="[vout]",
        skipped_image_ids=skipped_images,
    )


def layer_to_overlay_filter(
    layer: Dict,
    input_index: int,
    base_label: str,
    output_label: str,
    video_width: int,
    video_height: int,
    design_width: int,
    design_height: int,
) -> Optional[str]:
    scale, offset_x, offset_y = _layout_transform(
        video_width, video_height, design_width, design_height
    )
    layer_width = float(layer.get("width", 100))
    layer_height = float(layer.get("height", 100))
    target_width = max(1, round(layer_width * scale))
    target_height = max(1, round(layer_height * scale))
    left = round(offset_x + (float(layer.get("x", design_width / 2)) - layer_width / 2) * scale)
    top = round(offset_y + (float(layer.get("y", design_height / 2)) - layer_height / 2) * scale)
    opacity = clamp_float(layer.get("opacity", 1.0), 0.0, 1.0)

    input_label = f"[{input_index}:v]"
    temp_label = f"[img{input_index - 1}]"

    scale_filter = f"{input_label}scale={target_width}:{target_height},format=rgba,colorchannelmixer=aa={opacity:.3f}{temp_label}"
    overlay_filter = f"{base_label}{temp_label}overlay={left}:{top}:eof_action=repeat:shortest=0{output_label}"

    return f"{scale_filter};{overlay_filter}"


def _layout_transform(
    video_width: int,
    video_height: int,
    design_width: int,
    design_height: int,
) -> Tuple[float, float, float]:
    scale = min(
        video_width / max(1, design_width),
        video_height / max(1, design_height),
    )
    offset_x = (video_width - design_width * scale) / 2
    offset_y = (video_height - design_height * scale) / 2
    return scale, offset_x, offset_y


def resolve_image_path(source: str, template_path: str) -> Optional[str]:
    if not source:
        return None
    if os.path.isabs(source):
        return source if os.path.isfile(source) else None
    if template_path:
        template_dir = os.path.dirname(os.path.abspath(template_path))
        assets_dir = os.path.join(template_dir, "watermark_assets")
        abs_path = os.path.normpath(os.path.join(assets_dir, source))
        if os.path.isfile(abs_path):
            return abs_path
    return None


__all__ = [
    "DEFAULT_TEMPLATE_ID",
    "LANDSCAPE_TEMPLATE_ID",
    "default_template",
    "ensure_template_file",
    "load_template_data",
    "select_template",
    "build_vf_from_template",
    "template_to_vf",
    "layer_to_drawtext",
    "WatermarkFilterPlan",
    "build_filter_plan_from_template",
    "build_text_only_filter_plan_from_template",
    "template_to_filter_plan",
]
