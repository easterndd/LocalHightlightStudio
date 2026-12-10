"""Componentized Windows release builder for LocalHighlightStudio.

Running without a command keeps the historical behavior: build and publish a
complete offline directory. Individual commands support fast iteration without
rebuilding unchanged components.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from release_common import (
    COMPONENT_ROOTS,
    iter_files,
    safe_extract_zip,
    sha256_file,
    verify_file_records,
    write_release_manifest,
)


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
PACKAGING = ROOT / "packaging"
BUILD = ROOT / "build"
DIST = ROOT / "dist"
PYINSTALLER_DIST = BUILD / "pyinstaller_dist"
DESKTOP_OUT = PYINSTALLER_DIST / "desktop"
SIDECAR_OUT = PYINSTALLER_DIST / "sidecar"
UPDATER_OUT = PYINSTALLER_DIST / "updater"
UPDATE_LAUNCHER_OUT = PYINSTALLER_DIST / "update_launcher"
BUILD_ENVS = ROOT / ".build_envs"
STAGING = BUILD / "staging"
METADATA_FILE = PACKAGING / "release.json"
MAIN_ICON = ROOT / "desktop" / "assets" / "icons" / "LocalHighlightStudio.ico"
SETUP_ICON = ROOT / "desktop" / "assets" / "icons" / "LocalHighlightStudio-Setup.ico"
UPDATER_ICON = ROOT / "desktop" / "assets" / "icons" / "LocalHighlightStudio-Updater.ico"

SENSITIVE_NAMES = {
    ".env", ".env.local", ".env.production", "secrets.json", "credentials.json",
}
FORBIDDEN_SUFFIXES = {".log", ".db", ".sqlite", ".sqlite3", ".pyc", ".pyo", ".p8"}
DESKTOP_FORBIDDEN_PARTS = {
    "torch", "torchvision", "torchaudio", "cv2", "scipy", "onnxruntime",
    "ultralytics", "funasr", "modelscope", "open_clip", "chromadb", "llvmlite",
}


def log(message: str) -> None:
    print(f"[release] {message}", flush=True)


def run(command: list[str], cwd: Path = ROOT, *, env: dict[str, str] | None = None) -> None:
    log(" ".join(command))
    subprocess.run(command, cwd=cwd, check=True, env=env)


def replace_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)


def copy_tree(source: Path, target: Path, *, ignore=None) -> None:
    if not source.is_dir():
        raise FileNotFoundError(f"required release asset is missing: {source}")
    shutil.copytree(source, target, dirs_exist_ok=True, ignore=ignore)


def load_metadata() -> dict:
    if not METADATA_FILE.is_file():
        raise FileNotFoundError(f"release metadata is missing: {METADATA_FILE}")
    metadata = json.loads(METADATA_FILE.read_text(encoding="utf-8"))
    if not metadata.get("product_version"):
        raise ValueError("packaging/release.json must define product_version")
    return metadata


def venv_python(component: str) -> Path:
    return BUILD_ENVS / component / "Scripts" / "python.exe"


def inspect_build_env(component: str) -> tuple[bool, str]:
    """Return whether a component venv is usable with the active build Python."""
    python = venv_python(component)
    if not python.is_file():
        return False, f"environment Python is missing: {python}"
    probe = (
        "import json,sys;"
        "print(json.dumps({'base':sys._base_executable,"
        "'version':list(sys.version_info[:2])}))"
    )
    try:
        completed = subprocess.run(
            [str(python), "-c", probe],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        details = json.loads(completed.stdout.strip())
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        return False, f"environment Python cannot run: {exc}"

    expected_version = list(sys.version_info[:2])
    if details.get("version") != expected_version:
        return False, (
            f"Python version mismatch: environment={details.get('version')}, "
            f"builder={expected_version}"
        )

    environment_base = os.path.normcase(os.path.abspath(str(details.get("base", ""))))
    active_base = os.path.normcase(os.path.abspath(sys.executable))
    if environment_base != active_base:
        return False, (
            f"base interpreter mismatch: environment={details.get('base')}, "
            f"builder={sys.executable}"
        )
    return True, "ok"


def require_build_python(component: str) -> Path:
    python = venv_python(component)
    valid, reason = inspect_build_env(component)
    if not valid:
        raise RuntimeError(
            f"invalid isolated {component} build environment: {reason}\n"
            "Run the package command with -RefreshEnvironments, or run: "
            f"python tools\\build_release.py prepare-envs --component {component}"
        )
    return python


def run_pyinstaller(component: str, spec: Path, dist: Path, work: Path, *, clean: bool, release: bool = False) -> None:
    python = require_build_python(component)
    command = [
        str(python), "-S", str(TOOLS / "pyinstaller_runner.py"), str(spec),
        "--distpath", str(dist), "--workpath", str(work), "--noconfirm",
    ]
    if clean:
        command.append("--clean")
    environment = os.environ.copy()
    if release:
        environment["LOCALHIGHLIGHTSTUDIO_RELEASE_BUILD"] = "1"
    run(command, spec.parent, env=environment)


def prepare_env(component: str, requirements: Path) -> None:
    python = venv_python(component)
    environment_root = python.parents[1]
    valid, reason = inspect_build_env(component)
    if not valid:
        if environment_root.exists():
            log(f"recreating invalid {component} build environment: {reason}")
            replace_dir(environment_root)
        run([sys.executable, "-m", "venv", str(environment_root)])
    run([str(python), "-m", "pip", "install", "--upgrade", "pip"])
    run([str(python), "-m", "pip", "install", "-r", str(requirements)])
    report = BUILD / "reports" / f"{component}-requirements.lock"
    report.parent.mkdir(parents=True, exist_ok=True)
    with report.open("w", encoding="utf-8") as handle:
        subprocess.run([str(python), "-m", "pip", "freeze", "--all"], stdout=handle, check=True)
    log(f"recorded resolved dependencies: {report}")


def prepare_envs(component: str) -> None:
    choices = ("desktop", "sidecar", "updater") if component == "all" else (component,)
    requirement_files = {
        "desktop": PACKAGING / "requirements-desktop-build.txt",
        "sidecar": PACKAGING / "requirements-sidecar-build.txt",
        "updater": PACKAGING / "requirements-updater-build.txt",
    }
    for name in choices:
        prepare_env(name, requirement_files[name])


def build_desktop(*, clean: bool) -> None:
    if not MAIN_ICON.is_file():
        raise FileNotFoundError(f"main application icon is missing: {MAIN_ICON}")
    metadata = load_metadata()
    generated = BUILD / "generated" / "version_info.txt"
    generated.parent.mkdir(parents=True, exist_ok=True)
    generated.write_text(
        f"version={metadata['product_version']}\n"
        f"build_number={metadata.get('build_number', 1)}\n"
        f"build_date={datetime.now(timezone.utc).isoformat(timespec='seconds')}\n",
        encoding="utf-8",
    )
    trust = generated.with_name("update_trust.json")
    update_url = os.getenv("LHS_RELEASE_UPDATE_FEED_URL", metadata.get("update_feed_url", "")).strip()
    update_key = os.getenv("LHS_RELEASE_UPDATE_PUBLIC_KEY", metadata.get("update_public_key", "")).strip()
    if update_url or update_key:
        if not update_url.startswith("https://") or len(bytes.fromhex(update_key)) != 32:
            raise ValueError("online updates require an HTTPS feed and a 32-byte Ed25519 public key in hex")
        trust.write_text(json.dumps({"feed_url": update_url, "public_key": update_key}), encoding="utf-8")
    else:
        trust.unlink(missing_ok=True)
    run_pyinstaller(
        "desktop", ROOT / "desktop" / "localhighlightstudio.spec", DESKTOP_OUT,
        BUILD / "desktop_work", clean=clean,
    )


def build_sidecar(*, clean: bool) -> None:
    verify_license_contract("release")
    run_pyinstaller(
        "sidecar", ROOT / "backend" / "ai-clipper-sidecar.spec", SIDECAR_OUT,
        BUILD / "sidecar_work", clean=clean, release=True,
    )


def build_updater(*, clean: bool) -> None:
    if not UPDATER_ICON.is_file():
        raise FileNotFoundError(f"updater icon is missing: {UPDATER_ICON}")
    run_pyinstaller(
        "updater", PACKAGING / "updater.spec", UPDATER_OUT,
        BUILD / "updater_work", clean=clean,
    )


def build_update_launcher(*, clean: bool) -> None:
    if not UPDATER_ICON.is_file():
        raise FileNotFoundError(f"updater icon is missing: {UPDATER_ICON}")
    run_pyinstaller(
        "updater", PACKAGING / "update_launcher.spec", UPDATE_LAUNCHER_OUT,
        BUILD / "update_launcher_work", clean=clean,
    )


def ignore_model_cache(directory: str, names: list[str]) -> set[str]:
    ignored_names = {
        "_cache", "fig", "example", "readme.md", "license", ".ds_store",
        ".git", ".gitkeep",
    }
    ignored = {name for name in names if name.lower() in ignored_names}
    if Path(directory).name.lower() == "sensevoicesmall":
        ignored.update(name for name in names if name.lower() == "sensevoicesmall")
    return ignored


def copy_ffmpeg_runtime(target: Path) -> None:
    source = ROOT / "tools" / "ffmpeg" / "bin"
    target.mkdir(parents=True, exist_ok=True)
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        item = source / name
        if not item.is_file():
            raise FileNotFoundError(f"required FFmpeg binary is missing: {item}")
        shutil.copy2(item, target / name)


def verified_release_asset(path: Path, size: int, digest: str, url: str | None) -> None:
    if path.is_file() and path.stat().st_size == size and sha256_file(path) == digest:
        return
    if url is None:
        raise ValueError(f"asset does not match release metadata: {path}")

    path.parent.mkdir(parents=True, exist_ok=True)
    log(f"downloading pinned release asset: {path.name}")
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with urllib.request.urlopen(url, timeout=90) as response, temporary.open("wb") as handle:
            remaining = size + 1
            while remaining > 0 and (chunk := response.read(min(1024 * 1024, remaining))):
                handle.write(chunk)
                remaining -= len(chunk)
        if temporary.stat().st_size != size or sha256_file(temporary) != digest:
            raise ValueError(f"downloaded release asset failed verification: {path.name}")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def copy_release_models(source: Path, target: Path, artifact: dict | None) -> None:
    if not artifact:
        copy_tree(source, target, ignore=ignore_model_cache)
        return

    configured = os.getenv("LHS_WHISPER_TURBO_INT8_DIR", "").strip()
    cache = Path(configured).resolve() if configured else BUILD / "bundle_assets" / "whisper-turbo-int8"
    for name, (size, digest) in artifact["files"].items():
        verified_release_asset(cache / name, size, digest, None if configured else artifact["url"] + name)

    def ignore(directory: str, names: list[str]) -> set[str]:
        ignored = ignore_model_cache(directory, names)
        if Path(directory) == source:
            ignored.add("faster-whisper-turbo")
        return ignored

    copy_tree(source, target, ignore=ignore)
    whisper_target = target / "faster-whisper-turbo"
    whisper_target.mkdir()
    for name in artifact["files"]:
        shutil.copy2(cache / name, whisper_target / name)


def copy_nvidia_cublas(target: Path, artifact: dict) -> None:
    configured = os.getenv("LHS_NVIDIA_CUBLAS_WHEEL", "").strip()
    cache = BUILD / "bundle_assets" / artifact["url"].rsplit("/", 1)[-1]
    wheel = Path(configured).resolve() if configured else cache
    verified_release_asset(wheel, artifact["bytes"], artifact["sha256"], None if configured else artifact["url"])
    with zipfile.ZipFile(wheel) as archive:
        for member, relative in artifact["members"].items():
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, destination.open("wb") as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)


def staging_release(channel: str) -> Path:
    return STAGING / channel / "LocalHighlightStudio"


def assemble(channel: str) -> Path:
    if channel not in {"standard", "offline"}:
        raise ValueError(f"unsupported release channel: {channel}")
    release = staging_release(channel)
    replace_dir(release)
    release.parent.mkdir(parents=True, exist_ok=True)
    copy_tree(DESKTOP_OUT / "LocalHighlightStudio", release)
    copy_tree(SIDECAR_OUT / "ai-clipper-sidecar", release / "sidecar")
    updater = UPDATER_OUT / "updater.exe"
    if not updater.is_file():
        raise FileNotFoundError(f"updater build is missing: {updater}")
    shutil.copy2(updater, release / "updater.exe")
    copy_ffmpeg_runtime(release / "ffmpeg" / "bin")

    metadata = load_metadata()
    if metadata.get("bundle_env_file", False):
        env_source = Path(os.getenv("LOCALHIGHLIGHTSTUDIO_ENV_FILE", str(ROOT / ".env"))).expanduser()
        if not env_source.is_file():
            raise FileNotFoundError(f"required runtime environment file is missing: {env_source}")
        shutil.copy2(env_source, release / ".env")
        log(f"bundled runtime environment file: {env_source}")

    if channel == "offline":
        models_source = Path(os.getenv("LOCALHIGHLIGHTSTUDIO_MODELS_DIR", str(ROOT / "models")))
        copy_release_models(models_source.resolve(), release / "models", metadata.get("whisper_turbo_artifact"))
        if artifact := metadata.get("nvidia_cublas_artifact"):
            copy_nvidia_cublas(release / "sidecar" / "cuda", artifact)

    write_release_manifest(release, metadata, channel=channel)
    log(f"assembled {channel} staging directory: {release}")
    return release


def security_errors(release: Path, *, allow_env: bool = False) -> list[str]:
    errors: list[str] = []
    for path in release.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(release).as_posix()
        lower_name = path.name.lower()
        lower_parts = {part.lower() for part in path.parts}
        if lower_name in SENSITIVE_NAMES and not (allow_env and lower_name == ".env"):
            errors.append(f"sensitive file: {relative}")
        if path.suffix.lower() in FORBIDDEN_SUFFIXES:
            errors.append(f"forbidden artifact: {relative}")
        if path.suffix.lower() in {".pem", ".key"} and any(token in lower_name for token in {"private", "issuer", "license"}):
            errors.append(f"private key artifact: {relative}")
        if "__pycache__" in lower_parts or ".pytest_cache" in lower_parts:
            errors.append(f"cache artifact: {relative}")
    return errors


def verify_license_contract(flavor: str) -> None:
    """Fail closed before packaging if the release license boundary regresses."""
    metadata = load_metadata()
    if flavor != "release":
        raise ValueError("only release license contracts may be packaged")
    if metadata.get("license_enforcement") != "required":
        raise ValueError("release metadata must require license enforcement")
    if not isinstance(metadata.get("bundle_env_file"), bool):
        raise ValueError("release metadata bundle_env_file must be a boolean")
    key_id = str(metadata.get("license_public_key_id") or "")
    crypto_source = (ROOT / "backend" / "app" / "core" / "license_crypto.py").read_text(encoding="utf-8")
    if not key_id or f'"{key_id}"' not in crypto_source:
        raise ValueError("configured release license public key is missing")
    for path in (
        ROOT / "backend" / "tools" / "generate_license.py",
        ROOT / "backend" / "tools" / "license_generator_gui.py",
        ROOT / "backend" / "tools" / "build_license_generator.py",
    ):
        if path.exists() and "AI-HIGHLIGHT-CLIPPER-DEV-SECRET" in path.read_text(encoding="utf-8", errors="ignore"):
            raise ValueError(f"legacy HMAC material remains in {path.relative_to(ROOT)}")
    log("license contract verified: release enforcement is required")


def desktop_boundary_errors(release: Path) -> list[str]:
    internal = release / "_internal"
    if not internal.is_dir():
        return ["desktop _internal directory is missing"]
    errors = []
    for path in internal.rglob("*"):
        relative_parts = {part.lower() for part in path.relative_to(internal).parts}
        stem = path.stem.lower()
        found = sorted(part for part in DESKTOP_FORBIDDEN_PARTS if part in relative_parts or stem == part)
        if found:
            errors.append(f"desktop contains backend dependency {found[0]}: {path.relative_to(release).as_posix()}")
    return errors


def verify_release(release: Path, channel: str | None = None) -> None:
    required = [
        release / "LocalHighlightStudio.exe",
        release / "_internal",
        release / "sidecar" / "ai-clipper-sidecar.exe",
        release / "ffmpeg" / "bin" / "ffmpeg.exe",
        release / "ffmpeg" / "bin" / "ffprobe.exe",
        release / "updater.exe",
        release / "manifest.json",
    ]
    errors = [f"missing required path: {path}" for path in required if not path.exists()]
    manifest_path = release / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    bundled_env = bool(manifest.get("bundled_env", False))
    errors.extend(security_errors(release, allow_env=bundled_env))
    errors.extend(desktop_boundary_errors(release))
    if (channel or "") == "offline" and not (release / "models").is_dir():
        errors.append("offline release is missing models")
    if (channel or "") == "standard" and (release / "models").exists():
        errors.append("standard release must not bundle models")
    if (release / "config.json").exists():
        errors.append("user config must not be stored in the installation directory")
    if bundled_env and not (release / ".env").is_file():
        errors.append("release manifest requires a bundled .env file")
    if not bundled_env and (release / ".env").exists():
        errors.append("release manifest does not allow a bundled .env file")
    if manifest_path.is_file():
        recorded_paths: set[str] = set()
        for component in manifest.get("components", {}).values():
            records = component.get("files", [])
            errors.extend(verify_file_records(release, records))
            recorded_paths.update(str(item.get("path", "")) for item in records)
        actual_paths = {
            path.relative_to(release).as_posix()
            for path in release.rglob("*")
            if path.is_file() and path.relative_to(release).as_posix() != "manifest.json"
        }
        for relative in sorted(actual_paths - recorded_paths):
            errors.append(f"file is not tracked by manifest: {relative}")
        limits = load_metadata().get("size_limits_mb", {})
        for name, component in manifest.get("components", {}).items():
            limit = limits.get(name)
            if limit is not None and int(component.get("bytes", 0)) > int(limit) * 1024 * 1024:
                errors.append(
                    f"component size exceeds limit: {name} "
                    f"({int(component['bytes']) / 1024 / 1024:.1f} MB > {limit} MB)"
                )
    if errors:
        raise RuntimeError("release verification failed:\n- " + "\n- ".join(errors[:100]))
    log(f"verification passed: {release}")


def publish_directory(channel: str) -> Path:
    source = staging_release(channel)
    verify_release(source, channel)
    target = DIST / ("LocalHighlightStudio" if channel == "offline" else "LocalHighlightStudio-Standard")
    temporary = target.with_name(f".{target.name}.publishing")
    replace_dir(temporary)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, temporary)
    verify_release(temporary, channel)
    replace_dir(target)
    temporary.replace(target)
    log(f"published directory: {target}")
    return target


def update_dist_checksum(path: Path) -> Path:
    """Atomically add or replace one entry in dist/SHA256SUMS.txt."""
    path = path.resolve()
    if not path.is_file() or path.parent != DIST.resolve():
        raise ValueError(f"checksum target must be a file directly under dist: {path}")

    checksum_file = DIST / "SHA256SUMS.txt"
    entries: dict[str, str] = {}
    if checksum_file.is_file():
        for line in checksum_file.read_text(encoding="ascii").splitlines():
            checksum, separator, name = line.partition("  ")
            if not separator or len(checksum) != 64 or Path(name).name != name:
                continue
            if (DIST / name).is_file():
                entries[name] = checksum.upper()
    entries[path.name] = sha256_file(path).upper()

    temporary = checksum_file.with_suffix(".txt.tmp")
    temporary.write_text(
        "".join(f"{entries[name]}  {name}\n" for name in sorted(entries)),
        encoding="ascii",
    )
    temporary.replace(checksum_file)
    log(f"updated checksums: {checksum_file}")
    return checksum_file


def create_archive(channel: str) -> Path:
    release = staging_release(channel)
    verify_release(release, channel)
    metadata = load_metadata()
    output = DIST / (
        f"LocalHighlightStudio-{channel}-{metadata['product_version']}-windows-x64.zip"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.unlink(missing_ok=True)
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(release.rglob("*")):
            if path.is_file():
                archive.write(path, (Path("LocalHighlightStudio") / path.relative_to(release)).as_posix())
    with zipfile.ZipFile(temporary) as archive:
        corrupt_member = archive.testzip()
        if corrupt_member:
            raise RuntimeError(f"portable archive contains a corrupt file: {corrupt_member}")
    temporary.replace(output)
    update_dist_checksum(output)
    log(f"portable archive: {output}")
    return output


def create_update_package(
    component: str,
    release: Path | None = None,
    base_manifest_path: Path | None = None,
    *,
    publish_to_feed: bool = True,
    allow_updater: bool = False,
) -> Path:
    if component not in COMPONENT_ROOTS:
        raise ValueError(f"unknown component: {component}")
    if component == "updater" and not allow_updater:
        raise ValueError("updater.exe can only be replaced by the external one-click update bridge")
    release = release or staging_release("standard")
    manifest = json.loads((release / "manifest.json").read_text(encoding="utf-8"))
    component_manifest = manifest.get("components", {}).get(component)
    if not component_manifest:
        raise ValueError(f"component is not present in release manifest: {component}")
    remove: list[str] = []
    from_version = ""
    old_component = {}
    files = component_manifest["files"]
    if base_manifest_path:
        base = json.loads(base_manifest_path.read_text(encoding="utf-8"))
        if base.get("product") != manifest["product"]:
            raise ValueError("base and target manifests belong to different products")
        old_component = base.get("components", {}).get(component, {})
        from_version = str(old_component.get("version", ""))
        if not from_version:
            raise ValueError(f"component is not present in base manifest: {component}")
        old_files = {str(item["path"]): item for item in old_component.get("files", [])}
        new_files = {str(item["path"]) for item in component_manifest["files"]}
        remove = sorted(old_files.keys() - new_files)
        files = [record for record in files if old_files.get(record["path"]) != record]
    metadata = {
        "format": 2 if base_manifest_path else 1,
        "product": manifest["product"],
        "product_version": manifest["product_version"],
        "protocol_version": manifest["protocol_version"],
        "component": component,
        "from_version": from_version,
        "component_version": component_manifest["version"],
        "component_sha256": component_manifest["sha256"],
        "files": files,
        "remove": remove,
    }
    if base_manifest_path:
        metadata.update(
            base_files=old_component["files"],
            target_files=component_manifest["files"],
        )
    version_label = str(component_manifest["version"])
    transition = f"{from_version}-to-{version_label}" if from_version else version_label
    output = DIST / "updates" / f"{component}-{transition}-windows-x64.zip"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.unlink(missing_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.writestr("update-manifest.json", json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
        for record in files:
            relative = record["path"]
            archive.write(release / relative, f"payload/{relative}")
    checksum = sha256_file(output)
    output.with_suffix(output.suffix + ".sha256").write_text(f"{checksum}  {output.name}\n", encoding="ascii")
    if publish_to_feed:
        feed_path = output.parent / "release-feed.json"
        feed = json.loads(feed_path.read_text(encoding="utf-8")) if feed_path.is_file() else {
            "format": 1,
            "product": manifest["product"],
            "product_version": manifest["product_version"],
            "protocol_version": manifest["protocol_version"],
            "components": {},
        }
        feed["product_version"] = manifest["product_version"]
        feed["protocol_version"] = manifest["protocol_version"]
        package_entry = {
            "version": component_manifest["version"],
            "url": output.name,
            "bytes": output.stat().st_size,
            "sha256": checksum,
            "from_version": from_version,
        }
        previous = feed.setdefault("components", {}).get(component, {})
        packages = list(previous.get("packages", [])) if isinstance(previous, dict) else []
        packages = [
            item for item in packages
            if not (
                str(item.get("from_version", "")) == from_version
                and str(item.get("version", "")) == version_label
            )
        ]
        packages.append(package_entry)
        feed["components"][component] = {**package_entry, "packages": packages}
        feed_path.write_text(json.dumps(feed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"component update package: {output}")
    return output


def create_update_bundle(
    components: tuple[str, ...],
    release: Path,
    base_manifest_path: Path,
    launcher_executable: Path | None = None,
) -> Path:
    """Create the user-facing one-click ZIP from verified component packages."""
    if not base_manifest_path.is_file():
        raise FileNotFoundError(f"base manifest is missing: {base_manifest_path}")
    verify_release(release, json.loads((release / "manifest.json").read_text(encoding="utf-8")).get("channel"))
    current = json.loads((release / "manifest.json").read_text(encoding="utf-8"))
    base = json.loads(base_manifest_path.read_text(encoding="utf-8"))
    if base.get("product") != current.get("product"):
        raise ValueError("base and target manifests belong to different products")
    from_version = str(base.get("product_version") or "")
    target_version = str(current.get("product_version") or "")
    if not from_version or not target_version or from_version == target_version:
        raise ValueError("update bundle requires different source and target versions")

    launcher = launcher_executable or (UPDATE_LAUNCHER_OUT / "LocalHighlightStudio-Update.exe")
    if not launcher.is_file():
        raise FileNotFoundError(
            f"one-click update launcher is missing: {launcher}; run build-update-launcher first"
        )

    selected = tuple(dict.fromkeys(components))
    if not selected:
        raise ValueError("update bundle has no components")
    packages = [
        create_update_package(
            name,
            release,
            base_manifest_path,
            publish_to_feed=False,
            allow_updater=name == "updater",
        )
        for name in selected
    ]

    bundle_root = DIST / "updates" / f".bundle-{from_version}-to-{target_version}"
    replace_dir(bundle_root)
    package_dir = bundle_root / "packages"
    package_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(launcher, bundle_root / "LocalHighlightStudio-Update.exe")
    component_entries = []
    for package in packages:
        target = package_dir / package.name
        shutil.copy2(package, target)
        with zipfile.ZipFile(package) as archive:
            update = json.loads(archive.read("update-manifest.json"))
        component_entries.append({
            "component": update["component"],
            "version": update["component_version"],
            "package": (Path("packages") / package.name).as_posix(),
            "bytes": target.stat().st_size,
            "sha256": sha256_file(target),
        })
    bundle_manifest = {
        "format": 1,
        "product": current["product"],
        "target_version": target_version,
        "accepted_product_versions": [from_version],
        "components": component_entries,
    }
    (bundle_root / "update-bundle.json").write_text(
        json.dumps(bundle_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    output = DIST / f"LocalHighlightStudio-Update-{from_version}-to-{target_version}-windows-x64.zip"
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.unlink(missing_ok=True)
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(bundle_root.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(bundle_root).as_posix())
    with zipfile.ZipFile(temporary) as archive:
        corrupt_member = archive.testzip()
        if corrupt_member:
            raise RuntimeError(f"update bundle contains a corrupt file: {corrupt_member}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary.replace(output)
    replace_dir(bundle_root)
    update_dist_checksum(output)
    log(f"one-click update bundle: {output}")
    return output


def find_iscc() -> Path:
    configured = os.getenv("INNO_SETUP_COMPILER", "").strip()
    candidates = [Path(configured)] if configured else []
    candidates.extend([
        Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(os.getenv("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.getenv("ProgramFiles", "C:/Program Files")) / "Inno Setup 6" / "ISCC.exe",
    ])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("Inno Setup 6 compiler not found; set INNO_SETUP_COMPILER")


def build_installer(channel: str, *, amd_asr_archive: Path | None = None) -> Path:
    if not SETUP_ICON.is_file():
        raise FileNotFoundError(f"installer icon is missing: {SETUP_ICON}")
    if amd_asr_archive and channel != "offline":
        raise ValueError("bundled AMD ASR requires the offline release")
    release = staging_release(channel)
    verify_release(release, channel)
    metadata = load_metadata()
    installer_variant = "offline-universal" if amd_asr_archive else channel
    if amd_asr_archive:
        artifact = metadata["amd_asr_archive"]
        verified_release_asset(amd_asr_archive, artifact["bytes"], artifact["sha256"], None)
    temporary_output_dir = BUILD / "installer" / installer_variant
    replace_dir(temporary_output_dir)
    temporary_output_dir.mkdir(parents=True, exist_ok=True)
    amd_args = []
    if amd_asr_archive:
        with zipfile.ZipFile(amd_asr_archive) as archive:
            safe_extract_zip(archive, temporary_output_dir)
        amd_args.append(f"/DAmdAsrDir={temporary_output_dir / 'amd-asr'}")
    run([
        str(find_iscc()),
        f"/DMyAppVersion={metadata['product_version']}",
        f"/DMyBuildNumber={metadata.get('build_number', 1)}",
        f"/DSourceDir={release}",
        f"/DReleaseChannel={installer_variant}",
        f"/DOutputDir={temporary_output_dir}",
        *amd_args,
        str(PACKAGING / "LocalHighlightStudio.iss"),
    ])
    output_name = (
        f"LocalHighlightStudio-{installer_variant}-Setup-"
        f"{metadata['product_version']}-windows-x64.exe"
    )
    temporary_output = temporary_output_dir / output_name
    if not temporary_output.is_file():
        raise FileNotFoundError(
            f"Inno Setup did not create the expected installer: {temporary_output}"
        )
    if installer_variant == "offline" and (limit := metadata.get("max_offline_installer_bytes")):
        size = temporary_output.stat().st_size
        if size > limit:
            raise ValueError(f"offline installer is {size:,} bytes, above the {limit:,}-byte limit")
    DIST.mkdir(parents=True, exist_ok=True)
    output = DIST / output_name
    temporary_output.replace(output)
    update_dist_checksum(output)
    log(f"installer: {output}")
    return output


def clean(scope: str) -> None:
    targets = {
        "desktop": [DESKTOP_OUT, BUILD / "desktop_work"],
        "sidecar": [SIDECAR_OUT, BUILD / "sidecar_work"],
        "updater": [UPDATER_OUT, UPDATE_LAUNCHER_OUT, BUILD / "updater_work", BUILD / "update_launcher_work"],
        "staging": [STAGING],
    }
    selected = [item for values in targets.values() for item in values] if scope == "all" else targets[scope]
    for path in selected:
        replace_dir(path)
    log(f"cleaned: {scope}")


def build_all(channel: str, *, clean_build: bool, installer: bool, archive: bool) -> None:
    verify_license_contract("release")
    build_desktop(clean=clean_build)
    build_sidecar(clean=clean_build)
    build_updater(clean=clean_build)
    release = assemble(channel)
    verify_release(release, channel)
    publish_directory(channel)
    if archive:
        create_archive(channel)
    if installer:
        build_installer(channel)


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build LocalHighlightStudio Windows releases")
    parser.add_argument(
        "command", nargs="?", default="all",
        choices=[
            "all", "prepare-envs", "clean", "build-desktop", "build-sidecar",
            "build-updater", "build-update-launcher", "assemble", "verify", "publish", "archive",
            "update-package", "update-bundle", "installer", "verify-license-contract",
        ],
    )
    parser.add_argument("--channel", choices=["standard", "offline"], default="offline")
    parser.add_argument("--flavor", choices=["release"], default="release")
    parser.add_argument("--component", choices=["all", "desktop", "sidecar", "updater", "ffmpeg", "models"], default="all")
    parser.add_argument("--release-dir", type=Path)
    parser.add_argument("--base-manifest", type=Path, help="installed manifest used to calculate file-level changes")
    parser.add_argument("--clean-build", action="store_true", help="pass --clean to PyInstaller")
    parser.add_argument("--installer", action="store_true", help="also compile the Inno Setup installer")
    parser.add_argument("--amd-asr-archive", type=Path, help="include the pinned AMD runtime in the offline installer")
    parser.add_argument("--archive", action="store_true", help="also create a portable ZIP")
    parser.add_argument("--full", action="store_true", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    if sys.platform != "win32":
        raise SystemExit("Windows builds must be run on Windows.")
    args = make_parser().parse_args(argv)
    if args.amd_asr_archive is not None and args.command != "installer":
        raise SystemExit("--amd-asr-archive requires the installer command")
    if args.full:
        log("--full is deprecated; generating the offline channel and portable archive")
        args.channel = "offline"
        args.archive = True
    if args.command == "verify-license-contract":
        verify_license_contract(args.flavor)
    elif args.command == "prepare-envs":
        prepare_envs(args.component)
    elif args.command == "clean":
        clean(args.component if args.component in {"desktop", "sidecar", "updater"} else "all")
    elif args.command == "build-desktop":
        build_desktop(clean=args.clean_build)
    elif args.command == "build-sidecar":
        build_sidecar(clean=args.clean_build)
    elif args.command == "build-updater":
        build_updater(clean=args.clean_build)
    elif args.command == "build-update-launcher":
        build_update_launcher(clean=args.clean_build)
    elif args.command == "assemble":
        assemble(args.channel)
    elif args.command == "verify":
        verify_release(args.release_dir or staging_release(args.channel), args.channel)
    elif args.command == "publish":
        publish_directory(args.channel)
    elif args.command == "archive":
        create_archive(args.channel)
    elif args.command == "update-package":
        if args.component in {"all", "ffmpeg", "models", "desktop", "sidecar", "updater"}:
            names = ("desktop", "sidecar", "ffmpeg", "models") if args.component == "all" else (args.component,)
            for name in names:
                release = args.release_dir or staging_release(args.channel)
                if any((release / entry).exists() for entry in COMPONENT_ROOTS[name]):
                    create_update_package(name, release, args.base_manifest)
    elif args.command == "update-bundle":
        if not args.base_manifest:
            raise SystemExit("update-bundle requires --base-manifest")
        names = ("desktop", "sidecar", "updater") if args.component == "all" else (args.component,)
        unsupported = set(names) - {"desktop", "sidecar", "updater", "ffmpeg", "models"}
        if unsupported:
            raise SystemExit(f"unsupported bundle component: {sorted(unsupported)[0]}")
        create_update_bundle(
            names,
            args.release_dir or staging_release(args.channel),
            args.base_manifest,
        )
    elif args.command == "installer":
        build_installer(args.channel, amd_asr_archive=args.amd_asr_archive)
    else:
        build_all(args.channel, clean_build=args.clean_build, installer=args.installer, archive=args.archive)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
