"""Watermark text-outline editor and rendering contracts."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = ROOT / "backend"
DESKTOP_ROOT = ROOT / "desktop"
for path in (BACKEND_ROOT, DESKTOP_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from app.media import watermark_template
from core.watermark_template_store import WatermarkTemplateStore
from ui.dialogs import watermark_template_dialog


def _text_layer(**overrides):
    layer = {
        "id": "disclaimer",
        "type": "text",
        "role": "warning_text",
        "enabled": True,
        "text": "剧情纯属虚构 请勿模仿",
        "font_family": "Microsoft YaHei",
        "font_size": 42,
        "border_color": "#000000",
        "border_width": 3,
        "x": 540,
        "y": 1780,
        "width": 720,
        "height": 64,
        "color": "#FFFFFF",
        "opacity": 1.0,
        "align": "center",
        "direction": "horizontal",
    }
    layer.update(overrides)
    return layer


def test_layer_editor_updates_outline_width_immediately(monkeypatch):
    from PyQt6.QtWidgets import QApplication

    monkeypatch.setattr(
        watermark_template_dialog,
        "get_font_options",
        lambda *args, **kwargs: ["Microsoft YaHei"],
    )
    app = QApplication.instance() or QApplication([])
    layer = _text_layer()
    editor = watermark_template_dialog.LayerEditor(layer, 0)

    assert editor.border_width.minimum() == 0
    assert editor.border_width.maximum() == 20
    assert editor.border_width.accessibleName() == "描边宽度"
    assert editor.border_width.value() == 3

    editor.border_width.setValue(1)
    assert layer["border_width"] == 1

    editor.border_width.setValue(0)
    assert layer["border_width"] == 0

    editor.deleteLater()
    app.processEvents()


def test_template_store_normalizes_legacy_outline_width(tmp_path):
    template_path = tmp_path / "watermark_templates.json"
    template_path.write_text(
        json.dumps(
            {
                "version": 1,
                "active_template_id": "legacy",
                "templates": [
                    {
                        "id": "legacy",
                        "name": "旧模板",
                        "design_width": 1080,
                        "design_height": 1920,
                        "layers": [_text_layer(border_width="invalid")],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    store = WatermarkTemplateStore(str(template_path))

    assert store.get_template("legacy")["layers"][0]["border_width"] == 2


def test_ffmpeg_drawtext_uses_adjusted_outline_width(monkeypatch):
    monkeypatch.setattr(
        watermark_template,
        "resolve_font_for_text",
        lambda family, text: ("Microsoft YaHei", "C:/Windows/Fonts/msyh.ttc"),
    )

    no_outline = watermark_template.layer_to_drawtext_filters(
        _text_layer(border_width=0),
        "剧情纯属虚构 请勿模仿",
        1080,
        1920,
        1080,
        1920,
    )[0]
    thin_outline = watermark_template.layer_to_drawtext_filters(
        _text_layer(border_width=1),
        "剧情纯属虚构 请勿模仿",
        1080,
        1920,
        1080,
        1920,
    )[0]

    assert ":borderw=0" in no_outline
    assert ":borderw=1" in thin_outline


def test_canvas_preview_visibly_distinguishes_outline_widths():
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    canvas = watermark_template_dialog.WatermarkCanvas()
    canvas.resize(520, 760)
    canvas.set_template(
        {
            "design_width": 1080,
            "design_height": 1920,
            "layers": [],
        }
    )

    images = {
        border_width: canvas._get_text_render_image(
            _text_layer(
                text="《致命考场》",
                font_size=48,
                width=360,
                height=70,
                border_width=border_width,
            ),
            150,
            30,
        )
        for border_width in (0, 1, 3)
    }

    def visible_pixels(image):
        return sum(
            1
            for y in range(image.height())
            for x in range(image.width())
            if image.pixelColor(x, y).alpha() >= 24
        )

    counts = {width: visible_pixels(image) for width, image in images.items()}
    assert counts[0] < counts[1] < counts[3]

    canvas.deleteLater()
    app.processEvents()
