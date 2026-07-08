"""
流水线日志与计时工具。

提供 stage_timer 上下文管理器，统一记录各阶段开始/结束/耗时/异常，
便于报错时快速定位卡在哪个阶段、耗时多少。
日志经 structlog 落入 logs/app.log（INFO+）与 logs/error.log（ERROR+）。
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Any

from app.core.logging import get_logger

logger = get_logger("pipeline.timing")


@contextmanager
def stage_timer(name: str, **extra: Any):
    """记录一个阶段的开始/结束/耗时。

    用法:
        with stage_timer("vision", scenes=120):
            ...
    正常结束打 stage_done（含 elapsed）；异常打 stage_failed（含 elapsed+error）并 re-raise。
    """
    t0 = time.perf_counter()
    logger.info("stage_start", stage=name, **extra)
    try:
        yield
    except Exception as exc:
        logger.error(
            "stage_failed",
            stage=name,
            elapsed=round(time.perf_counter() - t0, 2),
            error=str(exc),
        )
        raise
    logger.info("stage_done", stage=name, elapsed=round(time.perf_counter() - t0, 2))


def step_timer(name: str, **extra: Any):
    """记录单个步骤的耗时并返回装饰器/上下文。语义同 stage_timer，用于更细粒度的子步骤。"""
    return stage_timer(name, **extra)
