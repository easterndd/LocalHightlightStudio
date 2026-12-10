"""
自适应采样配置和阶段超时设定，支持多集拼接后的长视频处理。
"""
from __future__ import annotations

from dataclasses import dataclass
import os

from shared.protocol.schemas import MAX_VIDEO_DURATION_SEC, PipelineStage


@dataclass(frozen=True)
class SamplingProfile:
    """采样配置：不同时长视频采用不同的采样密度。"""
    frames_per_scene: int       # 每个场景采样的帧数
    scene_window_sec: float     # 场景窗口长度（秒）
    min_scene_sec: float        # 最小场景长度
    enable_yolo: bool
    enable_clip: bool
    enable_sensevoice: bool
    asr_chunk_sec: int          # ASR 分块长度


# 各阶段超时时间（秒）
STAGE_TIMEOUT_SEC: dict[PipelineStage, float] = {
    PipelineStage.INGEST: 120,
    # The scene node applies separate proxy/detector limits.  This remains a
    # final guard for callers that use the generic stage wrapper directly.
    PipelineStage.SCENE_DETECT: 1200,
    PipelineStage.ASR: 1200,
    PipelineStage.VISION: 1200,
    PipelineStage.AUDIO_PEAK: 300,
    PipelineStage.EMBED: 600,
    PipelineStage.SCORE: 120,
    PipelineStage.LLM_RANK: 180,
    PipelineStage.NARRATIVE_NAMING: 60,
    PipelineStage.CLIP_RENDER: 7200,
}


def _timeout_override(name: str, default: float, *, minimum: float, maximum: float) -> float:
    """Read a bounded timeout override without letting invalid values fail a job."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return min(maximum, max(minimum, float(raw)))
    except ValueError:
        return default


def analysis_proxy_timeout_seconds(duration_sec: float) -> float:
    """Budget proxy creation independently of scene scanning."""
    duration = max(0.0, float(duration_sec or 0.0))
    default = min(1800.0, max(300.0, 180.0 + duration * 0.25))
    return _timeout_override(
        "LHS_ANALYSIS_PROXY_TIMEOUT_SEC", default, minimum=30.0, maximum=3600.0,
    )


def scene_detect_timeout_seconds(duration_sec: float) -> float:
    """Return a bounded, duration-aware budget for full-content scene scans."""
    duration = max(0.0, float(duration_sec or 0.0))
    # A 1200s floor replaces the previous fixed 600s limit.  Detection cost is
    # linear in decoded frames, so concatenated dramas receive additional time.
    default = min(3600.0, max(1200.0, 300.0 + duration * 0.40))
    return _timeout_override(
        "LHS_SCENE_DETECT_TIMEOUT_SEC", default, minimum=30.0, maximum=7200.0,
    )


def get_sampling_profile(duration_sec: float) -> SamplingProfile:
    """
    根据视频时长返回合适的采样配置。
    - ≤5 分钟：中密度采样
    - 5-12 分钟：低密度
    - 12-60 分钟：稀疏（关 YOLO）
    - 60-120 分钟：极稀疏（关 YOLO+CLIP，仅 ASR+音频）
    - >120 分钟：极稀疏（多集拼接，仅 ASR+音频）

    注：frames_per_scene 已下调，避免 CPU 机器跑 YOLO/CLIP 时 vision 阶段超时。
    """
    if duration_sec <= 300:  # 5 分钟
        return SamplingProfile(2, 8.0, 1.0, True, True, True, 60)
    elif duration_sec <= 720:  # 12 分钟
        return SamplingProfile(1, 10.0, 1.0, True, True, True, 60)
    elif duration_sec <= 1800:  # 30 分钟
        return SamplingProfile(1, 12.0, 1.5, False, True, True, 60)
    elif duration_sec <= 3600:  # 60 分钟
        return SamplingProfile(1, 15.0, 2.0, False, False, True, 60)
    else:  # >60 分钟（多集拼接，内存敏感）
        return SamplingProfile(1, 20.0, 3.0, False, False, True, 60)


def assert_duration_supported(duration_sec: float) -> None:
    """校验视频时长是否在允许范围内。"""
    if duration_sec > MAX_VIDEO_DURATION_SEC:
        raise ValueError(f"Video exceeds {MAX_VIDEO_DURATION_SEC // 60} minute limit")
