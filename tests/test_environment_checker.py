from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
if str(DESKTOP) not in sys.path:
    sys.path.insert(0, str(DESKTOP))

from core.environment_checker import EnvironmentChecker


def test_environment_checker_checks_backend_bundled_ffmpeg_location():
    candidates = {
        str(Path(value).resolve()).lower()
        for value in EnvironmentChecker._ffmpeg_candidates()
        if value != "ffmpeg"
    }
    expected = str((ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe").resolve()).lower()

    assert expected in candidates

