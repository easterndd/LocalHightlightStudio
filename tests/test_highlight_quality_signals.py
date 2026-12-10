from __future__ import annotations

import asyncio
import sys
from json import loads
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from app.media.scene_detect import SceneSegment
from app.pipeline.clip_selection import DialogueBoundaries, overlap_with_rendered
from app.pipeline.nodes import _derive_start_variants, _plan_delivery_window, _select_diverse_clips
from app.pipeline.performance import get_sampling_profile
from app.pipeline.types import AsrSegment, AsrWord, AudioPeak, HighlightCandidate, VisionEvent
from app.providers import asr_worker, deepseek, transnet, yolo_clip
from app.providers.ocr import _collect_text, extract_ocr_signal
from app.providers.sensevoice import _timestamp_bounds
from app.services.highlight_scoring import _score_scene, supplement_story_candidates
from shared.protocol.schemas import AppConfig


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


@pytest.mark.parametrize(
    ("language", "text"),
    [("en", "Wait, it was you!"), ("pt", "Foi VOCÊ!"), ("es", "¡Fuiste tú!"),
     ("vi", "Thì ra anh đã biết."), ("th", "เขาบอกความจริงกับฉันแล้ว")],
)
def test_supported_languages_add_dialogue_evidence_in_original_text(language, text):
    scene = SceneSegment(1, 0.0, 6.0)
    candidate = _score_scene(scene, [AsrSegment(0.0, 6.0, text, language=language)], [], [])
    assert candidate.signals["speech_keyword_score"] > 0.0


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


