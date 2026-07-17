"""Shared release-manifest and safe archive helpers."""
from __future__ import annotations

import hashlib
import json
import os
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable


MANIFEST_FORMAT = 2
COMPONENT_ROOTS: dict[str, tuple[str, ...]] = {
    "desktop": ("LocalHighlightStudio.exe", "_internal"),
    "sidecar": ("sidecar",),
    "ffmpeg": ("ffmpeg",),
    "models": ("models",),
    "updater": ("updater.exe",),
    "runtime_env": (".env",),
}


def sha256_file(path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def iter_files(root: Path, entries: Iterable[str]) -> list[Path]:
    files: list[Path] = []
    for entry in entries:
        path = root / entry
        if path.is_file():
            files.append(path)
        elif path.is_dir():
            files.extend(item for item in path.rglob("*") if item.is_file())
    return sorted(set(files), key=lambda item: item.relative_to(root).as_posix().lower())


def component_record(release: Path, entries: Iterable[str], version: str) -> dict:
    records = []
    aggregate = hashlib.sha256()
    for path in iter_files(release, entries):
        relative = path.relative_to(release).as_posix()
        size = path.stat().st_size
        digest = sha256_file(path)
        records.append({"path": relative, "bytes": size, "sha256": digest})
        aggregate.update(relative.encode("utf-8"))
        aggregate.update(str(size).encode("ascii"))
        aggregate.update(digest.encode("ascii"))
    return {
        "version": version,
        "files": records,
        "file_count": len(records),
        "bytes": sum(item["bytes"] for item in records),
        "sha256": aggregate.hexdigest(),
    }


def write_release_manifest(
    release: Path,
    metadata: dict,
    *,
    channel: str,
) -> dict:
    versions = metadata.get("components", {})
    components = {}
    for name, entries in COMPONENT_ROOTS.items():
        if any((release / entry).exists() for entry in entries):
            components[name] = component_record(
                release,
                entries,
                str(versions.get(name, metadata["product_version"])),
            )
    manifest = {
        "format": MANIFEST_FORMAT,
        "product": metadata.get("product", "LocalHighlightStudio"),
        "product_version": metadata["product_version"],
        "build_number": int(metadata.get("build_number", 1)),
        "built_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "protocol_version": int(metadata.get("protocol_version", 1)),
        "platform": "windows-x64",
        "channel": channel,
        "minimum_upgrade_version": metadata.get("minimum_upgrade_version", "0.0.0"),
        "update_feed_url": str(metadata.get("update_feed_url", "") or ""),
        "bundled_env": bool(metadata.get("bundle_env_file", False)),
        "components": components,
    }
    path = release / "manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def safe_extract_zip(
    archive: zipfile.ZipFile,
    target: Path,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> None:
    """Extract a ZIP while rejecting absolute and parent-traversal members."""
    target = target.resolve()
    members = archive.infolist()
    for member in members:
        member_path = Path(member.filename.replace("\\", "/"))
        if member_path.is_absolute() or ".." in member_path.parts:
            raise ValueError(f"unsafe archive member: {member.filename}")
        destination = (target / member_path).resolve()
        if os.path.commonpath([str(target), str(destination)]) != str(target):
            raise ValueError(f"archive member escapes target: {member.filename}")
    total = len(members)
    for index, member in enumerate(members, start=1):
        archive.extract(member, target)
        if progress_callback is not None:
            progress_callback(index, total, member.filename)


def verify_file_records(
    root: Path,
    records: Iterable[dict],
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> list[str]:
    errors: list[str] = []
    root = root.resolve()
    record_list = list(records)
    total = len(record_list)
    for index, record in enumerate(record_list, start=1):
        relative = str(record.get("path", ""))
        path = (root / relative).resolve()
        if os.path.commonpath([str(root), str(path)]) != str(root):
            errors.append(f"unsafe file path: {relative}")
        elif not path.is_file():
            errors.append(f"missing file: {relative}")
        else:
            expected_size = int(record.get("bytes", -1))
            if path.stat().st_size != expected_size:
                errors.append(f"size mismatch: {relative}")
            elif sha256_file(path).lower() != str(record.get("sha256", "")).lower():
                errors.append(f"sha256 mismatch: {relative}")
        if progress_callback is not None:
            progress_callback(index, total, relative)
    return errors
