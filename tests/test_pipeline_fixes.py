from __future__ import annotations

import asyncio
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.media.analysis_proxy import analysis_proxy_dimensions, should_use_analysis_proxy
from app.media.delivery_renderer import _build_command
from app.media import source_tail_assets
from app.media.scene_detect import fallback_uniform_scenes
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
    _guard_concat_duration_metadata,
    _remove_job_temp_roots,
)
from app.pipeline.performance import (
    analysis_proxy_timeout_seconds,
    assert_duration_supported,
    scene_detect_timeout_seconds,
)
from app.providers import sensevoice
from app.services.video_scan import is_duration_supported, probe_duration_sec
from shared.protocol.schemas import MAX_VIDEO_DURATION_SEC


def test_nvenc_encode_args_enforce_target_and_maxrate():
    args = nvenc_encode_args(4000, 5200)
    assert "-cq" not in args
    assert "0" not in args[args.index("-b:v") + 1:args.index("-maxrate")]
    assert args[args.index("-b:v") + 1] == "4000k"
    assert args[args.index("-maxrate") + 1] == "5200k"


@pytest.mark.parametrize("actual_gpu", [True, False])
def test_cuda_worker_native_exit_restarts_only_a_gpu_attempt(tmp_path, monkeypatch, actual_gpu):
    audio = tmp_path / "speech.wav"
    audio.write_bytes(b"w" * 100)
    monkeypatch.setattr(sensevoice, "_worker_environment", lambda: {})
    monkeypatch.setattr(sensevoice, "_windows_whisper_backends", lambda env: ())
    attempts = []

    def run_worker(command, *, env, **kwargs):
        attempts.append(env.get("LHS_ASR_DEVICE"))
        output = Path(command[-1])
        if len(attempts) == 1:
            if actual_gpu:
                output.with_suffix(".gpu").touch()
            return SimpleNamespace(returncode=1, stdout="", stderr="native crash")
        output.write_text(json.dumps({
            "schema_version": 1, "status": "ok", "device": "cpu",
            "segments": [{"start": 0.0, "end": 1.0, "text": "speech"}],
        }), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sensevoice.subprocess, "run", run_worker)
    if actual_gpu:
        result = sensevoice._transcribe_faster_whisper_sync(audio, 1.0)
        assert [item.text for item in result] == ["speech"]
        assert attempts == [None, "cpu"]
    else:
        with pytest.raises(RuntimeError, match="native crash"):
            sensevoice._transcribe_faster_whisper_sync(audio, 1.0)
        assert attempts == [None]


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
    monkeypatch.setattr("app.media.gpu_accel._list_video_controllers", lambda: ["NVIDIA GeForce"])
    assert encoder_attempts() == ("nvenc", "nvenc", "cpu")


@pytest.mark.parametrize(
    ("controllers", "expected"),
    [
        (["AMD Radeon RX 7900 XTX"], ("amf", "cpu")),
        (["AMD Radeon RX 7900 XTX", "NVIDIA GeForce"], ("nvenc", "amf", "cpu")),
    ],
)
def test_encoder_selection_prefers_installed_gpus(monkeypatch, controllers, expected):
    monkeypatch.setattr("app.media.gpu_accel._list_video_controllers", lambda: controllers)
    assert encoder_attempts(mode="auto") == expected
    assert encoder_attempts(mode="cpu") == ("cpu",)
    args = _video_encode_args("amf", 4000, max_bitrate_kbps=5200)
    assert args[args.index("-c:v") + 1] == "h264_amf"
    assert args[args.index("-maxrate") + 1] == "5200k"


@pytest.mark.parametrize("failure", ["unavailable", "native_exit", "timeout", None])
def test_amd_whisper_worker_falls_back_only_after_failure(monkeypatch, tmp_path, failure):
    audio = tmp_path / "speech.wav"
    audio.write_bytes(b"w" * 100)
    monkeypatch.setattr(sensevoice, "_worker_environment", lambda: {})
    monkeypatch.setattr(sensevoice, "_windows_whisper_backends", lambda env: ("rocm",))
    attempts = []

    def run_worker(command, *, env, timeout, **kwargs):
        backend = env.get("LHS_ASR_GPU_ATTEMPT")
        attempts.append(backend or env.get("LHS_ASR_DEVICE"))
        output = Path(command[-1])
        if backend == "rocm" and failure == "timeout":
            raise subprocess.TimeoutExpired(command, timeout)
        if backend == "rocm" and failure == "native_exit":
            return SimpleNamespace(returncode=1, stdout="", stderr="hip crash")
        if backend == "rocm" and failure == "unavailable":
            payload = {"schema_version": 1, "status": "retry", "error": "no compatible ROCm device"}
        else:
            payload = {
                "schema_version": 1, "status": "ok", "device": "cuda" if backend else "cpu",
                "gpu_backend": backend, "segments": [{"start": 0, "end": 1, "text": "speech"}],
            }
        output.write_text(json.dumps(payload), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sensevoice.subprocess, "run", run_worker)
    assert [item.text for item in sensevoice._transcribe_faster_whisper_sync(audio, 1.0)] == ["speech"]
    assert attempts == (["rocm", "cpu"] if failure else ["rocm"])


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


