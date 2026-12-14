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
import prepare_github_update  # noqa: E402
import updater as updater_module  # noqa: E402
from release_common import safe_extract_zip, sha256_file, write_release_manifest  # noqa: E402
from update_launcher import apply_bundle, load_update_bundle, validate_installed_version  # noqa: E402
from updater import apply_update  # noqa: E402
from core.update_manager import available_updates  # noqa: E402
from core import update_manager  # noqa: E402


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


def test_oversized_installer_is_not_published(tmp_path, monkeypatch):
    build = tmp_path / "build"
    dist = tmp_path / "dist"
    monkeypatch.setattr(build_release, "BUILD", build)
    monkeypatch.setattr(build_release, "DIST", dist)
    monkeypatch.setattr(build_release, "SETUP_ICON", _file(tmp_path / "setup.ico"))
    monkeypatch.setattr(build_release, "verify_release", lambda *args: None)
    monkeypatch.setattr(build_release, "find_iscc", lambda: tmp_path / "ISCC.exe")
    monkeypatch.setattr(
        build_release, "load_metadata", lambda: {**METADATA, "max_offline_installer_bytes": 3},
    )
    installer = "LocalHighlightStudio-offline-Setup-1.2.3-windows-x64.exe"
    monkeypatch.setattr(
        build_release, "run", lambda args: _file(build / "installer" / "offline" / installer, b"1234"),
    )
    with pytest.raises(ValueError, match="above the 3-byte limit"):
        build_release.build_installer("offline")
    assert not (dist / installer).exists()


def test_universal_installer_includes_verified_amd_payload(tmp_path, monkeypatch):
    build = tmp_path / "build"
    dist = tmp_path / "dist"
    archive = tmp_path / "amd-runtime.zip"
    with zipfile.ZipFile(archive, "w") as component:
        component.writestr("amd-asr/ctranslate2/ctranslate2.dll", b"HIP")
    metadata = {
        **METADATA,
        "max_offline_installer_bytes": 3,
        "amd_asr_archive": {"bytes": archive.stat().st_size, "sha256": sha256_file(archive)},
    }
    monkeypatch.setattr(build_release, "BUILD", build)
    monkeypatch.setattr(build_release, "DIST", dist)
    monkeypatch.setattr(build_release, "SETUP_ICON", _file(tmp_path / "setup.ico"))
    monkeypatch.setattr(build_release, "verify_release", lambda *args: None)
    monkeypatch.setattr(build_release, "find_iscc", lambda: tmp_path / "ISCC.exe")
    monkeypatch.setattr(build_release, "load_metadata", lambda: metadata)
    work = build / "installer" / "offline-universal"
    filename = "LocalHighlightStudio-offline-universal-Setup-1.2.3-windows-x64.exe"
    slim = _file(dist / "LocalHighlightStudio-offline-Setup-1.2.3-windows-x64.exe", b"old")

    def compile_installer(args):
        assert "/DReleaseChannel=offline-universal" in args
        assert f"/DAmdAsrDir={work / 'amd-asr'}" in args
        assert (work / "amd-asr/ctranslate2/ctranslate2.dll").read_bytes() == b"HIP"
        _file(work / filename, b"both")

    monkeypatch.setattr(build_release, "run", compile_installer)
    assert build_release.build_installer("offline", amd_asr_archive=archive) == dist / filename
    assert slim.read_bytes() == b"old"
    archive.write_bytes(b"wrong archive")
    with pytest.raises(ValueError, match="does not match release metadata"):
        build_release.build_installer("offline", amd_asr_archive=archive)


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


def test_release_uses_verified_int8_weights_and_keeps_other_models(tmp_path, monkeypatch):
    source = tmp_path / "source"
    _file(source / "faster-whisper-turbo" / "model.bin", b"old-fp16")
    _file(source / "iic" / "SenseVoiceSmall" / "model.pt", b"fallback")
    cache = tmp_path / "verified"
    model = _file(cache / "model.bin", b"int8")
    artifact = {"files": {"model.bin": [4, sha256_file(model)]}}
    monkeypatch.setenv("LHS_WHISPER_TURBO_INT8_DIR", str(cache))

    target = tmp_path / "release"
    build_release.copy_release_models(source, target, artifact)
    assert (target / "faster-whisper-turbo" / "model.bin").read_bytes() == b"int8"
    assert (target / "iic" / "SenseVoiceSmall" / "model.pt").read_bytes() == b"fallback"
    assert (source / "faster-whisper-turbo" / "model.bin").read_bytes() == b"old-fp16"

    model.write_bytes(b"oops")
    with pytest.raises(ValueError, match="does not match release metadata"):
        build_release.copy_release_models(source, tmp_path / "rejected", artifact)