def test_vision_encodes_prompts_once_and_keeps_clip_when_yolo_fails(monkeypatch):
    import torch

    class FakeClip(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.weight = torch.nn.Parameter(torch.ones(1))
            self.text_calls = 0
            self.image_calls = 0

        def encode_text(self, tokens):
            self.text_calls += 1
            return torch.ones((len(tokens), 2))

        def encode_image(self, image):
            self.image_calls += 1
            return torch.ones((1, 2))

    def unavailable_yolo():
        raise RuntimeError("missing YOLO weights")

    def preprocess(image):
        assert image.mode == "RGB"
        return torch.zeros(3, 8, 8)

    def load_clip():
        return clip, preprocess, lambda prompts: torch.arange(len(prompts))

    clip = FakeClip()
    capture = Mock()
    capture.isOpened.return_value = True
    capture.get.return_value = 25.0
    capture.read.return_value = (True, np.zeros((8, 8, 3), dtype=np.uint8))
    monkeypatch.setattr(yolo_clip, "open_sampling_capture", lambda path: capture)
    monkeypatch.setattr(yolo_clip, "_load_yolo", unavailable_yolo)
    monkeypatch.setattr(yolo_clip, "_load_clip", load_clip)
    events, _ = yolo_clip.analyze_scenes(
        Path("sample.mp4"), [SceneSegment(0, 0.0, 8.0)], get_sampling_profile(8.0), True, True,
    )

    assert len(events) == clip.image_calls == 2
    assert clip.text_calls == 1
    assert all(event.clip_score > 0 and not event.labels for event in events)


def test_frame_sampler_keeps_exact_targets_and_recovers_from_grab_failure():
    from app.media.frame_sampling import FrameSampler

    capture = Mock()
    capture.grab.side_effect = [True, True, False]
    capture.set.return_value = True
    capture.read.side_effect = [(True, index) for index in (0, 3, 5, 99, 7)]
    sampler = FrameSampler(capture, 10)

    assert [sampler.read(i) for i in (0, 3, 5, 99, 7)] == [(True, i) for i in (0, 3, 5, 99, 7)]
    assert [call.args[1] for call in capture.set.call_args_list] == [5, 99, 7]


def test_deepseek_can_select_beyond_the_requested_count(monkeypatch):
    candidates = [HighlightCandidate(index * 10.0, index * 10.0 + 8, index) for index in range(25)]
    candidates[20].hook_strength_3s = 0.8
    transcript = [AsrSegment(200.1, 202.0, "真正的遗嘱在我这里"), AsrSegment(205.0, 207.0, "但那不是他的名字")]

    async def post(client, url, *, headers, json):
        prompt = json["messages"][1]["content"]
        shortlist = loads(prompt.rsplit(" 候选: ", 1)[1])
        assert len(shortlist) == 24
        assert shortlist[20]["opening_dialogue"] == transcript[0].text
        assert shortlist[20]["ending_dialogue"] == transcript[1].text
        return deepseek.httpx.Response(200, request=deepseek.httpx.Request("POST", url), json={
            "choices": [{"message": {"content": '{"items":[{"id":20,"rank":1},{"id":20,"rank":2},{"id":24,"rank":3}]}'}}],
        })

    monkeypatch.setattr(deepseek.httpx.AsyncClient, "post", post)
    config = AppConfig(deepseek_api_key="test-key", output_number=12)
    ranked = asyncio.run(deepseek.rank_highlights_with_deepseek(config, candidates, transcript, "sample", 250.0))

    assert ranked[0].scene_id == 20
    assert ranked[0].hook_strength_3s == 0.8
    assert len({item.scene_id for item in ranked}) == len(ranked) == 12
    assert all(item.scene_id != 24 for item in ranked)


def test_render_uses_distinct_ranked_openings_before_deriving_variants():
    candidates = [
        HighlightCandidate(75.0, 82.0, 1, score=99.0),
        HighlightCandidate(25.0, 33.0, 2, score=90.0, rank=1),
        HighlightCandidate(50.0, 58.0, 3, score=60.0, rank=2),
    ]

    selected = _select_diverse_clips(candidates, 2, 100.0, min_gap_sec=0.0)
    planned = _derive_start_variants(selected, 2, 100.0, [], [])

    assert [item.start for item in planned] == [25.0, 50.0]


def test_diversity_compares_dialogue_for_candidates_in_rank_order():
    distinct = HighlightCandidate(50.0, 58.0, 1, score=70.0)
    repeated = HighlightCandidate(25.0, 33.0, 2, score=80.0)
    preferred = HighlightCandidate(5.0, 13.0, 3, score=90.0)
    transcript = [
        AsrSegment(6.0, 7.0, "交出真正的遗嘱"),
        AsrSegment(26.0, 27.0, "交出真正的遗嘱"),
        AsrSegment(51.0, 52.0, "火车马上发车了"),
    ]

    selected = _select_diverse_clips(
        [distinct, repeated, preferred], 2, 60.0, min_gap_sec=0.0, asr_segments=transcript,
    )

    assert selected == [preferred, distinct]


def test_word_aligned_transcript_split_keeps_measured_boundaries():
    words = [
        {"text": "放开她", "start": 10.0, "end": 10.4},
        {"text": "离她远点", "start": 12.0, "end": 13.5},
    ]
    result = asr_worker._split_long_segments([{"start": 10.0, "end": 13.5, "text": "放开她离她远点", "words": words}], 4)
    assert [(part["start"], part["end"]) for part in result] == [(10.0, 10.4), (12.0, 13.5)]


@pytest.mark.parametrize("override, expected", [(None, None), ("zh", "zh")])
def test_whisper_detects_language_by_default_and_honors_override(monkeypatch, tmp_path, override, expected):
    if override is None:
        monkeypatch.delenv("LHS_ASR_LANGUAGE", raising=False)
    else:
        monkeypatch.setenv("LHS_ASR_LANGUAGE", override)
    monkeypatch.delenv("LHS_ASR_MAX_SEGMENT_CHARS", raising=False)
    monkeypatch.setenv("LHS_ASR_DEVICE", "cpu")
    english_line = "Take the evidence and bring it straight to the police"
    model = Mock()
    model.transcribe.return_value = (
        [SimpleNamespace(start=1.0, end=5.0, text=english_line)],
        SimpleNamespace(language="en" if expected is None else expected),
    )
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Mock(return_value=model)))

    result = asr_worker._transcribe_once(tmp_path / "episode.wav")

    assert model.transcribe.call_args.kwargs.get("language") == expected
    if expected is None:
        assert result["language"] == "en"
        assert [segment["text"] for segment in result["segments"]] == [f"{english_line}."]


