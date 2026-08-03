from __future__ import annotations

import asyncio
from pathlib import Path

from app.media import ffmpeg_utils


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

