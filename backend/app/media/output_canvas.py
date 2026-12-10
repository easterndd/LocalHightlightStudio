"""Single source of truth for final-video canvas filters.

All delivery paths use this module when they must change a video's canvas.  In
particular, a source that already has the target aspect ratio is scaled directly
to the target canvas; it is never first reduced to an intermediate thumbnail.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OutputCanvas:
    """The final, displayable pixel canvas of an output video."""

    width: int
    height: int

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("output canvas dimensions must be positive")
        if self.width % 2 or self.height % 2:
            raise ValueError("output canvas dimensions must be even")

    @property
    def label(self) -> str:
        return f"{self.width}x{self.height}"


def has_same_aspect_ratio(
    source_width: int,
    source_height: int,
    target_width: int,
    target_height: int,
) -> bool:
    """Compare aspect ratios without float rounding errors."""
    if min(source_width, source_height, target_width, target_height) <= 0:
        return False
    return source_width * target_height == source_height * target_width


def build_output_canvas_filter(
    source_width: int,
    source_height: int,
    canvas: OutputCanvas,
) -> str:
    """Return the only allowed scale/pad chain for a final output canvas."""
    if min(source_width, source_height) <= 0:
        raise ValueError("source video dimensions must be positive")
    if has_same_aspect_ratio(source_width, source_height, canvas.width, canvas.height):
        # Direct scaling is intentional.  This is the critical guard against a
        # previous stage's 300px analysis thumbnail becoming a tiny final frame.
        return f"scale={canvas.width}:{canvas.height}:flags=lanczos,setsar=1"
    return (
        f"scale={canvas.width}:{canvas.height}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={canvas.width}:{canvas.height}:(ow-iw)/2:(oh-ih):color=black,setsar=1"
    )
