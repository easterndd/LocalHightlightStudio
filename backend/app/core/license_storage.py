"""User-owned, atomically persisted license files."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def license_directory() -> Path:
    root = os.getenv("LOCALHIGHLIGHTSTUDIO_LICENSE_DIR", "").strip()
    if root:
        return Path(root)
    appdata = os.getenv("APPDATA", "").strip()
    return Path(appdata or Path.home() / ".local" / "share") / "LocalHighlightStudio" / "license"


def license_path() -> Path:
    return license_directory() / "license.lhl.lic"


def state_path() -> Path:
    return license_directory() / "license-state.json"


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        if os.name == "nt":
            # Inherited ACLs normally already restrict %APPDATA% to its owner.
            # Do not invoke shell ACL tooling here: a failure must not lose an
            # otherwise valid license file.
            return
        os.chmod(path, 0o600)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load_license_text() -> str | None:
    try:
        return license_path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError:
        return None


def save_license_text(text: str) -> None:
    _atomic_write(license_path(), text.strip() + "\n")


def remove_license() -> None:
    license_path().unlink(missing_ok=True)
    state_path().unlink(missing_ok=True)


def save_state(state: dict) -> None:
    _atomic_write(state_path(), json.dumps(state, ensure_ascii=False, sort_keys=True) + "\n")
