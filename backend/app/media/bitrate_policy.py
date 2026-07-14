"""Small bitrate policy used by migrated watermark and tail helpers."""

from __future__ import annotations

from dataclasses import dataclass
from contextvars import ContextVar


@dataclass(frozen=True)
class BitrateProfile:
    target_kbps: int
    max_kbps: int


_active_profile: ContextVar[BitrateProfile | None] = ContextVar(
    "active_bitrate_profile", default=None
)


def set_active_bitrate_profile(target_kbps: int, max_kbps: int, min_kbps: int = 800) -> BitrateProfile:
    floor = max(800, int(min_kbps or 800))
    target = max(floor, int(target_kbps or 4000))
    maximum = max(target, int(max_kbps or 5400))
    profile = BitrateProfile(target_kbps=target, max_kbps=maximum)
    _active_profile.set(profile)
    return profile


def get_active_bitrate_profile() -> BitrateProfile | None:
    return _active_profile.get()


def choose_bitrate_profile(source_kbps: int, width: int, height: int) -> BitrateProfile:
    active = get_active_bitrate_profile()
    if active is not None:
        return active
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