def test_frozen_sidecar_dispatches_asr_worker_without_uvicorn(monkeypatch, tmp_path):
    import sidecar_launcher

    args = [str(tmp_path / "audio.wav"), "30.0", str(tmp_path / "result.json")]
    monkeypatch.setattr(sys, "argv", ["ai-clipper-sidecar.exe", "--asr-worker", *args])
    monkeypatch.setattr(sidecar_launcher.multiprocessing, "freeze_support", lambda: None)
    worker = Mock(return_value=0)
    monkeypatch.setattr(asr_worker, "main", worker)

    with pytest.raises(SystemExit) as exit_result:
        sidecar_launcher.main()

    assert exit_result.value.code == 0
    worker.assert_called_once_with(args)


@pytest.mark.parametrize("complete_runtime", [False, True])
def test_frozen_whisper_checks_cuda_runtime_separately_from_driver(monkeypatch, tmp_path, complete_runtime):
    if asr_worker.os.name != "nt":
        pytest.skip("Windows frozen runtime policy")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(asr_worker.os, "get_exec_path", lambda: [str(tmp_path)])
    monkeypatch.setattr(asr_worker, "_python_runtime_sites", lambda: [])
    add_dll_directory = Mock()
    monkeypatch.setattr(asr_worker.os, "add_dll_directory", add_dll_directory)
    monkeypatch.setattr(asr_worker, "_CUDA_DLL_HANDLES", [])
    monkeypatch.setattr(asr_worker, "_CUDA_DLL_PATHS", [])
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("CUDA_PATH", raising=False)
    monkeypatch.delenv("LHS_ASR_DEVICE", raising=False)
    monkeypatch.delenv("LHS_ASR_COMPUTE_TYPE", raising=False)
    monkeypatch.delenv("LHS_CUDA_RUNTIME_DIR", raising=False)
    driver = Mock(return_value={"float16"})
    monkeypatch.setitem(sys.modules, "ctranslate2", SimpleNamespace(get_supported_compute_types=driver))

    if complete_runtime:
        for dll_name in ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn64_9.dll"):
            (tmp_path / dll_name).touch()
        assert asr_worker._device() == ("cuda", "float16")
        driver.assert_called_once_with("cuda")
        add_dll_directory.assert_called_once_with(str(tmp_path))
    else:
        assert asr_worker._device() == ("cpu", "int8")
        driver.assert_not_called()


def test_frozen_cuda_finds_nvidia_wheels_in_registered_python(monkeypatch, tmp_path):
    if asr_worker.os.name != "nt":
        pytest.skip("Windows frozen runtime policy")
    site = tmp_path / "registered" / "Lib" / "site-packages"
    packages = {
        "cublas": ("cublas64_12.dll", "cublasLt64_12.dll"),
        "cudnn": ("cudnn64_9.dll",),
        "cuda_runtime": ("cudart64_12.dll",),
    }
    dirs = []
    for package, names in packages.items():
        directory = site / "nvidia" / package / "bin"
        directory.mkdir(parents=True)
        dirs.append(directory)
        for name in names:
            (directory / name).touch()
    monkeypatch.setattr(asr_worker.os, "get_exec_path", lambda: [])
    monkeypatch.setattr(asr_worker, "_python_runtime_sites", lambda: [site])
    monkeypatch.delenv("CUDA_PATH", raising=False)
    monkeypatch.delenv("LHS_CUDA_RUNTIME_DIR", raising=False)
    assert asr_worker._windows_cuda_runtime_dirs() == dirs


