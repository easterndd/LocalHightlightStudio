"""Optional PaddleOCR signals for burned-in subtitles and end-card detection.

The dependency is intentionally optional: quality mode is enabled explicitly in
configuration and an unavailable OCR runtime must never prevent a video job
from completing.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.logging import get_logger

logger = get_logger(__name__)

_ocr_model: Any | None = None
_ocr_unavailable_logged = False

END_CARD_TERMS = (
    "点击全集", "点击观看", "下集预告", "未完待续", "敬请期待", "关注", "点赞",
    "广告", "免责声明", "纯属虚构", "版权", "片尾", "演员表", "制作团队",
)


@dataclass(frozen=True)
class OcrSignal:
    text: str = ""
    confidence: float = 0.0
    is_end_card: bool = False


def _load_ocr() -> Any | None:
    global _ocr_model, _ocr_unavailable_logged
    if _ocr_model is not None:
        return _ocr_model
    try:
        from paddleocr import PaddleOCR
    except ImportError:
        if not _ocr_unavailable_logged:
            logger.info("paddle_ocr_unavailable", hint="install optional quality-model dependencies to enable OCR")
            _ocr_unavailable_logged = True
        return None
    try:
        # Avoid the document-oriented preprocessor models: highlight analysis
        # only needs lightweight scene text, not rotation/unwarping/layout.
        # Disabling host probing also prevents an offline worker from hanging
        # before it discovers cached model files.
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        # BOS is PaddleOCR's first-party distribution source.  It is more
        # reliable than an implicit multi-source probe on offline desktops.
        os.environ.setdefault("PADDLE_PDX_MODEL_SOURCE", "BOS")
        model_root = Path(os.getenv("LHS_PADDLEOCR_HOME", r"C:\quality-models\PaddleOCR"))
        det_dir = model_root / "PP-OCRv5_mobile_det"
        rec_dir = model_root / "PP-OCRv5_mobile_rec"
        required = ("inference.yml", "inference.json", "inference.pdiparams")
        if not all((det_dir / name).is_file() for name in required) or not all(
            (rec_dir / name).is_file() for name in required
        ):
            raise FileNotFoundError(
                "PaddleOCR local models are missing; expected PP-OCRv5_mobile_det and "
                f"PP-OCRv5_mobile_rec below {model_root}"
            )
        _ocr_model = PaddleOCR(
            text_detection_model_name="PP-OCRv5_mobile_det",
            text_detection_model_dir=str(det_dir),
            text_recognition_model_name="PP-OCRv5_mobile_rec",
            text_recognition_model_dir=str(rec_dir),
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )
        logger.info("paddle_ocr_loaded", model_root=str(model_root))
        return _ocr_model
    except Exception as exc:
        logger.warning("paddle_ocr_load_failed", error=str(exc)[:300])
        return None


def _collect_text(result: Any) -> list[tuple[str, float]]:
    """Normalize PaddleOCR 2.x/3.x result shapes without binding the pipeline to one API."""
    collected: list[tuple[str, float]] = []
    if isinstance(result, dict):
        if isinstance(result.get("res"), dict):
            return _collect_text(result["res"])
        texts = result.get("rec_texts") or result.get("texts") or []
        scores = result.get("rec_scores") or result.get("scores") or []
        for index, text in enumerate(texts):
            try:
                score = float(scores[index]) if index < len(scores) else 0.5
            except (TypeError, ValueError):
                score = 0.5
            if str(text).strip():
                collected.append((str(text).strip(), score))
        return collected
    if isinstance(result, (list, tuple)):
        for item in result:
            if isinstance(item, dict):
                collected.extend(_collect_text(item))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                payload = item[1]
                if isinstance(payload, (list, tuple)) and payload:
                    text = str(payload[0]).strip()
                    try:
                        score = float(payload[1]) if len(payload) > 1 else 0.5
                    except (TypeError, ValueError):
                        score = 0.5
                    if text:
                        collected.append((text, score))
                else:
                    collected.extend(_collect_text(item))
    return collected


def extract_ocr_signal(frame: Any, *, enabled: bool) -> OcrSignal:
    """Extract one lightweight OCR signal.  Failures safely degrade to no signal."""
    if not enabled:
        return OcrSignal()
    model = _load_ocr()
    if model is None:
        return OcrSignal()
    try:
        if hasattr(model, "predict"):
            result = list(model.predict(frame))
            normalized = [getattr(item, "json", item) for item in result]
        else:  # Compatibility for PaddleOCR 2.x installations.
            normalized = model.ocr(frame, cls=False)
        lines = _collect_text(normalized)
    except Exception as exc:
        logger.warning("paddle_ocr_frame_failed", error=str(exc)[:240])
        return OcrSignal()
    if not lines:
        return OcrSignal()
    text = " ".join(value for value, _ in lines)
    confidence = sum(score for _, score in lines) / len(lines)
    normalized = text.replace(" ", "")
    return OcrSignal(
        text=text[:300],
        confidence=max(0.0, min(confidence, 1.0)),
        is_end_card=any(term in normalized for term in END_CARD_TERMS),
    )
