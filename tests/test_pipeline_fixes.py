from __future__ import annotations

import json
from pathlib import Path

from app.media.gpu_accel import encode_args
from app.media.video_commands import _video_encode_args
from app.services.temp_workspace import (
    atomic_write_json,
    create_task_temp_dir,
    safe_remove_empty_temp_root,
    safe_remove_tree,
)
from app.services.pipeline_service import _remove_job_temp_roots


def test_nvenc_encode_args_enforce_target_and_maxrate():
    args = encode_args(4000, 5200)
    assert "-cq" not in args
    assert "0" not in args[args.index("-b:v") + 1:args.index("-maxrate")]
    assert args[args.index("-b:v") + 1] == "4000k"
    assert args[args.index("-maxrate") + 1] == "5200k"


def test_cpu_encode_args_honor_codec_and_limits():
    args = _video_encode_args("cpu", 2000, max_bitrate_kbps=2600)
    assert args[args.index("-c:v") + 1] == "libx264"
    assert args[args.index("-b:v") + 1] == "2000k"
    assert args[args.index("-maxrate") + 1] == "2600k"


def test_temp_workspace_is_atomic_and_idempotently_removed(tmp_path: Path):
    temp_dir = create_task_temp_dir(tmp_path / "Drama", "job-1")
    state_path = temp_dir / "state" / "resume_state.json"
    atomic_write_json(state_path, {"state_version": 1, "job_id": "job-1"})
    assert json.loads(state_path.read_text(encoding="utf-8"))["job_id"] == "job-1"
    assert safe_remove_tree(temp_dir)[0] is True
    assert safe_remove_tree(temp_dir)[0] is True


def test_empty_temp_root_is_removed_but_active_jobs_are_preserved(tmp_path: Path):
    drama_dir = tmp_path / "Drama"
    temp_root = drama_dir / "_highlight_temp"
    temp_dir = create_task_temp_dir(drama_dir, "job-1")

    assert safe_remove_empty_temp_root(temp_root) == (False, "temp root is not empty")
    assert safe_remove_tree(temp_dir)[0] is True
    assert safe_remove_empty_temp_root(temp_root) == (True, "")
    assert not temp_root.exists()


def test_job_temp_cleanup_does_not_depend_on_persisted_video_path(tmp_path: Path):
    class Task:
        video_stem = "Drama"
        video_path = str(tmp_path / "output" / "Drama" / "_concat_Drama.mp4")

    class Job:
        folder_path = str(tmp_path)
        video_tasks = [Task()]

    temp_dir = create_task_temp_dir(tmp_path / "Drama", "job-1")
    (temp_dir / "concat" / "_concat_Drama.mp4").write_bytes(b"working")
    _remove_job_temp_roots(Job(), "job-1")

    assert not temp_dir.exists()
    assert not (tmp_path / "Drama" / "_highlight_temp").exists()
