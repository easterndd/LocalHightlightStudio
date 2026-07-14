"""Cached launcher for the completely offline LocalHighlightStudio bundle.

The executable is a small PyInstaller launcher followed by an appended ZIP
payload.  PyInstaller extracts only this launcher on every start.  The large
payload is extracted once into the user's local cache and reused thereafter.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


APP_NAME = "LocalHighlightStudio"
CACHE_ROOT = Path(os.getenv("LOCALAPPDATA", tempfile.gettempdir())) / APP_NAME / "full-cache"


def _payload_key(archive: zipfile.ZipFile) -> str:
    digest = hashlib.sha256()
    for item in sorted(archive.infolist(), key=lambda entry: entry.filename):
        digest.update(item.filename.encode("utf-8"))
        digest.update(str(item.file_size).encode("ascii"))
        digest.update(str(item.CRC).encode("ascii"))
    return digest.hexdigest()[:16]


def _open_embedded_payload() -> zipfile.ZipFile:
    # The ZIP archive is appended after the launcher executable.  zipfile
    # reads the central directory from the end of the file and therefore does
    # not need a separate payload file beside Full.exe.
    return zipfile.ZipFile(Path(sys.executable), "r")


def _ensure_payload() -> Path:
    with _open_embedded_payload() as archive:
        key = _payload_key(archive)
        target = CACHE_ROOT / key
        marker = target / ".complete"
        if marker.is_file() and (target / "LocalHighlightStudio.exe").is_file():
            return target

        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        temp_dir = Path(tempfile.mkdtemp(prefix=f".{key}-", dir=str(CACHE_ROOT)))
        try:
            archive.extractall(temp_dir)
            if not (temp_dir / "LocalHighlightStudio.exe").is_file():
                raise RuntimeError("offline payload is missing LocalHighlightStudio.exe")
            marker = temp_dir / ".complete"
            marker.write_text(key, encoding="ascii")
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            temp_dir.replace(target)
            return target
        except Exception:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise


def main() -> int:
    try:
        payload_root = _ensure_payload()
    except Exception as exc:
        print(f"LocalHighlightStudio offline bundle extraction failed: {exc}", file=sys.stderr)
        return 1

    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    # Keep user-editable .env/config.json beside the original Full.exe, not
    # inside the versioned cache directory.
    env["LOCALHIGHLIGHTSTUDIO_USER_DIR"] = str(Path(sys.executable).resolve().parent)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(
        [str(payload_root / "LocalHighlightStudio.exe"), *sys.argv[1:]],
        cwd=str(payload_root),
        env=env,
        creationflags=creationflags,
    )
    return process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
