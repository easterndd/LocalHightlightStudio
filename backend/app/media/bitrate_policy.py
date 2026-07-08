"""Small bitrate policy used by migrated watermark and tail helpers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BitrateProfile:
    target_kbps: int
    max_kbps: int


def choose_bitrate_profile(source_kbps: int, width: int, height: int) -> BitrateProfile:
    pixels = max(1, int(width or 0) * int(height or 0))
    if pixels >= 1920 * 1080:
        floor, ceiling = 5000, 12000
    elif pixels >= 1280 * 720:
        floor, ceiling = 3000, 8000
    else:
        floor, ceiling = 1800, 5000

    source = max(0, int(source_kbps or 0))
    target = source if source else floor
    target = max(floor, min(target, ceiling))
    return BitrateProfile(target_kbps=target, max_kbps=max(target, int(target * 1.35)))
