from app.media.delivery_strategy import (
    SINGLE_PASS_DELIVERY,
    STAGED_FAST_CONCAT,
    STAGED_LEGACY,
    choose_delivery_strategy,
)


def _select(mode: str, **overrides):
    options = {
        "mode": mode,
        "watermark_enabled": True,
        "ending_count": 0,
        "convert_to_portrait": False,
        "has_drama_overlay": False,
        "has_text_overlays": False,
        "has_image_stickers": False,
        "has_intro": False,
        "has_output_resolution": False,
    }
    options.update(overrides)
    return choose_delivery_strategy(**options)


def test_tail_modes_prefer_signature_checked_fast_concat():
    assert _select("keep_source_tail_append_ending", ending_count=2).name == STAGED_FAST_CONCAT
    assert _select("trim_source_tail_append_ending", ending_count=1).name == STAGED_FAST_CONCAT
    assert _select("keep_source_tail_only", ending_count=1).name == STAGED_FAST_CONCAT


def test_body_only_uses_one_final_encode_only_when_simple():
    assert _select("body_only_to_source_end").name == SINGLE_PASS_DELIVERY
    assert _select("body_only_to_source_end", has_text_overlays=True).name == STAGED_LEGACY
    assert _select("body_only_to_source_end", watermark_enabled=False).name == STAGED_LEGACY


def test_missing_required_tail_does_not_select_fast_path():
    assert _select("keep_source_tail_only", ending_count=0).name == STAGED_LEGACY
