"""
模型健康检查服务：启动后后台预检三个模型加载状态，结果缓存供 API 查询。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from app.core.logging import get_logger

logger = get_logger(__name__)

# 预检状态：None=未开始，dict=已完成
_health_status: Optional[dict] = None
_check_task: Optional[asyncio.Task] = None


def get_models_health_status() -> dict:
    """返回当前预检状态。"""
    if _health_status is None:
        return {"status": "checking"}
    return _health_status


def start_models_health_check() -> None:
    """启动后台模型预检任务（进程级只跑一次，避免 sidecar 重启等场景反复预检）。"""
    global _check_task
    # 已完成过预检（_health_status 非 None）则不再重复，直接复用结果
    if _health_status is not None:
        return
    if _check_task is not None and not _check_task.done():
        return
    _check_task = asyncio.create_task(_run_check())


async def _run_check() -> None:
    """在后台线程执行模型预检，避免阻塞事件循环。"""
    global _health_status
    logger.info("models_health_check_starting")
    try:
        result = await asyncio.to_thread(_check_sync)
        _health_status = {"status": "done", **result}
        logger.info("models_health_check_done", result=result)
    except Exception as exc:
        _health_status = {"status": "error", "error": str(exc)[:200]}
        logger.error("models_health_check_failed", error=str(exc))


def _check_sync() -> dict:
    """同步预检三个模型（在线程中执行）。"""
    from app.core.model_paths import check_models_health
    return check_models_health()
