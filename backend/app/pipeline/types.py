"""
流水线共享数据类型。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from shared.protocol.schemas import NarrativeRole


@dataclass
class AsrWord:
    """带时间戳的词/字级 ASR 单元。"""
    text: str
    start: float
    end: float
    confidence: float = 1.0


@dataclass
class AsrSegment:
    """语音识别片段，保留来源和时间定位质量供评分阶段使用。"""
    start: float
    end: float
    text: str
    emotion: str = ""
    event: str = ""
    confidence: float = 1.0
    timing_estimated: bool = False
    is_fallback: bool = False
    source: str = "sensevoice"
    words: list[AsrWord] = field(default_factory=list)
    language: str = ""
    language_probability: float = 0.0
    device: str = ""
    fallback_reason: str = ""

    @property
    def usable_for_highlight(self) -> bool:
        """模拟文本或无置信度文本不能作为高光语义证据。"""
        return bool(self.text.strip()) and not self.is_fallback and self.confidence > 0.0


@dataclass
class VisionEvent:
    """视觉事件（单帧检测结果）。"""
    timestamp: float
    labels: list[str] = field(default_factory=list)
    confidence: float = 0.0
    clip_score: float = 0.0
    motion_score: float = 0.0
    semantic_scores: dict[str, float] = field(default_factory=dict)
    ocr_text: str = ""
    ocr_confidence: float = 0.0
    is_end_card: bool = False


@dataclass
class AudioPeak:
    """音频峰值片段。"""
    start: float
    end: float
    energy: float


@dataclass
class HighlightCandidate:
    """高光候选片段（综合信号评分后）。"""
    start: float
    end: float
    scene_id: int
    signals: dict[str, float] = field(default_factory=dict)
    score: float = 0.0
    rank: int = 0
    narrative_role: NarrativeRole = NarrativeRole.CLIMAX
    narrative_title: str = ""
    rationale: str = ""
    output_filename: str = ""
    # v2.0 短剧钩子字段
    hook_type: str = ""               # 钩子类型 (conflict/suspense/twist/emotion/action)
    hook_strength_3s: float = 0.0     # 前3秒钩子强度评分
    is_suspense_end: bool = False     # 是否为悬念结尾
    title_text: str = ""              # 钩子文案标题（投放用）
    duplicate_of: Optional[int] = None  # 不足 M 时复用的来源 rank（None 表示原始片段）


@dataclass
class VideoMetadataState:
    """视频元数据（用于运行时）。"""
    duration_sec: float
    width: int
    height: int
    fps: float
    codec: str


@dataclass
class PipelineRuntime:
    """流水线运行时上下文。"""
    job_id: str
    task_id: str
    video_stem: str
    video_path: str
    output_dir: str
    duration_sec: float = 0.0
    metadata: Optional[VideoMetadataState] = None
    analysis_video_path: str = ""
    analysis_proxy_used: bool = False
    analysis_proxy_width: int = 0
    analysis_proxy_height: int = 0
    analysis_proxy_mode: str = "source"
    scenes: list[Any] = field(default_factory=list)
    asr_segments: list[AsrSegment] = field(default_factory=list)
    vision_events: list[VisionEvent] = field(default_factory=list)
    audio_peaks: list[Any] = field(default_factory=list)
    candidates: list[HighlightCandidate] = field(default_factory=list)
    ranked_highlights: list[HighlightCandidate] = field(default_factory=list)
    rendered_files: list[str] = field(default_factory=list)
    planned_clip_count: int = 0
    output_shortfall_count: int = 0
    output_shortfall_reason: str = ""
    clip_results: list[dict[str, Any]] = field(default_factory=list)
    clip_failures: list[dict[str, Any]] = field(default_factory=list)
    error: Optional[str] = None
    # v2.0 短剧上下文
    drama_name: str = ""
    drama_synopsis: str = ""
    drama_cover: str = ""
    episode_number: int = 0
    episode_time_map: list[tuple[float, float, int]] = field(default_factory=list)  # [(start_sec, end_sec, ep_number), ...]
    source_tail_manifest: list[dict] = field(default_factory=list)
    clip_assets: list[dict] = field(default_factory=list)
    # 用户在创建作业时填入的命名占位符（缺省 "name"），用于输出文件名
    user_name: str = "name"
    # 创建任务时固化，只在最终水印编码和最终产物验收中使用。
    final_video_bitrate_kbps: int = 4000
