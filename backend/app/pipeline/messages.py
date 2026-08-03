"""Centralized pipeline status and error messages.

Logs, WebSocket events, and desktop progress labels should all describe the
same backend stage. Keep user-facing pipeline wording here.
"""
from __future__ import annotations

from dataclasses import dataclass

from shared.protocol.schemas import PipelineStage


STAGE_ORDER = tuple(PipelineStage)


def stage_index(stage: PipelineStage) -> int:
    return STAGE_ORDER.index(stage) + 1


@dataclass(frozen=True)
class StageMessage:
    step: int
    name: str
    started: str
    completed: str
    total: int = 11
    overall_start: float = 0.0
    overall_end: float = 100.0

    def overall_percent(self, stage_percent: float) -> float:
        percent = max(0.0, min(100.0, float(stage_percent)))
        return self.overall_start + (percent / 100.0) * (self.overall_end - self.overall_start)


STAGE_MESSAGES: dict[PipelineStage, StageMessage] = {
    PipelineStage.CONCAT: StageMessage(1, "拼接剧集长视频", "正在拼接剧集长视频", "剧集长视频拼接完成", overall_start=0, overall_end=9),
    PipelineStage.INGEST: StageMessage(2, "读取视频信息", "正在读取视频信息", "视频信息读取完成", overall_start=9, overall_end=10),
    PipelineStage.SCENE_DETECT: StageMessage(3, "场景检测", "正在检测场景切换", "场景检测完成", overall_start=10, overall_end=20),
    PipelineStage.ASR: StageMessage(4, "语音识别", "正在识别对白和字幕", "语音识别完成", overall_start=20, overall_end=35),
    PipelineStage.VISION: StageMessage(5, "视觉分析", "正在分析画面内容", "视觉分析完成", overall_start=35, overall_end=50),
    PipelineStage.AUDIO_PEAK: StageMessage(6, "音频峰值分析", "正在分析音频峰值", "音频峰值分析完成", overall_start=50, overall_end=60),
    PipelineStage.EMBED: StageMessage(7, "候选片段生成", "正在生成候选片段", "候选片段生成完成", overall_start=60, overall_end=70),
    PipelineStage.SCORE: StageMessage(8, "本地评分", "正在评分高光候选", "高光候选评分完成", overall_start=70, overall_end=78),
    PipelineStage.LLM_RANK: StageMessage(9, "精排高光", "正在精排高光片段", "高光精排完成", overall_start=78, overall_end=86),
    PipelineStage.NARRATIVE_NAMING: StageMessage(9, "标题命名", "正在生成叙事标题", "叙事标题生成完成", overall_start=86, overall_end=92),
    PipelineStage.CLIP_RENDER: StageMessage(10, "切割渲染与片尾拼接", "正在切割、渲染并拼接片尾", "切割渲染与片尾拼接完成", overall_start=92, overall_end=100),
}


HIGHLIGHT_MODE_LABELS = {
    "keep_source_tail_append_ending": "高光正文 + 原片片尾 + 外部片尾",
    "trim_source_tail_append_ending": "高光正文 + 外部片尾",
    "keep_source_tail_only": "高光正文 + 原片片尾",
    "body_only_to_source_end": "仅高光正文",
}

HIGHLIGHT_MODE_REQUIREMENTS = {
    "keep_source_tail_append_ending": "需要原片片尾资产和外部片尾视频",
    "trim_source_tail_append_ending": "需要外部片尾视频，不使用原片片尾",
    "keep_source_tail_only": "需要原片片尾资产，不使用外部片尾",
    "body_only_to_source_end": "不拼接任何片尾",
}


ERROR_MESSAGES = {
    "MISSING_EXTERNAL_ENDING": "当前高光处理模式需要外部片尾视频，但没有选择有效文件",
    "MISSING_SOURCE_TAIL": "当前高光处理模式需要原片片尾，但未提取到对应集数的片尾资产",
    "ENDING_CONCAT_FAILED": "片尾拼接失败",
    "UNKNOWN_HIGHLIGHT_MODE": "未知的高光处理模式",
    "CLIP_RENDER_FAILED": "高光片段渲染失败",
    "CONCAT_FAILED": "剧集拼接失败",
    "NO_VALID_OUTPUT": "没有生成有效高光视频",
    "EXACT_OUTPUT_COUNT_NOT_MET": "未达到准确输出数量，已保留实际产出并记录数量不足原因",
}


def stage_message(stage: PipelineStage) -> StageMessage:
    return STAGE_MESSAGES.get(
        stage,
        StageMessage(0, stage.value, f"正在执行 {stage.value}", f"{stage.value} 完成"),
    )


def mode_label(mode: str) -> str:
    return HIGHLIGHT_MODE_LABELS.get(mode, mode or "未设置")


def mode_requirement(mode: str) -> str:
    return HIGHLIGHT_MODE_REQUIREMENTS.get(mode, "请检查配置是否与当前版本兼容")


def format_mode_notice(mode: str) -> str:
    return f"高光处理模式: {mode_label(mode)}；{mode_requirement(mode)}"


def format_error(code: str, detail: str = "") -> str:
    message = ERROR_MESSAGES.get(code, code or "未知错误")
    return f"{message}: {detail}" if detail else message
