"""Compatibility helpers for migrated watermark encoding."""

from __future__ import annotations


def build_force_keyframes(start_times=None, end_times=None) -> str:
    values: list[float] = []
    for seq in (start_times or [], end_times or []):
        try:
            values.append(float(seq))
        except (TypeError, ValueError):
            continue
    values = sorted({round(v, 3) for v in values if v >= 0})
    return ",".join(f"{v:.3f}" for v in values)
