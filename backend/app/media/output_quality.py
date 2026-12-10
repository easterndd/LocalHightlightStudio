"""Final-output quality gate for canvas geometry and miniature-picture defects."""
from __future__ import annotations

import asyncio
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from app.media.process_utils import hidden_process_kwargs


class OutputQualityError(RuntimeError):
    """Raised when a render is not safe to hand to the user."""


@dataclass(frozen=True)
class FrameCoverage:
    active_width_ratio: float | None
    active_height_ratio: float | None

    @property
    def looks_like_miniature(self) -> bool:
        return (
            self.active_width_ratio is not None
            and self.active_height_ratio is not None
            and self.active_width_ratio < 0.50
            and self.active_height_ratio < 0.50
        )

    @property
    def looks_like_narrow_canvas(self) -> bool:
        """A portrait-like active strip inside a landscape canvas.

        This is distinct from a small picture on black: the accidental
        portrait conversion has a full-height blurred background, but it is
        still only a narrow strip after being contained in a landscape output.
        """
        return (
            self.active_width_ratio is not None
            and self.active_height_ratio is not None
            and self.active_width_ratio < 0.50
            and self.active_height_ratio >= 0.90
        )


@dataclass(frozen=True)
class OutputQualityReport:
    width: int
    height: int
    sample_aspect_ratio: str
    expected_width: int | None
    expected_height: int | None
    miniature_frames: int
    narrow_canvas_frames: int
    sampled_frames: int

    def as_dict(self) -> dict:
        return asdict(self)


