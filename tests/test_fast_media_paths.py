from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from subprocess import TimeoutExpired

import pytest
from structlog.testing import capture_logs

from app.media import ffmpeg_utils


def test_media_subprocess_obeys_explicit_timeout():
    with pytest.raises(TimeoutExpired):
        asyncio.run(ffmpeg_utils.run_cmd([sys.executable, "-c", "import time; time.sleep(10)"], timeout=0.2))


def test_media_subprocess_cancellation_reaps_the_selector_fallback(monkeypatch):
    children = []
    popen = subprocess.Popen

    async def unsupported(*_args, **_kwargs):
        raise NotImplementedError()

    def start(*args, **kwargs):
        child = popen(*args, **kwargs)
        children.append(child)
        return child

    async def cancel_running_child():
        running = asyncio.create_task(ffmpeg_utils.run_cmd([sys.executable, "-c", "import time; time.sleep(30)"]))
        while not children:
            await asyncio.sleep(0)
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        assert children[0].poll() is not None

    monkeypatch.setattr(asyncio, "create_subprocess_exec", unsupported)
    monkeypatch.setattr(subprocess, "Popen", start)
    asyncio.run(asyncio.wait_for(cancel_running_child(), timeout=5))


def test_concat_reencode_keeps_final_picture_when_last_audio_ends_early(tmp_path):
    if not ffmpeg_utils.ffmpeg_available():
        pytest.skip("FFmpeg is required")
    inputs = [tmp_path / "first.mp4", tmp_path / "last.mp4"]
    for path, video_seconds, audio_seconds, colour in (
        (inputs[0], 2, 2, "red"), (inputs[1], 5, 0.5, "blue"),
    ):
        subprocess.run([
            ffmpeg_utils._ffmpeg_cmd(), "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color={colour}:s=160x90:r=25:d={video_seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=600:duration={audio_seconds}",
            "-c:v", "libx264", "-c:a", "aac", str(path),
        ], check=True, timeout=30)

    output = tmp_path / "concat.mp4"
    asyncio.run(ffmpeg_utils._concat_filter_reencode(inputs, output))
    _, video, audio = asyncio.run(ffmpeg_utils._probe_duration_candidates(output))
    assert video == pytest.approx(7, abs=0.15)
    assert audio == pytest.approx(7, abs=0.15)


@pytest.mark.parametrize("gpu_times_out,cpu_succeeds", [(False, True), (True, True), (False, False)])
def test_resolution_conversion_retries_cpu_and_keeps_ffmpeg_errors(monkeypatch, tmp_path, gpu_times_out, cpu_succeeds):
    output = tmp_path / "converted.mp4"
    output.write_bytes(b"previous output")
    encoders = []

    async def fake_probe(_source):
        return ffmpeg_utils.VideoMetadata(60, 1080, 1920, 30, "h264")

    async def fake_run(args):
        assert "-hide_banner" in args and args[args.index("-loglevel") + 1] == "error"
        encoder = args[args.index("-c:v") + 1]
        encoders.append(encoder)
        staged = Path(args[-1])
        assert not staged.exists()
        if encoder == "h264_nvenc":
            staged.write_bytes(b"partial GPU output")
            if gpu_times_out:
                raise TimeoutExpired(args, 600, stderr=b"[h264_nvenc] No capable devices found")
            return 1, "", "[h264_nvenc] No capable devices found"
        if not cpu_succeeds:
            return 1, "", "[libx264] Error opening encoder"
        staged.write_bytes(b"CPU output")
        return 0, "", ""

    monkeypatch.setenv("LHS_VIDEO_ACCEL_MODE", "auto")
    monkeypatch.setattr(ffmpeg_utils, "probe_video", fake_probe)
    monkeypatch.setattr(ffmpeg_utils, "run_cmd", fake_run)
    monkeypatch.setattr(ffmpeg_utils, "_ffmpeg_cmd", lambda: "ffmpeg")

    with capture_logs() as logs:
        if cpu_succeeds:
            asyncio.run(ffmpeg_utils._scale_to_resolution(tmp_path / "input.mp4", output, 720, 1280))
        else:
            with pytest.raises(RuntimeError, match="Error opening encoder"):
                asyncio.run(ffmpeg_utils._scale_to_resolution(tmp_path / "input.mp4", output, 720, 1280))

    assert encoders == ["h264_nvenc", "libx264"]
    assert "[h264_nvenc] No capable devices found" in logs[0]["error"]
    assert output.read_bytes() == (b"CPU output" if cpu_succeeds else b"previous output")
    assert list(tmp_path.iterdir()) == [output]


def test_concat_time_base_preflight_keeps_stream_copy_for_matching_inputs(monkeypatch, tmp_path):
    async def fake_run(_args):
        return 0, json.dumps({"streams": [{"time_base": "1/15360"}]}), ""

    monkeypatch.setattr(ffmpeg_utils, "run_cmd", fake_run)

    assert not asyncio.run(ffmpeg_utils._concat_requires_timestamp_rebuild([
        tmp_path / "01.mp4", tmp_path / "02.mp4",
    ]))


