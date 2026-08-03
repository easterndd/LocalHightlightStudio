from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from app.core import build_info, license_policy


def test_development_source_automatically_skips_license(monkeypatch):
    monkeypatch.setattr(build_info, "BUILD_FLAVOR", "development")
    monkeypatch.setattr(license_policy.sys, "frozen", False, raising=False)
    assert license_policy.can_skip_license()


def test_frozen_development_build_does_not_skip_license(monkeypatch):
    monkeypatch.setattr(build_info, "BUILD_FLAVOR", "development")
    monkeypatch.setattr(license_policy.sys, "frozen", True, raising=False)
    assert not license_policy.can_skip_license()


def test_release_never_skips_license(monkeypatch):
    monkeypatch.setattr(build_info, "BUILD_FLAVOR", "release")
    monkeypatch.setenv("LICENSE_DEV_SKIP", "on")
    monkeypatch.setenv("LOCALHIGHLIGHTSTUDIO_BUILD_FLAVOR", "release")
    assert not license_policy.can_skip_license()
    assert license_policy.enforcement() == "required"
    assert license_policy.runtime_build_consistent()
