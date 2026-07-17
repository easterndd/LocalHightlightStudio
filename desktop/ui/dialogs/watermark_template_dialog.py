#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Jianying-style watermark template editor."""

import copy
import json
import math
import os
import time
import uuid
from collections import OrderedDict
from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal, QTimer
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPen, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QCompleter,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QSizePolicy,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.watermark_template_store import WatermarkTemplateStore, default_template_data
from core.watermark_asset_store import resolve_asset_path
from core.watermark_preview_cache import get_preview_cache
from ui.widgets.styled_controls import StyledCheckBox, StyledRadioButton


ROLE_LABELS = {
    "drama_title": "剧名",
    "warning_text": "警示语",
    "personal_mark": "个性水印",
    "custom_text": "自定义文本",
}

_FONT_OPTIONS_CACHE: dict[str, list] = {}


class WheelFontLineEdit(QLineEdit):
    """Font field that changes one cached font per wheel step."""

    wheelStepRequested = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._wheel_delta = 0

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self._wheel_delta += delta
            while abs(self._wheel_delta) >= 120:
                self.wheelStepRequested.emit(-1 if self._wheel_delta > 0 else 1)
                self._wheel_delta -= 120 if self._wheel_delta > 0 else -120
            event.accept()
            return
        super().wheelEvent(event)


def get_font_options(force_refresh: bool = False, compatible_text: str = "") -> list:
    global _FONT_OPTIONS_CACHE
    cache_key = compatible_text or ""
    if cache_key in _FONT_OPTIONS_CACHE and not force_refresh:
        return _FONT_OPTIONS_CACHE[cache_key]
    try:
        from core.font_discovery import get_fast_font_list, get_font_list
        if not compatible_text:
            _FONT_OPTIONS_CACHE[cache_key] = get_fast_font_list()
        elif force_refresh:
            _FONT_OPTIONS_CACHE[cache_key] = get_font_list(compatible_text=compatible_text)
        else:
            return get_font_options(compatible_text="")
    except (ImportError, ModuleNotFoundError):
        _FONT_OPTIONS_CACHE[cache_key] = [
            "Microsoft YaHei",
            "SimHei",
            "SimSun",
            "思源黑体",
        ]
    return _FONT_OPTIONS_CACHE[cache_key]


def compatible_font_family(font_family: str, text: str) -> str:
    try:
        from core.font_discovery import resolve_font_for_text
        family, _ = resolve_font_for_text(font_family or "Microsoft YaHei", text or "")
        return family
    except (ImportError, ModuleNotFoundError):
        return font_family or "Microsoft YaHei"


def layer_label(layer, index=0):
    layer_type = layer.get("type", "text")
    if layer_type == "image":
        return layer.get("name") or f"图片{index + 1}"
    role = layer.get("role", "custom_text")
    if role == "custom_text":
        return layer.get("name") or f"文本{index + 1}"
    return ROLE_LABELS.get(role, "文本")


def render_text(text):
    return str(text or "").replace("{drama_name}", "致命考场")