def test_frozen_native_cuda_convolution_uses_bundled_cublas_without_cudnn(monkeypatch, tmp_path):
    if asr_worker.os.name != "nt":
        pytest.skip("Windows frozen runtime policy")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "sidecar" / "ai-clipper-sidecar.exe"))
    monkeypatch.setattr(asr_worker, "_python_runtime_sites", lambda: [])
    monkeypatch.setenv("PATH", str(tmp_path))
    for key in ("CUDA_PATH", "LHS_CUDA_RUNTIME_DIR", "LHS_ASR_DEVICE", "LHS_ASR_COMPUTE_TYPE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(asr_worker, "_CUDA_DLL_HANDLES", [])
    monkeypatch.setattr(asr_worker, "_CUDA_DLL_PATHS", [])
    add_dll_directory = Mock()
    monkeypatch.setattr(asr_worker.os, "add_dll_directory", add_dll_directory)
    ctranslate2 = SimpleNamespace(__version__="4.9.2", get_supported_compute_types=Mock(return_value={"int8_float16"}))
    monkeypatch.setitem(sys.modules, "ctranslate2", ctranslate2)
    bindir = tmp_path / "sidecar" / "cuda" / "bin"
    bindir.mkdir(parents=True)
    for name in ("cublas64_12.dll", "cublasLt64_12.dll"):
        (bindir / name).touch()

    assert asr_worker._device() == ("cuda", "int8_float16")
    add_dll_directory.assert_called_once_with(str(bindir))


def test_story_anchors_keep_quiet_dialogue_and_later_action_independent():
    transcript = [AsrSegment(36.0, 38.0, "其实我早就知道真相")]
    evidence = [VisionEvent(timestamp=160.0, motion_score=0.9)]
    pool = supplement_story_candidates([], transcript, evidence, [], [(0.0, 100.0, 1), (100.0, 200.0, 2)], 200.0)
    assert any("dialogue_anchor" in item.signals and item.start == 36.0 for item in pool)
    assert any("action_anchor" in item.signals and item.start == 158.0 for item in pool)


def test_delivery_window_aligns_word_edges_and_preserves_selected_duration_limits():
    timeline = SimpleNamespace(episode_time_map=[(0.0, 150.0, 1)], duration_sec=150.0)
    speech = DialogueBoundaries([
        AsrSegment(9.0, 11.1, "等等", words=[AsrWord("等", 9.3, 9.7), AsrWord("等", 10.1, 11.0)]),
        AsrSegment(66.0, 73.0, "我终于找到你了"),
    ])

    window = _plan_delivery_window(
        HighlightCandidate(10.0, 40.0, 1), timeline, [], speech, 60.0, 55.0, 75.0, 0.0, False,
    )

    assert window.start < 9.3 and window.end > 73.0
    assert window.status == "within_range"
    assert speech.cut_speech(window.start) is None and speech.cut_speech(window.end) is None


@pytest.mark.parametrize("maximum, expected_end, contiguous", [(480.0, 1433.032, True), (253.0, 1428.173, False)])
def test_delivery_window_joins_nearby_fixed_source_tail_without_a_dialogue_gap(maximum, expected_end, contiguous):
    timeline = SimpleNamespace(
        episode_time_map=[(1170.0, 1408.323, 35), (1408.323, 1438.532, 36)], duration_sec=1438.648,
    )
    last_tail = {
        "episode_number": 36, "boundary_status": "fallback_fixed_duration", "tail_duration_seconds": 5.5,
        "global_body_end_seconds": 1433.032, "tail_asset_start_global_seconds": 1433.032,
    }
    dialogue = DialogueBoundaries([AsrSegment(1427.123, 1428.023, "A life.")])
    window = _plan_delivery_window(
        HighlightCandidate(1182.3, 1240.0, 1), timeline, [last_tail], dialogue, 250.3, 60.0, maximum, 0.0, True,
    )

    assert window.end == pytest.approx(expected_end, abs=0.001)
    assert window.continues_into_source_tail is contiguous
    assert window.final_duration <= maximum and window.status == "within_range"


def test_render_overlap_uses_shorter_clip_and_union_for_fresh_coverage():
    overlap, fresh = overlap_with_rendered(15.0, 95.0, [(0.0, 40.0), (30.0, 60.0)])
    assert overlap == 1.0
    assert fresh == 35.0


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
