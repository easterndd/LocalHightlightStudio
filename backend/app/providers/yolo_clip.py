"""
YOLOv8 目标检测 + CLIP 语义评分。
"""
from __future__ import annotations

from pathlib import Path
import os

import cv2
import numpy as np

from app.core.logging import get_logger
from app.media.frame_sampling import FrameSampler, open_sampling_capture
from app.core.model_paths import clip_available, clip_weights_path, yolo_available, yolo_weights_path
from app.core.settings import settings
from app.media.scene_detect import SceneSegment
from app.pipeline.performance import SamplingProfile
from app.pipeline.types import VisionEvent

logger = get_logger(__name__)

_yolo_model = None
_clip_model = None
_clip_preprocess = None
_clip_tokenizer = None


# A single pair of near-synonymous prompts cannot measure dramatic value.  These
# labels are intentionally competing hypotheses so their relative scores remain
# useful as a lightweight, all-local first-pass signal.
HIGHLIGHT_PROMPTS = {
    "conflict": "a dramatic argument or confrontation between people",
    "action": "an action scene, chase, fight or urgent movement",
    "emotion": "a close-up of strong emotion, crying or shock",
    "twist": "a dramatic reveal, surprise or important discovery",
    "dialogue": "a calm ordinary dialogue scene",
    "end_card": "an ending card, credits, advertisement or text screen",
}
HIGHLIGHT_POSITIVE_LABELS = ("conflict", "action", "emotion", "twist")


def _load_yolo():
    """加载 YOLOv8 模型（惰性）。"""
    global _yolo_model
    if _yolo_model is not None:
        return _yolo_model

    try:
        yolo_config_dir = settings.data_root / "data" / "ultralytics"
        yolo_config_dir.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("YOLO_CONFIG_DIR", str(yolo_config_dir))
        from ultralytics import YOLO

        if yolo_available():
            weights = yolo_weights_path()
            logger.info("yolo_using_local", path=str(weights))
            _yolo_model = YOLO(str(weights))
        else:
            # 本地缺失不再静默联网下载（会卡死且不可控）。明确报错，提示模型未随包。
            logger.error("yolo_local_missing", path=str(yolo_weights_path()))
            raise RuntimeError(
                f"YOLO 权重未找到: {yolo_weights_path()}。请确认模型已随包分发。"
            )
        return _yolo_model
    except RuntimeError:
        raise
    except Exception as exc:
        logger.error("yolo_load_failed", error=str(exc))
        raise RuntimeError(f"YOLO 模型加载失败: {exc}") from exc


def _load_clip():
    """
    加载 CLIP 模型（ViT-B-32）。
    注意：由于 torch.load 的 weights_only 参数，需要特殊处理。
    """
    global _clip_model, _clip_preprocess, _clip_tokenizer
    if _clip_model is not None:
        return _clip_model, _clip_preprocess, _clip_tokenizer

    try:
        import open_clip
        import torch

        # 修补 torch.load 以兼容旧权重
        original_load = torch.load

        def patched_load(*args, **kwargs):
            kwargs["weights_only"] = False
            return original_load(*args, **kwargs)

        torch.load = patched_load

        try:
            if clip_available():
                weights = str(clip_weights_path())
                logger.info("clip_using_local", path=weights)
                model, _, preprocess = open_clip.create_model_and_transforms(
                    "ViT-B-32", pretrained=weights
                )
            else:
                # 本地缺失不再静默联网下载（会卡死且不可控）。明确报错。
                logger.error("clip_local_missing", path=str(clip_weights_path()))
                raise RuntimeError(
                    f"CLIP 权重未找到: {clip_weights_path()}。请确认模型已随包分发。"
                )
        finally:
            torch.load = original_load  # 恢复

        tokenizer = open_clip.get_tokenizer("ViT-B-32")
        model.eval()
        device = "cuda" if torch.cuda.is_available() else "cpu"
        model = model.to(device)

        _clip_model = model
        _clip_preprocess = preprocess
        _clip_tokenizer = tokenizer
        return model, preprocess, tokenizer
    except RuntimeError:
        raise
    except Exception as exc:
        logger.error("clip_load_failed", error=str(exc))
        raise RuntimeError(f"CLIP 模型加载失败: {exc}") from exc