class WatermarkCanvas(QWidget):
    layerChanged = pyqtSignal(dict)
    layerInteractionFinished = pyqtSignal(dict)
    layerSelected = pyqtSignal(str)
    deleteRequested = pyqtSignal(str)
    TEXT_PREVIEW_RENDER_SCALE = 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(430, 680)
        self.setMouseTracking(True)
        self.template = {}
        self.preview_size = (1080, 1920)
        self.selected_layer_id = ""
        self._dragging = False
        self._resizing = False
        self._active_handle = ""
        self._drag_offset = QPointF()
        self._cache = get_preview_cache()
        self._templates_path = ""
        self._update_timer = QTimer(self)
        self._update_timer.setSingleShot(True)
        self._update_timer.setInterval(16)
        self._update_timer.timeout.connect(self._do_update)
        self._fast_update = False
        self._checkerboard_pixmap = QPixmap()
        self._checkerboard_key = None
        self._text_render_cache = OrderedDict()
        self._paint_count = 0
        self._last_paint_ms = 0.0
        self._max_paint_ms = 0.0
        self._last_hit_pos = QPointF(-9999, -9999)
        self._hit_cycle_ids = []
        self._hit_cycle_index = -1

    def sizeHint(self):
        return QSize(520, 760)

    def set_template(self, template):
        self.template = template or {}
        layers = self.template.get("layers", [])
        if layers and not self._find_layer(self.selected_layer_id):
            self.selected_layer_id = layers[0].get("id", "")
        self.update()

    def set_templates_path(self, path):
        self._templates_path = path
        self._cache.set_templates_path(path)

    def set_preview_size(self, width, height):
        self.preview_size = (width, height)
        self.update()

    def select_layer(self, layer_id):
        self.selected_layer_id = layer_id
        self.update()

    def paintEvent(self, event):
        started = time.perf_counter()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#151515"))
        frame = self._frame_rect()
        self._paint_video_frame(painter, frame)
        for layer in self.template.get("layers", []):
            if layer.get("enabled", True):
                self._paint_layer(painter, layer, layer.get("id") == self.selected_layer_id)
        painter.end()
        self._paint_count += 1
        self._last_paint_ms = (time.perf_counter() - started) * 1000.0
        self._max_paint_ms = max(self._max_paint_ms, self._last_paint_ms)

    def performance_snapshot(self):
        return {
            "paint_count": self._paint_count,
            "last_paint_ms": round(self._last_paint_ms, 3),
            "max_paint_ms": round(self._max_paint_ms, 3),
            "text_cache_size": len(self._text_render_cache),
        }

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        selected = self._find_layer(self.selected_layer_id)
        if selected:
            rect = self._layer_rect(selected)
            if self._delete_rect(rect).contains(event.position()):
                self.deleteRequested.emit(self.selected_layer_id)
                return
            image_mode = selected.get("type") == "image"
            handle = self._hit_handle(event.position(), rect, image_mode)
            if handle:
                self._resizing = True
                self._active_handle = handle
                return
        hit_layers = self._hit_layers_at(event.position())
        if hit_layers:
            layer = self._pick_hit_layer(event.position(), hit_layers)
            self.selected_layer_id = layer.get("id", "")
            self.layerSelected.emit(self.selected_layer_id)
            self._dragging = True
            rect = self._layer_rect(layer)
            self._drag_offset = event.position() - rect.center()
            self.update()
            return

    def mouseMoveEvent(self, event):
        layer = self._find_layer(self.selected_layer_id)
        if not layer:
            return
        if self._dragging:
            self._fast_update = True
            center = self._widget_to_design(event.position() - self._drag_offset)
            layer["x"] = int(center.x())
            layer["y"] = int(center.y())
            self._clamp_layer(layer)
            self.request_update()
        elif self._resizing:
            self._fast_update = True
            self._resize_layer(layer, event.position())
            self.request_update()

    def mouseReleaseEvent(self, event):
        was_interacting = self._dragging or self._resizing
        self._dragging = False
        self._resizing = False
        self._active_handle = ""
        self._fast_update = False
        self._do_update()
        if was_interacting:
            layer = self._find_layer(self.selected_layer_id)
            if layer:
                self.layerChanged.emit(layer)
                self.layerInteractionFinished.emit(layer)

    def request_update(self):
        if not self._update_timer.isActive():
            self._update_timer.start()

    def _do_update(self):
        self.update()

    def _paint_video_frame(self, painter, frame):
        width = max(1, int(frame.width()))
        height = max(1, int(frame.height()))
        cache_key = (width, height)
        if self._checkerboard_key != cache_key or self._checkerboard_pixmap.isNull():
            pixmap = QPixmap(width, height)
            pixmap.fill(QColor("#252525"))
            background_painter = QPainter(pixmap)
            cell = 18
            for y in range(0, height, cell):
                for x in range(0, width, cell):
                    color = QColor("#303030") if ((x + y) // cell) % 2 == 0 else QColor("#242424")
                    background_painter.fillRect(x, y, cell, cell, color)
            background_painter.end()
            self._checkerboard_pixmap = pixmap
            self._checkerboard_key = cache_key
        painter.drawPixmap(int(frame.left()), int(frame.top()), self._checkerboard_pixmap)
        painter.setPen(QPen(QColor("#3A3A3A"), 1))
        painter.drawRect(frame)

    def _paint_layer(self, painter, layer, selected):
        layer_type = layer.get("type", "text")
        if layer_type == "image":
            self._paint_image_layer(painter, layer, selected)
        else:
            self._paint_text_layer(painter, layer, selected)

    def _paint_text_layer(self, painter, layer, selected):
        rect = self._layer_rect(layer)
        image = self._get_text_render_image(layer, int(rect.width()), int(rect.height()))
        if image and not image.isNull():
            painter.drawImage(rect.topLeft(), image)
        if selected:
            self._paint_selection(painter, rect)

    def _get_text_render_image(self, layer, width, height):
        width = max(1, width)
        height = max(1, height)
        text = render_text(layer.get("text", ""))
        font_family = layer.get("font_family", "Microsoft YaHei") or "Microsoft YaHei"
        preview_border_width = self._widget_border_width(layer)
        key = (
            text, font_family, self._widget_font_size(layer), width, height,
            int(layer.get("font_weight", 500)), bool(layer.get("italic", False)),
            bool(layer.get("underline", False)), layer.get("direction", "horizontal"),
            layer.get("align", "center"), layer.get("color", "#FFFFFF"),
            layer.get("border_color", "#000000"), round(preview_border_width, 3),
            round(float(layer.get("opacity", 1.0)), 3),
        )
        if key in self._text_render_cache:
            image = self._text_render_cache.pop(key)
            self._text_render_cache[key] = image
            return image

        render_scale = self.TEXT_PREVIEW_RENDER_SCALE
        render_width = width * render_scale
        render_height = height * render_scale
        render_image = QImage(
            render_width,
            render_height,
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        render_image.fill(Qt.GlobalColor.transparent)
        render_painter = QPainter(render_image)
        render_painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        render_painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        text = "\n".join(list(text)) if layer.get("direction") == "vertical" else text
        font = QFont(font_family)
        font.setPointSizeF(self._widget_font_size(layer) * render_scale)
        font.setBold(int(layer.get("font_weight", 500)) >= 700)
        font.setItalic(bool(layer.get("italic", False)))
        font.setUnderline(bool(layer.get("underline", False)))
        render_painter.setFont(font)
        align = Qt.AlignmentFlag.AlignVCenter
        align |= {
            "left": Qt.AlignmentFlag.AlignLeft,
            "right": Qt.AlignmentFlag.AlignRight,
        }.get(layer.get("align", "center"), Qt.AlignmentFlag.AlignCenter)
        opacity = max(0.0, min(1.0, float(layer.get("opacity", 1.0))))
        border_color = QColor(layer.get("border_color", "#000000"))
        border_color.setAlphaF(opacity)
        text_color = QColor(layer.get("color", "#FFFFFF"))
        text_color.setAlphaF(opacity)
        border_radius = max(0, round(preview_border_width * render_scale))
        text_rect = QRectF(0, 0, render_width, render_height)
        if border_radius > 0:
            render_painter.setPen(border_color)
            for dx, dy in self._outline_offsets(border_radius):
                render_painter.drawText(text_rect.translated(dx, dy), align, text)
        render_painter.setPen(text_color)
        render_painter.drawText(text_rect, align, text)
        render_painter.end()
        image = render_image.scaled(
            width,
            height,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._text_render_cache[key] = image
        while len(self._text_render_cache) > 128:
            self._text_render_cache.popitem(last=False)
        return image

    @staticmethod
    def _outline_offsets(radius):
        if radius <= 0:
            return []
        sample_count = max(12, min(192, math.ceil(2 * math.pi * radius * 2)))
        offsets = {
            (
                round(math.cos(2 * math.pi * index / sample_count) * radius),
                round(math.sin(2 * math.pi * index / sample_count) * radius),
            )
            for index in range(sample_count)
        }
        offsets.discard((0, 0))
        return sorted(offsets)

    def _paint_image_layer(self, painter, layer, selected):
        rect = self._layer_rect(layer)
        target_w, target_h = int(rect.width()), int(rect.height())
        
        if self._fast_update and (target_w > 64 or target_h > 64):
            image = self._load_image(
                layer.get("source", ""),
                min(64, target_w),
                min(64, target_h)
            )
        else:
            image = self._load_image(
                layer.get("source", ""),
                target_w,
                target_h
            )
        
        opacity = max(0.0, min(1.0, float(layer.get("opacity", 1.0))))
        
        if image and not image.isNull():
            painter.setOpacity(opacity)
            painter.drawImage(rect, image)
            painter.setOpacity(1.0)
        else:
            painter.fillRect(rect, QColor("#333333"))
            painter.setPen(QColor("#888888"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "图片缺失")
        
        if selected:
            self._paint_selection(painter, rect, image_mode=True)

    def _paint_selection(self, painter, rect, image_mode=False):
        painter.setPen(QPen(QColor("#2F8CFF"), 1.5, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)
        painter.setPen(QPen(QColor("#FFFFFF"), 1))
        painter.setBrush(QColor("#2F8CFF"))
        handles = self._handles(rect, image_mode)
        for point in handles.values():
            painter.drawEllipse(point, 5, 5)
        painter.setBrush(QColor("#FF4D4F"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(self._delete_rect(rect))
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(self._delete_rect(rect), Qt.AlignmentFlag.AlignCenter, "x")

    def _load_image(self, source, target_width=0, target_height=0):
        if not source:
            return None
        if target_width <= 0 or target_height <= 0:
            abs_path = resolve_asset_path(source, self._templates_path)
            image = QImage(abs_path)
            return image if not image.isNull() else None
        return self._cache.get_preview_image(source, target_width, target_height)

    def _frame_rect(self):
        bounds = QRectF(self.rect()).adjusted(14, 14, -14, -14)
        aspect = self.preview_size[0] / self.preview_size[1]
        width = bounds.width()
        height = width / aspect
        if height > bounds.height():
            height = bounds.height()
            width = height * aspect
        return QRectF(bounds.left() + (bounds.width() - width) / 2, bounds.top(), width, height)

    def _layer_rect(self, layer):
        frame = self._frame_rect()
        design_w = self.template.get("design_width", 1080)
        design_h = self.template.get("design_height", 1920)
        sx = frame.width() / design_w
        sy = frame.height() / design_h
        return QRectF(
            frame.left() + (float(layer.get("x", 0)) - float(layer.get("width", 100)) / 2) * sx,
            frame.top() + (float(layer.get("y", 0)) - float(layer.get("height", 40)) / 2) * sy,
            float(layer.get("width", 100)) * sx,
            float(layer.get("height", 40)) * sy,
        )

    def _widget_to_design(self, point):
        frame = self._frame_rect()
        design_w = self.template.get("design_width", 1080)
        design_h = self.template.get("design_height", 1920)
        x = (point.x() - frame.left()) / max(1, frame.width()) * design_w
        y = (point.y() - frame.top()) / max(1, frame.height()) * design_h
        return QPointF(max(0, min(design_w, x)), max(0, min(design_h, y)))

    def _widget_font_size(self, layer):
        return max(8, round(float(layer.get("font_size", 42)) * self._widget_scale()))

    def _widget_border_width(self, layer):
        return max(0.0, float(layer.get("border_width", 2)) * self._widget_scale())

    def _widget_scale(self):
        frame = self._frame_rect()
        return min(
            frame.width() / self.template.get("design_width", 1080),
            frame.height() / self.template.get("design_height", 1920),
        )

    def _find_layer(self, layer_id):
        for layer in self.template.get("layers", []):
            if layer.get("id") == layer_id:
                return layer
        return None

    def _hit_layers_at(self, point):
        layers = []
        for layer in reversed(self.template.get("layers", [])):
            if layer.get("enabled", True) and self._layer_rect(layer).contains(point):
                layers.append(layer)
        return layers

    def _pick_hit_layer(self, point, hit_layers):
        hit_ids = [layer.get("id", "") for layer in hit_layers]
        same_spot = (point - self._last_hit_pos).manhattanLength() <= 4
        if same_spot and hit_ids == self._hit_cycle_ids and len(hit_layers) > 1:
            self._hit_cycle_index = (self._hit_cycle_index + 1) % len(hit_layers)
        else:
            self._hit_cycle_ids = hit_ids
            self._hit_cycle_index = 0
        self._last_hit_pos = QPointF(point)
        return hit_layers[self._hit_cycle_index]

    def _delete_rect(self, rect):
        return QRectF(rect.right() - 9, rect.top() - 13, 18, 18)

    def _handles(self, rect, image_mode=False):
        if image_mode:
            return {
                "nw": rect.topLeft(),
                "ne": rect.topRight(),
                "sw": rect.bottomLeft(),
                "se": rect.bottomRight(),
            }
        return {
            "nw": rect.topLeft(),
            "ne": rect.topRight(),
            "sw": rect.bottomLeft(),
            "se": rect.bottomRight(),
            "n": QPointF(rect.center().x(), rect.top()),
            "s": QPointF(rect.center().x(), rect.bottom()),
            "w": QPointF(rect.left(), rect.center().y()),
            "e": QPointF(rect.right(), rect.center().y()),
        }

    def _hit_handle(self, point, rect, image_mode=False):
        for name, handle in self._handles(rect, image_mode).items():
            if QRectF(handle.x() - 8, handle.y() - 8, 16, 16).contains(point):
                return name
        return ""

    def _resize_layer(self, layer, widget_point):
        layer_type = layer.get("type", "text")
        if layer_type == "image" and layer.get("lock_aspect_ratio", True):
            self._resize_image_keep_ratio(layer, widget_point)
        else:
            self._resize_layer_free(layer, widget_point)

    def _resize_layer_free(self, layer, widget_point):
        rect = self._layer_rect(layer)
        top_left = self._widget_to_design(rect.topLeft())
        bottom_right = self._widget_to_design(rect.bottomRight())
        point = self._widget_to_design(widget_point)
        left, top = top_left.x(), top_left.y()
        right, bottom = bottom_right.x(), bottom_right.y()
        handle = self._active_handle
        if "w" in handle:
            left = min(point.x(), right - 20)
        if "e" in handle:
            right = max(point.x(), left + 20)
        if "n" in handle:
            top = min(point.y(), bottom - 16)
        if "s" in handle:
            bottom = max(point.y(), top + 16)
        layer["width"] = int(max(30, right - left))
        layer["height"] = int(max(20, bottom - top))
        layer["x"] = int(left + layer["width"] / 2)
        layer["y"] = int(top + layer["height"] / 2)
        self._clamp_layer(layer)

    def _resize_image_keep_ratio(self, layer, widget_point):
        rect = self._layer_rect(layer)
        top_left = self._widget_to_design(rect.topLeft())
        bottom_right = self._widget_to_design(rect.bottomRight())
        point = self._widget_to_design(widget_point)
        left, top = top_left.x(), top_left.y()
        right, bottom = bottom_right.x(), bottom_right.y()
        original_right, original_bottom = right, bottom
        handle = self._active_handle

        if "w" in handle:
            left = min(point.x(), right - 20)
        if "e" in handle:
            right = max(point.x(), left + 20)
        if "n" in handle:
            top = min(point.y(), bottom - 16)
        if "s" in handle:
            bottom = max(point.y(), top + 16)

        new_width = right - left
        new_height = bottom - top

        orig_w = layer.get("original_width", layer.get("width", 100))
        orig_h = layer.get("original_height", layer.get("height", 100))
        if orig_h > 0:
            ratio = orig_w / orig_h
        else:
            ratio = 1.0

        if abs(new_width - (original_right - left)) > abs(new_height - (original_bottom - top)):
            new_height = new_width / ratio
        else:
            new_width = new_height * ratio

        new_width = max(20, new_width)
        new_height = max(20, new_height)

        center_x = (left + right) / 2
        center_y = (top + bottom) / 2

        layer["width"] = int(new_width)
        layer["height"] = int(new_height)
        layer["x"] = int(center_x)
        layer["y"] = int(center_y)
        self._clamp_layer(layer)

    def _clamp_layer(self, layer):
        design_w = self.template.get("design_width", 1080)
        design_h = self.template.get("design_height", 1920)
        half_w = float(layer.get("width", 100)) / 2
        half_h = float(layer.get("height", 40)) / 2
        layer["x"] = int(max(half_w, min(design_w - half_w, layer.get("x", half_w))))
        layer["y"] = int(max(half_h, min(design_h - half_h, layer.get("y", half_h))))


class TemplatePreviewCard(QFrame):
    clicked = pyqtSignal(str)
    doubleClicked = pyqtSignal(str)

    def __init__(self, template, title="", subtitle="", parent=None):
        super().__init__(parent)
        self.template = template
        self.template_id = template.get("id", "")
        self.title = title or template.get("name", "自定义模板")
        self.subtitle = subtitle
        self.setObjectName("templateCard")
        self.setFixedHeight(92)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._thumbnail = None
        self._cache = get_preview_cache()

    def set_selected_state(self, selected):
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def invalidate_thumbnail(self):
        self._thumbnail = None
        self.update()

    def update_template(self, template):
        self.template = template
        self.title = template.get("name", self.title)
        self.subtitle = template.get("description", self.subtitle)
        self.invalidate_thumbnail()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.template_id)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit(self.template_id)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        preview = QRectF(10, 24, self.width() - 20, 58)
        painter.setPen(QColor("#F2F2F2"))
        painter.setFont(QFont("Microsoft YaHei", 9, QFont.Weight.Bold))
        painter.drawText(QRectF(12, 5, self.width() - 24, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.title)
        self._paint_thumbnail(painter, preview)

    def _paint_thumbnail(self, painter, rect):
        if self._thumbnail is None:
            self._thumbnail = self._cache.get_template_thumbnail(self.template)
        if self._thumbnail:
            painter.drawPixmap(rect, self._thumbnail, QRectF(self._thumbnail.rect()))


class LayerListItem(QWidget):
    changed = pyqtSignal()
    selected = pyqtSignal(str)

    def __init__(self, layer, index, depth_label, parent=None):
        super().__init__(parent)
        self.layer = layer
        self.index = index
        self.depth_label = depth_label
        self.setObjectName("layerListItem")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._build_ui()
        self.set_layer(layer, index, depth_label)

    def _build_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)
        self.enabled = StyledCheckBox()
        self.enabled.toggled.connect(self._on_enabled_changed)
        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(2)
        self.title = QLabel()
        self.title.setObjectName("layerListTitle")
        self.meta = QLabel()
        self.meta.setObjectName("layerListMeta")
        text_layout.addWidget(self.title)
        text_layout.addWidget(self.meta)
        layout.addWidget(self.enabled)
        layout.addLayout(text_layout, 1)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.layer.get("id", ""))
        super().mousePressEvent(event)

    def set_layer(self, layer, index=None, depth_label=None):
        self.layer = layer
        if index is not None:
            self.index = index
        if depth_label is not None:
            self.depth_label = depth_label
        self.enabled.blockSignals(True)
        self.enabled.setChecked(bool(layer.get("enabled", True)))
        self.enabled.blockSignals(False)
        icon = "图" if layer.get("type") == "image" else "文"
        self.title.setText(f"{self.depth_label} · {layer_label(layer, self.index)}")
        if layer.get("type") == "image":
            self.meta.setText(f"{icon} · {int(layer.get('width', 0))} × {int(layer.get('height', 0))}")
        else:
            self.meta.setText(f"{icon} · {layer.get('font_family', 'Microsoft YaHei')} · {int(layer.get('font_size', 0))} pt")

    def set_selected_state(self, selected):
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)

    def apply_to_layer(self):
        self.layer["enabled"] = self.enabled.isChecked()

    def _on_enabled_changed(self, checked):
        self.layer["enabled"] = checked
        self.changed.emit()


class LayerEditor(QWidget):
    changed = pyqtSignal()
    selected = pyqtSignal(str)
    removeRequested = pyqtSignal(str)

    def __init__(self, layer, index, parent=None):
        super().__init__(parent)
        self.layer = layer
        self.index = index
        self.setObjectName("layerEditor")
        self._build_ui()
        self.set_layer(layer)

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.setSpacing(7)
        header = QHBoxLayout()
        header.setSpacing(6)
        self.enabled = StyledCheckBox()
        self.title = QPushButton()
        self.title.setObjectName("layerTitle")
        self.title.clicked.connect(lambda: self.selected.emit(self.layer.get("id", "")))
        self.refresh_fonts_btn = QPushButton("↻")
        self.refresh_fonts_btn.setFixedSize(28, 28)
        self.refresh_fonts_btn.setToolTip("重新扫描系统字体")
        self.refresh_fonts_btn.clicked.connect(self._refresh_fonts)
        self.reset_btn = QPushButton("重置")
        self.remove_btn = QPushButton("删除")
        self.reset_btn.setObjectName("miniActionButton")
        self.remove_btn.setObjectName("miniActionButton")
        self.refresh_fonts_btn.setObjectName("miniActionButton")
        self.reset_btn.setToolTip("恢复该文本到默认样式和位置")
        self.remove_btn.setToolTip("删除自定义文本")
        self.reset_btn.setFixedSize(50, 28)
        self.remove_btn.setFixedSize(50, 28)
        header.addWidget(self.enabled)
        header.addWidget(self.title, 1)
        header.addWidget(self.refresh_fonts_btn)
        header.addWidget(self.reset_btn)
        header.addWidget(self.remove_btn)
        layout.addLayout(header)

        text_row = QHBoxLayout()
        text_row.setSpacing(6)
        self.text = QLineEdit()
        self.text.setMaxLength(30)
        self.count_label = QLabel("0/30")
        text_row.addWidget(self.text, 1)
        text_row.addWidget(self.count_label)
        layout.addLayout(text_row)

        self._font_items = list(get_font_options())
        self._font_syncing = False
        self._font_scan_manager = None
        self._font_filter_timer = QTimer(self)
        self._font_filter_timer.setSingleShot(True)
        self._font_filter_timer.setInterval(220)
        self._font_filter_timer.timeout.connect(self._refresh_font_candidates)
        self.font_search = WheelFontLineEdit()
        self.font_search.setObjectName("fontSearch")
        self.font_search.setPlaceholderText("搜索字体，例如 YaHei / Arial / 黑体")
        self.font_search.setClearButtonEnabled(True)
        self._font_completion = self._font_completer()
        self.font_search.setCompleter(self._font_completion)
        self.font_search.wheelStepRequested.connect(self._on_font_wheel)
        self.font_search.setToolTip("输入关键字搜索字体，回车、点击候选或滚轮切换字体")
        self.font_size = QSpinBox()
        self.font_size.setRange(8, 220)
        self.font_size.setSingleStep(2)
        self.font_size.setSuffix(" pt")
        self.font_size.setToolTip("直接输入或用上下箭头调整字号")
        self.color_btn = QPushButton()
        self.color_btn.setObjectName("colorButton")
        self.color_btn.setFixedSize(28, 28)
        self.color_btn.setToolTip("点击选择文字颜色")
        font_row = QHBoxLayout()
        font_row.setSpacing(6)
        font_label = QLabel("字体")
        font_label.setFixedWidth(34)
        font_row.addWidget(font_label)
        font_row.addWidget(self.font_search, 1)
        layout.addLayout(font_row)
        size_row = QHBoxLayout()
        size_row.setSpacing(6)
        size_label = QLabel("字号")
        size_label.setFixedWidth(34)
        color_label = QLabel("颜色")
        color_label.setFixedWidth(30)
        size_row.addWidget(size_label)
        size_row.addWidget(self.font_size, 1)
        size_row.addWidget(color_label)
        size_row.addWidget(self.color_btn)
        layout.addLayout(size_row)

        outline_row = QHBoxLayout()
        outline_row.setSpacing(6)
        outline_label = QLabel("描边")
        outline_label.setFixedWidth(34)
        self.border_width = QSpinBox()
        self.border_width.setRange(0, 20)
        self.border_width.setSingleStep(1)
        self.border_width.setSuffix(" px")
        self.border_width.setSpecialValueText("关闭")
        self.border_width.setAccessibleName("描边宽度")
        self.border_width.setToolTip("调整文字外轮廓粗细；设为 0 可关闭描边")
        outline_label.setBuddy(self.border_width)
        outline_row.addWidget(outline_label)
        outline_row.addWidget(self.border_width, 1)
        layout.addLayout(outline_row)
        
        # 透明度调整
        opacity_row = QHBoxLayout()
        opacity_row.setSpacing(6)
        self.opacity_label = QLabel("透明度: 100%")
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(0, 100)
        self.opacity_slider.setSingleStep(5)
        self.opacity_slider.setValue(100)
        opacity_row.addWidget(self.opacity_label)
        opacity_row.addWidget(self.opacity_slider)
        layout.addLayout(opacity_row)

        style_row = QHBoxLayout()
        style_row.setSpacing(6)
        style_label = QLabel("样式")
        style_label.setFixedWidth(34)
        style_row.addWidget(style_label)
        self.bold = self._tool_button("𝐁")  # 粗体
        self.italic = self._tool_button("𝐼")  # 斜体
        self.underline = self._tool_button("𝑼")  # 下划线
        self.align_left = self._tool_button("≡", "left")  # 左对齐
        self.align_center = self._tool_button("≡", "center")  # 居中
        self.align_right = self._tool_button("≡", "right")  # 右对齐
        self.vertical = self._tool_button("↕")  # 竖排
        self.align_group = QButtonGroup(self)
        self.align_group.setExclusive(True)
        for button, name in ((self.align_left, "left"), (self.align_center, "center"), (self.align_right, "right")):
            self.align_group.addButton(button)
            button.setProperty("alignValue", name)
        for button in (self.bold, self.italic, self.underline, self.align_left, self.align_center, self.align_right, self.vertical):
            style_row.addWidget(button)
        style_row.addStretch(1)
        layout.addLayout(style_row)

        self.enabled.toggled.connect(self._emit)
        self.text.textChanged.connect(self._on_layer_text_changed)
        self.font_search.textChanged.connect(self._on_font_text_changed)
        self.font_search.returnPressed.connect(self._on_font_returned)
        self._font_completion.activated[str].connect(self._on_font_completed)
        self.font_size.valueChanged.connect(self._emit)
        self.border_width.valueChanged.connect(self._emit)
        self.opacity_slider.valueChanged.connect(self.on_opacity_changed)
        self.color_btn.clicked.connect(self.pick_color)
        for button in (self.bold, self.italic, self.underline, self.align_left, self.align_center, self.align_right, self.vertical):
            button.toggled.connect(self._emit)
        self.remove_btn.clicked.connect(lambda: self.removeRequested.emit(self.layer.get("id", "")))

    def _tool_button(self, text, align=None):
        button = QPushButton(text)
        button.setObjectName("toolButton")
        button.setCheckable(True)
        button.setFixedSize(32, 28)
        button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        if align == "left":
            button.setStyleSheet(button.styleSheet() + " QPushButton { text-align: left; padding-left: 6px; }")
        elif align == "center":
            button.setStyleSheet(button.styleSheet() + " QPushButton { text-align: center; }")
        elif align == "right":
            button.setStyleSheet(button.styleSheet() + " QPushButton { text-align: right; padding-right: 6px; }")
        return button

    def set_layer(self, layer):
        self.layer = layer
        self.title.setText(layer_label(layer, self.index))
        self.remove_btn.setVisible(layer.get("role") == "custom_text")
        widgets = [self.enabled, self.text, self.font_search, self.font_size, self.border_width, self.bold, self.italic, self.underline, self.align_left, self.align_center, self.align_right, self.vertical, self.opacity_slider]
        for widget in widgets:
            widget.blockSignals(True)
        self.enabled.setChecked(bool(layer.get("enabled", True)))
        self.text.setText(str(layer.get("text", "")))
        self.font_search.setText(layer.get("font_family", "Microsoft YaHei") or "Microsoft YaHei")
        size_val = int(layer.get("font_size", 42))
        self.font_size.setValue(max(self.font_size.minimum(), min(self.font_size.maximum(), size_val)))
        border_width = int(layer.get("border_width", 2))
        self.border_width.setValue(
            max(self.border_width.minimum(), min(self.border_width.maximum(), border_width))
        )
        # 设置透明度
        opacity = int(round(float(layer.get("opacity", 1.0)) * 100))
        self.opacity_slider.setValue(opacity)
        self.opacity_label.setText(f"透明度: {opacity}%")
        self.bold.setChecked(int(layer.get("font_weight", 500)) >= 700)
        self.italic.setChecked(bool(layer.get("italic", False)))
        self.underline.setChecked(bool(layer.get("underline", False)))
        align = layer.get("align", "center")
        self.align_left.setChecked(align == "left")
        self.align_center.setChecked(align == "center")
        self.align_right.setChecked(align == "right")
        self.vertical.setChecked(layer.get("direction", "horizontal") == "vertical")
        self._set_color_btn(layer.get("color", "#FFFFFF"))
        self._update_count()
        for widget in widgets:
            widget.blockSignals(False)

    def set_selected_state(self, selected):
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)

    def apply_to_layer(self):
        if not self.layer:
            return
        self.layer["enabled"] = self.enabled.isChecked()
        self.layer["text"] = self.text.text()
        self.layer["max_length"] = 30
        raw_font = self.font_search.text().strip() or "Microsoft YaHei"
        # Compatibility is computed asynchronously.  Keeping the user's
        # requested family here also prevents every keystroke from parsing a
        # font cmap on the UI thread.
        self.layer["font_family"] = raw_font
        self.layer["font_size"] = self.font_size.value()
        self.layer["border_width"] = self.border_width.value()
        self.layer["font_weight"] = 700 if self.bold.isChecked() else 500
        self.layer["italic"] = self.italic.isChecked()
        self.layer["underline"] = self.underline.isChecked()
        checked = self.align_group.checkedButton()
        self.layer["align"] = checked.property("alignValue") if checked else "center"
        self.layer["direction"] = "vertical" if self.vertical.isChecked() else "horizontal"
        # 设置透明度
        self.layer["opacity"] = self.opacity_slider.value() / 100.0

    def on_opacity_changed(self, value):
        self.opacity_label.setText(f"透明度: {value}%")
        self.apply_to_layer()
        self.changed.emit()

    def _font_completer(self):
        completer = QCompleter(self._font_items, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setMaxVisibleItems(8)
        popup = completer.popup()
        popup.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        popup.setTextElideMode(Qt.TextElideMode.ElideRight)
        return completer

    def pick_color(self):
        color = QColorDialog.getColor(QColor(self.layer.get("color", "#FFFFFF")), self, "选择文字颜色")
        if color.isValid():
            self.layer["color"] = color.name().upper()
            self._set_color_btn(self.layer["color"])
            self.changed.emit()

    def _set_color_btn(self, color):
        self.color_btn.setStyleSheet(
            "QPushButton#colorButton "
            f"{{ background-color:{color}; border:2px solid #94A3B8; border-radius:8px; }} "
            "QPushButton#colorButton:hover { border-color:#60A5FA; } "
            "QPushButton#colorButton:pressed { border-color:#2563EB; }"
        )

    def _emit(self, *_):
        self.apply_to_layer()
        self._update_count()
        self.changed.emit()

    def _update_count(self):
        self.count_label.setText(f"{len(self.text.text())}/30")

    def _refresh_fonts(self):
        global _FONT_OPTIONS_CACHE
        self._start_font_scan(render_text(self.text.text()), force_refresh=True)

    def _on_font_scan_finished(self, compatible_text, items, error):
        global _FONT_OPTIONS_CACHE
        if compatible_text != render_text(self.text.text()):
            self.refresh_fonts_btn.setEnabled(True)
            return
        if items:
            _FONT_OPTIONS_CACHE[compatible_text] = list(items)
            self._font_items = list(items)
            current_font = self.font_search.text()
            self._font_completion = self._font_completer()
            self.font_search.setCompleter(self._font_completion)
            self._font_completion.activated[str].connect(self._on_font_completed)
            self.font_search.blockSignals(True)
            self.font_search.setText(current_font)
            self.font_search.blockSignals(False)
        self.refresh_fonts_btn.setEnabled(True)
        self.refresh_fonts_btn.setToolTip("重新扫描系统字体")
        if error:
            self.refresh_fonts_btn.setToolTip(f"字体扫描失败：{error}")
        self.changed.emit()

    def _on_font_text_changed(self, *_):
        if self._font_syncing:
            return
        popup = self.font_search.completer().popup()
        popup.setFixedWidth(self.font_search.width())
        self._font_filter_timer.start()

    def _refresh_font_candidates(self):
        compatible_text = render_text(self.text.text())
        if compatible_text not in _FONT_OPTIONS_CACHE:
            self._start_font_scan(compatible_text)
            return
        items = get_font_options(compatible_text=compatible_text)
        if items == self._font_items:
            return
        self._font_items = list(items)
        self._font_completion = self._font_completer()
        self.font_search.setCompleter(self._font_completion)
        self._font_completion.activated[str].connect(self._on_font_completed)

    def _on_font_returned(self):
        self._apply_selected_font()

    def _on_font_wheel(self, step):
        if not self._font_items:
            return
        current = self.font_search.text().strip()
        try:
            index = self._font_items.index(current)
        except ValueError:
            index = 0 if step > 0 else len(self._font_items) - 1
        next_index = (index + step) % len(self._font_items)
        self._font_syncing = True
        self.font_search.blockSignals(True)
        self.font_search.setText(self._font_items[next_index])
        self.font_search.blockSignals(False)
        self._font_syncing = False
        self._apply_selected_font()

    def _apply_selected_font(self):
        if self.font_search.text().strip():
            self._emit()

    def _on_font_completed(self, font_name):
        self.font_search.setText(font_name)
        self.font_search.completer().popup().hide()
        self._apply_selected_font()

    def _on_layer_text_changed(self, *_):
        self._font_filter_timer.start()
        self._emit()

    def _start_font_scan(self, compatible_text: str, force_refresh: bool = False):
        if self._font_scan_manager is None:
            from core.font_scan_worker import FontScanManager
            self._font_scan_manager = FontScanManager(self)
            self._font_scan_manager.finished.connect(self._on_font_scan_finished)
        self.refresh_fonts_btn.setEnabled(False)
        self.refresh_fonts_btn.setToolTip("正在后台扫描系统字体")
        self._font_scan_manager.start(compatible_text, force_refresh=force_refresh)


class ImageLayerEditor(QWidget):
    changed = pyqtSignal()
    selected = pyqtSignal(str)
    removeRequested = pyqtSignal(str)
    replaceRequested = pyqtSignal(str)

    def __init__(self, layer, index, parent=None):
        super().__init__(parent)
        self.layer = layer
        self.index = index
        self.setObjectName("layerEditor")
        self._build_ui()
        self.set_layer(layer)

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.setSpacing(7)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.enabled = StyledCheckBox()
        self.title = QPushButton()
        self.title.setObjectName("layerTitle")
        self.title.clicked.connect(lambda: self.selected.emit(self.layer.get("id", "")))
        self.reset_btn = QPushButton("重置")
        self.remove_btn = QPushButton("删除")
        self.reset_btn.setObjectName("miniActionButton")
        self.remove_btn.setObjectName("miniActionButton")
        self.reset_btn.setToolTip("恢复图片到初始尺寸和位置")
        self.remove_btn.setToolTip("删除图片图层")
        self.reset_btn.setFixedSize(50, 28)
        self.remove_btn.setFixedSize(50, 28)
        header.addWidget(self.enabled)
        header.addWidget(self.title, 1)
        header.addWidget(self.reset_btn)
        header.addWidget(self.remove_btn)
        layout.addLayout(header)

        file_row = QHBoxLayout()
        file_row.setSpacing(6)
        self.filename_label = QLabel("")
        self.replace_btn = QPushButton("替换")
        self.replace_btn.setObjectName("miniActionButton")
        self.replace_btn.setFixedSize(50, 28)
        file_row.addWidget(self.filename_label, 1)
        file_row.addWidget(self.replace_btn)
        layout.addLayout(file_row)

        orig_size_row = QHBoxLayout()
        orig_size_row.setSpacing(6)
        self.orig_size_label = QLabel("原始尺寸:")
        orig_size_row.addWidget(self.orig_size_label)
        layout.addLayout(orig_size_row)

        lock_row = QHBoxLayout()
        lock_row.setSpacing(6)
        self.lock_check = StyledCheckBox("锁定宽高比")
        lock_row.addWidget(self.lock_check)
        layout.addLayout(lock_row)

        size_row = QHBoxLayout()
        size_row.setSpacing(6)
        width_label = QLabel("宽度")
        width_label.setFixedWidth(34)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(20, 2000)
        height_label = QLabel("高度")
        height_label.setFixedWidth(34)
        self.height_spin = QSpinBox()
        self.height_spin.setRange(20, 2000)
        size_row.addWidget(width_label)
        size_row.addWidget(self.width_spin)
        size_row.addWidget(height_label)
        size_row.addWidget(self.height_spin)
        layout.addLayout(size_row)

        scale_row = QHBoxLayout()
        scale_row.setSpacing(6)
        self.scale_label = QLabel("缩放: 100%")
        self.scale_slider = QSlider(Qt.Orientation.Horizontal)
        self.scale_slider.setRange(10, 200)
        self.scale_slider.setSingleStep(5)
        self.scale_slider.setValue(100)
        scale_row.addWidget(self.scale_label)
        scale_row.addWidget(self.scale_slider)
        layout.addLayout(scale_row)

        opacity_row = QHBoxLayout()
        opacity_row.setSpacing(6)
        self.opacity_label = QLabel("透明度: 100%")
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(0, 100)
        self.opacity_slider.setSingleStep(5)
        self.opacity_slider.setValue(100)
        opacity_row.addWidget(self.opacity_label)
        opacity_row.addWidget(self.opacity_slider)
        layout.addLayout(opacity_row)

        self.enabled.toggled.connect(self._emit)
        self.lock_check.toggled.connect(self._on_lock_changed)
        self.width_spin.valueChanged.connect(self._on_size_changed)
        self.height_spin.valueChanged.connect(self._on_size_changed)
        self.scale_slider.valueChanged.connect(self._on_scale_changed)
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        self.replace_btn.clicked.connect(lambda: self.replaceRequested.emit(self.layer.get("id", "")))
        self.remove_btn.clicked.connect(lambda: self.removeRequested.emit(self.layer.get("id", "")))
        self.reset_btn.clicked.connect(lambda: self._reset_layer())

    def set_layer(self, layer):
        self.layer = layer
        self.title.setText(layer_label(layer, self.index))
        widgets = [self.enabled, self.lock_check, self.width_spin, self.height_spin, self.scale_slider, self.opacity_slider]
        for widget in widgets:
            widget.blockSignals(True)

        self.enabled.setChecked(bool(layer.get("enabled", True)))
        source = layer.get("source", "")
        self.filename_label.setText(os.path.basename(source))
        orig_w = layer.get("original_width", 0)
        orig_h = layer.get("original_height", 0)
        self.orig_size_label.setText(f"原始尺寸: {orig_w} × {orig_h}")
        self.lock_check.setChecked(layer.get("lock_aspect_ratio", True))
        self.width_spin.setValue(layer.get("width", 100))
        self.height_spin.setValue(layer.get("height", 100))
        
        if orig_w > 0:
            scale = round(layer.get("width", 100) / orig_w * 100)
        else:
            scale = 100
        self.scale_slider.setValue(max(10, min(200, scale)))
        self.scale_label.setText(f"缩放: {scale}%")

        opacity = int(round(float(layer.get("opacity", 1.0)) * 100))
        self.opacity_slider.setValue(opacity)
        self.opacity_label.setText(f"透明度: {opacity}%")

        for widget in widgets:
            widget.blockSignals(False)

    def set_selected_state(self, selected):
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)

    def apply_to_layer(self):
        if not self.layer:
            return
        self.layer["enabled"] = self.enabled.isChecked()
        self.layer["lock_aspect_ratio"] = self.lock_check.isChecked()
        self.layer["width"] = self.width_spin.value()
        self.layer["height"] = self.height_spin.value()
        self.layer["opacity"] = self.opacity_slider.value() / 100.0

    def _on_lock_changed(self, checked):
        self.layer["lock_aspect_ratio"] = checked
        if checked:
            self._sync_size_to_ratio()
        self.apply_to_layer()
        self.changed.emit()

    def _on_size_changed(self, value):
        if self.layer.get("lock_aspect_ratio", True):
            sender = self.sender()
            if sender == self.width_spin:
                orig_w = self.layer.get("original_width", self.layer.get("width", 100))
                orig_h = self.layer.get("original_height", self.layer.get("height", 100))
                if orig_h > 0:
                    ratio = orig_w / orig_h
                    new_h = int(value / ratio)
                    self.height_spin.blockSignals(True)
                    self.height_spin.setValue(max(20, new_h))
                    self.height_spin.blockSignals(False)
            elif sender == self.height_spin:
                orig_w = self.layer.get("original_width", self.layer.get("width", 100))
                orig_h = self.layer.get("original_height", self.layer.get("height", 100))
                if orig_h > 0:
                    ratio = orig_w / orig_h
                    new_w = int(value * ratio)
                    self.width_spin.blockSignals(True)
                    self.width_spin.setValue(max(20, new_w))
                    self.width_spin.blockSignals(False)

        orig_w = self.layer.get("original_width", 100)
        if orig_w > 0:
            scale = round(self.width_spin.value() / orig_w * 100)
            self.scale_slider.blockSignals(True)
            self.scale_slider.setValue(max(10, min(200, scale)))
            self.scale_label.setText(f"缩放: {scale}%")
            self.scale_slider.blockSignals(False)

        self.apply_to_layer()
        self.changed.emit()

    def _on_scale_changed(self, value):
        orig_w = self.layer.get("original_width", self.layer.get("width", 100))
        orig_h = self.layer.get("original_height", self.layer.get("height", 100))
        new_w = max(20, round(orig_w * value / 100))
        new_h = max(20, round(orig_h * value / 100))

        self.width_spin.blockSignals(True)
        self.height_spin.blockSignals(True)
        self.width_spin.setValue(new_w)
        self.height_spin.setValue(new_h)
        self.width_spin.blockSignals(False)
        self.height_spin.blockSignals(False)

        self.scale_label.setText(f"缩放: {value}%")
        self.apply_to_layer()
        self.changed.emit()

    def _on_opacity_changed(self, value):
        self.opacity_label.setText(f"透明度: {value}%")
        self.apply_to_layer()
        self.changed.emit()

    def _sync_size_to_ratio(self):
        orig_w = self.layer.get("original_width", self.layer.get("width", 100))
        orig_h = self.layer.get("original_height", self.layer.get("height", 100))
        if orig_h > 0:
            ratio = orig_w / orig_h
            current_w = self.width_spin.value()
            new_h = int(current_w / ratio)
            self.height_spin.blockSignals(True)
            self.height_spin.setValue(max(20, new_h))
            self.height_spin.blockSignals(False)

    def _reset_layer(self):
        orig_w = self.layer.get("original_width", 100)
        orig_h = self.layer.get("original_height", 100)
        design_w = 1080
        max_size = design_w * 0.35
        if orig_w > max_size:
            scale = max_size / orig_w
            new_w = int(orig_w * scale)
            new_h = int(orig_h * scale)
        else:
            new_w = orig_w
            new_h = orig_h

        self.width_spin.setValue(max(20, new_w))
        self.height_spin.setValue(max(20, new_h))
        self.opacity_slider.setValue(100)
        self.apply_to_layer()
        self.changed.emit()

    def _emit(self, *_):
        self.apply_to_layer()
        self.changed.emit()


class WatermarkTemplateDialog(QDialog):
    templateSaved = pyqtSignal(str, str)

    def __init__(self, parent=None, initial_template_id: str = ""):
        super().__init__(parent)
        self.store = WatermarkTemplateStore()
        if initial_template_id and self.store.get_template(initial_template_id):
            self.store.set_active(initial_template_id)
        active_template = self.store.active_template()
        self.template = copy.deepcopy(active_template)
        self.layer_editors = {}
        self.selected_layer_id = ""
        self.selected_preset_id = ""
        self.setWindowTitle("视频水印模板编辑器")
        self.resize(1380, 920)
        self.setMinimumSize(1220, 820)
        self.preset_templates = self._build_preset_templates()
        self._build_ui()
        self._refresh_template_cards()
        self._load_template(self.template)
        self._start_initial_font_scan()
        self._apply_style()
        self.setAcceptDrops(True)

    def _start_initial_font_scan(self):
        try:
            from core.font_scan_worker import FontScanManager
            self._initial_font_scan_manager = FontScanManager(self)
            self._initial_font_scan_manager.finished.connect(self._on_initial_font_scan_finished)
            layers = self.template.get("layers") or [{}]
            text = render_text(layers[0].get("text", ""))
            # Keep cached names for immediate UI creation.  Compatibility
            # (cmap) work always happens after the dialog is visible; when the
            # name cache is absent, get_font_list builds it in this worker.
            self._initial_font_scan_manager.start(text, force_refresh=False)
        except (ImportError, ModuleNotFoundError):
            self._initial_font_scan_manager = None

    def _on_initial_font_scan_finished(self, compatible_text, items, error):
        if not items or not self.property_editor:
            return
        if hasattr(self.property_editor, "_on_font_scan_finished"):
            self.property_editor._on_font_scan_finished(
                compatible_text, items, error
            )

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        header.setContentsMargins(18, 12, 18, 10)
        title = QLabel("视频水印模板编辑器")
        title.setObjectName("dialogTitle")
        self.save_btn = QPushButton("保存模板")
        self.save_btn.setObjectName("primaryButton")
        self.save_btn.clicked.connect(self.save_template)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.save_btn)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setContentsMargins(18, 0, 18, 18)
        body.setSpacing(16)
        body.addWidget(self._left_panel(), 0)
        body.addWidget(self._center_panel(), 1)
        body.addWidget(self._right_panel(), 0)
        root.addLayout(body, 1)

    def _left_panel(self):
        panel = QFrame()
        panel.setObjectName("sidePanel")
        panel.setFixedWidth(390)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("图层编辑")
        title.setObjectName("sectionTitle")
        self.reset_selected_btn = QPushButton("重置")
        self.reset_selected_btn.setObjectName("miniActionButton")
        self.reset_selected_btn.setToolTip("恢复当前选中图层到默认样式和位置")
        self.reset_selected_btn.setFixedSize(56, 28)
        self.reset_selected_btn.clicked.connect(self.reset_selected_layer)
        self.layer_to_top_btn = QPushButton("置顶")
        self.layer_to_top_btn.setObjectName("miniActionButton")
        self.layer_to_top_btn.setToolTip("把当前图层移到最上方")
        self.layer_to_top_btn.setFixedSize(50, 28)
        self.layer_to_top_btn.clicked.connect(lambda: self.move_selected_layer("top"))
        self.layer_up_btn = QPushButton("上移")
        self.layer_up_btn.setObjectName("miniActionButton")
        self.layer_up_btn.setToolTip("当前图层上移一层")
        self.layer_up_btn.setFixedSize(50, 28)
        self.layer_up_btn.clicked.connect(lambda: self.move_selected_layer("up"))
        self.layer_down_btn = QPushButton("下移")
        self.layer_down_btn.setObjectName("miniActionButton")
        self.layer_down_btn.setToolTip("当前图层下移一层")
        self.layer_down_btn.setFixedSize(50, 28)
        self.layer_down_btn.clicked.connect(lambda: self.move_selected_layer("down"))
        header.addWidget(title, 1)
        header.addWidget(self.layer_down_btn)
        header.addWidget(self.layer_up_btn)
        header.addWidget(self.layer_to_top_btn)
        header.addWidget(self.reset_selected_btn)
        layout.addLayout(header)
        self.layer_scroll = QScrollArea()
        self.layer_scroll.setObjectName("layerScroll")
        self.layer_scroll.setWidgetResizable(True)
        self.layer_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.layer_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.layer_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.layer_container = QWidget()
        self.layer_layout = QVBoxLayout(self.layer_container)
        self.layer_layout.setContentsMargins(0, 0, 6, 10)
        self.layer_layout.setSpacing(6)
        self.layer_scroll.setWidget(self.layer_container)

        property_title = QLabel("当前属性")
        property_title.setObjectName("subSectionTitle")
        self.property_scroll = QScrollArea()
        self.property_scroll.setObjectName("propertyScroll")
        self.property_scroll.setWidgetResizable(True)
        self.property_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.property_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.property_container = QWidget()
        self.property_layout = QVBoxLayout(self.property_container)
        self.property_layout.setContentsMargins(0, 0, 6, 0)
        self.property_layout.setSpacing(6)
        self.property_scroll.setWidget(self.property_container)
        self.property_editor = None

        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(8)
        self.add_text_btn = QPushButton("+ 添加文本")
        self.add_text_btn.setObjectName("wideButton")
        self.add_text_btn.setFixedHeight(36)
        self.add_text_btn.clicked.connect(self.add_text_layer)
        self.add_image_btn = QPushButton("+ 导入图片")
        self.add_image_btn.setObjectName("wideButton")
        self.add_image_btn.setFixedHeight(36)
        self.add_image_btn.clicked.connect(self.add_image_layer)
        buttons_row.addWidget(self.add_text_btn)
        buttons_row.addWidget(self.add_image_btn)
        layout.addWidget(self.layer_scroll, 2)
        layout.addWidget(property_title)
        layout.addWidget(self.property_scroll, 3)
        layout.addLayout(buttons_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        self.clear_btn = QPushButton("清空水印")
        self.clear_btn.setObjectName("miniActionButton")
        self.clear_btn.setToolTip("清空当前模板全部水印")
        self.clear_btn.setFixedSize(80, 28)
        self.clear_btn.clicked.connect(self.clear_all_watermarks)
        self.restore_btn = QPushButton("恢复默认")
        self.restore_btn.setObjectName("miniActionButton")
        self.restore_btn.setToolTip("恢复当前模板到默认水印配置")
        self.restore_btn.setFixedSize(80, 28)
        self.restore_btn.clicked.connect(self.restore_default_watermarks)
        action_row.addStretch()
        action_row.addWidget(self.clear_btn)
        action_row.addWidget(self.restore_btn)
        layout.addLayout(action_row)

        return panel

    def _center_panel(self):
        panel = QFrame()
        panel.setObjectName("mainPanel")
        layout = QVBoxLayout(panel)
        size_row = QHBoxLayout()
        size_row.addWidget(QLabel("画布尺寸"))
        self.size_portrait = StyledRadioButton("9:16 (1080*1920)")
        self.size_landscape = StyledRadioButton("16:9 (1920*1080)")
        self.size_portrait.setChecked(True)
        self.size_portrait.toggled.connect(self.on_size_changed)
        size_row.addWidget(self.size_portrait)
        size_row.addWidget(self.size_landscape)
        size_row.addStretch()
        layout.addLayout(size_row)
        self.canvas = WatermarkCanvas()
        self.canvas.layerChanged.connect(self.on_canvas_layer_changed)
        self.canvas.layerSelected.connect(self.select_layer)
        self.canvas.deleteRequested.connect(self.remove_layer)
        layout.addWidget(self.canvas, 1)
        tips = QLabel("拖动图层可调整位置，拖动蓝色控制点可调整范围；图片默认等比缩放；可从资源管理器拖入图片。")
        tips.setObjectName("tips")
        tips.setWordWrap(True)
        layout.addWidget(tips)
        return panel

    def _right_panel(self):
        panel = QFrame()
        panel.setObjectName("sidePanel")
        panel.setFixedWidth(320)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        header = QHBoxLayout()
        title = QLabel("模板预设")
        title.setObjectName("sectionTitle")
        self.new_template_btn = QPushButton("+ 新建模板")
        self.new_template_btn.setObjectName("smallButton")
        self.new_template_btn.clicked.connect(self.new_template)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.new_template_btn)
        layout.addLayout(header)

        self.card_scroll = QScrollArea()
        self.card_scroll.setWidgetResizable(True)
        self.card_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.card_container = QWidget()
        self.card_layout = QVBoxLayout(self.card_container)
        self.card_layout.setContentsMargins(0, 0, 0, 0)
        self.card_layout.setSpacing(8)
        self.card_scroll.setWidget(self.card_container)
        layout.addWidget(self.card_scroll, 1)

        self.delete_template_btn = QPushButton("删除当前模板")
        self.delete_template_btn.setObjectName("dangerButton")
        self.delete_template_btn.clicked.connect(self.delete_current_template)
        layout.addWidget(self.delete_template_btn)

        return panel

    def _load_template(self, template):
        self.template = template
        is_landscape = (
            int(self.template.get("design_width", 1080))
            > int(self.template.get("design_height", 1920))
        )
        self.size_portrait.blockSignals(True)
        self.size_landscape.blockSignals(True)
        self.size_portrait.setChecked(not is_landscape)
        self.size_landscape.setChecked(is_landscape)
        self.size_portrait.blockSignals(False)
        self.size_landscape.blockSignals(False)
        if is_landscape:
            self.canvas.set_preview_size(1920, 1080)
        else:
            self.canvas.set_preview_size(1080, 1920)
        layers = self.template.setdefault("layers", [])
        if layers and not self.selected_layer_id:
            self.selected_layer_id = layers[0].get("id", "")
        self.canvas.set_templates_path(self.store.path)
        self.canvas.set_template(self.template)
        self.canvas.select_layer(self.selected_layer_id)
        self._rebuild_layer_editors()

    def _rebuild_layer_editors(self):
        while self.layer_layout.count():
            item = self.layer_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        self.layer_editors = {}
        layers = self.template.get("layers", [])
        top_index = len(layers) - 1
        for row, layer in enumerate(reversed(layers)):
            index = top_index - row
            depth_label = "顶层" if index == top_index else ("底层" if index == 0 else f"第 {index + 1} 层")
            editor = LayerListItem(layer, index, depth_label)
            editor.changed.connect(self.on_editor_changed)
            editor.selected.connect(self.select_layer)
            self.layer_layout.addWidget(editor)
            self.layer_editors[layer.get("id")] = editor
        self.layer_layout.addStretch()
        self._rebuild_property_editor()
        self._update_editor_selection()

    def _build_preset_templates(self):
        base = copy.deepcopy(self.store.active_template())
        base["layers"] = [layer for layer in base.get("layers", []) if layer.get("type") != "image"]
        sx = float(base.get("design_width", 1080)) / 1080
        sy = float(base.get("design_height", 1920)) / 1920
        presets = []
        for preset_id, name, positions, disabled in (
            ("preset_default", "默认-上中下", {"title": (540, 78), "personal": (820, 1505), "disclaimer": (540, 1780)}, set()),
            ("preset_center", "模板1-居中上下", {"title": (540, 130), "personal": (540, 1460), "disclaimer": (540, 1760)}, set()),
            ("preset_right", "模板2-右上左下", {"title": (210, 100), "personal": (900, 140), "disclaimer": (540, 1780)}, set()),
            ("preset_bottom", "模板4-底部居中", {"title": (540, 78), "personal": (820, 1505), "disclaimer": (540, 1810)}, {"title", "personal"}),
        ):
            template = copy.deepcopy(base)
            template["id"] = preset_id
            template["name"] = name
            for layer in template.get("layers", []):
                if layer.get("id") in positions:
                    x, y = positions[layer.get("id")]
                    layer["x"], layer["y"] = round(x * sx), round(y * sy)
                layer["enabled"] = layer.get("id") not in disabled
            presets.append(template)
        return presets

    def _refresh_template_cards(self):
        while self.card_layout.count():
            item = self.card_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        self.template_cards = {}
        active_id = self.template.get("id") if self.template else self.store.active_template_id()
        for preset in self.preset_templates:
            card = TemplatePreviewCard(preset, preset.get("name", "模板预设"))
            card.clicked.connect(self.apply_preset_template)
            card.set_selected_state(preset.get("id") == self.selected_preset_id)
            self.card_layout.addWidget(card)
            self.template_cards[preset.get("id")] = card
        custom_label = QLabel("自定义模板")
        custom_label.setObjectName("subSectionTitle")
        self.card_layout.addWidget(custom_label)
        for template in self.store.templates():
            card = TemplatePreviewCard(template, template.get("name", "自定义模板"), template.get("description", ""))
            card.clicked.connect(self.on_template_selected)
            card.doubleClicked.connect(self.on_template_double_clicked)
            card.set_selected_state(not self.selected_preset_id and template.get("id") == active_id)
            self.card_layout.addWidget(card)
            self.template_cards[template.get("id")] = card
        self.card_layout.addStretch()

    def on_template_double_clicked(self, template_id):
        template = self.store.get_template(template_id)
        if not template:
            return
        
        current_name = template.get("name", "自定义模板")
        new_name, ok = QInputDialog.getText(self, "修改模板名称", "请输入新的模板名称：", text=current_name)
        
        if ok and new_name.strip():
            template["name"] = new_name.strip()
            self.store.update_template(template)
            card = self.template_cards.get(template_id)
            if card:
                card.update_template(template)
            
            if template_id == self.template.get("id"):
                self.template["name"] = new_name.strip()

    def _sync_current_template_fields(self):
        for editor in self.layer_editors.values():
            editor.apply_to_layer()
        if self.property_editor:
            self.property_editor.apply_to_layer()

    def on_template_selected(self, template_id):
        if not template_id:
            return
        if template_id == self.template.get("id"):
            self.selected_preset_id = ""
            self._sync_current_template_fields()
            self.store.update_template(self.template)
            self._update_template_card_selection(template_id)
            return
        self._sync_current_template_fields()
        self.store.update_template_and_activate(self.template, template_id)
        template = self.store.get_template(template_id)
        if not template:
            return
        self.template = copy.deepcopy(template)
        self.selected_preset_id = ""
        self.selected_layer_id = ""
        self._load_template(self.template)
        self._update_template_card_selection(template_id)

    def _update_template_card_selection(self, selected_id):
        for tid, card in self.template_cards.items():
            card.set_selected_state(not self.selected_preset_id and tid == selected_id)

    def on_editor_changed(self):
        self._refresh_layer_editor_titles()
        if self.property_editor:
            layer = next((item for item in self.template.get("layers", []) if item.get("id") == self.property_editor.layer.get("id")), None)
            if layer:
                self.property_editor.set_layer(layer)
        self.canvas.request_update()

    def on_canvas_layer_changed(self, layer):
        editor = self.layer_editors.get(layer.get("id"))
        if editor:
            self._refresh_layer_editor_titles()
        if self.property_editor and self.property_editor.layer.get("id") == layer.get("id"):
            self.property_editor.set_layer(layer)
            self._refresh_layer_editor_titles()

    def select_layer(self, layer_id):
        self.selected_layer_id = layer_id
        self.canvas.select_layer(layer_id)
        self._rebuild_property_editor()
        self._update_editor_selection()

    def _update_editor_selection(self):
        for layer_id, editor in self.layer_editors.items():
            editor.set_selected_state(layer_id == self.selected_layer_id)
        self._update_layer_order_buttons()

    def _refresh_layer_editor_titles(self):
        layers = self.template.get("layers", [])
        top_index = len(layers) - 1
        for index, layer in enumerate(layers):
            editor = self.layer_editors.get(layer.get("id"))
            if not editor:
                continue
            depth_label = "顶层" if index == top_index else ("底层" if index == 0 else f"第 {index + 1} 层")
            editor.set_layer(layer, index, depth_label)

    def _rebuild_property_editor(self):
        while self.property_layout.count():
            item = self.property_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        self.property_editor = None
        layer = next((item for item in self.template.get("layers", []) if item.get("id") == self.selected_layer_id), None)
        if not layer:
            empty = QLabel("选择一个图层后编辑属性")
            empty.setObjectName("emptyState")
            empty.setWordWrap(True)
            self.property_layout.addWidget(empty)
            self.property_layout.addStretch()
            return
        index = self.template.get("layers", []).index(layer)
        if layer.get("type") == "image":
            editor = ImageLayerEditor(layer, index)
            editor.replaceRequested.connect(self.replace_image_layer)
        else:
            editor = LayerEditor(layer, index)
        editor.changed.connect(self.on_property_editor_changed)
        editor.selected.connect(self.select_layer)
        editor.removeRequested.connect(self.remove_layer)
        editor.reset_btn.clicked.connect(lambda checked=False, lid=layer.get("id"): self.reset_layer(lid))
        self.property_layout.addWidget(editor)
        self.property_layout.addStretch()
        self.property_editor = editor

    def closeEvent(self, event):
        for manager_name in ("_initial_font_scan_manager",):
            manager = getattr(self, manager_name, None)
            if manager is not None:
                manager.stop()
        for editor in self.layer_editors.values():
            manager = getattr(editor, "_font_scan_manager", None)
            if manager is not None:
                manager.stop()
        super().closeEvent(event)

    def on_property_editor_changed(self):
        self._refresh_layer_editor_titles()
        self.canvas.request_update()

    def _update_layer_order_buttons(self):
        layers = self.template.get("layers", [])
        index = next((i for i, layer in enumerate(layers) if layer.get("id") == self.selected_layer_id), -1)
        has_selection = index >= 0
        for button in (self.layer_to_top_btn, self.layer_up_btn, self.layer_down_btn):
            button.setEnabled(has_selection)
        if has_selection:
            self.layer_up_btn.setEnabled(index < len(layers) - 1)
            self.layer_to_top_btn.setEnabled(index < len(layers) - 1)
            self.layer_down_btn.setEnabled(index > 0)

    def on_size_changed(self):
        if self.size_portrait.isChecked():
            self.canvas.set_preview_size(1080, 1920)
        else:
            self.canvas.set_preview_size(1920, 1080)

    def add_text_layer(self):
        layers = self.template.setdefault("layers", [])
        layer_id = f"text_{uuid.uuid4().hex[:8]}"
        layer = {
            "id": layer_id,
            "type": "text",
            "role": "custom_text",
            "name": f"文本{len(layers) + 1}",
            "enabled": True,
            "text": "新文本",
            "max_length": 30,
            "x": 540,
            "y": 960,
            "width": 300,
            "height": 70,
            "font_family": "Microsoft YaHei",
            "font_size": 36,
            "font_weight": 500,
            "italic": False,
            "underline": False,
            "color": "#FFFFFF",
            "opacity": 1.0,
            "border_color": "#000000",
            "border_width": 2,
            "align": "center",
            "direction": "horizontal",
        }
        layers.append(layer)
        self.selected_layer_id = layer_id
        self._load_template(self.template)

    def add_image_layer(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择图片水印", "", "图片文件 (*.png *.jpg *.jpeg *.webp)"
        )
        if not paths:
            return
        self._start_batch_import(paths)

    def replace_image_layer(self, layer_id):
        layer = next((item for item in self.template.get("layers", []) if item.get("id") == layer_id), None)
        if not layer or layer.get("type") != "image":
            return

        path, _ = QFileDialog.getOpenFileName(
            self, "替换图片", "", "图片文件 (*.png *.jpg *.jpeg *.webp)"
        )
        if not path:
            return

        self._start_batch_import([path], replace_layer_id=layer_id)
        return


    def remove_layer(self, layer_id):
        layer = next((item for item in self.template.get("layers", []) if item.get("id") == layer_id), None)
        if not layer:
            return
        layer_type = layer.get("type", "text")
        if layer_type == "text" and layer.get("role") != "custom_text":
            layer["enabled"] = False
        else:
            self.template["layers"] = [item for item in self.template.get("layers", []) if item.get("id") != layer_id]
        layers = self.template.get("layers", [])
        self.selected_layer_id = layers[0].get("id", "") if layers else ""
        self._load_template(self.template)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                path = url.toLocalFile()
                ext = os.path.splitext(path)[1].lower()
                if ext in {".png", ".jpg", ".jpeg", ".webp"}:
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            paths = []
            for url in event.mimeData().urls():
                path = url.toLocalFile()
                ext = os.path.splitext(path)[1].lower()
                if ext in {".png", ".jpg", ".jpeg", ".webp"}:
                    paths.append(path)
            if paths:
                self._start_batch_import(paths)
        event.acceptProposedAction()

    def reset_layer(self, layer_id):
        default_data = default_template_data()
        is_landscape = (
            int(self.template.get("design_width", 1080))
            > int(self.template.get("design_height", 1920))
        )
        default_template = next(
            (
                item for item in default_data.get("templates", [])
                if (
                    int(item.get("design_width", 1080))
                    > int(item.get("design_height", 1920))
                ) == is_landscape
            ),
            default_data.get("templates", [{}])[0],
        )
        defaults = {layer.get("id"): layer for layer in default_template.get("layers", [])}
        current = {layer.get("id"): layer for layer in self.template.get("layers", [])}
        if layer_id in defaults and layer_id in current:
            current[layer_id].update(copy.deepcopy(defaults[layer_id]))
            self._load_template(self.template)

    def reset_selected_layer(self):
        if self.selected_layer_id:
            self.reset_layer(self.selected_layer_id)

    def move_selected_layer(self, direction):
        if not self.selected_layer_id:
            return
        layers = self.template.get("layers", [])
        index = next((i for i, layer in enumerate(layers) if layer.get("id") == self.selected_layer_id), -1)
        if index < 0:
            return
        layer = layers.pop(index)
        if direction == "top":
            new_index = len(layers)
        elif direction == "up":
            new_index = min(len(layers), index + 1)
        elif direction == "down":
            new_index = max(0, index - 1)
        else:
            new_index = index
        layers.insert(new_index, layer)
        self.canvas.set_template(self.template)
        self.canvas.select_layer(self.selected_layer_id)
        self._rebuild_layer_editors()
        self._update_current_template_card()

    def apply_preset_template(self, preset_id):
        preset = next((item for item in self.preset_templates if item.get("id") == preset_id), None)
        if not preset:
            return
        self.selected_preset_id = preset_id
        self.template["source_preset_id"] = preset_id
        self.template["source_preset_name"] = preset.get("name", "")
        preset_layers = {layer.get("id"): layer for layer in preset.get("layers", [])}
        for layer in self.template.get("layers", []):
            preset_layer = preset_layers.get(layer.get("id"))
            if preset_layer:
                for key in ("x", "y", "width", "height", "font_size", "enabled", "align", "direction"):
                    layer[key] = copy.deepcopy(preset_layer.get(key, layer.get(key)))
        self._load_template(self.template)
        self._update_current_template_card()
        for tid, card in self.template_cards.items():
            card.set_selected_state(tid == preset_id)

    def new_template(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("新建模板")
        dialog.setFixedSize(320, 150)
        
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(15)
        
        layout.addWidget(QLabel("请输入模板名称："))
        
        # 生成推荐名称
        current_name = self.template.get("name", "自定义模板")
        recommended_name = f"{current_name} 副本"
        
        name_edit = QLineEdit(recommended_name)
        name_edit.selectAll()  # 自动选中全部文本方便修改
        layout.addWidget(name_edit)
        
        button_layout = QHBoxLayout()
        button_layout.addStretch()
        
        cancel_btn = QPushButton("✕")
        cancel_btn.setFixedSize(48, 40)
        cancel_btn.setObjectName("dangerButton")
        cancel_btn.clicked.connect(dialog.reject)
        
        ok_btn = QPushButton("✓")
        ok_btn.setFixedSize(48, 40)
        ok_btn.setObjectName("primaryButton")
        ok_btn.clicked.connect(dialog.accept)
        
        button_layout.addWidget(cancel_btn)
        button_layout.addWidget(ok_btn)
        layout.addLayout(button_layout)
        
        if dialog.exec() == QDialog.DialogCode.Accepted:
            custom_name = name_edit.text().strip()
            if not custom_name:
                custom_name = recommended_name
            
            self._sync_current_template_fields()
            self.store.update_template(self.template)
            template = self.store.duplicate_template(self.template)
            template["name"] = custom_name
            
            self.template = copy.deepcopy(template)
            self.selected_layer_id = ""
            self._refresh_template_cards()
            self._load_template(self.template)

    def save_template(self):
        self._sync_current_template_fields()
        if self.selected_preset_id:
            preset = next((item for item in self.preset_templates if item.get("id") == self.selected_preset_id), None)
            if preset:
                self.template["source_preset_id"] = self.selected_preset_id
                self.template["source_preset_name"] = preset.get("name", "")
        self.store.update_template(self.template)
        self._update_current_template_card()
        self.templateSaved.emit(self.store.active_template_id(), self.store.path)
        QMessageBox.information(self, "保存成功", "水印模板已保存，并会用于后续视频处理。")

    def _update_current_template_card(self):
        template_id = self.template.get("id", "")
        if template_id in self.template_cards:
            card = self.template_cards[template_id]
            card.invalidate_thumbnail()
            card.set_selected_state(not self.selected_preset_id and template_id == self.template.get("id"))

    def delete_current_template(self):
        template_id = self.template.get("id", "")
        if not template_id:
            return
        if len(self.store.templates()) <= 1:
            QMessageBox.information(self, "无法删除", "至少需要保留一个水印模板。")
            return
        reply = QMessageBox.question(self, "删除模板", f"确定删除模板「{self.template.get('name', '自定义模板')}」吗？")
        if reply != QMessageBox.StandardButton.Yes:
            return
        if self.store.delete_template(template_id):
            self.template = copy.deepcopy(self.store.active_template())
            self.selected_layer_id = ""
            self._load_template(self.template)
            self._refresh_template_cards()

    def _start_batch_import(self, paths, replace_layer_id=""):
        from core.watermark_import_worker import WatermarkImportManager

        self._replace_import_layer_id = replace_layer_id
        self._import_manager = WatermarkImportManager(self)
        self._import_manager.progressChanged.connect(self._on_import_progress)
        self._import_manager.finished.connect(self._on_import_finished)

        self._import_dialog = QDialog(self)
        self._import_dialog.setWindowTitle("批量导入图片")
        self._import_dialog.setFixedSize(420, 280)
        self._import_dialog.setWindowModality(Qt.WindowModality.WindowModal)

        layout = QVBoxLayout(self._import_dialog)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        title_label = QLabel(f"正在导入 {len(paths)} 张图片...")
        title_label.setObjectName("dialogTitle")
        layout.addWidget(title_label)

        self._import_progress = QSlider(Qt.Orientation.Horizontal)
        self._import_progress.setRange(0, 100)
        self._import_progress.setValue(0)
        self._import_progress.setEnabled(False)
        layout.addWidget(self._import_progress)

        self._import_progress_text = QLabel("0 / 0")
        self._import_progress_text.setObjectName("tips")
        layout.addWidget(self._import_progress_text)

        self._import_log = QTextEdit()
        self._import_log.setReadOnly(True)
        self._import_log.setFixedHeight(100)
        layout.addWidget(self._import_log)

        button_row = QHBoxLayout()
        button_row.addStretch()
        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.setObjectName("dangerButton")
        self._cancel_btn.clicked.connect(self._cancel_import)
        button_row.addWidget(self._cancel_btn)
        layout.addLayout(button_row)

        self._import_dialog.show()
        self._import_manager.start_import(paths, self.store.path)

    def _on_import_progress(self, current, total, message):
        if self._import_dialog and self._import_progress and self._import_progress_text and self._import_log:
            percent = int(current / total * 100)
            self._import_progress.setValue(percent)
            self._import_progress_text.setText(f"{current} / {total}")
            self._import_log.append(message)
            self._import_log.verticalScrollBar().setValue(self._import_log.verticalScrollBar().maximum())

    def _on_import_finished(self, results):
        if self._import_dialog:
            self._import_dialog.close()
            self._import_dialog = None

        success_count = sum(1 for r in results if r["success"])
        fail_count = len(results) - success_count

        replace_layer_id = getattr(self, "_replace_import_layer_id", "")
        self._replace_import_layer_id = ""
        if replace_layer_id:
            if results and results[0]["success"]:
                self._apply_replaced_image(replace_layer_id, results[0])
            elif results:
                QMessageBox.warning(self, "鏇挎崲澶辫触", results[0]["error"] or "图片导入失败")
            return

        if fail_count == 0:
            self._add_imported_layers(results)
            QMessageBox.information(self, "导入完成", f"成功导入 {success_count} 张图片！")
        else:
            self._add_imported_layers(results)
            fail_details = "\n".join(
                f"{os.path.basename(r['source_path'])}: {r['error']}"
                for r in results
                if not r["success"]
            )
            QMessageBox.warning(self, "导入完成", f"成功导入 {success_count} 张图片，失败 {fail_count} 张：\n\n{fail_details}")

    def _apply_replaced_image(self, layer_id, result):
        layer = next((item for item in self.template.get("layers", []) if item.get("id") == layer_id), None)
        if not layer:
            return
        orig_w = result["original_width"]
        orig_h = result["original_height"]
        layer["source"] = result["asset_name"]
        layer["original_width"] = orig_w
        layer["original_height"] = orig_h
        layer["name"] = os.path.splitext(os.path.basename(result["source_path"]))[0]

        design_w = self.template.get("design_width", 1080)
        max_size = design_w * 0.35
        if orig_w > max_size:
            scale = max_size / orig_w
            layer["width"] = max(20, int(orig_w * scale))
            layer["height"] = max(20, int(orig_h * scale))
        else:
            layer["width"] = orig_w
            layer["height"] = orig_h
        self._load_template(self.template)

    def _cancel_import(self):
        if hasattr(self, '_import_manager') and self._import_manager:
            self._import_manager.cancel()
        if self._import_dialog:
            self._import_dialog.close()
            self._import_dialog = None

    def _add_imported_layers(self, results):
        design_w = self.template.get("design_width", 1080)
        design_h = self.template.get("design_height", 1920)
        max_size = design_w * 0.35
        layers = self.template.setdefault("layers", [])

        grid_cols = 3
        grid_rows = (len(results) + grid_cols - 1) // grid_cols
        spacing_x = design_w / (grid_cols + 1)
        spacing_y = design_h / (grid_rows + 1)

        for idx, result in enumerate(results):
            if not result["success"]:
                continue

            orig_w = result["original_width"]
            orig_h = result["original_height"]
            if orig_w > max_size:
                scale = max_size / orig_w
                initial_w = int(orig_w * scale)
                initial_h = int(orig_h * scale)
            else:
                initial_w = orig_w
                initial_h = orig_h

            col = idx % grid_cols
            row = idx // grid_cols
            x = int(spacing_x * (col + 1))
            y = int(spacing_y * (row + 1))

            layer_id = f"image_{uuid.uuid4().hex[:8]}"
            layer = {
                "id": layer_id,
                "type": "image",
                "role": "custom_image",
                "name": os.path.splitext(os.path.basename(result["source_path"]))[0],
                "enabled": True,
                "source": result["asset_name"],
                "x": x,
                "y": y,
                "width": max(20, initial_w),
                "height": max(20, initial_h),
                "original_width": orig_w,
                "original_height": orig_h,
                "lock_aspect_ratio": True,
                "opacity": 1.0,
            }
            layers.append(layer)
            self.selected_layer_id = layer_id

        if layers:
            self._load_template(self.template)

    def clear_all_watermarks(self):
        text_layers_count = 0
        image_layers_count = 0
        custom_text_count = 0

        for layer in self.template.get("layers", []):
            if layer.get("type") == "text":
                if layer.get("role") == "custom_text":
                    custom_text_count += 1
                else:
                    text_layers_count += 1
            elif layer.get("type") == "image":
                image_layers_count += 1

        if text_layers_count == 0 and image_layers_count == 0 and custom_text_count == 0:
            QMessageBox.information(self, "提示", "当前模板没有水印可清空。")
            return

        msg = f"将禁用 {text_layers_count} 个内置文本图层，删除 {custom_text_count} 个自定义文本图层和 {image_layers_count} 个图片图层。"
        reply = QMessageBox.question(self, "清空水印", f"确定清空当前模板的全部水印吗？\n\n{msg}")
        if reply != QMessageBox.StandardButton.Yes:
            return

        new_layers = []
        for layer in self.template.get("layers", []):
            if layer.get("type") == "text" and layer.get("role") != "custom_text":
                layer["enabled"] = False
                new_layers.append(layer)

        self.template["layers"] = new_layers
        self.selected_layer_id = ""
        self._load_template(self.template)

    def restore_default_watermarks(self):
        default_data = default_template_data()
        is_landscape = (
            int(self.template.get("design_width", 1080))
            > int(self.template.get("design_height", 1920))
        )
        default_template = next(
            (
                item for item in default_data.get("templates", [])
                if (
                    int(item.get("design_width", 1080))
                    > int(item.get("design_height", 1920))
                ) == is_landscape
            ),
            default_data.get("templates", [{}])[0],
        )

        reply = QMessageBox.question(self, "恢复默认", "确定恢复当前模板到默认水印配置吗？\n\n自定义图层将被移除。")
        if reply != QMessageBox.StandardButton.Yes:
            return

        original_layers = self.template.get("layers", [])
        image_layers = [layer for layer in original_layers if layer.get("type") == "image"]

        self.template["layers"] = copy.deepcopy(default_template.get("layers", []))
        for layer in self.template["layers"]:
            layer["enabled"] = True

        self.template["layers"].extend(image_layers)
        self.selected_layer_id = ""
        self._load_template(self.template)

    def _apply_style(self):
        self.setStyleSheet(
            """
            QDialog, QWidget { background:#111827; color:#E5E7EB; font-family:"Microsoft YaHei"; font-size:13px; }
            QLabel { color:#E5E7EB; background:transparent; }
            QLabel#dialogTitle { color:#F8FAFC; font-size:18px; font-weight:700; }
            QLabel#sectionTitle { font-size:15px; font-weight:700; color:#F8FAFC; padding:2px 0 8px 2px; border-bottom:2px solid #3B82F6; }
            QLabel#subSectionTitle { color:#CBD5E1; font-weight:700; padding:7px 2px 2px 2px; }
            QFrame#sidePanel, QFrame#mainPanel { background:#182235; border:1px solid #263247; border-radius:8px; }
            QWidget#layerEditor { background:#1F2937; border:1px solid #334155; border-radius:8px; }
            QWidget#layerEditor[selected="true"] { border:1px solid #60A5FA; background:#1D314A; }
            QWidget#layerListItem { background:#101A2B; border:1px solid #2D3A50; border-radius:7px; }
            QWidget#layerListItem:hover { background:#17243A; border-color:#4B5E7A; }
            QWidget#layerListItem[selected="true"] { background:#1E3A5F; border:1px solid #60A5FA; }
            QLabel#layerListTitle { color:#F8FAFC; font-weight:700; }
            QLabel#layerListMeta { color:#9CA3AF; font-size:12px; }
            QLabel#emptyState { color:#94A3B8; background:#0F172A; border:1px dashed #334155; border-radius:7px; padding:14px; }
            QFrame#templateCard { background:#1F2937; border:1px solid #334155; border-radius:7px; }
            QFrame#templateCard:hover { border-color:#64748B; background:#263244; }
            QFrame#templateCard[selected="true"] { border:2px solid #3B82F6; background:#1D314A; }
            QFrame#divider { color:#334155; background:#334155; max-height:1px; }
            QPushButton { background:#253247; color:#F8FAFC; border:1px solid #3B4A63; border-radius:7px; padding:5px 11px; min-height:28px; }
            QPushButton:hover { background:#30415A; border-color:#60A5FA; }
            QPushButton:pressed { background:#1E3A5F; border-color:#93C5FD; }
            QPushButton:focus { border:1px solid #93C5FD; background:#30415A; }
            QPushButton:disabled { color:#64748B; background:#1E293B; border-color:#334155; }
            QPushButton#primaryButton { background:#2563EB; border-color:#60A5FA; color:#FFFFFF; font-weight:700; min-height:30px; padding:4px 14px; border-radius:8px; }
            QPushButton#primaryButton:hover { background:#1D4ED8; border-color:#93C5FD; }
            QPushButton#wideButton { min-height:30px; max-height:36px; padding:4px 10px; border-radius:8px; }
            QPushButton#smallButton { min-height:28px; padding:4px 9px; color:#93C5FD; }
            QPushButton#dangerButton { min-height:32px; color:#FCA5A5; border-color:#7F1D1D; background:#2A1C22; }
            QPushButton#dangerButton:hover { background:#3F1D28; border-color:#EF4444; }
            QPushButton#layerTitle { text-align:left; border:0; background:transparent; padding:0; font-weight:700; color:#F8FAFC; }
            QPushButton#miniActionButton { min-height:28px; max-height:28px; padding:3px 9px; font-size:12px; color:#DDE7F3; background:#243044; border:1px solid #3B4A63; border-radius:7px; }
            QPushButton#miniActionButton:hover { color:#FFFFFF; background:#30415A; border-color:#60A5FA; }
            QPushButton#toolButton { min-width:36px; max-width:36px; min-height:30px; max-height:30px; padding:0; font-weight:700; border-radius:8px; }
            QPushButton#toolButton:checked { background:#2563EB; border-color:#93C5FD; color:white; }
            QPushButton#colorButton { min-width:28px; max-width:28px; min-height:28px; max-height:28px; padding:0; border-radius:7px; }
            QLineEdit, QTextEdit, QSpinBox, QComboBox { background:#0F172A; color:#F8FAFC; border:1px solid #334155; border-radius:6px; padding:5px 7px; min-height:24px; selection-background-color:#2563EB; }
            QLineEdit:focus, QTextEdit:focus, QSpinBox:focus, QComboBox:focus { border-color:#60A5FA; }
            QLineEdit#fontSearch { background:#0B1220; border-color:#2563EB; min-height:24px; max-height:28px; }
            QComboBox::drop-down { subcontrol-origin:padding; subcontrol-position:top right; border-left:1px solid #334155; width:26px; }
            QComboBox::down-arrow { image:none; width:0; height:0; border-left:5px solid transparent; border-right:5px solid transparent; border-top:6px solid #CBD5E1; margin-right:8px; }
            QComboBox QAbstractItemView, QCompleter QAbstractItemView { background:#0F172A; color:#F8FAFC; border:1px solid #60A5FA; selection-background-color:#2563EB; outline:0; }
            QCheckBox, QRadioButton { color:#E5E7EB; spacing:8px; background:transparent; }
            QCheckBox::indicator, QRadioButton::indicator { width:16px; height:16px; border:1px solid #64748B; background:#F8FAFC; }
            QCheckBox::indicator { border-radius:4px; }
            QRadioButton::indicator { border-radius:8px; }
            QCheckBox::indicator:checked, QRadioButton::indicator:checked { background:#3B82F6; border-color:#93C5FD; }
            QSlider { min-height:24px; }
            QSlider::groove:horizontal { height:6px; background:#334155; border-radius:3px; }
            QSlider::sub-page:horizontal { background:#3B82F6; border-radius:3px; }
            QSlider::add-page:horizontal { background:#263247; border-radius:3px; }
            QSlider::handle:horizontal { background:#F8FAFC; border:2px solid #60A5FA; width:18px; height:18px; margin:-7px 0; border-radius:9px; }
            QSlider::handle:horizontal:hover { border-color:#BFDBFE; background:#FFFFFF; }
            QSlider::handle:horizontal:pressed { border-color:#2563EB; background:#DBEAFE; }
            QScrollArea { border:0; background:transparent; }
            QScrollArea > QWidget > QWidget { background:transparent; }
            QScrollBar:vertical, QScrollBar:horizontal { width:0px; height:0px; } /* 完全隐藏滚动条 */
            QScrollArea#layerScroll QScrollBar:vertical, QScrollArea#propertyScroll QScrollBar:vertical { width:6px; background:transparent; margin:2px 0; }
            QScrollArea#layerScroll QScrollBar::handle:vertical, QScrollArea#propertyScroll QScrollBar::handle:vertical { background:#64748B; border-radius:3px; min-height:28px; }
            QScrollArea#layerScroll QScrollBar::handle:vertical:hover, QScrollArea#propertyScroll QScrollBar::handle:vertical:hover { background:#94A3B8; }
            QScrollArea#layerScroll QScrollBar::add-line:vertical, QScrollArea#layerScroll QScrollBar::sub-line:vertical, QScrollArea#propertyScroll QScrollBar::add-line:vertical, QScrollArea#propertyScroll QScrollBar::sub-line:vertical { height:0px; }
            QLabel#tips { color:#CBD5E1; background:#0F172A; border:1px solid #334155; border-radius:8px; padding:10px; }
            """
        )
        for checkbox in self.findChildren(StyledCheckBox):
            checkbox.setProperty("checkTheme", "dark")
            checkbox.update()
        for radio in self.findChildren(StyledRadioButton):
            radio.setProperty("radioTheme", "dark")
            radio.update()
