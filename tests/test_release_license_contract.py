from __future__ import annotations

import pytest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import build_release


def test_release_license_contract_is_closed():
    build_release.verify_license_contract("release")


def test_non_release_contract_is_rejected():
    with pytest.raises(ValueError):
        build_release.verify_license_contract("development")
