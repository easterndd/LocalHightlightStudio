"""
数据契约：枚举、请求/响应模型、WebSocket 事件模型。
所有后端和前端共享此定义。
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Optional, List, Literal

from pydantic import BaseModel, ConfigDict, Field


# ===== 常量 =====
API_VERSION = "0.1.0"
MAX_VIDEO_DURATION_SEC = 72000  # 1200 分钟（20 小时，支持多集拼接）
OUTPUT_FOLDER_NAME = "高光输出结果"  # 兼容旧逻辑


def build_default_output_folder_name() -> str:
    """默认输出文件夹名：YYYYMMDD-HH-MM-AI高光输出（如 20260623-22-11-AI高光输出）。"""
    from datetime import datetime
    return datetime.now().strftime("%Y%m%d-%H-%M") + "-AI高光输出"


# ===== 枚举 =====
class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class NarrativeRole(str, Enum):
    HOOK = "hook"
    CLIMAX = "climax"
    TRANSITION = "transition"
    OUTRO = "outro"


class ClipType(str, Enum):
    """切片类型。"""
    HIGHLIGHT = "highlight"        # 高光切片（单一类型）


class ClipAssetStatus(str, Enum):
    """切片素材审批状态。"""
    DRAFT = "draft"
    APPROVED = "approved"
    REJECTED = "rejected"


class PipelineStage(str, Enum):
    CONCAT = "concat"
    INGEST = "ingest"
    SCENE_DETECT = "scene_detect"
    ASR = "asr"
    VISION = "vision"
    AUDIO_PEAK = "audio_peak"
    EMBED = "embed"
    SCORE = "score"
    LLM_RANK = "llm_rank"
    NARRATIVE_NAMING = "narrative_naming"
    CLIP_RENDER = "clip_render"


class WsEventType(str, Enum):
    VIDEO_PROGRESS = "video_progress"
    STAGE_COMPLETE = "stage_complete"
    HIGHLIGHT_SCORED = "highlight_scored"
    JOB_STARTED = "job_started"
    VIDEO_DONE = "video_done"
    VIDEO_FAILED = "video_failed"
    JOB_COMPLETE = "job_complete"
    ERROR = "error"
    NOTICE = "notice"


# ===== 基础事件 =====
class WsEvent(BaseModel):
    type: WsEventType
    timestamp: str = Field(default_factory=lambda: __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc
    ).isoformat())


# ===== 具体事件 =====
class WsVideoProgressEvent(WsEvent):
    type: WsEventType = WsEventType.VIDEO_PROGRESS
    job_id: str
    video_stem: str
    stage: PipelineStage
    percent: float
    message: Optional[str] = None
    stage_index: Optional[int] = None
    stage_total: Optional[int] = None
    stage_name: Optional[str] = None
    overall_percent: Optional[float] = None


class WsStageCompleteEvent(WsEvent):
    type: WsEventType = WsEventType.STAGE_COMPLETE
    job_id: str
    video_stem: str
    stage: PipelineStage
    duration_ms: int
    stage_index: Optional[int] = None
    stage_total: Optional[int] = None
    stage_name: Optional[str] = None
    overall_percent: Optional[float] = None


class WsHighlightScoredEvent(WsEvent):
    type: WsEventType = WsEventType.HIGHLIGHT_SCORED
    job_id: str
    video_stem: str
    narrative_title: str
    narrative_role: NarrativeRole
    score: float
    start_sec: Optional[float] = None


class WsJobStartedEvent(WsEvent):
    type: WsEventType = WsEventType.JOB_STARTED
    job_id: str
    total: int
    skipped: int
    eta_seconds: int


class WsVideoDoneEvent(WsEvent):
    type: WsEventType = WsEventType.VIDEO_DONE
    job_id: str
    video_stem: str
    output_dir: str
    requested_clip_count: int = 0
    rendered_clip_count: int = 0
    output_shortfall_count: int = 0
    warning: str = ""


class WsVideoFailedEvent(WsEvent):
    type: WsEventType = WsEventType.VIDEO_FAILED
    job_id: str
    video_stem: str
    error: str


class WsJobCompleteEvent(WsEvent):
    type: WsEventType = WsEventType.JOB_COMPLETE
    job_id: str
    done: int
    failed: int
    skipped: int
    summary_path: str
    output_root: str = ""
    final_status: Optional[JobStatus] = None


class WsErrorEvent(WsEvent):
    type: WsEventType = WsEventType.ERROR
    job_id: str
    message: str
    code: Optional[str] = None
    detail: Optional[str] = None


class WsNoticeEvent(WsEvent):
    """非阻断式通知（如 DeepSeek 未配置 → 退化为本地评分）。前端弹提示。"""
    type: WsEventType = WsEventType.NOTICE
    job_id: str
    message: str
    level: str = "warning"   # info | warning | error
    code: Optional[str] = None


# ===== REST 模型 =====
class HealthResponse(BaseModel):
    status: str
    version: str
    capabilities: dict[str, bool] = {}


class TextOverlay(BaseModel):
    """画面文字叠加（最多4处）。"""
    text: str = ""
    auto_drama_name: bool = False  # True=自动取文件夹剧名（《剧名》），text 字段忽略
    font_size: int = 36          # 像素，0=自动
    preset: str = "左上"         # 位置预设：左上/中上/右上/左中/居中/右中/左下/中下/右下/自定义
    x: str = "0"                 # 在预设基础上的偏移量(像素)，正值=右/下
    y: str = "0"
    font_family: str = "微软雅黑"  # 字体名（映射系统字体文件）
    color: str = "#ffffff"       # #RRGGBB 或颜色名
    enabled: bool = True


class ImageSticker(BaseModel):
    """图片贴纸/logo（文件夹轮询）。"""
    folder: str = ""             # 图片文件夹（轮询取图）
    size: int = 0                # 0=原始大小，否则缩放宽度到该像素
    preset: str = "左上"         # 位置预设
    x: str = "0"                 # 在预设基础上的偏移量(像素)
    y: str = "0"
    enabled: bool = True


class OverlayConfig(BaseModel):
    """竖屏/横屏各自的文字+片头片尾+贴纸配置。"""
    text_overlays: list[TextOverlay] = []
    intro_folder: Optional[str] = None
    outro_folder: Optional[str] = None
    image_stickers: list[ImageSticker] = []


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    max_concurrency: int = 1
    mock_fail_rate: float = 0.08
    pipeline_mode: str = "ai"  # "ai" or "mock"
    # Video encoding policy. ``True`` means prefer NVENC; the runtime mode
    # (LHS_VIDEO_ACCEL_MODE) decides whether a CPU fallback is permitted.
    use_gpu: bool = True
    enable_sensevoice: bool = True
    asr_language: Literal["auto", "en", "pt", "es", "vi", "th", "zh"] = "auto"
    enable_yolo: bool = True
    enable_clip: bool = True
    enable_ocr: bool = False              # 可选 PaddleOCR：硬字幕/片尾卡信号
    enable_transnet: bool = False         # 可选 TransNetV2：神经镜头边界检测
    enable_transition: bool = True  # 片段间过渡特效
    transition_duration_sec: float = 0.5  # 过渡特效时长（秒）
    # 切片配置
    episode_range: int = 20             # 兼容旧字段（前 N 集），新逻辑用 episode_start/episode_end
    episode_start: int = 1              # 加工起始集 n（含）
    episode_end: int = 0                # 加工结束集 m（含）；0 表示当前最新集
    duration_min: float = 2.0           # 单个高光最短时长（分钟）
    duration_max: float = 14.0          # 单个高光最长时长（分钟）
    output_number: int = 30             # 每部剧准确输出数量（1-50）
    # 三档时长产出个数（取代旧 output_clips_count），三者之和上限 50
    clip_count_a: int = 5               # 2~3 分钟视频个数 a
    clip_count_b: int = 15              # 3~8 分钟视频个数 b
    clip_count_c: int = 10              # 8~14 分钟视频个数 c
    first_episode_clips: int = 1        # 要求包含第一集的视频个数 H（在 A/B/C 中均匀分配，取整）
    first_episode_random: bool = False  # H 随机模式：True 时运行时随机取 H ∈ [1, min(6, a+b+c)]
    enable_subtitle_burn: bool = False   # 字幕烧录（Phase 2 预留）
    enable_drama_overlay: bool = False   # 是否在视频底部叠加剧名 + 提示语（默认关闭）
    output_dir: Optional[str] = None     # 自定义输出目录；None=默认时间戳目录
    output_layout_mode: str = "date_flat"  # run_timestamp | date_batch | date_flat
    cleanup_intermediate_files: bool = True
    keep_concat_cache: bool = False
    keep_source_tail_cache: bool = False
    keep_watermark_cache: bool = False
    tail_probe_seconds: float = 30.0
    video_bitrate_min_kbps: int = 3000
    video_bitrate_target_kbps: int = 4000
    video_bitrate_max_kbps: int = 5400
    final_video_bitrate_kbps: int = 4000
    user_name: str = "name"              # 用户名（输出文件名标识）
    highlight_mode: str = "keep_source_tail_only"  # 四种高光正文/原片片尾/外部片尾组合模式
    ending_video: str = ""               # Deprecated: kept only for legacy config migration.
    ending_folder: str = ""              # 外部片尾文件夹，A/B 模式按输出片段顺序轮询
    # 视频加工增强：竖屏/横屏两套方案，加工时按视频方向自动选
    portrait: OverlayConfig = OverlayConfig()    # 竖屏方案（width<height）
    landscape: OverlayConfig = OverlayConfig()   # 横屏方案（width>=height）
    # Turning a landscape body into a portrait canvas is an explicit creative
    # choice.  It must never be the implicit default for a landscape delivery.
    convert_to_portrait: bool = False
    blur_strength: int = 10                      # 虚化层度 0~30，默认10


class AppConfigView(AppConfig):
    deepseek_configured: bool
    deepseek_api_key_hint: str
    ffmpeg_available: bool
    ffmpeg_bin_dir: Optional[str]
    local_models: dict[str, bool]
    gpu_info: Optional[dict] = None


class UpdateAppConfigRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    deepseek_api_key: Optional[str] = None
    deepseek_base_url: Optional[str] = None
    deepseek_model: Optional[str] = None
    max_concurrency: Optional[int] = None
    mock_fail_rate: Optional[float] = None
    pipeline_mode: Optional[str] = None
    use_gpu: Optional[bool] = None
    enable_sensevoice: Optional[bool] = None
    enable_yolo: Optional[bool] = None
    enable_clip: Optional[bool] = None
    enable_ocr: Optional[bool] = None
    enable_transnet: Optional[bool] = None
    enable_transition: Optional[bool] = None
    transition_duration_sec: Optional[float] = None
    # 切片配置
    episode_range: Optional[int] = None
    episode_start: Optional[int] = None
    episode_end: Optional[int] = None
    duration_min: Optional[float] = None
    duration_max: Optional[float] = None
    output_number: Optional[int] = None
    clip_count_a: Optional[int] = None
    clip_count_b: Optional[int] = None
    clip_count_c: Optional[int] = None
    first_episode_clips: Optional[int] = None
    first_episode_random: Optional[bool] = None
    enable_subtitle_burn: Optional[bool] = None
    enable_drama_overlay: Optional[bool] = None
    output_dir: Optional[str] = None
    output_layout_mode: Optional[str] = None
    cleanup_intermediate_files: Optional[bool] = None
    keep_concat_cache: Optional[bool] = None
    keep_source_tail_cache: Optional[bool] = None
    keep_watermark_cache: Optional[bool] = None
    tail_probe_seconds: Optional[float] = None
    video_bitrate_min_kbps: Optional[int] = None
    video_bitrate_target_kbps: Optional[int] = None
    video_bitrate_max_kbps: Optional[int] = None
    final_video_bitrate_kbps: Optional[int] = None
    user_name: Optional[str] = None
    highlight_mode: Optional[str] = None
    ending_folder: Optional[str] = None
    # 视频加工增强：竖屏/横屏两套方案
    portrait: Optional[OverlayConfig] = None
    landscape: Optional[OverlayConfig] = None
    convert_to_portrait: Optional[bool] = None
    blur_strength: Optional[int] = None


class CreateJobRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    folder_path: str
    asr_language: Literal["auto", "en", "pt", "es", "vi", "th", "zh"] | None = None
    episode_range: int = 20
    episode_start: int = 1
    episode_end: int = 0
    duration_min: float = 2.0
    duration_max: float = 14.0
    output_number: int = 30
    clip_count_a: int = 5
    clip_count_b: int = 15
    clip_count_c: int = 10
    first_episode_clips: int = 1
    first_episode_random: bool = False
    user_name: str = "name"
    final_video_bitrate_kbps: int = 4000
    highlight_mode: str = "keep_source_tail_only"
    ending_folder: str = ""
    # Keep this explicit in the task contract.  The desktop client previously
    # omitted it, which made the server fall back to its old ``True`` default.
    convert_to_portrait: Optional[bool] = None
    blur_strength: Optional[int] = None
    output_dir: Optional[str] = None  # 自定义输出目录；为空则在输入文件夹同级生成时间戳目录
    output_layout_mode: Optional[str] = None


class CreateJobResponse(BaseModel):
    job_id: str
    total: int
    skipped: int
    output_root: str


class VideoTaskSummary(BaseModel):
    id: str
    job_id: str
    video_path: str
    video_stem: str
    output_dir: str
    duration_sec: float
    status: JobStatus
    progress: float
    error: Optional[str] = None


class JobSummary(BaseModel):
    asr_language: Literal["auto", "en", "pt", "es", "vi", "th", "zh"] = "auto"
    id: str
    folder_path: str
    output_root: str
    status: JobStatus
    total: int
    done: int
    failed: int
    skipped: int
    user_name: str = "name"
    final_video_bitrate_kbps: int = 4000


class JobDetailResponse(JobSummary):
    video_tasks: List[VideoTaskSummary] = []
    summary_path: Optional[str] = None
    final_status: Optional[JobStatus] = None
    summary: Optional[dict[str, Any]] = None
    output_metrics: dict[str, int] = {}
    outputs: List[dict[str, Any]] = []


class CancelJobResponse(BaseModel):
    job_id: str
    status: JobStatus


class LicenseStatusResponse(BaseModel):
    state: str
    enforcement: str
    machine_code: str
    license_id: Optional[str] = None
    edition: Optional[str] = None
    customer_name: str = ""
    expires_at: Optional[str] = None
    message: str = ""


class ImportLicenseRequest(BaseModel):
    license_text: str


# ===== v2.0 短剧切片模型 =====

class ScanPreviewRequest(BaseModel):
    """文件夹扫描预览请求。"""
    folder_path: str


class DramaPreview(BaseModel):
    """扫描预览中的剧集信息。"""
    name: str
    folder_path: str
    cover_image_path: Optional[str] = None
    synopsis: str = ""
    episode_count: int = 0
    episodes: List[str] = []


class ScanPreviewResponse(BaseModel):
    """文件夹扫描预览结果。"""
    dramas: List[DramaPreview]
    total_episodes: int
    total_videos: int


class ClipAssetSummary(BaseModel):
    """切片素材摘要。"""
    id: str
    video_task_id: str
    clip_type: ClipType
    hook_type: Optional[str] = None
    has_subtitle: bool
    cover_path: str = ""
    output_path: str
    score: float
    status: ClipAssetStatus


class ClipAssetActionResponse(BaseModel):
    """切片素材审批操作响应。"""
    clip_id: str
    status: ClipAssetStatus