def test_scene_detection_timeouts_are_adaptive_and_env_overridable(monkeypatch):
    assert analysis_proxy_timeout_seconds(0) == 300.0
    assert analysis_proxy_timeout_seconds(3600) == 1080.0
    assert scene_detect_timeout_seconds(0) == 1200.0
    assert scene_detect_timeout_seconds(3600) == 1740.0

    monkeypatch.setenv("LHS_ANALYSIS_PROXY_TIMEOUT_SEC", "9999")
    monkeypatch.setenv("LHS_SCENE_DETECT_TIMEOUT_SEC", "invalid")
    assert analysis_proxy_timeout_seconds(10) == 3600.0
    assert scene_detect_timeout_seconds(10) == 1200.0


def test_video_duration_limit_allows_1200_minutes_and_rejects_longer():
    assert MAX_VIDEO_DURATION_SEC == 1200 * 60
    assert_duration_supported(1200 * 60)
    assert is_duration_supported(1200 * 60) is True

    with pytest.raises(ValueError, match="Video exceeds 1200 minute limit"):
        assert_duration_supported((1200 * 60) + 1)
    assert is_duration_supported((1200 * 60) + 1) is False


def test_concat_duration_guard_prefers_episode_map_for_inflated_metadata():
    time_map = [(0.0, 180.0, 1), (180.0, 360.0, 2), (360.0, 5400.0, 30)]

    assert _guard_concat_duration_metadata((1200 * 60) + 1, time_map, drama="老婆的毒闺蜜") == 5400.0
    assert _guard_concat_duration_metadata(5401.0, time_map, drama="老婆的毒闺蜜") == 5401.0


