"""Tests for release assembly contracts without running PyInstaller."""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
DESKTOP = ROOT / "desktop"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
if str(DESKTOP) not in sys.path:
    sys.path.insert(0, str(DESKTOP))

import build_release  # noqa: E402
import updater as updater_module  # noqa: E402
from release_common import safe_extract_zip, sha256_file, write_release_manifest  # noqa: E402
from update_launcher import apply_bundle, load_update_bundle, validate_installed_version  # noqa: E402
from updater import apply_update  # noqa: E402
from core.update_manager import available_updates  # noqa: E402


METADATA = {
    "product": "LocalHighlightStudio",
    "product_version": "1.2.3",
    "build_number": 7,
    "protocol_version": 2,
    "minimum_upgrade_version": "1.0.0",
    "components": {
        "desktop": "1.2.3",
        "sidecar": "1.2.1",
        "updater": "1.0.0",
        "ffmpeg": "8.1.0",
        "models": "1.0.0",
    },
}


def _file(path: Path, content: bytes = b"test") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _release(root: Path, *, models: bool = False) -> Path:
    _file(root / "LocalHighlightStudio.exe", b"desktop")
    _file(root / "_internal" / "desktop-runtime.dll")
    _file(root / "sidecar" / "ai-clipper-sidecar.exe", b"sidecar")
    _file(root / "ffmpeg" / "bin" / "ffmpeg.exe")
    _file(root / "ffmpeg" / "bin" / "ffprobe.exe")
    _file(root / "updater.exe", b"updater")
    if models:
        _file(root / "models" / "yolo" / "yolov8n.pt", b"model")
    write_release_manifest(root, METADATA, channel="offline" if models else "standard")
    return root