def analyze_scenes(
    video_path: Path,
    scenes: list[SceneSegment],
    profile: SamplingProfile,
    enable_yolo: bool,
    enable_clip: bool,
    enable_ocr: bool = False,
    text_prompts: list[str] | None = None,
) -> tuple[list[VisionEvent], list[list[float]]]:
    """
    对每个场景采样帧，进行 YOLO 检测和 CLIP 评分。
    返回 (事件列表, 嵌入向量列表)。
    """
    import time
    events = []
    embeddings = []

    t_total_start = time.perf_counter()
    capture = open_sampling_capture(video_path)
    if not capture.isOpened():
        logger.error("vision_open_failed", video=str(video_path))
        return events, embeddings

    fps = capture.get(cv2.CAP_PROP_FPS) or 25.0
    sampler = FrameSampler(capture, fps)

    # 模型加载（带耗时日志）——这是诊断卡死的关键环节之一
    t0 = time.perf_counter()
    yolo = None
    if enable_yolo and profile.enable_yolo:
        try:
            yolo = _load_yolo()
        except Exception as exc:
            logger.warning("vision_yolo_unavailable", error=str(exc))
    t_yolo_load = time.perf_counter() - t0
    t0 = time.perf_counter()
    clip_model = clip_preprocess = clip_device = clip_text_features = None
    use_default_highlight_prompts = text_prompts is None
    prompt_labels = list(HIGHLIGHT_PROMPTS) if use_default_highlight_prompts else [
        f"prompt_{index}" for index, _ in enumerate(text_prompts)
    ]
    if enable_clip and profile.enable_clip and prompt_labels:
        try:
            import torch
            from PIL import Image

            clip_model, clip_preprocess, clip_tokenizer = _load_clip()
            clip_device = next(clip_model.parameters()).device
            prompts = list(HIGHLIGHT_PROMPTS.values()) if use_default_highlight_prompts else text_prompts
            with torch.no_grad():
                features = clip_model.encode_text(clip_tokenizer(prompts).to(clip_device))
                clip_text_features = features / features.norm(dim=-1, keepdim=True)
        except Exception as exc:
            logger.warning("vision_clip_unavailable", error=str(exc))
    t_clip_load = time.perf_counter() - t0
    logger.info("vision_models_loaded",
                yolo_loaded=yolo is not None, clip_loaded=clip_text_features is not None,
                yolo_load_elapsed=round(t_yolo_load, 2),
                clip_load_elapsed=round(t_clip_load, 2))

    total_frames = len(scenes) * max(profile.frames_per_scene, 1)
    logger.info("vision_plan", scenes=len(scenes),
                frames_per_scene=profile.frames_per_scene,
                total_frames=total_frames, fps=round(fps, 2))

    # 累计耗时，用于诊断卡在 YOLO 还是 CLIP 还是解码
    t_yolo_total = 0.0
    t_clip_total = 0.0
    t_decode_total = 0.0
    frames_done = 0
    scenes_done = 0
    next_log_at = max(1, total_frames // 20)  # 约 5% 进度打一次

    previous_gray = None
    for scene in scenes:
        sample_points = np.linspace(
            scene.start,
            max(scene.end - 0.1, scene.start),
            num=max(profile.frames_per_scene, 1),
        )
        for sample_index, ts in enumerate(sample_points):
            t0 = time.perf_counter()
            ok, frame = sampler.read(int(ts * fps))
            t_decode_total += time.perf_counter() - t0
            if not ok:
                logger.warning("vision_frame_read_failed", ts=round(ts, 2))
                continue

            labels = []
            confidence = 0.0
            ocr_text = ""
            ocr_confidence = 0.0
            ocr_end_card = False

            # YOLO 检测
            if yolo is not None:
                t0 = time.perf_counter()
                try:
                    results = yolo(frame, verbose=False)
                    if results and results[0].boxes is not None and len(results[0].boxes) > 0:
                        names = results[0].names
                        confs = results[0].boxes.conf.cpu().numpy()
                        classes = results[0].boxes.cls.cpu().numpy().astype(int)
                        for cls, conf in zip(classes, confs):
                            labels.append(str(names.get(int(cls), cls)))
                            confidence = max(confidence, float(conf))
                except Exception as exc:
                    logger.warning("vision_yolo_frame_error", ts=round(ts, 2), error=str(exc))
                t_yolo_total += time.perf_counter() - t0

            # OCR 每个场景仅抽第一帧，避免把字幕增强变成全片的重型逐帧任务。
            if enable_ocr and sample_index == 0:
                from app.providers.ocr import extract_ocr_signal

                ocr_signal = extract_ocr_signal(frame, enabled=True)
                ocr_text = ocr_signal.text
                ocr_confidence = ocr_signal.confidence
                ocr_end_card = ocr_signal.is_end_card

            # 连续采样帧差作为实际运动信号；首帧自然为 0。
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            motion_score = _frame_motion_score(gray, previous_gray)
            previous_gray = gray
            clip_score = 0.0
            embedding = []
            semantic_scores: dict[str, float] = {}

            # CLIP 语义评分
            if clip_text_features is not None:
                t0 = time.perf_counter()
                try:
                    rgb_frame = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    image = clip_preprocess(rgb_frame).unsqueeze(0)
                    with torch.no_grad():
                        image_features = clip_model.encode_image(image.to(clip_device))
                        image_features = image_features / image_features.norm(dim=-1, keepdim=True)
                        similarity = (100.0 * image_features @ clip_text_features.T).softmax(dim=-1)[0].cpu().tolist()
                        semantic_scores = dict(zip(prompt_labels, similarity))
                        if use_default_highlight_prompts:
                            positive = max(
                                (semantic_scores.get(label, 0.0) for label in HIGHLIGHT_POSITIVE_LABELS),
                                default=0.0,
                            )
                            # 片尾卡不能作为剧情高光，即使画面本身显著。
                            clip_score = max(0.0, positive - semantic_scores.get("end_card", 0.0) * 0.5)
                        else:
                            # 调用方传入的首个 prompt 是目标类（当前用于片尾卡判断）。
                            clip_score = similarity[0]
                        embedding = image_features[0].detach().cpu().numpy().tolist()[:64]
                except Exception as exc:
                    logger.warning("vision_clip_frame_error", ts=round(ts, 2), error=str(exc))
                    embedding = []
                t_clip_total += time.perf_counter() - t0

            events.append(VisionEvent(
                timestamp=float(ts),
                labels=labels,
                confidence=confidence,
                clip_score=clip_score,
                motion_score=motion_score,
                semantic_scores=semantic_scores,
                ocr_text=ocr_text,
                ocr_confidence=ocr_confidence,
                is_end_card=ocr_end_card,
            ))
            embeddings.append(embedding or [clip_score, confidence, float(ts % 10)])

            frames_done += 1
            if frames_done >= next_log_at:
                elapsed = time.perf_counter() - t_total_start
                avg_per_frame = elapsed / frames_done if frames_done else 0
                logger.info("vision_progress",
                            frames_done=frames_done, total_frames=total_frames,
                            scenes_done=scenes_done, total_scenes=len(scenes),
                            elapsed=round(elapsed, 1),
                            avg_per_frame=round(avg_per_frame, 2),
                            yolo_total=round(t_yolo_total, 1),
                            clip_total=round(t_clip_total, 1),
                            decode_total=round(t_decode_total, 1))
                next_log_at = frames_done + max(1, total_frames // 20)
        scenes_done += 1

    capture.release()
    total_elapsed = time.perf_counter() - t_total_start
    logger.info("vision_done",
                frames_done=frames_done, scenes=len(scenes),
                total_elapsed=round(total_elapsed, 1),
                yolo_total=round(t_yolo_total, 1),
                clip_total=round(t_clip_total, 1),
                decode_total=round(t_decode_total, 1),
                yolo_device=str(getattr(yolo, "device", "") or ""),
                clip_device=str(clip_device or ""),
                events=len(events))
    return events, embeddings


def _frame_motion_score(gray: np.ndarray, previous_gray: np.ndarray | None) -> float:
    """使用连续采样帧差估算真实运动，避免把纹理当成动作。"""
    if previous_gray is None or previous_gray.shape != gray.shape:
        return 0.0
    return float(min(np.mean(cv2.absdiff(gray, previous_gray)) / 48.0, 1.0))


def analyze_tail_window(
    video_path: Path,
    duration_sec: float,
    enable_yolo: bool = True,
    enable_clip: bool = True,
) -> dict:
    """Analyze the final window with YOLO and end-card-specific CLIP prompts."""
    duration = max(float(duration_sec or 0.0), 0.0)
    if duration <= 0.0:
        return {"status": "unknown", "signals": []}
    profile = SamplingProfile(
        frames_per_scene=max(8, min(20, int(duration / 0.5))),
        scene_window_sec=duration,
        min_scene_sec=0.5,
        enable_yolo=bool(enable_yolo),
        enable_clip=bool(enable_clip),
        enable_sensevoice=False,
        asr_chunk_sec=60,
    )
    events, _ = analyze_scenes(
        video_path,
        [SceneSegment(0, 0.0, duration)],
        profile,
        enable_yolo=enable_yolo,
        enable_clip=enable_clip,
        text_prompts=["片尾字幕 片尾卡 广告结束画面", "正常剧情画面"],
    )
    if not events:
        return {"status": "unknown", "signals": []}

    card_flags = []
    no_person_flags = []
    for event in events:
        labels = {str(label).lower() for label in event.labels}
        has_person = bool(labels & {"person", "人", "人类"})
        card_flags.append(float(event.clip_score) >= 0.58 and not has_person)
        no_person_flags.append(not has_person)

    # A tail must be stable through at least two consecutive samples and end
    # close to the source end; this avoids cutting on a single dark scene.
    run = 0
    card_start = None
    for index, flag in enumerate(card_flags):
        run = run + 1 if flag else 0
        if run >= 2:
            card_start = events[index - run + 1].timestamp
            break
    if card_start is None:
        return {"status": "ok", "signals": [], "samples": len(events)}

    signals = ["clip_end_card"]
    if all(no_person_flags[max(0, len(no_person_flags) - max(2, run)):]):
        signals.append("yolo_no_person")
    return {
        "status": "ok",
        "semantic_tail_start_seconds": round(float(card_start), 3),
        "signals": signals,
        "samples": len(events),
        "clip_scores": [round(float(event.clip_score), 4) for event in events],
    }
