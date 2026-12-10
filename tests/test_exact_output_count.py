from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.pipeline.nodes import _build_output_shortfall_reason, _derive_start_variants
from app.pipeline.types import HighlightCandidate
from app.providers.deepseek import _pad_ranked_clips
from app.services import pipeline_service
from app.services.pipeline_service import _collect_output_documents, _summarize_output_documents
from shared.protocol.schemas import JobStatus


def _candidate(start: float, rank: int) -> HighlightCandidate:
    return HighlightCandidate(
        start=start,
        end=start + 8.0,
        scene_id=rank,
        score=60.0 - rank,
        rank=rank,
    )


def test_exact_candidate_plan_fills_requested_count_beyond_llm_seed_count():
    seeds = [_candidate(float(index * 120), index + 1) for index in range(6)]

    planned = _derive_start_variants(
        seeds,
        count=30,
        duration_sec=3600.0,
        episode_time_map=[(0.0, 1800.0, 1), (1800.0, 3600.0, 2)],
        source_tail_manifest=[],
    )

    assert len(planned) == 30
    assert len({round(item.start, 2) for item in planned}) == 30


def test_deepseek_seed_padding_obeys_requested_count():
    seeds = [_candidate(float(index * 60), index + 1) for index in range(8)]

    ranked = _pad_ranked_clips(
        list(seeds),
        seeds,
        asr_segments=[],
        duration_sec=600.0,
        target_count=3,
    )

    assert len(ranked) == 3


def test_output_shortfall_reason_explains_candidate_and_render_failures():
    reason = _build_output_shortfall_reason(
        requested=30,
        rendered=12,
        attempted=18,
        attempt_failures=[{"error": "watermark validation failed"}],
    )

    assert "可用及可衍生候选不足" in reason
    assert "1 次候选渲染或后处理失败" in reason
    assert "watermark validation failed" in reason


def test_output_summary_is_scoped_to_current_job_directories(tmp_path):
    current = tmp_path / "Drama_current"
    stale = tmp_path / "Drama_old"
    current.mkdir()
    stale.mkdir()
    (current / "manifest.json").write_text(
        json.dumps({"planned_clip_count": 30, "rendered_clip_count": 30}),
        encoding="utf-8",
    )
    (stale / "manifest.json").write_text(
        json.dumps({"planned_clip_count": 12, "rendered_clip_count": 12}),
        encoding="utf-8",
    )

    outputs = _collect_output_documents(tmp_path, output_dirs=[current])

    assert len(outputs) == 1
    assert outputs[0]["output_dir"] == str(current)
    assert outputs[0]["planned_clip_count"] == 30


def test_output_summary_treats_count_shortfall_as_warning_not_failure(tmp_path):
    current = tmp_path / "Drama_current"
    current.mkdir()
    (current / "manifest.json").write_text(
        json.dumps(
            {
                "planned_clip_count": 30,
                "rendered_clip_count": 12,
                "failed_clip_count": 0,
                "output_shortfall_count": 18,
            }
        ),
        encoding="utf-8",
    )

    outputs = _collect_output_documents(tmp_path, output_dirs=[current])
    metrics = _summarize_output_documents(outputs)

    assert metrics == {
        "planned_clips": 30,
        "rendered_clips": 12,
        "failed_clips": 0,
        "shortfall_clips": 18,
    }


def test_output_summary_keeps_explicit_zero_with_older_videos_in_same_directory(tmp_path):
    current = tmp_path / "Drama_current"
    current.mkdir()
    (current / "previous-run.mp4").touch()
    (current / "manifest.json").write_text(
        json.dumps({"planned_clip_count": 2, "rendered_clip_count": 0, "output_shortfall_count": 2}),
        encoding="utf-8",
    )

    outputs = _collect_output_documents(tmp_path, output_dirs=[current])
    assert outputs[0]["clip_count"] == 0
    assert outputs[0]["video_files"] == []
    assert _summarize_output_documents(outputs)["rendered_clips"] == 0


@pytest.mark.parametrize("cancelled, expected", [(False, JobStatus.FAILED), (True, JobStatus.CANCELLED)])
def test_job_finalization_requires_output_and_preserves_cancelled_status(tmp_path, monkeypatch, cancelled, expected):
    output = tmp_path / "Drama"
    output.mkdir()
    job = SimpleNamespace(video_tasks=[SimpleNamespace(status=JobStatus.DONE, output_dir=str(output))],
                          user_name="tester", final_video_bitrate_kbps=4000)
    update = AsyncMock()
    broadcast = AsyncMock()
    monkeypatch.setattr(pipeline_service, "get_job", AsyncMock(return_value=job))
    monkeypatch.setattr(pipeline_service, "get_job_counters", AsyncMock(return_value=(1, 0, 0, 1)))
    monkeypatch.setattr(pipeline_service, "is_cancel_requested", AsyncMock(return_value=cancelled))
    monkeypatch.setattr(pipeline_service, "get_app_config", AsyncMock(return_value=SimpleNamespace()))
    monkeypatch.setattr(pipeline_service, "update_job_status", update)
    monkeypatch.setattr(pipeline_service.ws_hub, "broadcast", broadcast)
    monkeypatch.setattr(pipeline_service, "_remove_job_temp_roots", lambda *_args: None)

    asyncio.run(pipeline_service._finalize_job("test-job", tmp_path))

    summary = json.loads((tmp_path / "job_summary_test-job.json").read_text(encoding="utf-8"))
    assert summary["final_status"] == expected.value
    assert summary["rendered_clips"] == 0
    assert update.await_args.kwargs["status"] == expected
    assert broadcast.await_args.args[1].final_status == expected
