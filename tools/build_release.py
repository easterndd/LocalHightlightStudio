"""Build LocalHighlightStudio's componentized Windows release.

The normal build is an onedir release with one desktop entry point.  The
optional ``--full`` build additionally creates a completely offline one-file
bundle for users who need to carry everything in one executable.  The normal
developer/release loop deliberately does not build that expensive one-file
artifact.
"""
from __future__ import annotations

import json
import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD_PYTHON = ROOT / ".build_venv" / "Scripts" / "python.exe"
PYINSTALLER = [
    str(BUILD_PYTHON if BUILD_PYTHON.exists() else Path(sys.executable)),
    "-S",
    str(Path(__file__).resolve().parent / "pyinstaller_runner.py"),
]
DIST = ROOT / "dist"
BUILD = ROOT / "build"
RELEASE = DIST / "LocalHighlightStudio"
PYINSTALLER_DIST = BUILD / "pyinstaller_dist"
SIDECAR_OUT = PYINSTALLER_DIST / "sidecar"
DESKTOP_OUT = PYINSTALLER_DIST / "desktop"


def run(command: list[str], cwd: Path) -> None:
    print("[build]", " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def replace_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)


def copy_tree(source: Path, target: Path, *, ignore=None) -> None:
    if not source.is_dir():
        raise FileNotFoundError(f"Required release asset is missing: {source}")
    shutil.copytree(source, target, dirs_exist_ok=True, ignore=ignore)


def copy_ffmpeg_runtime(source: Path, target: Path) -> None:
    """Copy only the binaries used by the application."""
    target.mkdir(parents=True, exist_ok=True)
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        shutil.copy2(source / name, target / name)


def ignore_model_cache(directory: str, names: list[str]) -> set[str]:
    """Remove caches and documentation from the shipped model component.

    In particular, CLIP's ``_cache/ViT-B-32.pt`` is a byte-for-byte duplicate
    of the canonical ``clip/ViT-B-32.pt``.  Runtime code reads the canonical
    path, so shipping the cache only increases the installer size.
    """
    ignored_names = {"_cache", "fig", "example", "readme.md", "license", ".ds_store"}
    ignored = {name for name in names if name.lower() in ignored_names}
    # ModelScope can leave a second repository nested inside the canonical
    # SenseVoiceSmall directory. Keep the canonical directory itself, but
    # remove only that nested duplicate.
    if Path(directory).name.lower() == "sensevoicesmall":
        ignored.update(name for name in names if name.lower() == "sensevoicesmall")
    return ignored


def write_manifest(release: Path) -> None:
    """Write a small component manifest for future component-level updates."""
    components = {}
    for name in ("LocalHighlightStudio.exe", "sidecar", "models", "ffmpeg"):
        path = release / name
        if not path.exists():
            continue
        files = list(path.rglob("*") if path.is_dir() else [path])
        files = [item for item in files if item.is_file()]
        components[name] = {
            "files": len(files),
            "bytes": sum(item.stat().st_size for item in files),
        }
    (release / "manifest.json").write_text(
        json.dumps({"format": 1, "components": components}, indent=2),
        encoding="utf-8",
    )


def create_payload_archive(release: Path, archive_path: Path) -> None:
    """Create the offline payload that will be appended to the small launcher."""
    if archive_path.exists():
        archive_path.unlink()
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    # Use the fastest deflate level.  The payload is extracted only once on
    # the user's machine, so this keeps the offline package reasonably small
    # without making the first-run extraction needlessly CPU-heavy.
    with zipfile.ZipFile(
        archive_path,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=1,
    ) as archive:
        for source in sorted(release.rglob("*")):
            if source.is_file():
                archive.write(source, source.relative_to(release).as_posix())


def append_payload(launcher: Path, payload: Path, target: Path) -> None:
    """Append the ZIP payload to the launcher executable."""
    if target.exists():
        target.unlink()
    with target.open("wb") as output:
        with launcher.open("rb") as source:
            shutil.copyfileobj(source, output, length=1024 * 1024)
        with payload.open("rb") as source:
            shutil.copyfileobj(source, output, length=1024 * 1024)


def main(argv: list[str] | None = None) -> int:
    if sys.platform != "win32":
        raise SystemExit("Windows builds must be run on Windows.")

    parser = argparse.ArgumentParser(description="Build LocalHighlightStudio Windows releases")
    parser.add_argument(
        "--full",
        action="store_true",
        help="also create the optional appended-payload single-file launcher",
    )
    args = parser.parse_args(argv)

    required = [
        ROOT / "backend" / "ai-clipper-sidecar.spec",
        ROOT / "desktop" / "localhighlightstudio.spec",
        ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe",
        ROOT / "tools" / "ffmpeg" / "bin" / "ffprobe.exe",
    ]
    for path in required:
        if not path.exists():
            raise FileNotFoundError(f"Required build input is missing: {path}")

    replace_dir(PYINSTALLER_DIST)
    replace_dir(RELEASE)
    BUILD.mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)

    run(
        PYINSTALLER
        + [
            str(ROOT / "backend" / "ai-clipper-sidecar.spec"),
            "--distpath", str(SIDECAR_OUT),
            "--workpath", str(BUILD / "sidecar_work"),
            "--noconfirm", "--clean",
        ],
        ROOT / "backend",
    )
    run(
        PYINSTALLER
        + [
            str(ROOT / "desktop" / "localhighlightstudio.spec"),
            "--distpath", str(DESKTOP_OUT),
            "--workpath", str(BUILD / "desktop_work"),
            "--noconfirm", "--clean",
        ],
        ROOT / "desktop",
    )

    copy_tree(DESKTOP_OUT / "LocalHighlightStudio", RELEASE)
    copy_tree(SIDECAR_OUT / "ai-clipper-sidecar", RELEASE / "sidecar")
    models_source = Path(
        os.getenv("LOCALHIGHLIGHTSTUDIO_MODELS_DIR", str(ROOT / "models"))
    )
    if not models_source.is_dir():
        raise FileNotFoundError(f"Required bundled models directory is missing: {models_source}")
    copy_tree(models_source, RELEASE / "models", ignore=ignore_model_cache)
    print(f"[INFO] bundled models copied from {models_source}")
    copy_ffmpeg_runtime(ROOT / "tools" / "ffmpeg" / "bin", RELEASE / "ffmpeg" / "bin")
    # .env is a user-editable runtime secret/config file. It is intentionally
    # copied only into the local release directory (and remains ignored by
    # Git), so the frozen desktop process can load it and pass DEEPSEEK_API_KEY
    # to the sidecar. Never embed it into a single-file payload or source code.
    env_source = Path(
        os.getenv("LOCALHIGHLIGHTSTUDIO_ENV_FILE", str(ROOT / ".env"))
    ).expanduser()
    if env_source.is_file():
        shutil.copy2(env_source, RELEASE / ".env")
        print(f"[INFO] runtime environment copied from {env_source}")
    else:
        print(f"[WARN] runtime environment file is missing: {env_source}")
    (RELEASE / "config.json").write_text(
        '{"api_key":"","input_dir":"","ending_folder":""}\n',
        encoding="utf-8",
    )
    write_manifest(RELEASE)
    if not args.full:
        # Avoid leaving the previous full-package artifact beside the onedir
        # release, where users could accidentally launch the wrong package.
        stale_full = DIST / "LocalHighlightStudio.exe"
        if stale_full.exists():
            stale_full.unlink()
        print(f"[OK] onedir release ready: {RELEASE}")
        return 0

    # Optional single-file launcher. Models are deliberately outside the payload.
    full_dir = BUILD / "full_dist"
    payload = BUILD / "LocalHighlightStudio-payload.zip"
    replace_dir(full_dir)
    if payload.exists():
        payload.unlink()
    create_payload_archive(RELEASE, payload)
    run(
        PYINSTALLER
        + [
            str(ROOT / "desktop" / "full_launcher.spec"),
            "--distpath", str(full_dir),
            "--workpath", str(BUILD / "full_work"),
            "--noconfirm", "--clean",
        ],
        ROOT / "desktop",
    )
    full_exe = full_dir / "LocalHighlightStudio-Full.exe"
    target = DIST / "LocalHighlightStudio.exe"
    append_payload(full_exe, payload, target)
    old_target = DIST / "LocalHighlightStudio-Full.exe"
    if old_target.exists():
        old_target.unlink()
    replace_dir(full_dir)
    payload.unlink()
    replace_dir(RELEASE)
    print(f"[OK] full release ready: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
