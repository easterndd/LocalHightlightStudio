from __future__ import annotations

import json

from app.pipeline.nodes import _derive_start_variants
from app.pipeline.types import HighlightCandidate
from app.providers.deepseek import _pad_ranked_clips
from app.services.pipeline_service import _collect_output_documents, _exact_output_count_met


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


def test_exact_output_contract_rejects_reduced_plan_and_overproduction():
    assert _exact_output_count_met(30, 30) is True
    assert _exact_output_count_met(30, 12) is False
    assert _exact_output_count_met(30, 31) is False
    assert _exact_output_count_met(0, 0) is False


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