def test_concat_time_base_preflight_rebuilds_mixed_inputs(monkeypatch, tmp_path):
    async def fake_run(args):
        time_base = "1/30" if Path(args[-1]).name == "01.mp4" else "1/15360"
        return 0, json.dumps({"streams": [{"time_base": time_base}]}), ""

    monkeypatch.setattr(ffmpeg_utils, "run_cmd", fake_run)

    assert asyncio.run(ffmpeg_utils._concat_requires_timestamp_rebuild([
        tmp_path / "01.mp4", tmp_path / "02.mp4",
    ]))


def test_concat_audio_preflight_rebuilds_mixed_audio_timelines(monkeypatch, tmp_path):
    async def fake_run(args):
        sample_rate = "44100" if Path(args[-1]).name == "01.mp4" else "48000"
        return 0, json.dumps({
            "streams": [{"time_base": f"1/{sample_rate}", "sample_rate": sample_rate}],
        }), ""

    monkeypatch.setattr(ffmpeg_utils, "run_cmd", fake_run)

    assert asyncio.run(ffmpeg_utils._concat_requires_audio_rebuild([
        tmp_path / "01.mp4", tmp_path / "02.mp4",
    ]))


def test_concat_filter_reencode_falls_back_to_cpu(monkeypatch, tmp_path):
    output = tmp_path / "joined.mp4"
    calls: list[list[str]] = []

    async def fake_probe(_paths):
        return [
            {"has_video": True, "has_audio": True, "duration": 10.0},
            {"has_video": True, "has_audio": True, "duration": 12.0},
        ]

    async def fake_run(args, *, timeout=None):
        assert timeout == 180
        calls.append(args)
        if "-c:v" in args and args[args.index("-c:v") + 1] == "h264_nvenc":
            return 1, "", "No capable devices found"
        output.write_bytes(b"joined")
        return 0, "", ""

    monkeypatch.setattr(ffmpeg_utils, "_probe_concat_inputs", fake_probe)
    monkeypatch.setattr(ffmpeg_utils, "run_cmd", fake_run)

    asyncio.run(ffmpeg_utils._concat_filter_reencode([
        tmp_path / "01.mp4", tmp_path / "02.mp4",
    ], output))

    assert len(calls) == 2
    assert all(args[args.index("-fps_mode:v") + 1] == "vfr" for args in calls)
    assert all(args[args.index("-enc_time_base:v") + 1] == "1:90000" for args in calls)
    assert calls[-1][calls[-1].index("-c:v") + 1] == "libx264"
    filter_graph = calls[-1][calls[-1].index("-filter_complex") + 1]
    assert "aformat=sample_rates=48000:channel_layouts=stereo" in filter_graph
    assert "concat=n=2:v=1:a=1" in filter_graph


def test_long_mixed_concat_limits_each_decoder_and_preserves_vfr(monkeypatch, tmp_path):
    from app.media import gpu_accel

    clips = [tmp_path / f"episode-{index}.mp4" for index in range(36)]
    output = tmp_path / "merged.mp4"
    calls = []

    async def fake_probe(paths):
        return [{"has_video": True, "has_audio": True, "duration": 1.0} for _ in paths]

    async def fake_run(args, *, timeout=None):
        calls.append(args)
        if args[args.index("-c:v") + 1] == "h264_nvenc":
            return 1, "", "Failed to allocate packet"
        output.write_bytes(b"test media")
        return 0, "", ""

    monkeypatch.setattr(gpu_accel, "encoder_attempts", lambda: ["nvenc", "cpu"])
    monkeypatch.setattr(ffmpeg_utils, "_probe_concat_inputs", fake_probe)
    monkeypatch.setattr(ffmpeg_utils, "run_cmd", fake_run)
    asyncio.run(ffmpeg_utils._concat_filter_reencode(clips, output))

    assert [args[args.index("-c:v") + 1] for args in calls] == ["h264_nvenc", "libx264"]
    for args in calls:
        assert args[args.index("-filter_complex_threads") + 1] == "2"
        for index, argument in enumerate(args):
            if argument == "-i":
                assert args[index - 2 : index] == ["-threads:v", "1"]
        assert args[args.index("-fps_mode:v") + 1] == "vfr"
        assert "-shortest" not in args
    cpu_options = calls[-1][calls[-1].index("libx264") + 1 :]
    assert cpu_options[cpu_options.index("-threads:v") + 1] == "4"


