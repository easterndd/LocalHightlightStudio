"""
基于 PySceneDetect 的场景检测，并自动合并/拆分以适配高光选择。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.core.logging import get_logger
from app.pipeline.performance import get_sampling_profile

logger = get_logger(__name__)


@dataclass
class SceneSegment:
    """场景片段。"""
    scene_id: int
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(self.end - self.start, 0.0)


def detect_scenes(
    video_path: Path,
    duration_sec: float,
    *,
    enable_transnet: bool = False,
) -> list[SceneSegment]:
    """
    检测视频中的场景切换，并调整片段长度至合理范围。
    若检测失败，则回退到均匀分段。
    """
    profile = get_sampling_profile(duration_sec)

    try:
        from scenedetect import SceneManager, open_video
        from scenedetect.detectors import ContentDetector

        video = open_video(str(video_path))
        segments: list[SceneSegment] = []
        if enable_transnet:
            from app.providers.transnet import detect_transnet_scenes

            detected = detect_transnet_scenes(
                video_path,
                float(getattr(video, "frame_rate", 25.0) or 25.0),
            )
            if detected:
                segments = [
                    SceneSegment(index, start, min(end, duration_sec))
                    for index, (start, end) in enumerate(detected)
                    if end > start
                ]
                logger.info("scene_detect_transnet_done", scenes=len(segments))

        if not segments:
            manager = SceneManager()
            manager.add_detector(ContentDetector(threshold=27.0))
            manager.detect_scenes(video)
            scene_list = manager.get_scene_list()
            for idx, (start, end) in enumerate(scene_list):
                segments.append(SceneSegment(
                    scene_id=idx,
                    start=start.get_seconds(),
                    end=end.get_seconds(),
                ))

        if segments:
            # 合并过短的场景，拆分过长的场景
            merged = _merge_short_scenes(segments, profile.min_scene_sec)
            normalized = _split_long_scenes(merged, profile.scene_window_sec)

            # 如果检测到的场景太少，补充均匀分段的场景
            if len(normalized) >= 6:
                return normalized

            fallback = _fallback_uniform_scenes(duration_sec, profile.scene_window_sec)
            # 去重：避免与已有场景重叠过多
            combined = normalized + [
                seg for seg in fallback
                if all(abs(seg.start - s.start) > 1.0 for s in normalized)
            ]
            if len(combined) >= 3:
                return _split_long_scenes(combined, profile.scene_window_sec)

        # 完全回退：均匀分段
        return _split_long_scenes(
            _fallback_uniform_scenes(duration_sec, profile.scene_window_sec),
            profile.scene_window_sec,
        )
    except Exception as e:
        logger.warning("scene_detect_failed", error=str(e))
        # 最后回退
        return _split_long_scenes(
            _fallback_uniform_scenes(duration_sec, profile.scene_window_sec),
            profile.scene_window_sec,
        )


def fallback_uniform_scenes(duration_sec: float) -> list[SceneSegment]:
    """Return a usable deterministic timeline when full detection times out."""
    profile = get_sampling_profile(duration_sec)
    return _split_long_scenes(
        _fallback_uniform_scenes(duration_sec, profile.scene_window_sec),
        profile.scene_window_sec,
    )


def _split_long_scenes(segments: list[SceneSegment], max_scene_sec: float) -> list[SceneSegment]:
    """将过长的场景拆分为多个片段，每个不超过 max_scene_sec。"""
    max_scene_sec = max(max_scene_sec, 6.0)
    output = []
    next_id = 0
    for seg in segments:
        if seg.duration <= max_scene_sec:
            output.append(SceneSegment(next_id, seg.start, seg.end))
            next_id += 1
        else:
            start = seg.start
            while start < seg.end:
                end = min(start + max_scene_sec, seg.end)
                if end - start >= 1.0:
                    output.append(SceneSegment(next_id, start, end))
                    next_id += 1
                start = end
    return output


def _merge_short_scenes(segments: list[SceneSegment], min_scene_sec: float) -> list[SceneSegment]:
    """合并过短的场景到下一个场景。"""
    if not segments:
        return segments
    merged = []
    current = segments[0]
    for seg in segments[1:]:
        if current.duration < min_scene_sec:
            current = SceneSegment(current.scene_id, current.start, seg.end)
        else:
            merged.append(current)
            current = seg
    merged.append(current)
    return merged


def _fallback_uniform_scenes(duration_sec: float, window_sec: float) -> list[SceneSegment]:
    """生成均匀分段的场景（回退方案）。"""
    segments = []
    start = 0.0
    idx = 0
    while start < duration_sec:
        end = min(start + window_sec, duration_sec)
        if end - start >= 1.0:
            segments.append(SceneSegment(idx, start, end))
            idx += 1
        start = end
    return segments
