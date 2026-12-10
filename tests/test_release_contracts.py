"""Release contract smoke tests for postprocess modes and job result APIs."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.routes import jobs as job_routes
from app.media import font_discovery, watermark_template
from app.media import tail_service
from app.pipeline import nodes as pipeline_nodes
from app.services.artifact_cleanup import ArtifactCleanupPolicy, cleanup_job_artifacts
from app.services.job_repository import _allocate_drama_output_dir


def _touch(path: Path, text: str = "video") -> str:
    path.write_text(text, encoding="utf-8")
    return str(path)


@pytest.fixture(autouse=True)
def _patch_tail_media(monkeypatch):
    calls: list[tuple[str, str]] = []

    def fake_probe(_path):
        return {
            "width": 1080,
            "height": 1920,
            "fps": 25.0,
            "duration": 1.0,
            "has_video": True,
            "has_audio": True,
            "video_bitrate_kbps": 1200,
        }

    def fake_preprocess(path, *_args, **_kwargs):
        return path

    def fake_concat(clip, ending, output_path, *_args, **_kwargs):
        calls.append((Path(clip).name, Path(ending).name))
        shutil.copy2(clip, output_path)
        return True, output_path

    monkeypatch.setattr(tail_service, "probe_media_info", fake_probe)
    monkeypatch.setattr(tail_service, "_preprocess_ending_for_concat", fake_preprocess)
    monkeypatch.setattr(tail_service, "_concat_clip_with_ending", fake_concat)
    return calls


def test_tail_mode_matrix_success_paths(tmp_path, _patch_tail_media):
    body = _touch(tmp_path / "body.mp4")
    source_tail = _touch(tmp_path / "source_tail.mp4")
    external = _touch(tmp_path / "external.mp4")
    output_dir = tmp_path / "out"

    modes = {
        "mode_a": tail_service.KEEP_SOURCE_TAIL_APPEND_ENDING,
        "mode_b": tail_service.TRIM_SOURCE_TAIL_APPEND_ENDING,
        "mode_c": tail_service.KEEP_SOURCE_TAIL_ONLY,
        "mode_d": tail_service.BODY_ONLY_TO_SOURCE_END,
    }
    plans = {
        plan_id: {
            "ending_mode": mode,
            "source_video_index": 0,
            "source_tail_asset_path": source_tail,
            "external_ending_path": external,
        }
        for plan_id, mode in modes.items()
    }
    results = tail_service.add_ending_with_plan(
        {plan_id: {"path": body, "status": "success"} for plan_id in modes},
        plans,
        [{"source_video_index": 0, "tail_asset_path": source_tail}],
        external,
        str(output_dir),
        False,
    )

    assert {item["plan_id"]: item["status"] for item in results} == {
        "mode_a": "success",
        "mode_b": "success",
        "mode_c": "success",
        "mode_d": "success",
    }
    for item in results:
        assert Path(item["path"]).is_file()

    assert _patch_tail_media == [
        ("body.mp4", "source_tail.mp4"),
        ("_plan_mode_a_01.mp4", "external.mp4"),
        ("body.mp4", "external.mp4"),
        ("body.mp4", "source_tail.mp4"),
    ]


def test_tail_delivery_records_actual_concat_strategy(tmp_path, monkeypatch):
    body = _touch(tmp_path / "body.mp4")
    source_tail = _touch(tmp_path / "source_tail.mp4")

    monkeypatch.setattr(tail_service, "probe_media_info", lambda _path: {
        "width": 1080, "height": 1920, "fps": 25.0, "duration": 1.0,
        "has_video": True, "has_audio": True, "video_bitrate_kbps": 1200,
    })
    monkeypatch.setattr(
        tail_service, "_preprocess_ending_for_concat", lambda path, *_args: path
    )

    def fake_concat(clip, _ending, output_path, *_args, **_kwargs):
        shutil.copy2(clip, output_path)
        return True, output_path, "stream_copy", ""

    monkeypatch.setattr(tail_service, "_concat_clip_with_ending", fake_concat)
    result = tail_service.add_ending_with_plan(
        {"clip": {"path": body, "status": "success"}},
        {
            "clip": {
                "ending_mode": tail_service.KEEP_SOURCE_TAIL_ONLY,
                "source_video_index": 0,
                "source_tail_asset_path": source_tail,
            }
        },
        [{"source_video_index": 0, "tail_asset_path": source_tail}],
        output_dir=str(tmp_path / "out"),
        use_gpu=True,
    )[0]

    assert result["status"] == "success"
    assert result["concat_steps"] == [{
        "label": "原集片尾",
        "strategy": "stream_copy",
        "reason": "",
        "elapsed_sec": pytest.approx(result["concat_steps"][0]["elapsed_sec"]),
        "use_gpu": True,
    }]


@pytest.mark.parametrize(
    ("mode", "expected_code"),
    [
        (tail_service.KEEP_SOURCE_TAIL_APPEND_ENDING, "missing_source_tail"),
        (tail_service.KEEP_SOURCE_TAIL_ONLY, "missing_source_tail"),
        (tail_service.TRIM_SOURCE_TAIL_APPEND_ENDING, "missing_external_ending"),
    ],
)
def test_tail_mode_matrix_missing_required_assets(tmp_path, mode, expected_code):
    body = _touch(tmp_path / "body.mp4")
    result = tail_service.add_ending_with_plan(
        {"clip": {"path": body, "status": "success"}},
        {"clip": {"ending_mode": mode, "source_video_index": 0}},
        [],
        "",
        str(tmp_path / "out"),
        False,
    )

    assert result[0]["status"] == "failed"
    assert result[0]["error_code"] == expected_code


def test_create_job_validation_rejects_missing_external_ending(tmp_path):
    config = SimpleNamespace(
        highlight_mode=tail_service.TRIM_SOURCE_TAIL_APPEND_ENDING,
        ending_video="",
        ending_folder="",
        watermark_enabled=False,
        output_resolution_mode="source",
    )

    with pytest.raises(HTTPException) as exc:
        job_routes._validate_create_job_config(config, str(tmp_path / "out"))

    assert exc.value.status_code == 400
    assert "外部片尾" in str(exc.value.detail)



def test_create_job_validation_accepts_external_ending_folder(tmp_path):
    ending_folder = tmp_path / "endings"
    ending_folder.mkdir()
    _touch(ending_folder / "ending_a.mp4")
    config = SimpleNamespace(
        highlight_mode=tail_service.TRIM_SOURCE_TAIL_APPEND_ENDING,
        ending_video="",
        ending_folder=str(ending_folder),
        watermark_enabled=False,
        output_resolution_mode="source",
    )

    job_routes._validate_create_job_config(config, str(tmp_path / "out"))


def test_external_ending_candidates_uses_folder_sources_only(tmp_path):
    ending_folder = tmp_path / "folder"
    ending_folder.mkdir()
    first = Path(_touch(ending_folder / "a.mp4"))
    second = Path(_touch(ending_folder / "b.mov"))
    overlay_folder = tmp_path / "overlay"
    overlay_folder.mkdir()
    _touch(overlay_folder / "overlay.mp4")
    video_exts = {".mp4", ".mov"}

    config = SimpleNamespace(ending_folder=str(ending_folder), ending_video=str(tmp_path / "single.mp4"))
    overlay = SimpleNamespace(outro_folder=str(overlay_folder))
    assert pipeline_nodes._external_ending_candidates(config, overlay, video_exts) == [first, second]

    config = SimpleNamespace(ending_folder="", ending_video=str(tmp_path / "single.mp4"))
    overlay = SimpleNamespace(outro_folder=str(overlay_folder))
    assert pipeline_nodes._external_ending_candidates(config, overlay, video_exts) == [overlay_folder / "overlay.mp4"]

    config = SimpleNamespace(ending_folder="", ending_video=str(tmp_path / "single.mp4"))
    overlay = SimpleNamespace(outro_folder="")
    assert pipeline_nodes._external_ending_candidates(config, overlay, video_exts) == []


def test_required_source_tail_mode_converts_confirmed_no_tail_to_fixed_fallback(tmp_path, monkeypatch):
    concat = Path(_touch(tmp_path / "concat.mp4"))
    output_dir = tmp_path / "output"
    runtime = SimpleNamespace(
        video_path=str(concat),
        episode_time_map=[(0.0, 100.0, 1), (100.0, 220.0, 2)],
        source_tail_manifest=[
            {
                "schema_version": "3.0",
                "source_video_index": 0,
                "episode_number": 1,
                "boundary_status": "confirmed_no_tail",
                "tail_asset_path": "",
                "global_body_start_seconds": 0.0,
                "global_body_end_seconds": 100.0,
            },
            {
                "schema_version": "3.0",
                "source_video_index": 1,
                "episode_number": 2,
                "boundary_status": "confirmed_no_tail",
                "tail_asset_path": "",
                "global_body_start_seconds": 100.0,
                "global_body_end_seconds": 220.0,
            },
        ],
    )
    calls: list[tuple[str, float, float]] = []

    def fake_extract(input_path, output_path, start_time, end_time, _use_gpu):
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text("fallback tail", encoding="utf-8")
        calls.append((str(input_path), float(start_time), float(end_time)))
        return True

    monkeypatch.setattr(pipeline_nodes, "extract_tail_segment", fake_extract)

    manifest = asyncio.run(
        pipeline_nodes._ensure_source_tail_manifest(
            runtime,
            output_dir,
            require_source_tail=True,
        )
    )

    assert calls == [(str(concat), 94.5, 100.0), (str(concat), 214.5, 220.0)]
    assert [item["boundary_status"] for item in manifest] == ["fallback_fixed_duration", "fallback_fixed_duration"]
    assert [item["global_body_end_seconds"] for item in manifest] == [94.5, 214.5]
    assert all(Path(item["tail_asset_path"]).is_file() for item in manifest)
    assert all(item["tail_duration_seconds"] == 5.5 for item in manifest)
    assert all(item["fallbacks"][-1]["from_boundary_status"] == "confirmed_no_tail" for item in manifest)
    assert runtime.source_tail_manifest == manifest
    assert (output_dir / "_source_tail" / "source_tail_manifest.json").is_file()


def test_required_source_tail_mode_recovers_when_detected_tail_asset_is_missing(tmp_path, monkeypatch):
    concat = Path(_touch(tmp_path / "concat.mp4"))
    runtime = SimpleNamespace(
        video_path=str(concat),
        episode_time_map=[(0.0, 100.0, 1)],
        source_tail_manifest=[
            {
                "schema_version": "3.0",
                "source_video_index": 0,
                "episode_number": 1,
                "boundary_status": "reliable",
                "tail_asset_path": "",
                "global_body_start_seconds": 0.0,
                "global_body_end_seconds": 95.0,
            }
        ],
    )
    calls: list[tuple[str, float, float]] = []

    def fake_extract(input_path, output_path, start_time, end_time, _use_gpu):
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text("fallback tail", encoding="utf-8")
        calls.append((str(input_path), float(start_time), float(end_time)))
        return True

    monkeypatch.setattr(pipeline_nodes, "extract_tail_segment", fake_extract)

    manifest = asyncio.run(
        pipeline_nodes._ensure_source_tail_manifest(
            runtime,
            tmp_path / "output",
            require_source_tail=True,
        )
    )

    assert calls == [(str(concat), 94.5, 100.0)]
    assert manifest[0]["boundary_status"] == "fallback_fixed_duration"
    assert manifest[0]["fallbacks"][-1]["from_boundary_status"] == "reliable"
    assert Path(manifest[0]["tail_asset_path"]).is_file()


def test_source_tail_fallback_is_not_used_when_mode_does_not_require_it(tmp_path, monkeypatch):
    runtime = SimpleNamespace(
        video_path=str(Path(_touch(tmp_path / "concat.mp4"))),
        episode_time_map=[(0.0, 100.0, 1)],
        source_tail_manifest=[
            {
                "episode_number": 1,
                "boundary_status": "confirmed_no_tail",
                "tail_asset_path": "",
            }
        ],
    )

    def fail_extract(*_args, **_kwargs):
        raise AssertionError("fallback extraction must not run")

    monkeypatch.setattr(pipeline_nodes, "extract_tail_segment", fail_extract)

    manifest = asyncio.run(
        pipeline_nodes._ensure_source_tail_manifest(
            runtime,
            tmp_path / "output",
            require_source_tail=False,
        )
    )

    assert manifest[0]["boundary_status"] == "confirmed_no_tail"
    assert manifest[0]["tail_asset_path"] == ""


def test_source_tail_body_end_accepts_local_and_legacy_global_offsets():
    episode_time_map = [(0.0, 100.0, 1), (100.0, 220.0, 2)]

    local_manifest = [
        {
            "source_video_index": 1,
            "episode_number": 2,
            "tail_asset_start_local_seconds": 112.0,
        }
    ]
    assert pipeline_nodes._source_body_end_for_start(130.0, episode_time_map, local_manifest, 220.0) == 212.0

    legacy_global_manifest = [
        {
            "source_video_index": 1,
            "episode_number": 2,
            "tail_asset_start_local_seconds": 212.0,
        }
    ]
    assert pipeline_nodes._source_body_end_for_start(130.0, episode_time_map, legacy_global_manifest, 220.0) == 212.0

    explicit_global_manifest = [
        {
            "source_video_index": 1,
            "episode_number": 2,
            "tail_asset_start_local_seconds": 112.0,
            "tail_asset_start_global_seconds": 212.0,
        }
    ]
    assert pipeline_nodes._source_body_end_for_start(130.0, episode_time_map, explicit_global_manifest, 220.0) == 212.0


def test_cleanup_removes_ai_intermediate_artifacts_and_metadata(tmp_path):
    drama_dir = tmp_path / "Drama"
    (drama_dir / "_source_tail").mkdir(parents=True)
    (drama_dir / "_tail_outputs").mkdir()
    (drama_dir / "watermark_cache").mkdir()
    (drama_dir / "_delivery_cache").mkdir()
    for path in [
        drama_dir / "_concat_Drama.mp4",
        drama_dir / "_plan_clip_01.mp4",
        drama_dir / "_tail_trim_clip_01.mp4",
        drama_dir / "_tmp_clip_01.mp4",
        drama_dir / "_lst_clip_01.txt",
        drama_dir / "manifest.json",
    ]:
        path.write_text("x", encoding="utf-8")

    result = cleanup_job_artifacts(
        tmp_path,
        ArtifactCleanupPolicy(
            cleanup_intermediate_files=True,
            keep_generated_metadata=False,
            keep_job_summary=False,
        ),
    )

    assert result["warnings"] == []
    assert not (drama_dir / "_source_tail").exists()
    assert not (drama_dir / "_tail_outputs").exists()
    assert not (drama_dir / "watermark_cache").exists()
    assert not (drama_dir / "_delivery_cache").exists()
    assert not (drama_dir / "_concat_Drama.mp4").exists()
    assert not (drama_dir / "_plan_clip_01.mp4").exists()
    assert not (drama_dir / "_tail_trim_clip_01.mp4").exists()
    assert not (drama_dir / "_tmp_clip_01.mp4").exists()
    assert not (drama_dir / "_lst_clip_01.txt").exists()
    assert not (drama_dir / "manifest.json").exists()


def test_cleanup_retains_delivery_cache_with_watermark_cache_opt_in(tmp_path):
    drama_dir = tmp_path / "Drama"
    delivery_cache = drama_dir / "_delivery_cache"
    delivery_cache.mkdir(parents=True)
    (delivery_cache / "ending.mp4").write_bytes(b"cache")

    result = cleanup_job_artifacts(
        tmp_path,
        ArtifactCleanupPolicy(
            cleanup_intermediate_files=True,
            keep_watermark_cache=True,
        ),
    )

    assert delivery_cache.is_dir()
    assert str(delivery_cache) in result["retained"]


def test_cleanup_removes_failed_atomic_and_encoder_part_files(tmp_path):
    drama_dir = tmp_path / "Drama"
    drama_dir.mkdir()
    for name in ("clip.part.mp4", "clip.__watermark__.mp4", "resume.tmp", "canvas.part.png"):
        (drama_dir / name).write_bytes(b"temporary")

    cleanup_job_artifacts(
        tmp_path,
        ArtifactCleanupPolicy(cleanup_intermediate_files=True),
    )

    for name in ("clip.part.mp4", "clip.__watermark__.mp4", "resume.tmp", "canvas.part.png"):
        assert not (drama_dir / name).exists()


def test_repeated_drama_runs_get_incremented_output_directories(tmp_path):
    output_root = tmp_path / "20260710"
    output_root.mkdir()
    (output_root / "Drama").mkdir()
    (output_root / "Drama_1").mkdir()

    name, path = _allocate_drama_output_dir(output_root, "Drama")

    assert name == "Drama_2"
    assert path == output_root / "Drama_2"


def test_cross_episode_body_boundary_allows_extension_into_following_episodes():
    episode_time_map = [(0.0, 100.0, 1), (100.0, 220.0, 2), (220.0, 340.0, 3)]
    tail_manifest = [
        {"episode_number": 1, "tail_asset_start_global_seconds": 92.0},
        {"episode_number": 2, "tail_asset_start_global_seconds": 212.0},
        {"episode_number": 3, "tail_asset_start_global_seconds": 332.0},
    ]

    assert pipeline_nodes._cross_episode_body_end_for_start(
        80.0, episode_time_map, tail_manifest, 340.0
    ) == 332.0
    assert pipeline_nodes._cross_episode_body_end_for_start(
        130.0, episode_time_map, tail_manifest, 340.0
    ) == 332.0


def test_body_boundary_prefers_episode_number_when_processing_starts_late():
    episode_time_map = [(0.0, 100.0, 3), (100.0, 220.0, 4)]
    tail_manifest = [
        {
            "source_video_index": 0,
            "episode_number": 3,
            "tail_asset_start_global_seconds": 92.0,
        },
        {
            "source_video_index": 1,
            "episode_number": 4,
            "tail_asset_start_global_seconds": 212.0,
        },
    ]

    assert pipeline_nodes._source_body_end_for_start(
        50.0, episode_time_map, tail_manifest, 220.0
    ) == 92.0


def test_create_job_validation_rejects_missing_watermark_template(tmp_path):
    config = SimpleNamespace(
        highlight_mode=tail_service.BODY_ONLY_TO_SOURCE_END,
        ending_video="",
        watermark_enabled=True,
        watermark_template_path=str(tmp_path / "missing.json"),
        watermark_template_id="default_portrait",
        output_resolution_mode="source",
    )

    with pytest.raises(HTTPException) as exc:
        job_routes._validate_create_job_config(config, str(tmp_path / "out"))

    assert exc.value.status_code == 400
    assert "水印模板文件不存在" in str(exc.value.detail)


def test_create_job_validation_rejects_invalid_custom_resolution(tmp_path):
    config = SimpleNamespace(
        highlight_mode=tail_service.BODY_ONLY_TO_SOURCE_END,
        ending_video="",
        watermark_enabled=False,
        output_resolution_mode="custom",
        output_width=1001,
        output_height=1001,
    )

    with pytest.raises(HTTPException) as exc:
        job_routes._validate_create_job_config(config, str(tmp_path / "out"))

    assert exc.value.status_code == 400
    assert "输出分辨率配置无效" in str(exc.value.detail)


def test_manifest_result_index_and_summary_metrics(tmp_path):
    manifest_path = tmp_path / "manifest.json"
    output_path = tmp_path / "clip.mp4"
    manifest_path.write_text(
        json.dumps(
            {
                "clip_results": [
                    {
                        "output_path": str(output_path),
                        "watermark_status": "applied",
                        "external_ending_status": "applied",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    index = job_routes._manifest_results_by_output([{"manifest_path": str(manifest_path)}])
    assert index[str(output_path)]["watermark_status"] == "applied"
    assert index[output_path.name]["external_ending_status"] == "applied"

    assert job_routes._summary_metrics(
        {"planned_clips": 3, "rendered_clips": 2, "failed_clips": 1}
    ) == {
        "planned_clips": 3,
        "rendered_clips": 2,
        "failed_clips": 1,
        "shortfall_clips": 1,
    }


def test_font_discovery_filters_fonts_without_required_glyphs(monkeypatch, tmp_path):
    bad_font = tmp_path / "agency.ttf"
    good_font = tmp_path / "yahei.ttc"
    bad_font.write_bytes(b"bad")
    good_font.write_bytes(b"good")
    monkeypatch.setattr(
        font_discovery,
        "discover_fonts",
        lambda force_scan=False: {
            "Agency FB Bold": str(bad_font),
            "Microsoft YaHei": str(good_font),
        },
    )
    monkeypatch.setattr(
        font_discovery,
        "_get_codepoints",
        lambda path: {ord("N"), ord("M")} if path == str(bad_font) else {ord(char) for char in "剧情纯属虚构请勿模仿NM"},
    )

    assert font_discovery.get_font_list("剧情纯属虚构 请勿模仿") == ["Microsoft YaHei"]
    family, path = font_discovery.resolve_font_for_text("Agency FB Bold", "剧情纯属虚构 请勿模仿")
    assert family == "Microsoft YaHei"
    assert path == str(good_font)


def test_watermark_drawtext_uses_compatible_font_fallback(monkeypatch):
    monkeypatch.setattr(
        watermark_template,
        "resolve_font_for_text",
        lambda family, text: ("Microsoft YaHei", "C:/Windows/Fonts/msyh.ttc"),
    )
    layer = {
        "text": "剧情纯属虚构 请勿模仿",
        "font_family": "Agency FB Bold",
        "font_size": 42,
        "border_width": 2,
        "x": 540,
        "y": 1780,
        "width": 720,
        "height": 64,
        "color": "#FFFFFF",
        "border_color": "#000000",
    }

    filters = watermark_template.layer_to_drawtext_filters(layer, layer["text"], 1080, 1920, 1080, 1920)

    assert "msyh.ttc" in filters[0]
    assert "Agency FB Bold" not in filters[0]