def test_ingest_uses_episode_map_when_concat_duration_metadata_is_inflated(monkeypatch, tmp_path: Path):
    from app.media.ffmpeg_utils import VideoMetadata
    from app.pipeline import nodes

    class Emitter:
        async def stage_start(self, stage):
            return None

        async def stage_complete(self, stage, percent):
            return None

    async def inflated_probe(_path):
        return VideoMetadata(
            duration_sec=(1200 * 60) + 1,
            width=720,
            height=1280,
            fps=25.0,
            codec="h264",
        )

    runtime = SimpleNamespace(
        video_path=str(tmp_path / "concat.mp4"),
        duration_sec=90 * 60,
        metadata=None,
        episode_time_map=[(0.0, 30 * 180.0, 30)],
    )
    monkeypatch.setattr(nodes, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(nodes, "probe_video", inflated_probe)

    asyncio.run(nodes.ingest_node({"runtime": runtime, "emitter": Emitter()}))

    assert runtime.duration_sec == 90 * 60
    assert runtime.metadata.duration_sec == 90 * 60


def test_source_body_reuses_full_source_when_no_tail_exists(monkeypatch, tmp_path: Path):
    source = tmp_path / "episode.mp4"
    source.write_bytes(b"source")
    output_dir = tmp_path / "temp"
    calls: list[tuple[str, str, float, bool]] = []

    def fake_probe(_path):
        return {
            "duration": 180.0,
            "has_video": True,
            "has_audio": True,
            "width": 720,
            "height": 1280,
            "video_bitrate_kbps": 2000,
        }

    def fake_extract(input_path, output_path, end_time, use_gpu=False):
        calls.append((input_path, output_path, end_time, use_gpu))
        Path(output_path).write_bytes(b"normalized")
        return True

    monkeypatch.setattr(source_tail_assets, "probe_media_info", fake_probe)
    monkeypatch.setattr(source_tail_assets, "extract_body_segment", fake_extract)
    monkeypatch.setattr(source_tail_assets, "_verify_extracted", lambda *_args: True)

    body_paths, manifest, tails = source_tail_assets.generate_source_tail_assets(
        [str(source)],
        str(output_dir),
        [
            {
                "source": str(source),
                "boundary_status": source_tail_assets.BOUNDARY_STATUS_CONFIRMED_NO_TAIL,
                "body_end_local_seconds": 180.0,
                "tail_asset_start_local_seconds": 180.0,
                "tail_end_local_seconds": 180.0,
            }
        ],
        use_gpu=False,
    )

    assert body_paths == [str(source)]
    assert calls == []
    assert manifest[0]["body_path"] == body_paths[0]
    assert tails == []


def test_source_body_extracts_when_a_tail_cut_is_required(monkeypatch, tmp_path: Path):
    source = tmp_path / "episode.mp4"
    source.write_bytes(b"source")
    output_dir = tmp_path / "temp"
    calls: list[tuple[str, str, float, bool]] = []

    monkeypatch.setattr(source_tail_assets, "probe_media_info", lambda _path: {
        "duration": 180.0,
        "has_video": True,
        "has_audio": True,
        "width": 720,
        "height": 1280,
        "video_bitrate_kbps": 2000,
    })

    def fake_extract(input_path, output_path, end_time, use_gpu=False):
        calls.append((input_path, output_path, end_time, use_gpu))
        Path(output_path).write_bytes(b"body")
        return True

    monkeypatch.setattr(source_tail_assets, "extract_body_segment", fake_extract)
    monkeypatch.setattr(source_tail_assets, "_verify_extracted", lambda *_args: True)

    body_paths, manifest, tails = source_tail_assets.generate_source_tail_assets(
        [str(source)],
        str(output_dir),
        [{
            "source": str(source),
            "boundary_status": source_tail_assets.BOUNDARY_STATUS_RELIABLE,
            "body_end_local_seconds": 170.0,
            "tail_asset_start_local_seconds": 170.0,
            "tail_end_local_seconds": 170.0,
        }],
        use_gpu=False,
    )

    expected_body = str(output_dir / "source_body" / "000_body.mp4")
    assert body_paths == [expected_body]
    assert calls == [(str(source), expected_body, 170.0, False)]
    assert manifest[0]["body_path"] == expected_body
    assert tails == []


def test_source_body_can_keep_boundary_without_exporting_tail(monkeypatch, tmp_path: Path):
    source = tmp_path / "episode.mp4"
    source.write_bytes(b"source")
    cut_points = []

    def extract_body(_source, output, end_time, use_gpu=False):
        cut_points.append(end_time)
        Path(output).write_bytes(b"body")
        return True

    def unexpected_tail(*args, **kwargs):
        pytest.fail("Body-only preprocessing must not encode a tail asset")

    monkeypatch.setattr(source_tail_assets, "probe_media_info", lambda _path: {"duration": 180.0})
    monkeypatch.setattr(source_tail_assets, "extract_body_segment", extract_body)
    monkeypatch.setattr(source_tail_assets, "extract_tail_segment", unexpected_tail)
    body_paths, manifest, tails = source_tail_assets.generate_source_tail_assets(
        [str(source)], str(tmp_path / "work"), [{
            "source": str(source),
            "boundary_status": source_tail_assets.BOUNDARY_STATUS_RELIABLE,
            "body_end_local_seconds": 170.0,
            "tail_asset_start_local_seconds": 170.0,
            "tail_end_local_seconds": 180.0,
        }], extract_source_tails=False,
    )

    assert cut_points == [170.0]
    assert Path(body_paths[0]).is_file()
    assert manifest[0]["tail_duration_seconds"] == 10.0
    assert manifest[0]["tail_asset_path"] == ""
    assert not (tmp_path / "work" / "source_tail").exists()
    assert tails == []


def test_source_body_rebuilds_continuous_timestamps(monkeypatch, tmp_path: Path):
    source = tmp_path / "episode.mp4"
    output = tmp_path / "body.mp4"
    source.write_bytes(b"source")
    captured: dict[str, list[str]] = {}

    monkeypatch.setattr(
        source_tail_assets,
        "probe_media_info",
        lambda _path: {
            "duration": 180.0,
            "has_video": True,
            "has_audio": True,
            "width": 720,
            "height": 1280,
            "video_bitrate_kbps": 2000,
        },
    )

    def fake_run(command, _label):
        captured["command"] = command
        output.write_bytes(b"normalized")
        return True, ""

    monkeypatch.setattr(source_tail_assets, "_run_ffmpeg_command", fake_run)

    assert source_tail_assets.extract_body_segment(str(source), str(output), 180.0) is True
    command = captured["command"]
    assert command[command.index("-vf") + 1] == "setpts=N/(FRAME_RATE*TB)"
    assert command[command.index("-af") + 1] == "aresample=async=1:first_pts=0,asetpts=N/SR/TB"


@pytest.mark.parametrize(("vendor", "gpu_encoder"), [("AMD Radeon", "h264_amf"), ("NVIDIA GeForce", "h264_nvenc")])
def test_source_body_falls_back_to_cpu_after_gpu_failure(monkeypatch, tmp_path: Path, vendor, gpu_encoder):
    source = tmp_path / "episode.mp4"
    output = tmp_path / "body.mp4"
    source.write_bytes(b"source")
    attempts: list[str] = []
    monkeypatch.setattr("app.media.gpu_accel._list_video_controllers", lambda: [vendor])

    monkeypatch.setattr(source_tail_assets, "probe_media_info", lambda _path: {
        "duration": 180.0,
        "has_video": True,
        "has_audio": True,
        "width": 720,
        "height": 1280,
        "video_bitrate_kbps": 2000,
    })

    def fake_run(command, _label):
        codec = command[command.index("-c:v") + 1]
        attempts.append(codec)
        if codec == gpu_encoder:
            return False, "正文片段提取 failed: No capable devices found"
        output.write_bytes(b"cpu-body")
        return True, ""

    monkeypatch.setattr(source_tail_assets, "_run_ffmpeg_command", fake_run)

    assert source_tail_assets.extract_body_segment(
        str(source), str(output), 170.0, use_gpu=True
    ) is True
    assert attempts == [gpu_encoder, "libx264"]
    assert output.read_bytes() == b"cpu-body"


def test_source_body_rejects_invalid_nvenc_timestamps_after_success(monkeypatch, tmp_path: Path):
    source = tmp_path / "episode.mp4"
    output = tmp_path / "body.mp4"
    source.write_bytes(b"source")
    attempts = []
    monkeypatch.setattr(source_tail_assets, "encoder_attempts", lambda **_: ("h264_nvenc", "libx264"))

    def fake_probe(path):
        return {
            "duration": 170.0,
            "has_video": True,
            "has_audio": True,
            "video_duration": 170.0,
            "audio_duration": 170.0,
            "video_start_time": 1707.57 if Path(path).read_bytes() == b"h264_nvenc" else 0.02,
        }

    def fake_run(command, _label):
        codec = command[command.index("-c:v") + 1]
        if codec == "h264_nvenc":
            assert command[command.index("-bf") + 1] == "0"
        else:
            assert "-bf" not in command
        attempts.append(codec)
        output.write_bytes(codec.encode())
        return True, ""

    monkeypatch.setattr(source_tail_assets, "probe_media_info", fake_probe)
    monkeypatch.setattr(source_tail_assets, "_run_ffmpeg_command", fake_run)

    assert source_tail_assets.extract_body_segment(str(source), str(output), 170.0, use_gpu=True)
    assert attempts == ["h264_nvenc", "libx264"]
    assert output.read_bytes() == b"libx264"


def test_probe_video_prefers_video_duration_over_inflated_audio_duration(monkeypatch):
    from app.media import ffmpeg_utils

    async def fake_run_cmd(_args):
        return (
            0,
            json.dumps(
                {
                    "format": {"duration": "72010"},
                    "streams": [
                        {"codec_type": "video", "duration": "180", "width": 720, "height": 1280,
                         "avg_frame_rate": "25/1", "codec_name": "h264"},
                        {"codec_type": "audio", "duration": "72010", "codec_name": "aac",
                         "sample_rate": "48000", "channels": 2},
                    ],
                }
            ),
            "",
        )

    monkeypatch.setattr(ffmpeg_utils, "run_cmd", fake_run_cmd)
    monkeypatch.setattr(ffmpeg_utils, "_ffprobe_cmd", lambda: "ffprobe")

    metadata = asyncio.run(ffmpeg_utils.probe_video(Path("episode.mp4")))

    assert metadata.duration_sec == 180.0


def test_probe_media_info_prefers_video_duration_over_inflated_container(monkeypatch):
    from app.media import media_probe

    monkeypatch.setattr(
        media_probe,
        "_probe",
        lambda _path: {
            "format": {"duration": "72010"},
            "streams": [
                {"codec_type": "video", "duration": "180", "width": 720, "height": 1280,
                 "avg_frame_rate": "25/1", "codec_name": "h264"},
                {"codec_type": "audio", "duration": "72010", "codec_name": "aac",
                 "sample_rate": "48000", "channels": 2},
            ],
        },
    )

    info = media_probe.probe_media_info(Path("episode.mp4"))

    assert info["duration"] == 180.0


def test_scan_duration_uses_consistent_media_probe(monkeypatch, tmp_path: Path):
    from app.services import video_scan

    async def fake_probe(_path):
        return SimpleNamespace(duration_sec=180.0)

    monkeypatch.setattr(video_scan, "probe_video", fake_probe)

    assert asyncio.run(probe_duration_sec(tmp_path / "episode.mp4")) == 180.0


def test_backend_bundled_schema_keeps_duration_limit_in_sync():
    schema_path = Path(__file__).resolve().parents[1] / "backend" / "shared" / "protocol" / "schemas.py"
    spec = importlib.util.spec_from_file_location("backend_shared_protocol_schemas", schema_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    assert module.MAX_VIDEO_DURATION_SEC == MAX_VIDEO_DURATION_SEC


def test_uniform_scene_fallback_matches_sampling_profile():
    scenes = fallback_uniform_scenes(45.0)
    assert [(scene.start, scene.end) for scene in scenes] == [
        (0.0, 8.0), (8.0, 16.0), (16.0, 24.0), (24.0, 32.0),
        (32.0, 40.0), (40.0, 45.0),
    ]


def test_scene_detection_timeout_degrades_and_completes(monkeypatch, tmp_path: Path):
    from app.pipeline import nodes

    class Emitter:
        def __init__(self):
            self.progress_events = []
            self.completed = []

        async def stage_start(self, stage):
            return None

        async def progress(self, stage, percent, message=None):
            self.progress_events.append((stage, percent, message))

        async def stage_complete(self, stage, percent):
            self.completed.append((stage, percent))

    async def proxy(*_args, **_kwargs):
        return SimpleNamespace(
            path=tmp_path / "analysis.mp4",
            used_proxy=True,
            width=540,
            height=960,
            decode_mode="cached",
            encoder="cached",
            cache_hit=True,
        )

    async def blocked_to_thread(*_args, **_kwargs):
        await asyncio.sleep(1)

    async def config():
        return SimpleNamespace(use_gpu=False, enable_transnet=False)

    runtime = SimpleNamespace(
        video_path=str(tmp_path / "source.mp4"),
        output_dir=str(tmp_path),
        duration_sec=45.0,
        analysis_video_path="",
        analysis_proxy_used=False,
        analysis_proxy_width=0,
        analysis_proxy_height=0,
        analysis_proxy_mode="source",
        scenes=[],
    )
    emitter = Emitter()
    monkeypatch.setattr(nodes, "get_app_config", config)
    monkeypatch.setattr(nodes, "ensure_analysis_proxy", proxy)
    monkeypatch.setattr(nodes, "analysis_proxy_timeout_seconds", lambda _duration: 1.0)
    monkeypatch.setattr(nodes, "scene_detect_timeout_seconds", lambda _duration: 0.01)
    monkeypatch.setattr(nodes.asyncio, "to_thread", blocked_to_thread)

    asyncio.run(nodes.scene_detect_node({"runtime": runtime, "emitter": emitter}))

    assert [(scene.start, scene.end) for scene in runtime.scenes] == [
        (0.0, 8.0), (8.0, 16.0), (16.0, 24.0), (24.0, 32.0),
        (32.0, 40.0), (40.0, 45.0),
    ]
    assert emitter.completed
    assert any(message == "正在扫描场景切换" for _, _, message in emitter.progress_events)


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


@pytest.mark.parametrize("single_drama", [False, True])
def test_job_temp_cleanup_does_not_depend_on_persisted_video_path(tmp_path: Path, single_drama: bool):
    title = "Don't Save Me, Bad Boy"
    drama_dir = tmp_path / title

    class Task:
        video_stem = title
        video_path = str(tmp_path / "output" / title / "_concat_Drama.mp4")

    class Job:
        folder_path = str(drama_dir if single_drama else tmp_path)
        video_tasks = [Task()]

    temp_dir = create_task_temp_dir(drama_dir, "job-1")
    (temp_dir / "concat" / "_concat_Drama.mp4").write_bytes(b"working")
    other_job_dir = create_task_temp_dir(drama_dir, "job-2")
    _remove_job_temp_roots(Job(), "job-1")

    assert not temp_dir.exists()
    assert other_job_dir.exists()
    _remove_job_temp_roots(Job(), "job-2")
    assert not (drama_dir / "_highlight_temp").exists()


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


def test_tail_asr_uses_the_wav_and_keeps_late_dialogue(monkeypatch, tmp_path):
    from app.pipeline.types import AsrSegment
    from app.providers import sensevoice

    wav = tmp_path / "probe.wav"
    probe = {
        "status": "ok",
        "probe_start_local_seconds": 70.0,
        "probe_end_local_seconds": 100.0,
        "video_path": str(tmp_path / "silent-probe.mp4"),
        "audio_path": str(wav),
    }
    monkeypatch.setattr(tail_boundary_fusion, "extract_tail_probe", lambda *_: probe)
    monkeypatch.setattr(tail_boundary_fusion, "detect_audio_tail", lambda *_: {"status": "ok", "signals": []})
    monkeypatch.setattr(tail_boundary_fusion, "detect_visual_tail", lambda *_: {"status": "ok", "terminal_black_start_seconds": 22.0})
    monkeypatch.setattr(tail_boundary_fusion, "detect_tail_scene", lambda *_: {"status": "ok"})

    def asr(path, duration, enabled):
        assert (path, duration, enabled) == (wav, 30.0, True)
        return [AsrSegment(22.0, 27.0, "你听我说完")]

    monkeypatch.setattr(sensevoice, "transcribe_video_sync", asr)
    result = tail_boundary_fusion.detect_tail_boundary(tmp_path / "source.mp4", tmp_path, enable_yolo=False, enable_clip=False)

    assert result["sensevoice"]["last_speech_end_seconds"] == 27.0
    assert result["body_end_local_seconds"] == 97.0

    monkeypatch.setattr(tail_boundary_fusion, "detect_visual_tail", lambda *_: {"status": "ok"})
    monkeypatch.setattr(tail_boundary_fusion, "detect_tail_scene", lambda *_: {"status": "ok", "scene_cut_seconds": 26.0})
    result = tail_boundary_fusion.detect_tail_boundary(tmp_path / "source.mp4", tmp_path, enable_yolo=False, enable_clip=False)
    assert result["boundary_status"] == "confirmed_no_tail"
    assert result["body_end_local_seconds"] == 100.0


def test_tail_skips_semantic_scan_when_terminal_dialogue_vetoes_every_candidate(monkeypatch, tmp_path):
    from app.pipeline.types import AsrSegment
    from app.providers import sensevoice, yolo_clip

    probe = {
        "status": "ok", "probe_start_local_seconds": 70.0, "probe_end_local_seconds": 100.0,
        "video_path": str(tmp_path / "probe.mp4"), "audio_path": str(tmp_path / "probe.wav"),
    }
    monkeypatch.setattr(tail_boundary_fusion, "extract_tail_probe", lambda *_: probe)
    monkeypatch.setattr(tail_boundary_fusion, "detect_audio_tail", lambda *_: {"status": "ok", "signals": []})
    monkeypatch.setattr(tail_boundary_fusion, "detect_visual_tail", lambda *_: {"status": "ok", "terminal_black_start_seconds": 29.5})
    monkeypatch.setattr(tail_boundary_fusion, "detect_tail_scene", lambda *_: {"status": "ok"})

    def semantic(*_args, **_kwargs):
        raise AssertionError("Terminal dialogue already vetoes every possible cut")

    monkeypatch.setattr(yolo_clip, "analyze_tail_window", semantic)
    observed_languages = []

    def asr(*_args, **_kwargs):
        observed_languages.append(sensevoice.asr_job_language.get())
        return [AsrSegment(27, 29.82, "Listen to me.")]

    monkeypatch.setattr(sensevoice, "transcribe_video_sync", asr)
    token = sensevoice.asr_job_language.set("en")
    try:
        result = tail_boundary_fusion.detect_tail_boundary(tmp_path / "source.mp4", tmp_path)
    finally:
        sensevoice.asr_job_language.reset(token)
    assert observed_languages == ["en"]
    assert result["boundary_status"] == "confirmed_no_tail"
    assert result["body_end_local_seconds"] == 100.0
    assert result["semantic"]["reason"] == "terminal_dialogue"
