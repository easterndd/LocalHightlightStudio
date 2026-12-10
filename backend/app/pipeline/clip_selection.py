"""Dialogue boundaries and overlap for final, rather than candidate, clips."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from app.pipeline.types import AsrSegment


@dataclass(frozen=True)
class DeliveryWindow:
    start: float
    end: float
    final_duration: float
    status: str
    reason: str
    ending_episode: int | None
    continues_into_source_tail: bool = False


class DialogueBoundaries:
    """Index time ranges that should be kept together at an edit point."""

    def __init__(self, segments: list[AsrSegment]):
        ranges = []
        for segment in segments:
            if not segment.usable_for_highlight:
                continue
            words = [word for word in segment.words if word.confidence >= 0.45]
            if words:
                ranges.append((min(word.start for word in words), max(word.end for word in words)))
            elif segment.end > segment.start:
                ranges.append((segment.start, segment.end))

        self.ranges: list[tuple[float, float]] = []
        for start, end in sorted(ranges):
            start, end = max(0.0, start - 0.15), end + 0.15
            if self.ranges and start <= self.ranges[-1][1] + 0.18:
                previous_start, previous_end = self.ranges[-1]
                self.ranges[-1] = (previous_start, max(previous_end, end))
            else:
                self.ranges.append((start, end))
        self.starts = [start for start, _ in self.ranges]

    def cut_speech(self, point: float) -> tuple[float, float] | None:
        index = bisect_right(self.starts, point) - 1
        if index >= 0:
            start, end = self.ranges[index]
            if start < point < end:
                return start, end
        return None

    def align_start(self, point: float, minimum: float) -> float:
        span = self.cut_speech(point)
        if span and point - 8.0 <= span[0] and minimum <= span[0]:
            return span[0]
        return point

    def align_end(self, point: float, minimum: float, maximum: float) -> float:
        span = self.cut_speech(point)
        if not span:
            return point
        for boundary in (span[1], span[0]):
            if minimum <= boundary <= maximum and abs(boundary - point) <= 8.0:
                return boundary
        return point


def overlap_with_rendered(
    start: float, end: float, rendered: list[tuple[float, float]],
) -> tuple[float, float]:
    """Return max shorter-clip overlap and seconds of new source coverage."""
    duration = max(end - start, 0.001)
    overlap_ratio = 0.0
    covered = 0.0
    covered_end = start
    for earlier_start, earlier_end in sorted(rendered):
        left, right = max(start, earlier_start), min(end, earlier_end)
        if right <= left:
            continue
        overlap_ratio = max(overlap_ratio, (right - left) / min(duration, earlier_end - earlier_start))
        covered += max(0.0, right - max(covered_end, left))
        covered_end = max(covered_end, right)
    return overlap_ratio, max(0.0, duration - covered)
