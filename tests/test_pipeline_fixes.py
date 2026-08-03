from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.media.analysis_proxy import analysis_proxy_dimensions, should_use_analysis_proxy
from app.media.delivery_renderer import _build_command
from app.media import tail_boundary_fusion
from app.media.tail_boundary_fusion import _fuse_boundary_candidates
from app.media.gpu_accel import (
    GpuInfo,
    VideoAccelCapabilities,
    decode_input_args,
    encoder_attempts,
    encode_args,
    nvenc_encode_args,
    video_accel_mode,
)
from app.media.video_commands import _video_encode_args
from app.services.temp_workspace import (
    atomic_write_json,
    create_task_temp_dir,
    safe_remove_empty_temp_root,
    safe_remove_tree,
)
from app.services.pipeline_service import (
    _fallback_unresolved_tail_boundary,
    _remove_job_temp_roots,
)


def test_nvenc_encode_args_enforce_target_and_maxrate():
    args = nvenc_encode_args(4000, 5200)
    assert "-cq" not in args
    assert "0" not in args[args.index("-b:v") + 1:args.index("-maxrate")]
    assert args[args.index("-b:v") + 1] == "4000k"
    assert args[args.index("-maxrate") + 1] == "5200k"


def test_encode_args_keeps_nvenc_first_when_probe_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        "app.media.gpu_accel._detect",
        lambda: GpuInfo(encoder="h264_nvenc", available=False),
    )
    args = encode_args(2000, 2600)
    assert args[args.index("-c:v") + 1] == "h264_nvenc"


def test_video_accel_mode_cpu_is_an_explicit_opt_out(monkeypatch):
    monkeypatch.setenv("LHS_VIDEO_ACCEL_MODE", "cpu")
    assert video_accel_mode() == "cpu"
    assert encoder_attempts() == ("cpu",)
    args = encode_args(2000, 2600)
    assert args[args.index("-c:v") + 1] == "libx264"


def test_video_accel_mode_require_gpu_retries_nvenc_then_falls_back_to_cpu(monkeypatch):
    monkeypatch.setenv("LHS_VIDEO_ACCEL_MODE", "require_gpu")
    assert encoder_attempts() == ("nvenc", "nvenc", "cpu")


def test_decode_input_args_keep_cpu_filter_frames_in_system_memory(monkeypatch):
    monkeypatch.setattr(
        "app.media.gpu_accel.video_accel_capabilities",
        lambda: VideoAccelCapabilities(cuda=True, nvdec_h264=True, nvenc_h264=True),
    )
    hybrid = decode_input_args("h264", keep_frames_on_gpu=False)
    full_gpu = decode_input_args("h264", keep_frames_on_gpu=True)

    assert hybrid[:2] == ["-hwaccel", "cuda"]
    assert "-hwaccel_output_format" not in hybrid
    assert full_gpu[-2:] == ["-hwaccel_output_format", "cuda"]
    assert decode_input_args("mpeg2video") == []


def test_portrait_analysis_proxy_defaults_to_540x960():
    assert analysis_proxy_dimensions(1080, 1920) == (540, 960)
    assert analysis_proxy_dimensions(720, 1280) == (540, 960)
    assert should_use_analysis_proxy(1080, 1920, 60.0) is True
    assert should_use_analysis_proxy(540, 960, 600.0) is False


def test_single_pass_delivery_command_has_one_video_encode_and_no_body_scale(tmp_path):
    source = tmp_path / "source.mp4"
    ending = tmp_path / "ending.mp4"
    output = tmp_path / "output.part.mp4"
    media = [
        SimpleNamespace(duration_sec=10.0, audio_codec="aac"),
        SimpleNamespace(duration_sec=1.0, audio_codec="aac"),
    ]
    command = _build_command(
        source,
        [ending],
        media,
        output,
        3.0,
        5.0,
        6.0,
        540,
        960,
        25,
        ["-hwaccel", "cuda"],
        "nvenc",
        4000,
        "canvas.png",
        "",
    )

    filter_graph = command[command.index("-filter_complex") + 1]
    assert command.count("-c:v") == 1
    assert "[0:v]scale=" not in filter_graph
    assert "[1:v]scale=540:960" in filter_graph
    assert "concat=n=2:v=1:a=1" in filter_graph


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


