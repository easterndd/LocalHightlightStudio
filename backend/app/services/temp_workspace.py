"""Per-job temporary workspace helpers.

All generated media for one drama task lives below the drama input folder and
is removed as one tree when the task reaches a terminal state.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import time
from pathlib import Path


def create_task_temp_dir(drama_dir: Path, job_id: str) -> Path:
    root = Path(drama_dir) / "_highlight_temp" / str(job_id)
    for name in ("state", "source", "tail_probe", "tail_trim", "body", "tail", "concat", "watermark", "render", "normalize", "logs", "manifest"):
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f"{path.name}.tmp")
    temp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp_path, path)


def safe_remove_tree(path: Path, retries: int = 5, delay_seconds: float = 0.35) -> tuple[bool, str]:
    """Idempotently remove a tree, including transient Windows file locks."""
    path = Path(path)
    # Only task workspaces are eligible for recursive cleanup. This prevents
    # an early pipeline exception from turning a derived path into a broad
    # drama-folder deletion.
    if path.name == "_highlight_temp" or path.parent.name != "_highlight_temp":
        return False, "refusing to remove non-task temp directory"
    if not path.exists():
        return True, ""

    last_error = ""
    for attempt in range(max(1, retries)):
        try:
            shutil.rmtree(path)
            return True, ""
        except FileNotFoundError:
            return True, ""
        except Exception as exc:  # Windows handles may close shortly later.
            last_error = str(exc)
            if attempt < retries - 1:
                time.sleep(delay_seconds * (attempt + 1))

    remaining: list[str] = []
    if path.exists():
        for child in path.rglob("*"):
            if not child.is_file():
                continue
            try:
                os.chmod(child, 0o666)
                child.unlink(missing_ok=True)
            except Exception as exc:
                remaining.append(f"{child}: {exc}")
        for directory in sorted((p for p in path.rglob("*") if p.is_dir()), reverse=True):
            try:
                directory.rmdir()
            except OSError:
                pass
        try:
            path.rmdir()
            return True, ""
        except OSError as exc:
            last_error = str(exc)

    if remaining:
        return False, "; ".join(remaining[:3])
    return False, last_error


def safe_remove_empty_temp_root(path: Path) -> tuple[bool, str]:
    """Remove an empty drama-level ``_highlight_temp`` directory safely.

    Job directories are removed independently.  The root must only be removed
    when no other job is using it, so concurrent jobs are left untouched.
    """
    path = Path(path)
    if path.name != "_highlight_temp" or not path.parent.exists():
        return False, "refusing to remove invalid temp root"
    if not path.exists():
        return True, ""
    if not path.is_dir():
        return False, "temp root is not a directory"
    try:
        path.rmdir()
        return True, ""
    except FileNotFoundError:
        return True, ""
    except OSError as exc:
        # A non-empty root is expected when another job is still running.
        if exc.errno in {errno.ENOTEMPTY, errno.EEXIST}:
            return False, "temp root is not empty"
        return False, str(exc)
