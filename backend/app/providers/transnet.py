"""Optional TransNetV2 shot-boundary adapter.

The primary backend is the PyTorch implementation.  It keeps the model on CPU
so a 4GB rendering GPU is not exhausted while a highlight job is running.  The
adapter deliberately has no hard dependency; callers receive ``None`` and use
PySceneDetect when the optional runtime or its weights are absent.
"""
from __future__ import annotations

from pathlib import Path

from app.core.logging import get_logger

logger = get_logger(__name__)

_model = None
_unavailable_logged = False


def _load_model():
    global _model, _unavailable_logged
    if _model is not None:
        return _model
    try:
        from transnetv2_pytorch import TransNetV2
    except ImportError:
        if not _unavailable_logged:
            logger.info("transnet_unavailable", hint="install the optional TransNetV2 runtime to enable neural shot detection")
            _unavailable_logged = True
        return None
    try:
        # CPU is intentional: video encoding and CLIP may already occupy the
        # user's small GPU.  The lightweight model is still fast enough for
        # optional shot-boundary refinement.
        _model = TransNetV2(device="cpu")
        logger.info("transnet_loaded", backend="pytorch", device="cpu")
        return _model
    except Exception as exc:
        logger.warning("transnet_load_failed", error=str(exc)[:300])
        return None


def detect_transnet_scenes(video_path: Path, fps: float) -> list[tuple[float, float]] | None:
    """Return TransNetV2 scenes in seconds, or ``None`` when unavailable/invalid."""
    model = _load_model()
    if model is None:
        return None
    try:
        scenes = model.detect_scenes(str(video_path))
    except Exception as exc:
        logger.warning("transnet_detect_failed", video=str(video_path), error=str(exc)[:300])
        return None

    output: list[tuple[float, float]] = []
    for scene in scenes or []:
        if not isinstance(scene, dict):
            continue
        try:
            start = max(float(scene.get("start_time", 0.0)), 0.0)
            end = max(float(scene.get("end_time", start)), start)
        except (TypeError, ValueError):
            continue
        if end - start >= 0.2:
            output.append((start, end))
    return output or None