def test_cublas_bundle_selects_only_declared_runtime_files(tmp_path, monkeypatch):
    wheel = tmp_path / "nvidia.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("nvidia/cublas/bin/cublas64_12.dll", b"runtime")
        archive.writestr("nvidia/cublas/bin/nvblas64_12.dll", b"unused")
        archive.writestr("nvidia.dist-info/License.txt", b"notice")
    monkeypatch.setenv("LHS_NVIDIA_CUBLAS_WHEEL", str(wheel))
    artifact = {
        "url": "https://example.invalid/nvidia.whl", "bytes": wheel.stat().st_size, "sha256": sha256_file(wheel),
        "members": {
            "nvidia/cublas/bin/cublas64_12.dll": "bin/cublas64_12.dll",
            "nvidia.dist-info/License.txt": "License.txt",
        },
    }

    target = tmp_path / "cuda"
    build_release.copy_nvidia_cublas(target, artifact)
    assert (target / "bin" / "cublas64_12.dll").read_bytes() == b"runtime"
    assert (target / "License.txt").read_bytes() == b"notice"
    assert not (target / "bin" / "nvblas64_12.dll").exists()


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
    executable = install / "LocalHighlightStudio.exe"
    original = executable.read_bytes()

    def before_install():
        assert executable.read_bytes() == original
        assert json.loads((install / "manifest.json").read_bytes())["product_version"] == "1.2.3"

    updater_module.apply_updates(
        [(package, sha256_file(package))],
        install,
        progress_callback=lambda percent, status, detail: progress_events.append(
            (percent, status, detail)
        ),
        before_install=before_install,
    )

    assert (install / "LocalHighlightStudio.exe").read_bytes() == replacement
    local = json.loads((install / "manifest.json").read_text(encoding="utf-8"))
    assert local["product_version"] == "1.2.4"
    assert local["components"]["desktop"]["version"] == "1.2.4"
    assert progress_events[-1][0] == 100
    assert progress_events[-1][1] == "更新完成"
    assert [item[0] for item in progress_events] == sorted(item[0] for item in progress_events)
    assert any(item[1] == "正在安装 desktop" for item in progress_events)


@pytest.mark.parametrize("failure_after_exit", [False, True])
def test_online_updater_reopens_original_only_after_desktop_has_exited(
    tmp_path, monkeypatch, failure_after_exit,
):
    handoff = tmp_path / "handoff"
    handoff.mkdir()
    moved = []
    reported = []

    def fake_apply(_packages, install_dir, *, before_install):
        if not failure_after_exit:
            raise ValueError("package rejected")
        before_install()
        raise PermissionError("file is locked")

    monkeypatch.setattr(updater_module, "apply_updates", fake_apply)
    monkeypatch.setattr(updater_module, "_confirm_handoff", lambda _install, path: (path / "proceed").touch())
    monkeypatch.setattr(updater_module, "wait_for_pid", lambda pid: moved.append(pid))
    monkeypatch.setattr(updater_module, "restart_application", moved.append)
    monkeypatch.setattr(updater_module, "_report_update_error", lambda error, **kw: reported.append((error, kw)))
    assert updater_module.main([
        "--install-dir", str(tmp_path), "--package", str(tmp_path / "patch.zip"),
        "--wait-pid", "123", "--handoff-dir", str(handoff), "--restart",
    ]) == 1
    if failure_after_exit:
        assert moved == [123, tmp_path]
        assert reported[0][1]["show_dialog"]
    else:
        assert moved == []
        assert not reported[0][1]["show_dialog"]
        assert (handoff / "error.txt").read_text(encoding="utf-8") == "package rejected"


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


