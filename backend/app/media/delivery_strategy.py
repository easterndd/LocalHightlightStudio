"""Select the least-expensive safe final-media delivery path.

NVENC accelerates encoding, not every FFmpeg filter.  In particular, a
multi-input ``concat`` filter forces all frames through a software filter graph.
When the body and endings can be concatenated as compatible streams, staged
delivery is faster and preserves the existing exact-cut semantics.
"""

from __future__ import annotations

from dataclasses import dataclass


SINGLE_PASS_DELIVERY = "single_pass_delivery"
STAGED_FAST_CONCAT = "staged_precise_render_fast_concat"
STAGED_LEGACY = "staged_compatible_delivery"

_SUPPORTED_MODES = frozenset({
    "keep_source_tail_append_ending",
    "trim_source_tail_append_ending",
    "keep_source_tail_only",
    "body_only_to_source_end",
})


@dataclass(frozen=True)
class DeliveryStrategy:
    name: str
    reason: str


def required_ending_count(mode: str) -> int:
    normalized = (mode or "").strip()
    if normalized == "keep_source_tail_append_ending":
        return 2
    if normalized in {"trim_source_tail_append_ending", "keep_source_tail_only"}:
        return 1
    return 0


def choose_delivery_strategy(
    *,
    mode: str,
    watermark_enabled: bool,
    ending_count: int,
    convert_to_portrait: bool,
    has_drama_overlay: bool,
    has_text_overlays: bool,
    has_image_stickers: bool,
    has_intro: bool,
    has_output_resolution: bool,
) -> DeliveryStrategy:
    """Return the fastest path that does not weaken output correctness.

    A tail mode deliberately uses the existing staged tail service.  That
    service probes actual stream signatures and chooses ``-c copy`` whenever
    possible; otherwise it normalizes only the incompatible ending and falls
    back to a GPU/CPU encode safely.  This avoids forcing every frame of body
    and tail through a CPU concat filter merely to achieve a one-command path.
    """
    normalized = (mode or "").strip()
    expected_endings = required_ending_count(normalized)
    if normalized not in _SUPPORTED_MODES:
        return DeliveryStrategy(STAGED_LEGACY, "unsupported_delivery_mode")
    if ending_count != expected_endings:
        return DeliveryStrategy(STAGED_LEGACY, "required_ending_missing")
    if expected_endings:
        return DeliveryStrategy(
            STAGED_FAST_CONCAT,
            "tail_mode_uses_signature_checked_stream_copy",
        )
    if not watermark_enabled:
        return DeliveryStrategy(STAGED_LEGACY, "watermark_disabled_render_only")
    if convert_to_portrait:
        return DeliveryStrategy(STAGED_LEGACY, "portrait_conversion_requires_filter")
    if has_drama_overlay or has_text_overlays or has_image_stickers:
        return DeliveryStrategy(STAGED_LEGACY, "custom_overlay_requires_filter")
    if has_intro or has_output_resolution:
        return DeliveryStrategy(STAGED_LEGACY, "intro_or_output_resolution_requires_filter")
    return DeliveryStrategy(SINGLE_PASS_DELIVERY, "body_only_single_final_encode")
