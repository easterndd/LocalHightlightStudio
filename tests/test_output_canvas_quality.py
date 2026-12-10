from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.media import ffmpeg_utils, output_quality
from app.media.output_canvas import OutputCanvas, build_output_canvas_filter
from app.media.output_quality import (
    OutputQualityError,
    _frame_coverage,
    validate_output_metadata,
)


def _rgb_frame(width: int, height: int, *, left: int, top: int, right: int, bottom: int) -> bytes:
    raw = bytearray(width * height * 3)
    for y in range(top, bottom):
        for x in range(left, right):
            offset = (y * width + x) * 3
            raw[offset:offset + 3] = b"\x80\x80\x80"
    return bytes(raw)


def test_matching_landscape_aspect_scales_directly_to_final_canvas():
    assert build_output_canvas_filter(1280, 720, OutputCanvas(1920, 1080)) == (
        "scale=1920:1080:flags=lanczos,setsar=1"
    )


def test_matching_low_resolution_landscape_uses_direct_fill_not_black_padding():
    """The legacy renderer's minimum-resolution guard must not miniaturize 16:9 bodies."""
    assert build_output_canvas_filter(640, 360, OutputCanvas(1280, 720)) == (
        "scale=1280:720:flags=lanczos,setsar=1"
    )


def test_mismatched_aspect_uses_contain_and_pad_once():
    filter_graph = build_output_canvas_filter(1280, 720, OutputCanvas(1080, 1920))
    assert "force_original_aspect_ratio=decrease" in filter_graph
    assert "pad=1080:1920" in filter_graph
    assert "scale=300" not in filter_graph


def test_miniature_picture_inside_black_canvas_is_detected():
    coverage = _frame_coverage(
        _rgb_frame(160, 90, left=55, top=31, right=105, bottom=59),
        160,
        90,
    )
    assert coverage.looks_like_miniature is True
    assert coverage.active_width_ratio == pytest.approx(50 / 160)
    assert coverage.active_height_ratio == pytest.approx(28 / 90)


def test_miniature_detection_ignores_short_title_and_disclaimer_bands():
    frame = bytearray(_rgb_frame(160, 90, left=55, top=31, right=105, bottom=59))
    # Simulate the rendered title and disclaimer that previously enlarged the
    # union of bright pixels enough to hide a miniature body.
    for y in (4, 5, 6, 80, 81, 82):
        for x in range(50, 110):
            offset = (y * 160 + x) * 3
            frame[offset:offset + 3] = b"\x80\x80\x80"
    coverage = _frame_coverage(bytes(frame), 160, 90)
    assert coverage.looks_like_miniature is True
    assert coverage.active_width_ratio == pytest.approx(50 / 160)
    assert coverage.active_height_ratio == pytest.approx(28 / 90)


def test_full_canvas_content_is_not_reported_as_miniature():
    coverage = _frame_coverage(
        _rgb_frame(160, 90, left=0, top=0, right=160, bottom=90),
        160,
        90,
    )
    assert coverage.looks_like_miniature is False


def test_narrow_full_height_canvas_is_identified_separately():
    coverage = _frame_coverage(
        _rgb_frame(160, 90, left=54, top=0, right=106, bottom=90),
        160,
        90,
    )
    assert coverage.looks_like_miniature is False
    assert coverage.looks_like_narrow_canvas is True


def test_final_metadata_requires_requested_canvas_and_square_pixels():
    validate_output_metadata(
        width=1280,
        height=720,
        sample_aspect_ratio="1:1",
        expected_resolution=(1280, 720),
    )
    with pytest.raises(OutputQualityError, match="canvas mismatch"):
        validate_output_metadata(
            width=960,
            height=544,
            sample_aspect_ratio="1:1",
            expected_resolution=(1280, 720),
        )


def test_final_output_requires_decodable_frames_even_with_valid_metadata(monkeypatch):
    async def probe(_path):
        return SimpleNamespace(width=720, height=1280, sample_aspect_ratio="1:1", duration_sec=60.0)

    monkeypatch.setattr(ffmpeg_utils, "probe_video", probe)
    monkeypatch.setattr(ffmpeg_utils, "_ffmpeg_cmd", lambda: "ffmpeg")
    monkeypatch.setattr(
        output_quality.subprocess, "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=b""),
    )

    with pytest.raises(OutputQualityError, match="unreadable video frames"):
        asyncio.run(output_quality.validate_final_output(Path("invalid.mp4")))
    with pytest.raises(OutputQualityError, match="square pixels"):
        validate_output_metadata(
            width=1280,
            height=720,
            sample_aspect_ratio="136:135",
            expected_resolution=(1280, 720),
        )
