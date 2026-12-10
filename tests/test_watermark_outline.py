"""Watermark text-outline editor and rendering contracts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = ROOT / "backend"
DESKTOP_ROOT = ROOT / "desktop"
for path in (BACKEND_ROOT, DESKTOP_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from app.media import ffmpeg_utils, watermark_template
from app.media import font_discovery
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


@pytest.mark.parametrize("title", ["Bị Đuổi Khỏi Nhà, Trở Thành Vua Ngư Biển Sâu",
                                   "ถูกไล่ออกจากบ้าน กลายเป็นราชาแห่งท้องทะเลลึก"])
def test_vietnamese_and_thai_title_keep_brackets_and_all_glyphs(tmp_path, title):
    from PIL import Image

    windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    font = str(windows_fonts / "msyh.ttc")
    if not ffmpeg_utils.ffmpeg_available() or not Path(font).is_file() or not (windows_fonts / "tahoma.ttf").is_file():
        pytest.skip("FFmpeg, Microsoft YaHei and Tahoma are required")
    full_title = f"《{title}》"
    runs = font_discovery.title_font_runs(full_title, font)
    assert "".join(text for text, _ in runs) == full_title
    assert all(font_discovery.font_path_supports_text(path, text) for text, path in runs)
    assert len(runs) > 1

    graph = ",".join(watermark_template.title_drawtext_filters(
        _text_layer(color="#FFFFFF"), full_title, 360, 120, 48, 1, font, 720, 1280,
    ))
    frame = tmp_path / "title.png"
    subprocess.run([
        ffmpeg_utils._ffmpeg_cmd(), "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=black:s=720x1280:r=1", "-vf", graph,
        "-frames:v", "1", str(frame),
    ], check=True, timeout=30)
    with Image.open(frame) as output:
        left, top, right, bottom = output.convert("RGB").getbbox()
    assert 0 < left < right < 720 and 0 < top < bottom < 1280


@pytest.mark.parametrize("title", ["Don't Save Me, Bad Boy", "  A: 50%; [B] 'C'  "])
def test_ffmpeg_watermark_preserves_literal_title(tmp_path, title):
    font = watermark_template.get_font_path("Microsoft YaHei")
    if not ffmpeg_utils.ffmpeg_available() or not font:
        pytest.skip("FFmpeg and a local font are required")

    title_path = tmp_path / "title.txt"
    title_path.write_text(title, encoding="utf-8")
    filter_graph = watermark_template._drawtext_filter(_text_layer(), title, 320, 64, 22, 0, font)
    inline_option = f"text={watermark_template.escape_drawtext_text(title)}:"
    file_option = f"textfile='{watermark_template._esc(str(title_path))}':"
    reference_filter = filter_graph.replace(inline_option, file_option, 1)
    assert reference_filter != filter_graph

    def render_checksum(graph):
        return subprocess.check_output([
            ffmpeg_utils._ffmpeg_cmd(), "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=black:s=640x128:r=1",
            "-vf", graph, "-frames:v", "1", "-f", "md5", "-",
        ])

    assert render_checksum(filter_graph) == render_checksum(reference_filter)


@pytest.mark.parametrize(("width", "height", "line_count"), [(720, 1280, 2), (1280, 720, 1)])
def test_long_drama_title_keeps_every_word_inside_video(tmp_path, width, height, line_count):
    from PIL import Image

    if not ffmpeg_utils.ffmpeg_available():
        pytest.skip("FFmpeg is required")
    title = "MY SIREN ENEMY HEARD MY TRUE VOICE AFTER ONE KISS"
    template = watermark_template.select_template(
        watermark_template.default_template(), video_width=width, video_height=height,
    )
    layer = template["layers"][0]
    text = watermark_template.render_layer_text(layer, title)
    assert text == f"《{title}》"
    filters = watermark_template.layer_to_drawtext_filters(
        layer, text, width, height, template["design_width"], template["design_height"],
    )
    assert len(filters) == line_count
    assert "AFTER ONE KISS" in filters[-1]
    frame = tmp_path / "title.png"
    subprocess.run([
        ffmpeg_utils._ffmpeg_cmd(), "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=black:s={width}x{height}:r=1",
        "-vf", ",".join(filters), "-frames:v", "1", "-threads", "1", str(frame),
    ], check=True)
    with Image.open(frame) as image:
        left, top, right, bottom = image.convert("L").point(lambda level: 255 if level > 64 else 0).getbbox()
    assert left >= 20 and right <= width - 20
    assert top >= 15 and bottom < height // 4


def test_short_title_preserves_size_and_long_custom_title_reduces_font():
    template = watermark_template.default_template()["templates"][0]
    layer = template["layers"][0]
    short = "《Don't Save Me, Bad Boy》"
    assert watermark_template.render_layer_text(layer, "Don't Save Me, Bad Boy") == short
    one = watermark_template.layer_to_drawtext_filters(layer, short, 720, 1280, 1080, 1920)
    assert len(one) == 1 and ":fontsize=32:" in one[0] and ":y=52-text_h/2" in one[0]
    assert watermark_template.escape_drawtext_text(short) in one[0]

    long = "THE FATE OF OUR LOST KINGDOM " * 8 + "THE END"
    fitted = watermark_template.layer_to_drawtext_filters(layer, long, 720, 1280, 1080, 1920)
    assert 1 < len(fitted) <= 3
    assert ":fontsize=32:" not in fitted[0]
    assert "THE END" in fitted[-1]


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
