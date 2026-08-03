from __future__ import annotations

from app.media.scene_detect import SceneSegment
from app.pipeline.types import AsrSegment, AudioPeak, VisionEvent
from app.providers.ocr import _collect_text, extract_ocr_signal
from app.providers.sensevoice import _timestamp_bounds
from app.providers import transnet
from app.services.highlight_scoring import _score_scene


def test_fallback_asr_is_not_used_as_highlight_evidence():
    scene = SceneSegment(1, 0.0, 6.0)
    fallback = AsrSegment(
        0.0,
        6.0,
        "你居然背叛了我",
        confidence=0.0,
        is_fallback=True,
        source="fallback",
    )

    candidate = _score_scene(scene, [fallback], [], [])

    assert candidate.signals["speech_keyword_score"] == 0.0


def test_vision_score_uses_motion_and_semantic_events_not_sample_count():
    scene = SceneSegment(1, 0.0, 6.0)
    event = VisionEvent(
        timestamp=2.0,
        motion_score=0.8,
        semantic_scores={"action": 0.7, "emotion": 0.6},
    )

    candidate = _score_scene(scene, [], [event], [AudioPeak(1.0, 2.0, 0.0)])

    assert candidate.signals["visual_action_score"] == 0.8
    assert candidate.signals["clip_semantic_score"] == 0.6


def test_asr_timestamp_parser_accepts_millisecond_token_pairs():
    assert _timestamp_bounds([[120, 320], [350, 880]], chunk_dur=10.0) == (0.12, 0.88)


def test_end_card_ocr_signal_reduces_candidate_score():
    scene = SceneSegment(1, 0.0, 6.0)
    clean = _score_scene(scene, [], [VisionEvent(timestamp=1.0, clip_score=0.8)], [])
    end_card = _score_scene(
        scene,
        [],
        [VisionEvent(timestamp=1.0, clip_score=0.8, is_end_card=True)],
        [],
    )

    assert end_card.signals["end_card_penalty"] == 1.0
    assert end_card.score < clean.score


def test_ocr_parser_marks_end_card_copy_without_optional_runtime(monkeypatch):
    lines = _collect_text([[[[0, 0], [1, 0]], ("点击全集", 0.95)]])
    assert lines == [("点击全集", 0.95)]

    monkeypatch.setattr("app.providers.ocr._load_ocr", lambda: None)
    assert extract_ocr_signal(object(), enabled=True).text == ""


def test_transnet_adapter_uses_timestamped_scenes(monkeypatch, tmp_path):
    class FakeModel:
        def detect_scenes(self, _path):
            return [{"start_time": "1.0", "end_time": "3.0"}]

    monkeypatch.setattr(transnet, "_load_model", lambda: FakeModel())
    assert transnet.detect_transnet_scenes(tmp_path / "source.mp4", 10.0) == [(1.0, 3.0)]
