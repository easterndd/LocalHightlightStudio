"""
任务进度 WebSocket 端点。
客户端连接后可实时接收当前任务的进度、阶段完成、高光评分等事件。
"""
from __future__ import annotations

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.logging import get_logger
from app.services.job_repository import get_job
from app.services.ws_hub import ws_hub

logger = get_logger(__name__)
router = APIRouter()


@router.websocket("/ws/jobs/{job_id}")
async def job_events_socket(job_id: str, websocket: WebSocket) -> None:
    """
    WebSocket 端点：接受连接，验证任务是否存在，然后推播实时事件。
    - 连接后立即重播已缓冲的历史事件。
    - 保持连接直到客户端断开。
    """
    # 验证任务是否存在
    job = await get_job(job_id)
    if not job:
        await websocket.close(code=4404)  # 自定义状态码表示任务不存在
        return

    # 接受连接、注册、重播历史事件
    await ws_hub.connect(job_id, websocket)
    await ws_hub.replay(job_id, websocket)

    try:
        # 保持连接，等待客户端消息（可处理 ping/pong 或客户端指令）
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        # 客户端主动断开
        logger.info("ws_client_disconnected", job_id=job_id)
    finally:
        # 清理连接
        await ws_hub.disconnect(job_id, websocket)