def test_manifest_contains_versioned_components_and_file_hashes(tmp_path):
    release = _release(tmp_path / "release", models=True)
    manifest = json.loads((release / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["format"] == 2
    assert manifest["product_version"] == "1.2.3"
    assert manifest["protocol_version"] == 2
    assert manifest["components"]["desktop"]["version"] == "1.2.3"
    desktop_file = manifest["components"]["desktop"]["files"][0]
    assert len(desktop_file["sha256"]) == 64
    assert manifest["components"]["models"]["bytes"] == 5


def test_release_verifier_enforces_channel_and_dependency_boundary(tmp_path):
    standard = _release(tmp_path / "standard")
    build_release.verify_release(standard, "standard")

    _file(standard / "_internal" / "torch" / "lib" / "torch_cpu.dll")
    with pytest.raises(RuntimeError, match="desktop contains backend dependency torch"):
        build_release.verify_release(standard, "standard")


def test_release_verifier_rejects_secrets_and_user_config(tmp_path):
    release = _release(tmp_path / "release")
    _file(release / ".env", b"DEEPSEEK_API_KEY=secret")
    _file(release / "config.json", b"{}")

    with pytest.raises(RuntimeError) as exc:
        build_release.verify_release(release, "standard")

    assert "sensitive file: .env" in str(exc.value)
    assert "user config must not be stored" in str(exc.value)


def test_release_verifier_allows_manifest_managed_runtime_env(tmp_path):
    release = _release(tmp_path / "release")
    _file(release / ".env", b"DEEPSEEK_API_KEY=placeholder")
    metadata = dict(METADATA)
    metadata["bundle_env_file"] = True
    metadata["components"] = {**METADATA["components"], "runtime_env": "1.2.3"}
    manifest = write_release_manifest(release, metadata, channel="standard")

    build_release.verify_release(release, "standard")

    assert manifest["bundled_env"] is True
    assert manifest["components"]["runtime_env"]["file_count"] == 1


def test_safe_extract_rejects_parent_traversal(tmp_path):
    archive_path = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("../outside.txt", "bad")

    with zipfile.ZipFile(archive_path) as archive, pytest.raises(ValueError, match="unsafe archive member"):
        safe_extract_zip(archive, tmp_path / "target")


def test_updater_applies_and_verifies_component_package(monkeypatch, tmp_path):
    install = _release(tmp_path / "install")
    monkeypatch.setenv("LOCALHIGHLIGHTSTUDIO_USER_DIR", str(tmp_path / "user-data"))
    replacement = b"new desktop executable"
    record = {
        "path": "LocalHighlightStudio.exe",
        "bytes": len(replacement),
        "sha256": __import__("hashlib").sha256(replacement).hexdigest(),
    }
    update_manifest = {
        "format": 1,
        "product": "LocalHighlightStudio",
        "product_version": "1.2.4",
        "protocol_version": 2,
        "component": "desktop",
        "from_version": "1.2.3",
        "component_version": "1.2.4",
        "component_sha256": "aggregate",
        "files": [record],
        "remove": [],
    }
    package = tmp_path / "desktop-update.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("update-manifest.json", json.dumps(update_manifest))
        archive.writestr("payload/LocalHighlightStudio.exe", replacement)

    progress_events: list[tuple[int, str, str]] = []
    apply_update(
        package,
        install,
        sha256_file(package),
        progress_callback=lambda percent, status, detail: progress_events.append(
            (percent, status, detail)
        ),
    )

    assert (install / "LocalHighlightStudio.exe").read_bytes() == replacement
    local = json.loads((install / "manifest.json").read_text(encoding="utf-8"))
    assert local["product_version"] == "1.2.4"
    assert local["components"]["desktop"]["version"] == "1.2.4"
    assert progress_events[-1][0] == 100
    assert progress_events[-1][1] == "更新完成"
    assert [item[0] for item in progress_events] == sorted(item[0] for item in progress_events)
    assert any(item[1] == "正在安装 desktop" for item in progress_events)


def test_stop_sidecar_hides_windows_console(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows-only process flag")
    captured = {}

    def fake_run(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs

    monkeypatch.setattr(updater_module.subprocess, "run", fake_run)

    updater_module.stop_sidecar()

    assert captured["kwargs"]["creationflags"] == getattr(
        updater_module.subprocess,
        "CREATE_NO_WINDOW",
        0,
    )


def test_component_package_records_removed_files_and_feed(monkeypatch, tmp_path):
    release = _release(tmp_path / "release")
    base = json.loads((release / "manifest.json").read_text(encoding="utf-8"))
    base["components"]["desktop"]["version"] = "1.2.2"
    base["components"]["desktop"]["files"].append({
        "path": "_internal/obsolete.dll",
        "bytes": 10,
        "sha256": "0" * 64,
    })
    base_path = tmp_path / "old-manifest.json"
    base_path.write_text(json.dumps(base), encoding="utf-8")
    monkeypatch.setattr(build_release, "DIST", tmp_path / "dist")

    package = build_release.create_update_package("desktop", release, base_path)

    with zipfile.ZipFile(package) as archive:
        update = json.loads(archive.read("update-manifest.json"))
    assert update["from_version"] == "1.2.2"
    assert update["remove"] == ["_internal/obsolete.dll"]
    feed = json.loads((package.parent / "release-feed.json").read_text(encoding="utf-8"))
    assert feed["components"]["desktop"]["sha256"] == sha256_file(package)
    assert feed["components"]["desktop"]["packages"][-1]["from_version"] == "1.2.2"


def test_update_feed_selects_package_for_installed_component_version():
    local = {
        "protocol_version": 1,
        "components": {
            "desktop": {"version": "1.0.0"},
            "sidecar": {"version": "1.0.0"},
        },
    }
    feed = {
        "format": 1,
        "product": "LocalHighlightStudio",
        "protocol_version": 1,
        "components": {
            "desktop": {
                "packages": [
                    {"version": "1.0.1", "from_version": "0.9.0", "url": "desktop-older.zip", "bytes": 10, "sha256": "a" * 64},
                    {"version": "1.0.1", "from_version": "1.0.0", "url": "desktop-current.zip", "bytes": 11, "sha256": "b" * 64},
                ]
            },
            "sidecar": {
                "version": "1.0.1",
                "from_version": "1.0.0",
                "url": "sidecar-current.zip",
                "bytes": 12,
                "sha256": "c" * 64,
            },
        },
    }

    updates = available_updates(local, feed)

    assert [(item.component, item.url, item.from_version, item.version) for item in updates] == [
        ("desktop", "desktop-current.zip", "1.0.0", "1.0.1"),
        ("sidecar", "sidecar-current.zip", "1.0.0", "1.0.1"),
    ]


def test_one_click_bundle_contains_launcher_and_validates_source_install(monkeypatch, tmp_path):
    release = _release(tmp_path / "target")
    target_manifest = json.loads((release / "manifest.json").read_text(encoding="utf-8"))
    target_manifest["product_version"] = "1.0.1"
    target_manifest["components"]["desktop"]["version"] = "1.0.1"
    target_manifest["components"]["sidecar"]["version"] = "1.0.1"
    target_manifest["components"]["updater"]["version"] = "1.0.1"
    (release / "manifest.json").write_text(json.dumps(target_manifest), encoding="utf-8")

    base = json.loads(json.dumps(target_manifest))
    base["product_version"] = "1.0.0"
    base["components"]["desktop"]["version"] = "1.0.0"
    base["components"]["sidecar"]["version"] = "1.0.0"
    base["components"]["updater"]["version"] = "1.0.0"
    base_path = tmp_path / "1.0.0-manifest.json"
    base_path.write_text(json.dumps(base), encoding="utf-8")
    launcher = _file(tmp_path / "LocalHighlightStudio-Update.exe", b"launcher")
    monkeypatch.setattr(build_release, "DIST", tmp_path / "dist")

    output = build_release.create_update_bundle(
        ("desktop", "sidecar", "updater"),
        release,
        base_path,
        launcher,
    )

    extracted = tmp_path / "bundle"
    with zipfile.ZipFile(output) as archive:
        archive.extractall(extracted)
        assert "LocalHighlightStudio-Update.exe" in archive.namelist()
        assert "update-bundle.json" in archive.namelist()
    plan = load_update_bundle(extracted)
    install = _release(tmp_path / "install")
    installed_manifest = json.loads((install / "manifest.json").read_text(encoding="utf-8"))
    installed_manifest["product_version"] = "1.0.0"
    installed_manifest["components"]["desktop"]["version"] = "1.0.0"
    installed_manifest["components"]["sidecar"]["version"] = "1.0.0"
    installed_manifest["components"]["updater"]["version"] = "1.0.0"
    (install / "manifest.json").write_text(json.dumps(installed_manifest), encoding="utf-8")

    validate_installed_version(install, plan)
    monkeypatch.setenv("LOCALHIGHLIGHTSTUDIO_USER_DIR", str(tmp_path / "user-data"))
    apply_bundle(install, plan, restart=False)
    updated_manifest = json.loads((install / "manifest.json").read_text(encoding="utf-8"))

    assert plan.target_version == "1.0.1"
    assert plan.accepted_product_versions == ("1.0.0",)
    assert len(plan.packages) == 3
    assert updated_manifest["product_version"] == "1.0.1"
    assert updated_manifest["components"]["desktop"]["version"] == "1.0.1"
    assert updated_manifest["components"]["sidecar"]["version"] == "1.0.1"
    assert updated_manifest["components"]["updater"]["version"] == "1.0.1"


def test_release_metadata_uses_current_product_version():
    metadata = json.loads((ROOT / "packaging" / "release.json").read_text(encoding="utf-8"))
    version_text = (ROOT / "desktop" / "version_info.txt").read_text(encoding="utf-8")

    assert metadata["product_version"] == "1.0.2"
    assert metadata["components"]["desktop"] == "1.0.2"
    assert metadata["components"]["sidecar"] == "1.0.2"
    assert metadata["minimum_upgrade_version"] == "1.0.0"
    assert "version=1.0.2" in version_text


def test_dist_checksum_file_is_updated_atomically_and_drops_missing_entries(monkeypatch, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    first = _file(dist / "first.zip", b"first")
    second = _file(dist / "second.exe", b"second")
    monkeypatch.setattr(build_release, "DIST", dist)

    checksum_file = build_release.update_dist_checksum(first)
    build_release.update_dist_checksum(second)

    entries = checksum_file.read_text(encoding="ascii").splitlines()
    assert entries == [
        f"{sha256_file(first).upper()}  first.zip",
        f"{sha256_file(second).upper()}  second.exe",
    ]
    assert not checksum_file.with_suffix(".txt.tmp").exists()

    first.unlink()
    second.write_bytes(b"second version")
    build_release.update_dist_checksum(second)

    assert checksum_file.read_text(encoding="ascii") == (
        f"{sha256_file(second).upper()}  second.exe\n"
    )


def test_portable_archive_is_validated_before_publish(monkeypatch, tmp_path):
    release = _release(tmp_path / "staging")
    dist = tmp_path / "dist"
    monkeypatch.setattr(build_release, "DIST", dist)
    monkeypatch.setattr(build_release, "staging_release", lambda _channel: release)

    output = build_release.create_archive("standard")

    with zipfile.ZipFile(output) as archive:
        assert archive.testzip() is None
        assert "LocalHighlightStudio/LocalHighlightStudio.exe" in archive.namelist()
    assert not output.with_suffix(output.suffix + ".tmp").exists()
    assert output.name in (dist / "SHA256SUMS.txt").read_text(encoding="ascii")


def test_directory_publish_replaces_target_only_after_verification(monkeypatch, tmp_path):
    release = _release(tmp_path / "staging")
    dist = tmp_path / "dist"
    old_target = dist / "LocalHighlightStudio-Standard"
    _file(old_target / "old.txt", b"old release")
    monkeypatch.setattr(build_release, "DIST", dist)
    monkeypatch.setattr(build_release, "staging_release", lambda _channel: release)

    target = build_release.publish_directory("standard")

    assert (target / "LocalHighlightStudio.exe").read_bytes() == b"desktop"
    assert not (target / "old.txt").exists()
    assert not (dist / ".LocalHighlightStudio-Standard.publishing").exists()
