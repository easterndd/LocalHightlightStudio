from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
import shutil


@dataclass
class ArtifactCleanupPolicy:
    cleanup_intermediate_files: bool = True
    keep_concat_cache: bool = False
    keep_source_tail_cache: bool = False
    keep_watermark_cache: bool = False
    keep_generated_metadata: bool = False
    keep_job_summary: bool = True
    cleanup_failed_task_files: bool = False


def cleanup_job_artifacts(output_root: Path, policy: ArtifactCleanupPolicy) -> dict:
    result = {
        "policy": asdict(policy),
        "removed": [],
        "retained": [],
        "warnings": [],
        "removed_bytes": 0,
    }
    output_root = Path(output_root)
    if not output_root.exists():
        return result

    # Never allow cleanup to operate on a path that is not an existing
    # directory. The caller owns the output root; this function only removes
    # known intermediate artifacts below it.
    if not output_root.is_dir():
        result["warnings"].append({"path": str(output_root), "error": "output root is not a directory"})
        return result

    # The concat source is only a working input for the current job.  Remove
    # it even when the broader intermediate-file cleanup is disabled; keeping
    # it remains an explicit opt-in via keep_concat_cache.
    if not policy.cleanup_intermediate_files:
        if not policy.keep_concat_cache:
            for directory in _output_directories(output_root):
                for path in directory.glob("_concat_*.mp4"):
                    _remove_path(path, result)
        result["removed_mb"] = round(result["removed_bytes"] / (1024 * 1024), 2)
        return result

    for directory in _output_directories(output_root):
        _cleanup_output_dir(directory, policy, result)

    result["removed_mb"] = round(result["removed_bytes"] / (1024 * 1024), 2)
    return result


def _output_directories(output_root: Path) -> list[Path]:
    directories = [output_root]
    directories.extend(p for p in output_root.rglob("*") if p.is_dir())
    return directories


def _cleanup_output_dir(output_dir: Path, policy: ArtifactCleanupPolicy, result: dict) -> None:
    removable_dirs = ["_tail_outputs", "_body_tmp", "_faded_tmp", "analysis_proxy", ".tmp"]
    conditional_dirs = [
        ("_source_tail", policy.keep_source_tail_cache),
        ("watermark_cache", policy.keep_watermark_cache),
        # Watermarked/normalized ending assets are reusable watermark work.
        # They follow the existing cache-retention switch rather than leaving
        # hidden output directories behind when cleanup is requested.
        ("_delivery_cache", policy.keep_watermark_cache),
    ]

    for name in removable_dirs:
        _remove_path(output_dir / name, result)

    for name, keep in conditional_dirs:
        path = output_dir / name
        if keep:
            if path.exists():
                result["retained"].append(str(path))
        else:
            _remove_path(path, result)

    for path in output_dir.glob("_concat_*.mp4"):
        if policy.keep_concat_cache:
            result["retained"].append(str(path))
        else:
            _remove_path(path, result)

    for pattern in (
        "_temp_base_*.mp4",
        "*.__watermark__.mp4",
        "*.__resolution__.mp4",
        "*.tmp.mp4",
        "*.part",
        "*.part.*",
        "*.tmp",
        "_intro_*.mp4",
        "_outro_*.mp4",
        "_tail_trim_*.mp4",
        "_plan_*.mp4",
        "_tmp_*.mp4",
        "_lst_*.txt",
        "_concat_list.txt",
    ):
        for path in output_dir.glob(pattern):
            _remove_path(path, result)

    if not policy.keep_generated_metadata:
        for pattern in (
            "manifest.json",
            "result_manifest.json",
            "source_tail_manifest.json",
        ):
            for path in output_dir.glob(pattern):
                _remove_path(path, result)

    if not policy.keep_job_summary:
        _remove_path(output_dir / "job_summary.json", result)


def _remove_path(path: Path, result: dict) -> None:
    if not path.exists():
        return
    try:
        size = _path_size(path)
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        result["removed"].append(str(path))
        result["removed_bytes"] += size
    except Exception as exc:
        result["warnings"].append({"path": str(path), "error": str(exc)})


def _path_size(path: Path) -> int:
    try:
        if path.is_file():
            return path.stat().st_size
        total = 0
        for child in path.rglob("*"):
            if child.is_file():
                total += child.stat().st_size
        return total
    except Exception:
        return 0
