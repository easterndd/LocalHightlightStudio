"""
WebSocket 进度推送封装，用于流水线各阶段。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from app.core.logging import get_logger
from app.pipeline.messages import stage_index, stage_message
from app.services.job_repository import update_video_task
from app.services.ws_hub import ws_hub
from shared.protocol.schemas import (
    NarrativeRole,
    PipelineStage,
    WsHighlightScoredEvent,
    WsNoticeEvent,
    WsStageCompleteEvent,
    WsVideoProgressEvent,
)

logger = get_logger(__name__)


@dataclass
class PipelineEmitter:
    """阶段事件发射器。"""
    job_id: str
    task_id: str
    video_stem: str
    _stage_started: dict[PipelineStage, float] = field(default_factory=dict)

    async def progress(self, stage: PipelineStage, percent: float, message: str | None = None) -> None:
        """发送进度更新事件。"""
        percent = min(max(percent, 0.0), 100.0)
        await update_video_task(self.task_id, progress=percent)
        status = stage_message(stage)
        await ws_hub.broadcast(
            self.job_id,
            WsVideoProgressEvent(
                job_id=self.job_id,
                video_stem=self.video_stem,
                stage=stage,
                percent=percent,
                message=message or status.name,
                stage_index=stage_index(stage),
                stage_total=status.total,
                stage_name=status.name,
                overall_percent=status.overall_percent(percent),
            ),
        )

    async def stage_start(self, stage: PipelineStage) -> None:
        """记录阶段开始时间。"""
        self._stage_started[stage] = time.perf_counter()
        status = stage_message(stage)
        await ws_hub.broadcast(
            self.job_id,
            WsNoticeEvent(
                job_id=self.job_id,
                message=status.started,
                level="info",
                code=f"stage.{stage.value}.start",
            ),
        )

    async def stage_complete(self, stage: PipelineStage, percent: float) -> None:
        """阶段完成，发送完成事件并计算耗时。"""
        started = self._stage_started.get(stage, time.perf_counter())
        duration_ms = int((time.perf_counter() - started) * 1000)
        status = stage_message(stage)
        await self.progress(stage, percent, status.completed)
        await ws_hub.broadcast(
            self.job_id,
            WsStageCompleteEvent(
                job_id=self.job_id,
                video_stem=self.video_stem,
                stage=stage,
                duration_ms=duration_ms,
                stage_index=stage_index(stage),
                stage_total=status.total,
                stage_name=status.name,
                overall_percent=status.overall_percent(percent),
            ),
        )

    async def highlight_scored(
        self,
        title: str,
        role: NarrativeRole,
        score: float,
        start_sec: float | None = None,
    ) -> None:
        """发送高光评分事件。"""
        await ws_hub.broadcast(
            self.job_id,
            WsHighlightScoredEvent(
                job_id=self.job_id,
                video_stem=self.video_stem,
                narrative_title=title,
                narrative_role=role,
                score=score,
                start_sec=start_sec,
            ),
        )

    async def notice(self, message: str, level: str = "info", code: str | None = None) -> None:
        await ws_hub.broadcast(
            self.job_id,
            WsNoticeEvent(
                job_id=self.job_id,
                message=message,
                level=level,
                code=code,
            ),
        )
