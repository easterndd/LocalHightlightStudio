#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Preview image cache with target-size decoding and LRU eviction."""

import os
import time
from collections import OrderedDict
from typing import Optional, Tuple, Dict, Any

from PyQt6.QtGui import QColor, QFont, QImage, QImageReader, QPen, QPixmap, QPainter
from PyQt6.QtCore import QSize, Qt

from .watermark_asset_store import resolve_asset_path


MAX_CACHE_PIXELS = 128 * 1024 * 1024 // 4
PREVIEW_SIZE_BUCKETS = (64, 128, 256, 512, 1024)


def render_text(text: str) -> str:
    return str(text or "").replace("{drama_name}", "致命考场")


class WatermarkPreviewCache:
    def __init__(self):
        self._preview_cache: OrderedDict[str, Tuple[QImage, int, float]] = OrderedDict()
        self._thumbnail_cache: OrderedDict[str, Tuple[QPixmap, int]] = OrderedDict()
        self._total_pixels: int = 0
        self._templates_path: str = ""

    def set_templates_path(self, path: str):
        self._templates_path = path

    def get_preview_image(
        self,
        source: str,
        target_width: int,
        target_height: int,
        device_pixel_ratio: float = 1.0,
    ) -> Optional[QImage]:
        if not source:
            return None

        abs_path = resolve_asset_path(source, self._templates_path)
        if not os.path.isfile(abs_path):
            return None

        file_mtime = int(os.path.getmtime(abs_path))
        scaled_w, scaled_h = self._quantize_size(
            int(target_width * device_pixel_ratio),
            int(target_height * device_pixel_ratio),
        )

        cache_key = f"{source}_{file_mtime}_{scaled_w}_{scaled_h}"

        if cache_key in self._preview_cache:
            self._preview_cache.move_to_end(cache_key)
            return self._preview_cache[cache_key][0]

        image = self._decode_at_size(abs_path, scaled_w, scaled_h)
        if image is None or image.isNull():
            return None

        pixels = image.width() * image.height()
        self._ensure_capacity(pixels)

        self._preview_cache[cache_key] = (image, file_mtime, pixels)
        self._total_pixels += pixels

        return image

    def get_template_thumbnail(self, template: Dict[str, Any]) -> QPixmap:
        template_id = template.get("id", "")
        cache_key = f"thumb_{template_id}"

        layers = template.get("layers", [])
        layer_signature = self._layer_signature(layers)

        if cache_key in self._thumbnail_cache:
            stored_signature = self._thumbnail_cache[cache_key][1]
            if stored_signature == layer_signature:
                return self._thumbnail_cache[cache_key][0]

        pixmap = self._render_template_thumbnail(template)
        if pixmap:
            self._thumbnail_cache[cache_key] = (pixmap, layer_signature)

        return pixmap

    def invalidate_source(self, source: str):
        keys_to_remove = []
        for key in self._preview_cache:
            if key.startswith(f"{source}_"):
                keys_to_remove.append(key)
        for key in keys_to_remove:
            _, _, pixels = self._preview_cache.pop(key)
            self._total_pixels -= pixels

    def invalidate_template(self, template_id: str):
        cache_key = f"thumb_{template_id}"
        if cache_key in self._thumbnail_cache:
            self._thumbnail_cache.pop(cache_key)

    def clear(self):
        self._preview_cache.clear()
        self._thumbnail_cache.clear()
        self._total_pixels = 0

    def _decode_at_size(self, abs_path: str, target_width: int, target_height: int) -> Optional[QImage]:
        try:
            reader = QImageReader(abs_path)
            reader.setAutoTransform(True)
            original_size = reader.size()
            if original_size.width() <= 0 or original_size.height() <= 0:
                return None

            if (
                original_size.width() <= target_width
                and original_size.height() <= target_height
            ):
                return reader.read()

            scale = min(
                target_width / original_size.width(),
                target_height / original_size.height(),
            )
            scaled_size = QSize(
                max(1, int(original_size.width() * scale)),
                max(1, int(original_size.height() * scale)),
            )

            reader.setScaledSize(scaled_size)
            return reader.read()
        except Exception:
            return None

    def _quantize_size(self, width: int, height: int) -> Tuple[int, int]:
        """Use a small set of preview sizes to avoid cache churn while dragging."""
        width = max(1, int(width))
        height = max(1, int(height))
        longest = max(width, height)
        bucket = next(
            (size for size in reversed(PREVIEW_SIZE_BUCKETS) if longest >= size),
            PREVIEW_SIZE_BUCKETS[0],
        )
        scale = min(1.0, bucket / longest)
        return max(1, int(width * scale)), max(1, int(height * scale))

    def _ensure_capacity(self, required_pixels: int):
        while self._total_pixels + required_pixels > MAX_CACHE_PIXELS and self._preview_cache:
            oldest_key = next(iter(self._preview_cache))
            _, _, pixels = self._preview_cache.pop(oldest_key)
            self._total_pixels -= pixels

    def _layer_signature(self, layers: list) -> str:
        parts = []
        for layer in layers:
            parts.append(layer.get("id", ""))
            parts.append(str(layer.get("enabled", True)))
            parts.append(layer.get("source", ""))
            parts.append(str(layer.get("x", 0)))
            parts.append(str(layer.get("y", 0)))
            parts.append(str(layer.get("width", 0)))
            parts.append(str(layer.get("height", 0)))
            parts.append(str(layer.get("opacity", 1.0)))
        return "|".join(parts)

    def _render_template_thumbnail(self, template: Dict[str, Any]) -> QPixmap:
        design_w = template.get("design_width", 1080)
        design_h = template.get("design_height", 1920)
        thumbnail_w, thumbnail_h = 300, 58

        pixmap = QPixmap(thumbnail_w, thumbnail_h)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        self._paint_thumbnail_checker(painter, 0, 0, thumbnail_w, thumbnail_h)

        for layer in template.get("layers", []):
            if not layer.get("enabled", True):
                continue
            layer_type = layer.get("type", "text")
            if layer_type == "image":
                self._paint_thumbnail_image(painter, layer, thumbnail_w, thumbnail_h, design_w, design_h)
            else:
                self._paint_thumbnail_text(painter, layer, thumbnail_w, thumbnail_h, design_w, design_h)

        painter.end()
        return pixmap

    def _paint_thumbnail_checker(self, painter, x, y, w, h):
        painter.setPen(Qt.PenStyle.NoPen)
        cell = 10
        yy = y
        while yy < y + h:
            xx = x
            while xx < x + w:
                color = QColor("#303030") if ((xx + yy) // cell) % 2 == 0 else QColor("#242424")
                painter.fillRect(xx, yy, cell, cell, color)
                xx += cell
            yy += cell
        painter.setPen(QPen(QColor("#363636"), 1))
        painter.drawRoundedRect(x, y, w, h, 4, 4)

    def _paint_thumbnail_image(self, painter, layer, tw, th, dw, dh):
        source = layer.get("source", "")
        if not source:
            return

        sx = float(layer.get("x", 0)) / dw * tw
        sy = float(layer.get("y", 0)) / dh * th
        sw = float(layer.get("width", 100)) / dw * tw
        sh = float(layer.get("height", 100)) / dh * th

        image = self.get_preview_image(source, int(sw), int(sh))
        if image is None or image.isNull():
            return

        opacity = max(0.0, min(1.0, float(layer.get("opacity", 1.0))))
        painter.setOpacity(opacity)
        painter.drawImage(int(sx - sw / 2), int(sy - sh / 2), image)
        painter.setOpacity(1.0)

    def _paint_thumbnail_text(self, painter, layer, tw, th, dw, dh):
        text = render_text(layer.get("text", ""))
        if not text:
            return

        x = float(layer.get("x", 0)) / dw * tw
        y = float(layer.get("y", 0)) / dh * th
        size = max(7, min(12, round(float(layer.get("font_size", 30)) / 4)))

        font = QFont(layer.get("font_family", "Microsoft YaHei"), size)
        font.setBold(int(layer.get("font_weight", 500)) >= 700)
        painter.setFont(font)

        color = QColor(layer.get("color", "#FFFFFF"))
        color.setAlphaF(max(0.0, min(1.0, float(layer.get("opacity", 1.0)))))
        painter.setPen(color)

        painter.drawText(
            int(x - tw / 4), int(y - 8), int(tw / 2), 16,
            Qt.AlignmentFlag.AlignCenter,
            text[:10]
        )


_cache_instance: Optional[WatermarkPreviewCache] = None


def get_preview_cache() -> WatermarkPreviewCache:
    global _cache_instance
    if _cache_instance is None:
        _cache_instance = WatermarkPreviewCache()
    return _cache_instance