def test_unresolved_tail_boundary_uses_conservative_source_tail_fallback(monkeypatch, tmp_path: Path):
    episode = tmp_path / "episode.mp4"
    episode.write_bytes(b"placeholder")
    monkeypatch.setattr(
        "app.services.pipeline_service.probe_media_info",
        lambda _path: {"has_video": True, "duration": 42.0},
    )

    result = _fallback_unresolved_tail_boundary(
        {"source": str(episode), "boundary_status": "unresolved", "reason": "detectors_unavailable"},
        episode,
    )

    assert result["boundary_status"] == "fallback_fixed_duration"
    assert result["body_end_local_seconds"] == 42.0
    assert result["tail_asset_start_local_seconds"] == 42.0
    assert result["fallbacks"][-1]["type"] == "unresolved_boundary_fixed_duration_source_tail"


def test_unresolved_tail_boundary_rejects_unplayable_source(monkeypatch, tmp_path: Path):
    episode = tmp_path / "broken.mp4"
    monkeypatch.setattr(
        "app.services.pipeline_service.probe_media_info",
        lambda _path: {"has_video": False, "duration": 0.0},
    )

    try:
        _fallback_unresolved_tail_boundary({"boundary_status": "unresolved"}, episode)
    except RuntimeError as exc:
        assert "源视频不可用于保守兜底" in str(exc)
    else:
        raise AssertionError("unplayable source must not be silently accepted")


def test_tail_boundary_fusion_requires_corroborating_evidence():
    result = _fuse_boundary_candidates(
        [
            {"time": 22.0, "signal": "terminal_silence", "family": "audio", "weight": 0.42},
            {"time": 22.4, "signal": "adaptive_scene_cut", "family": "scene", "weight": 0.30},
            {"time": 28.0, "signal": "local_scene_cut", "family": "scene", "weight": 0.24},
        ],
        0.0,
        30.0,
    )

    assert result is not None
    assert result["boundary_status"] == "reliable"
    assert result["body_end_local_seconds"] == 22.0
    assert {item["family"] for item in result["evidence"]} == {"audio", "scene"}


def test_tail_boundary_fusion_does_not_use_weak_lone_scene_cut():
    result = _fuse_boundary_candidates(
        [{"time": 25.0, "signal": "local_scene_cut", "family": "scene", "weight": 0.24}],
        0.0,
        30.0,
    )

    assert result is None


def test_tail_boundary_detector_records_multi_signal_audit_data(monkeypatch, tmp_path: Path):
    probe = {
        "status": "ok",
        "probe_start_local_seconds": 70.0,
        "probe_end_local_seconds": 100.0,
        "video_path": str(tmp_path / "probe.mp4"),
        "audio_path": str(tmp_path / "probe.wav"),
    }
    monkeypatch.setattr(tail_boundary_fusion, "extract_tail_probe", lambda *_args: probe)
    monkeypatch.setattr(
        tail_boundary_fusion,
        "detect_audio_tail",
        lambda *_args: {"status": "ok", "terminal_silence_start_seconds": 20.0, "signals": ["terminal_silence"]},
    )
    monkeypatch.setattr(
        tail_boundary_fusion,
        "detect_visual_tail",
        lambda *_args: {"status": "ok", "terminal_black_start_seconds": 20.5, "signals": ["terminal_black"]},
    )
    monkeypatch.setattr(
        tail_boundary_fusion,
        "detect_tail_scene",
        lambda *_args: {"status": "ok", "scene_cut_seconds": None, "signals": []},
    )

    result = tail_boundary_fusion.detect_tail_boundary(
        tmp_path / "episode.mp4",
        tmp_path,
        enable_sensevoice=False,
        enable_yolo=False,
        enable_clip=False,
    )

    assert result["boundary_status"] == "reliable"
    assert result["body_end_local_seconds"] == 90.0
    assert result["tail_type"] == "terminal_silence+terminal_black"
    assert {item["signal"] for item in result["boundary_evidence"]} == {"terminal_silence", "terminal_black"}