def test_gpu_batch_unsafe_timestamp_uses_existing_fallback(monkeypatch, tmp_path):
    from app.media import gpu_accel

    clips = [tmp_path / f"episode-{index}.mp4" for index in range(8)]
    output = tmp_path / "merged.mp4"
    calls = []

    async def fake_probe(paths):
        return [{"has_video": True, "has_audio": True, "duration": 1.0,
                 "video": {"codec_name": "h264", "width": 1080, "height": 1920, "pix_fmt": "yuv420p"}}
                for _ in paths]

    async def fake_run(args, *, timeout=None):
        calls.append(args)
        Path(args[-1]).write_bytes(b"test media")
        return 0, "", "Invalid DTS" if "-hwaccel" in args else ""

    monkeypatch.setattr(gpu_accel, "encoder_attempts", lambda: ["nvenc", "cpu"])
    monkeypatch.setattr(gpu_accel, "video_accel_capabilities",
                        lambda: gpu_accel.VideoAccelCapabilities(cuda=True, nvdec_h264=True, nvenc_h264=True))
    monkeypatch.setattr(ffmpeg_utils, "_probe_concat_inputs", fake_probe)
    monkeypatch.setattr(ffmpeg_utils, "run_cmd", fake_run)
    with capture_logs() as logs:
        asyncio.run(ffmpeg_utils._concat_filter_reencode(clips, output))

    assert output.read_bytes() == b"test media"
    assert ["-hwaccel" in args for args in calls] == [True, False]
    assert any(log["event"] == "concat_nvdec_batches_fallback" for log in logs)
    assert not list(tmp_path.glob(".concat-nvdec-*"))


def test_smart_concat_fails_instead_of_omitting_an_unreadable_trim(monkeypatch, tmp_path):
    episodes = [tmp_path / "01.mp4", tmp_path / "02.mp4"]

    async def probe(_path):
        return ffmpeg_utils.VideoMetadata(10.0, 1080, 1920, 30.0, "h264", audio_codec="aac")

    async def no_overlap(*_args):
        return 0.0

    async def freeze(*_args, **_kwargs):
        return 2.0

    async def fail(*_args, **_kwargs):
        return 1, "", "could not read frame"

    monkeypatch.setattr(ffmpeg_utils, "probe_video", probe)
    monkeypatch.setattr(ffmpeg_utils, "_detect_audio_overlap", no_overlap)
    monkeypatch.setattr(ffmpeg_utils, "_detect_freeze_at_end", freeze)
    monkeypatch.setattr(ffmpeg_utils, "_run_video_encoders", fail)
    monkeypatch.setattr(ffmpeg_utils, "run_cmd", fail)

    with pytest.raises(RuntimeError, match=r"episode 1 could not be trimmed: could not read frame"):
        asyncio.run(ffmpeg_utils.smart_concat(episodes, tmp_path / "joined.mp4"))


def test_smart_concat_uses_original_episodes_when_no_trim_is_required(monkeypatch, tmp_path):
    episodes = [tmp_path / "01.mp4", tmp_path / "02.mp4"]
    output = tmp_path / "joined.mp4"
    captured: dict[str, object] = {}

    async def fake_probe(_path):
        return ffmpeg_utils.VideoMetadata(
            duration_sec=10.0,
            width=720,
            height=1280,
            fps=25.0,
            codec="h264",
            audio_codec="aac",
            sample_rate=48000,
            channels=2,
        )

    async def fake_overlap(*_args):
        return 0.0

    async def fake_freeze(*_args, **_kwargs):
        return 0.0

    async def fake_concat(paths, target):
        captured["paths"] = list(paths)
        captured["target"] = target

    monkeypatch.setattr(ffmpeg_utils, "probe_video", fake_probe)
    monkeypatch.setattr(ffmpeg_utils, "_detect_audio_overlap", fake_overlap)
    monkeypatch.setattr(ffmpeg_utils, "_detect_freeze_at_end", fake_freeze)
    monkeypatch.setattr(ffmpeg_utils, "_concat_demuxer", fake_concat)

    result = asyncio.run(ffmpeg_utils.smart_concat(episodes, output))

    assert captured["paths"] == episodes
    assert captured["target"] == output
    assert result == [(0.0, 10.0, 1), (10.0, 20.0, 2)]


def test_smart_concat_keeps_fast_path_when_duration_is_consistent(monkeypatch, tmp_path):
    episodes = [tmp_path / "01.mp4", tmp_path / "02.mp4"]
    output = tmp_path / "joined.mp4"
    captured: dict[str, object] = {}

    async def fake_probe(_path):
        return ffmpeg_utils.VideoMetadata(
            duration_sec=10.0,
            width=720,
            height=1280,
            fps=25.0,
            codec="h264",
            audio_codec="aac",
            sample_rate=48000,
            channels=2,
        )

    async def fake_overlap(*_args):
        return 0.0

    async def fake_freeze(*_args, **_kwargs):
        return 0.0

    async def fake_concat(paths, target, **kwargs):
        captured["paths"] = list(paths)
        captured["target"] = target
        captured["kwargs"] = kwargs

    monkeypatch.setattr(ffmpeg_utils, "probe_video", fake_probe)
    monkeypatch.setattr(ffmpeg_utils, "_detect_audio_overlap", fake_overlap)
    monkeypatch.setattr(ffmpeg_utils, "_detect_freeze_at_end", fake_freeze)
    monkeypatch.setattr(ffmpeg_utils, "_concat_demuxer", fake_concat)

    result = asyncio.run(ffmpeg_utils.smart_concat(episodes, output))

    assert captured["paths"] == episodes
    assert captured["target"] == output
    assert captured["kwargs"] == {}
    assert result == [(0.0, 10.0, 1), (10.0, 20.0, 2)]