def _frame_coverage(raw: bytes, width: int, height: int, threshold: int = 16) -> FrameCoverage:
    """Find the sustained bright-content extent while ignoring a black canvas.

    A simple union of every bright row/column is not sufficient: a title at
    the top, a disclaimer at the bottom, and a corner sticker would make a
    miniature body appear to cover the whole frame.  We instead find the
    tallest contiguous active band (the moving body) and calculate its width
    only from that band.  Short overlay-only bands are deliberately ignored.

    We only flag a defect when both axes are under 50%. This avoids rejecting
    normal letterboxing or a deliberately dark scene, while catching the
    characteristic 300x169-in-960x544 failure.
    """
    if len(raw) < width * height * 3 or width <= 0 or height <= 0:
        return FrameCoverage(None, None)
    active_rows: list[int] = []
    active_map: list[list[bool]] = []
    row_minimum = max(4, width // 12)
    for y in range(height):
        row_active = 0
        pixels = [False] * width
        offset = y * width * 3
        for x in range(width):
            pixel = offset + x * 3
            if max(raw[pixel], raw[pixel + 1], raw[pixel + 2]) > threshold:
                row_active += 1
                pixels[x] = True
        if row_active >= row_minimum:
            active_rows.append(y)
            active_map.append(pixels)

    # Keep only sustained rows. Text is generally a two- to five-row band at
    # this sampling resolution; real picture content occupies a larger span.
    minimum_band_rows = max(6, height // 12)
    bands: list[list[tuple[int, list[bool]]]] = []
    current: list[tuple[int, list[bool]]] = []
    for y, pixels in zip(active_rows, active_map):
        if current and y != current[-1][0] + 1:
            if len(current) >= minimum_band_rows:
                bands.append(current)
            current = []
        current.append((y, pixels))
    if len(current) >= minimum_band_rows:
        bands.append(current)

    if not bands:
        return FrameCoverage(None, None)
    body_band = max(bands, key=len)
    active_cols = [0] * width
    for _, pixels in body_band:
        for x, is_active in enumerate(pixels):
            active_cols[x] += int(is_active)
    col_minimum = max(2, len(body_band) // 4)
    active_columns = [x for x, count in enumerate(active_cols) if count >= col_minimum]
    if not active_columns:
        return FrameCoverage(None, None)
    return FrameCoverage(
        active_width_ratio=(active_columns[-1] - active_columns[0] + 1) / width,
        active_height_ratio=len(body_band) / height,
    )


def validate_output_metadata(
    *,
    width: int,
    height: int,
    sample_aspect_ratio: str,
    expected_resolution: tuple[int, int] | None,
) -> None:
    if width <= 0 or height <= 0:
        raise OutputQualityError("final output has invalid dimensions")
    if width % 2 or height % 2:
        raise OutputQualityError(f"final output dimensions must be even: {width}x{height}")
    if sample_aspect_ratio not in {"", "1:1", "1/1"}:
        raise OutputQualityError(f"final output must use square pixels (SAR 1:1), got {sample_aspect_ratio}")
    if expected_resolution and (width, height) != expected_resolution:
        expected = f"{expected_resolution[0]}x{expected_resolution[1]}"
        raise OutputQualityError(f"final output canvas mismatch: expected {expected}, got {width}x{height}")


async def validate_final_output(
    video_path: Path,
    *,
    expected_resolution: tuple[int, int] | None = None,
    source_resolution: tuple[int, int] | None = None,
) -> OutputQualityReport:
    """Probe final media and reject persistent miniature content on a large canvas."""
    # Delayed import prevents a cycle: ffmpeg_utils owns probing, while it may
    # use this module after an output is generated.
    from app.media.ffmpeg_utils import _ffmpeg_cmd, probe_video

    metadata = await probe_video(video_path)
    validate_output_metadata(
        width=metadata.width,
        height=metadata.height,
        sample_aspect_ratio=metadata.sample_aspect_ratio,
        expected_resolution=expected_resolution,
    )

    sample_width, sample_height = 160, 90
    duration = max(metadata.duration_sec, 0.1)
    sample_times = [duration * point for point in (0.15, 0.50, 0.85)]

    def extract_frame(at_sec: float) -> bytes:
        cmd = [
            _ffmpeg_cmd(), "-hide_banner", "-loglevel", "error", "-ss", f"{at_sec:.3f}",
            "-i", str(video_path), "-frames:v", "1",
            "-vf", f"scale={sample_width}:{sample_height}:flags=bilinear",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ]
        result = subprocess.run(
            cmd, capture_output=True, timeout=20, check=False, **hidden_process_kwargs()
        )
        return result.stdout if result.returncode == 0 else b""

    frames = await asyncio.gather(*(asyncio.to_thread(extract_frame, point) for point in sample_times))
    if any(len(frame) != sample_width * sample_height * 3 for frame in frames):
        raise OutputQualityError("final output contains unreadable video frames")
    coverages = [_frame_coverage(frame, sample_width, sample_height) for frame in frames]
    miniature_frames = sum(coverage.looks_like_miniature for coverage in coverages)
    narrow_canvas_frames = sum(coverage.looks_like_narrow_canvas for coverage in coverages)
    if miniature_frames >= 2:
        raise OutputQualityError(
            "final output contains a miniature picture inside a large canvas; render rejected"
        )
    # Only impose a fill rule when the source and requested delivery canvas
    # have the same aspect ratio.  A genuine portrait source delivered to a
    # landscape canvas may legitimately be pillarboxed; a landscape source
    # delivered as landscape may not silently become a narrow portrait strip.
    if (
        expected_resolution
        and source_resolution
        and source_resolution[0] * expected_resolution[1]
        == source_resolution[1] * expected_resolution[0]
        and narrow_canvas_frames >= 2
    ):
        raise OutputQualityError(
            "final output contains a narrow portrait canvas inside a matching landscape delivery; render rejected"
        )
    return OutputQualityReport(
        width=metadata.width,
        height=metadata.height,
        sample_aspect_ratio=metadata.sample_aspect_ratio or "1:1",
        expected_width=expected_resolution[0] if expected_resolution else None,
        expected_height=expected_resolution[1] if expected_resolution else None,
        miniature_frames=miniature_frames,
        narrow_canvas_frames=narrow_canvas_frames,
        sampled_frames=len(frames),
    )
