"""License-enforcement policy; kept separate from user configuration."""
from __future__ import annotations

import os
import sys

from app.core import build_info


def can_skip_license() -> bool:
    """Source checkouts never require a customer license.

    The bypass is deliberately tied to both the development build marker and
    the absence of PyInstaller's ``sys.frozen`` marker. Environment variables
    cannot make a distributed executable bypass licensing.
    """
    return (
        build_info.BUILD_FLAVOR == "development"
        and not getattr(sys, "frozen", False)
    )


def enforcement() -> str:
    return "required" if build_info.BUILD_FLAVOR == "release" else "development"


def runtime_build_consistent() -> bool:
    """The desktop controller pins a frozen release sidecar to release mode."""
    if build_info.BUILD_FLAVOR != "release":
        return True
    return os.getenv("LOCALHIGHLIGHTSTUDIO_BUILD_FLAVOR", "").strip() == "release"
