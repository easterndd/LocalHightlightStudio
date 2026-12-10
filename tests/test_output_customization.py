"""Acceptance tests for delivery filenames and final-video bitrate."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException


ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = ROOT / "backend"
DESKTOP_ROOT = ROOT / "desktop"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api.routes.jobs import _validate_final_video_bitrate
from app.core.database import fetch_one, init_db
from app.media import media_probe, watermark_renderer
from app.pipeline.nodes import _resolve_portrait_conversion
from app.media.narrative_naming import (
    build_delivery_filename,
    sanitize_user_name,
)
from app.services.job_repository import create_job
from app.services.video_scan import ScanResult, ScannedDrama, ScannedVideo

if str(DESKTOP_ROOT) not in sys.path:
    sys.path.insert(0, str(DESKTOP_ROOT))

from core.api_job_controller import ApiJobController
from core.config_manager import ConfigManager, PipelineConfig
from shared.protocol.schemas import CreateJobRequest
from ui.widgets.config_panel import ConfigPanel, build_output_filename_preview


def _value_after(args: list[str], flag: str) -> str:
    return args[args.index(flag) + 1]


def test_delivery_filename_and_desktop_preview_match_contract():
    expected = "素代-GZXY-出师表：见龙在田-原片-0715-张三-BCZF-接8.mp4"
    assert build_delivery_filename(
        "出师表：见龙在田",
        "张三",
        [1, 7],
        current_date=date(2026, 7, 15),
        random_code="BCZF",
    ) == expected
    assert build_output_filename_preview(
        "张三",
        date(2026, 7, 15),
    ) == "素代-GZXY-示例剧名-原片-0715-张三-ABCD-接8.mp4"


def test_user_name_is_windows_safe_and_has_fallback():
    assert sanitize_user_name("张/三:*?") == "张_三_"
    assert sanitize_user_name('   .<>:"/\\|?*') == "name"
    assert sanitize_user_name("甲" * 40) == "甲" * 32


def test_config_panel_realtime_preview_and_round_trip(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    panel = ConfigPanel()
    panel.user_name_edit.setText("张三")
    panel.final_video_bitrate_spin.setValue(6000)

    assert "张三" in panel.output_filename_preview.text()
    assert panel.get_config()["user_name"] == "张三"
    assert panel.get_config()["final_video_bitrate_kbps"] == 6000

    panel.set_config({"user_name": "李四", "final_video_bitrate_kbps": 8000})
    assert "李四" in panel.output_filename_preview.text()
    assert panel.final_video_bitrate_spin.value() == 8000
    panel.deleteLater()
    app.processEvents()


def test_config_panel_shows_the_resolution_that_will_be_submitted(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    panel = ConfigPanel()
    panel.resolution_preset_radio.setChecked(True)
    index = panel.output_resolution_preset_combo.findData("landscape_720p")
    panel.output_resolution_preset_combo.setCurrentIndex(index)
    panel._on_output_resolution_changed()

    config = panel.get_config()
    assert config["output_resolution_mode"] == "preset"
    assert config["output_resolution_preset"] == "landscape_720p"
    assert "实际提交：1280x720" in panel.output_resolution_hint.text()
    panel.deleteLater()
    app.processEvents()


def test_desktop_job_payload_explicitly_disables_portrait_conversion():
    config = PipelineConfig(
        drama_folder=r"D:\\input",
        convert_to_portrait=False,
        output_resolution_mode="preset",
        output_resolution_preset="landscape_720p",
    )
    controller = ApiJobController(config)
    payload = controller._build_create_job_payload()

    assert payload["convert_to_portrait"] is False
    assert payload["blur_strength"] == 10
    assert CreateJobRequest(**payload).convert_to_portrait is False


def test_landscape_delivery_suppresses_conflicting_portrait_conversion():
    landscape = SimpleNamespace(
        convert_to_portrait=True,
        output_resolution_mode="preset",
        output_resolution_preset="landscape_720p",
    )
    portrait = SimpleNamespace(
        convert_to_portrait=True,
        output_resolution_mode="preset",
        output_resolution_preset="portrait_720p",
    )

    assert _resolve_portrait_conversion(landscape, 1280, 720) == (
        False,
        "landscape_target_conflict",
    )
    assert _resolve_portrait_conversion(portrait, 1280, 720) == (True, "enabled")


def test_config_panel_reflows_between_wide_and_compact_layouts(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    panel = ConfigPanel()

    panel.set_compact_mode(True)
    compact_episode = panel.config_grid.getItemPosition(
        panel.config_grid.indexOf(panel.episode_card)
    )
    compact_output = panel.config_grid.getItemPosition(
        panel.config_grid.indexOf(panel.output_card)
    )
    compact_mode = panel.config_grid.getItemPosition(
        panel.config_grid.indexOf(panel.mode_card)
    )
    assert compact_episode == (0, 0, 1, 1)
    assert compact_output == (0, 1, 1, 1)
    assert compact_mode == (3, 0, 1, 2)

    panel.set_compact_mode(False)
    wide_episode = panel.config_grid.getItemPosition(
        panel.config_grid.indexOf(panel.episode_card)
    )
    wide_output = panel.config_grid.getItemPosition(
        panel.config_grid.indexOf(panel.output_card)
    )
    wide_ending = panel.config_grid.getItemPosition(
        panel.config_grid.indexOf(panel.ending_card)
    )
    wide_mode = panel.config_grid.getItemPosition(
        panel.config_grid.indexOf(panel.mode_card)
    )
    assert wide_episode == (0, 0, 1, 1)
    assert wide_output == (0, 1, 1, 1)
    assert wide_ending == (0, 2, 1, 1)
    assert wide_mode == (2, 0, 1, 3)
    panel.deleteLater()
    app.processEvents()


def test_legacy_config_migrates_final_bitrate(tmp_path: Path):
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "user_name": "张三",
                "video_bitrate_target_kbps": 6100,
                "highlight_mode": "keep_source_tail_only",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    loaded = ConfigManager(str(config_path)).load()

    assert loaded.user_name == "张三"
    assert loaded.final_video_bitrate_kbps == 6100
    persisted = json.loads(config_path.read_text(encoding="utf-8"))
    assert persisted["final_video_bitrate_kbps"] == 6100


@pytest.mark.parametrize("value", [799, 50001])
def test_final_bitrate_request_validation_rejects_out_of_range(value: int):
    with pytest.raises(HTTPException) as exc_info:
        _validate_final_video_bitrate(value)
    assert exc_info.value.status_code == 400


def test_final_bitrate_is_saved_in_job_snapshot(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AI_CLIPPER_DATA_DIR", str(tmp_path / "app-data"))
    input_root = tmp_path / "input"
    drama_dir = input_root / "出师表：见龙在田"
    drama_dir.mkdir(parents=True)
    episode_path = drama_dir / "第1集.mp4"
    episode_path.write_bytes(b"placeholder")
    scan_result = ScanResult(
        dramas=[
            ScannedDrama(
                name=drama_dir.name,
                folder_path=drama_dir,
                cover_image_path=None,
                synopsis="",
                episodes=[
                    ScannedVideo(
                        path=episode_path,
                        stem=episode_path.stem,
                        duration_sec=1.0,
                    )
                ],
            )
        ],
        total_episodes=1,
        total_videos=1,
    )

    async def scenario():
        await init_db()
        job = await create_job(
            input_root,
            scan_result,
            episode_range=1,
            user_name="张三",
            final_video_bitrate_kbps=6000,
            output_dir=str(tmp_path / "output"),
        )
        row = await fetch_one(
            "SELECT user_name, final_video_bitrate_kbps FROM jobs WHERE id = ?",
            (job.id,),
        )
        return job, row

    job, row = asyncio.run(scenario())
    assert job.user_name == "张三"
    assert job.final_video_bitrate_kbps == 6000
    assert row["user_name"] == "张三"
    assert row["final_video_bitrate_kbps"] == 6000


@pytest.mark.parametrize("codec, expected_encoder", [("nvenc", "h264_nvenc"), ("cpu", "libx264")])
def test_final_watermark_encoder_uses_exact_user_bitrate(codec: str, expected_encoder: str):
    args = watermark_renderer.build_final_watermark_encode_args(codec, 6000)
    assert _value_after(args, "-c:v") == expected_encoder
    assert _value_after(args, "-b:v") == "6000k"
    assert _value_after(args, "-minrate") == "6000k"
    assert _value_after(args, "-maxrate") == "6000k"
    assert _value_after(args, "-bufsize") == "12000k"


def test_cpu_fallback_keeps_same_user_bitrate(tmp_path: Path, monkeypatch):
    output_path = tmp_path / "final.mp4"
    commands: list[list[str]] = []

    def fake_run(command, _duration):
        commands.append(command)
        Path(command[-1]).write_bytes(b"encoded")
        return len(commands) == 2, 1.0, "nvenc unavailable"

    monkeypatch.setattr(watermark_renderer, "_run_ffmpeg_progress", fake_run)
    monkeypatch.setattr(watermark_renderer, "_validate_watermark_output", lambda *_: True)

    ok = watermark_renderer._run_watermark_encode(
        ["ffmpeg", "-i", "input.mp4"],
        "input.mp4",
        str(output_path),
        6000,
        1.0,
        audio_copy=True,
    )

    assert ok is True
    assert output_path.exists()
    assert len(commands) == 2
    assert _value_after(commands[0], "-c:v") == "h264_nvenc"
    assert _value_after(commands[1], "-c:v") == "libx264"
    for command in commands:
        assert _value_after(command, "-b:v") == "6000k"
        assert _value_after(command, "-minrate") == "6000k"
        assert _value_after(command, "-maxrate") == "6000k"


def test_legacy_watermark_branch_explicitly_maps_video(monkeypatch):
    captured: dict[str, list[str]] = {}

    def fake_encode(common_args, *_args, **_kwargs):
        captured["common_args"] = common_args
        return True

    monkeypatch.setattr(watermark_renderer, "_run_watermark_encode", fake_encode)
    assert watermark_renderer._run_vf(
        "input.mp4",
        "output.mp4",
        "drawtext=text=test",
        "",
        6000,
        1.0,
    ) is True
    args = captured["common_args"]
    assert args[args.index("-map") + 1] == "0:v:0"


def test_legacy_watermark_uses_font_file_without_fontconfig(monkeypatch):
    monkeypatch.setattr(
        watermark_renderer.os.path,
        "exists",
        lambda path: str(path).endswith("simhei.ttf"),
    )
    vf = watermark_renderer._build_legacy_vf("验收剧名")
    assert "fontfile=" in vf
    assert "simhei.ttf" in vf
    assert "font='SimHei'" not in vf


@pytest.mark.parametrize(
    "actual, expected_status",
    [(5400, "within_target"), (6000, "within_target"), (6600, "within_target"), (5399, "invalid")],
)
def test_final_bitrate_probe_uses_ten_percent_tolerance(
    actual: int,
    expected_status: str,
    monkeypatch,
):
    monkeypatch.setattr(
        media_probe,
        "probe_media_info",
        lambda _path: {"video_bitrate_kbps": actual},
    )
    result = media_probe.validate_target_video_bitrate("final.mp4", 6000)
    assert result == {
        "target_kbps": 6000,
        "lower_kbps": 5400,
        "upper_kbps": 6600,
        "actual_video_kbps": actual,
        "status": expected_status,
    }
@pytest.mark.parametrize("via_websocket", [True, False])
def test_job_completion_reports_zero_output_as_failure(monkeypatch, via_websocket):
    controller = ApiJobController(None)
    status = {
        "status": "done",
        "output_metrics": {"planned_clips": 1, "rendered_clips": 0},
    }
    monkeypatch.setattr(controller, "_fetch_job_status", lambda: status)
    monkeypatch.setattr(controller, "_fetch_job_clips", lambda: {})
    completions, progress, results = [], [], []
    controller.processing_finished.connect(lambda ok, message: completions.append((ok, message)))
    controller.progress_updated.connect(lambda *args: progress.append(args))
    controller.result_details_ready.connect(results.append)

    if via_websocket:
        controller._handle_event({"type": "job_complete", "final_status": "done"}, 1, 1, 0)
    else:
        controller._finish_job(1, 0, status, "done")

    assert completions == [(False, "任务失败：设置 1 个，实际产出 0 个。")]
    assert progress[-1][-1] == "任务失败"
    assert results[-1]["status"] == "failed"
