#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Storage helper for the watermark template editor."""

import copy
import json
import os
import sys
import tempfile
import uuid
from datetime import datetime


DEFAULT_TEMPLATE_ID = "default_portrait"
LANDSCAPE_TEMPLATE_ID = "default_landscape"


def project_root() -> str:
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def default_storage_path() -> str:
    return os.path.join(project_root(), "data", "watermark_templates.json")


def default_template_data() -> dict:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    data = {
        "version": 2,
        "active_template_id": DEFAULT_TEMPLATE_ID,
        "templates": [
            {
                "id": DEFAULT_TEMPLATE_ID,
                "name": "默认模板",
                "description": "三文本竖屏水印模板",
                "design_width": 1080,
                "design_height": 1920,
                "applicable_sizes": ["9:16"],
                "updated_at": now,
                "layers": [
                    _layer("title", "drama_title", "《{drama_name}》", 540, 78, 360, 70, 48, 700, 1.0, 3),
                    _layer("personal", "personal_mark", "NM", 820, 1505, 120, 58, 36, 500, 0.85, 2),
                    _layer("disclaimer", "warning_text", "剧情纯属虚构 请勿模仿", 540, 1780, 720, 64, 42, 700, 1.0, 3),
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


def _layer(layer_id, role, text, x, y, width, height, font_size, weight, opacity, border_width):
    return {
        "id": layer_id,
        "type": "text",
        "role": role,
        "enabled": True,
        "text": text,
        "max_length": 30,
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "font_family": "Microsoft YaHei",
        "font_size": font_size,
        "font_weight": weight,
        "italic": False,
        "underline": False,
        "color": "#FFFFFF",
        "opacity": opacity,
        "border_color": "#000000",
        "border_width": border_width,
        "align": "center",
        "direction": "horizontal",
    }


def _validate_font_family(layer: dict) -> None:
    font_family = layer.get("font_family", "")
    if not font_family:
        layer["font_family"] = "Microsoft YaHei"
        return
    try:
        from core.font_discovery import is_font_available
        if not is_font_available(font_family):
            layer["font_family"] = "Microsoft YaHei"
    except (ImportError, ModuleNotFoundError):
        pass


class WatermarkTemplateStore:
    def __init__(self, path: str = ""):
        self.path = path or default_storage_path()
        self.data = self.load()

    def load(self) -> dict:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        if not os.path.exists(self.path):
            data = default_template_data()
            self._write(data)
            return data
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not data.get("templates"):
                raise ValueError("missing templates")
            self._normalize(data)
            self._write(data)
            return data
        except Exception:
            data = default_template_data()
            self._write(data)
            return data

    def save(self) -> None:
        self._write(self.data)

    def _write(self, data: dict) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd, temp_path = tempfile.mkstemp(
            prefix=".watermark_templates-",
            suffix=".json",
            dir=os.path.dirname(self.path),
        )
        os.close(fd)
        try:
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(temp_path, self.path)
        finally:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

    def templates(self) -> list:
        return self.data.setdefault("templates", [])

    def _normalize(self, data: dict) -> None:
        templates = data.setdefault("templates", [])
        defaults = default_template_data()["templates"]
        for default_template in reversed(defaults):
            if not any(template.get("id") == default_template["id"] for template in templates):
                templates.insert(0, default_template)
        builtins = {
            template.get("id"): template
            for template in templates
            if template.get("id") in {DEFAULT_TEMPLATE_ID, LANDSCAPE_TEMPLATE_ID}
        }
        custom_templates = [
            template
            for template in templates
            if template.get("id") not in builtins
        ]
        templates[:] = [
            builtins[template_id]
            for template_id in (DEFAULT_TEMPLATE_ID, LANDSCAPE_TEMPLATE_ID)
            if template_id in builtins
        ] + custom_templates

        data["version"] = max(data.get("version", 1), 2)

        for template in data.get("templates", []):
            template.setdefault("design_width", 1080)
            template.setdefault("design_height", 1920)
            template["applicable_sizes"] = [
                "16:9" if template["design_width"] > template["design_height"] else "9:16"
            ]
            for layer in template.get("layers", []):
                if "type" not in layer:
                    layer["type"] = "text"
                if layer.get("type") == "text":
                    layer["max_length"] = 30
                    layer.setdefault("font_family", "Microsoft YaHei")
                    _validate_font_family(layer)
                    layer.setdefault("border_color", "#000000")
                    try:
                        border_width = int(layer.get("border_width", 2))
                    except (TypeError, ValueError):
                        border_width = 2
                    layer["border_width"] = max(0, min(20, border_width))
                    layer.setdefault("align", "center")
                    layer.setdefault("direction", "horizontal")
                elif layer.get("type") == "image":
                    layer.setdefault("lock_aspect_ratio", True)
                    layer.setdefault("opacity", 1.0)

        if not any(template.get("id") == data.get("active_template_id") for template in templates):
            data["active_template_id"] = DEFAULT_TEMPLATE_ID

    def active_template_id(self) -> str:
        return self.data.get("active_template_id") or DEFAULT_TEMPLATE_ID

    def set_active(self, template_id: str) -> None:
        self.data["active_template_id"] = template_id
        self.save()

    def active_template(self) -> dict:
        return self.get_template(self.active_template_id()) or self.templates()[0]

    def get_template(self, template_id: str) -> dict:
        for template in self.templates():
            if template.get("id") == template_id:
                return template
        return {}

    def duplicate_template(self, source: dict) -> dict:
        template = copy.deepcopy(source)
        template["id"] = f"template_{uuid.uuid4().hex[:8]}"
        template["name"] = f"{source.get('name', '自定义模板')} 副本"
        template["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.templates().append(template)
        self.data["active_template_id"] = template["id"]
        self.save()
        return template

    def update_template(self, template: dict) -> None:
        self.update_template_and_activate(template, template.get("id"))

    def update_template_and_activate(self, template: dict, active_template_id: str = "") -> None:
        template["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        found = False
        for index, item in enumerate(self.templates()):
            if item.get("id") == template.get("id"):
                self.templates()[index] = template
                found = True
                break
        if not found:
            self.templates().append(template)
        self.data["active_template_id"] = active_template_id or template.get("id")
        self.save()

    def delete_template(self, template_id: str) -> bool:
        templates = self.templates()
        if len(templates) <= 1:
            return False
        next_templates = [item for item in templates if item.get("id") != template_id]
        if len(next_templates) == len(templates):
            return False
        self.data["templates"] = next_templates
        if self.data.get("active_template_id") == template_id:
            self.data["active_template_id"] = next_templates[0].get("id")
        self.save()
        return True