def test_signed_delta_rejects_tampering_and_only_replaces_changed_files(monkeypatch, tmp_path):
    from io import BytesIO
    from urllib.error import URLError
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    install = _release(tmp_path / "install", models=True)
    release = _release(tmp_path / "release", models=True)
    _file(release / "LocalHighlightStudio.exe", b"replacement executable")
    target_meta = {**METADATA, "product_version": "1.2.4",
                   "components": {**METADATA["components"], "desktop": "1.2.4"}}
    write_release_manifest(release, target_meta, channel="offline")
    base = install / "manifest.json"
    baseline = json.loads(base.read_bytes())
    monkeypatch.setattr(build_release, "DIST", tmp_path / "dist")
    monkeypatch.setenv("LOCALHIGHLIGHTSTUDIO_USER_DIR", str(tmp_path / "user-data"))
    key = Ed25519PrivateKey.generate()
    public_key = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    output = tmp_path / "publish"
    prepare_github_update.prepare(release, [base], "example/releases", output, key)
    envelope = (output / "release-feed.json").read_bytes()
    package, = output.glob("*.zip")
    with zipfile.ZipFile(package) as archive:
        assert archive.namelist() == ["update-manifest.json", "payload/LocalHighlightStudio.exe"]

    class Response(BytesIO):
        def geturl(self):
            return "https://github.com/example/releases/releases/latest/download/release-feed.json"

    monkeypatch.setattr(update_manager, "_update_trust", lambda: {"public_key": public_key})
    monkeypatch.setattr(update_manager.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(update_manager.urllib.request, "urlopen", lambda *args, **kwargs: Response(envelope))
    feed = update_manager.fetch_update_feed("https://github.com/example/releases/feed")
    [change] = update_manager.available_updates(baseline, feed)
    assert change.sha256 == sha256_file(package)
    destination = tmp_path / "user-data" / "updates" / "downloads" / package.name

    def offline(*_args, **_kwargs):
        raise URLError("offline")

    monkeypatch.setattr(update_manager.urllib.request, "urlopen", offline)
    with pytest.raises(URLError, match="offline"):
        update_manager.download_update("https://github.com/example/releases/feed", change)
    assert not destination.exists() and not destination.with_suffix(".zip.part").exists()
    package_data = package.read_bytes()
    bad_package = bytes([package_data[0] ^ 1]) + package_data[1:]
    monkeypatch.setattr(update_manager.urllib.request, "urlopen", lambda *a, **k: Response(bad_package))
    with pytest.raises(ValueError, match="SHA256"):
        update_manager.download_update("https://github.com/example/releases/feed", change)
    assert not destination.exists() and not destination.with_suffix(".zip.part").exists()
    attempts = iter((URLError("transient TLS interruption"), Response(package_data)))

    def interrupted_once(*_args, **_kwargs):
        response = next(attempts)
        if isinstance(response, URLError):
            raise response
        return response

    monkeypatch.setattr(update_manager.urllib.request, "urlopen", interrupted_once)
    assert update_manager.download_update("https://github.com/example/releases/feed", change) == destination
    monkeypatch.setattr(update_manager.urllib.request, "urlopen", offline)
    assert update_manager.download_update("https://github.com/example/releases/feed", change) == destination
    unchanged = install / "_internal" / "desktop-runtime.dll"
    _file(unchanged, b"corrupted baseline")
    with pytest.raises(ValueError, match="baseline verification failed"):
        apply_update(package, install, change.sha256)
    _file(unchanged, b"test")
    old_mtime = unchanged.stat().st_mtime_ns
    prior_executable = (install / "LocalHighlightStudio.exe").read_bytes()
    original_replace = updater_module.os.replace

    def block_manifest_write(source, target):
        if Path(target) == base:
            raise PermissionError("simulated write failure")
        return original_replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(updater_module.os, "replace", block_manifest_write)
        with pytest.raises(PermissionError, match="simulated write failure"):
            apply_update(package, install, change.sha256)
    assert (install / "LocalHighlightStudio.exe").read_bytes() == prior_executable
    assert json.loads(base.read_bytes()) == baseline
    apply_update(package, install, change.sha256)
    assert unchanged.stat().st_mtime_ns == old_mtime
    assert (install / "models" / "yolo" / "yolov8n.pt").read_bytes() == b"model"
    manifest = json.loads(base.read_bytes())
    assert manifest["components"]["desktop"]["file_count"] == 2
    assert manifest["product_version"] == "1.2.4"
    assert update_manager.available_updates(manifest, feed) == []
    tampered = json.loads(envelope)
    tampered["payload"] = "e30="
    monkeypatch.setattr(update_manager.urllib.request, "urlopen",
                        lambda *_args, **_kwargs: Response(json.dumps(tampered).encode()))
    with pytest.raises(ValueError, match="签名无效"):
        update_manager.fetch_update_feed("https://github.com/example/releases/feed")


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
    version_info = dict(
        line.split("=", 1)
        for line in version_text.splitlines()
        if "=" in line
    )

    assert metadata["product_version"] == version_info["version"]
    assert metadata["components"]["desktop"] == metadata["product_version"]
    assert metadata["components"]["sidecar"] == metadata["product_version"]
    assert metadata["minimum_upgrade_version"] == "1.0.0"
    assert f"version={metadata['product_version']}" in version_text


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
