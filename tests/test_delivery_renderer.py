from __future__ import annotations

from app.media.delivery_renderer import DeliveryPlan, supports_unified_delivery_mode


def test_all_highlight_ending_modes_support_unified_delivery():
    modes = (
        "keep_source_tail_append_ending",
        "trim_source_tail_append_ending",
        "keep_source_tail_only",
        "body_only_to_source_end",
    )

    assert all(supports_unified_delivery_mode(mode) for mode in modes)
    assert not supports_unified_delivery_mode("unknown")


def test_delivery_plan_preserves_ordered_tail_and_external_inputs(tmp_path):
    source_tail = tmp_path / "source-tail.mp4"
    external_ending = tmp_path / "external-ending.mp4"
    plan = DeliveryPlan(
        mode="keep_source_tail_append_ending",
        source_path=tmp_path / "source.mp4",
        output_path=tmp_path / "out.mp4",
        start_sec=1.0,
        end_sec=5.0,
        ending_paths=(source_tail, external_ending),
    )

    assert plan.ending_paths == (source_tail, external_ending)

