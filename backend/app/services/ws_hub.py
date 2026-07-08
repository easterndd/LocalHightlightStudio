"""
WebSocket 连接中心：管理每个任务的连接、事件缓冲和广播。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket
from pydantic import BaseModel

from app.core.logging import get_logger

logger = get_logger(__name__)

MAX_EVENT_BUFFER = 400


class WsHub:
    """单例 WebSocket 连接管理器。"""

    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = {}
        self._event_buffer: dict[str, list[dict]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, job_id: str, websocket: WebSocket) -> None:
        """接受连接并将其加入对应任务集合。"""
        await websocket.accept()
        async with self._lock:
            self._connections.setdefault(job_id, set()).add(websocket)
        logger.info("ws_connected", job_id=job_id, clients=len(self._connections.get(job_id, set())))

    async def disconnect(self, job_id: str, websocket: WebSocket) -> None:
        """移除连接，若集合为空则删除任务条目。"""
        async with self._lock:
            clients = self._connections.get(job_id)
            if not clients:
                return
            clients.discard(websocket)
            if not clients:
                self._connections.pop(job_id, None)
        logger.info("ws_disconnected", job_id=job_id)

    async def replay(self, job_id: str, websocket: WebSocket) -> None:
        """向新连接重播已缓冲的历史事件。"""
        async with self._lock:
            buffered = list(self._event_buffer.get(job_id, []))
        for payload in buffered:
            try:
                await websocket.send_json(payload)
            except Exception as exc:
                logger.warning("ws_replay_failed", job_id=job_id, error=str(exc))
                return

    def clear_buffer(self, job_id: str) -> None:
        """清除某个任务的事件缓冲（任务完成后调用）。"""
        self._event_buffer.pop(job_id, None)

    async def broadcast(self, job_id: str, event: BaseModel | dict[str, Any]) -> None:
        """向任务的所有客户端广播事件。"""
        payload = event.model_dump(mode="json") if isinstance(event, BaseModel) else event
        if "timestamp" not in payload:
            payload["timestamp"] = datetime.now(timezone.utc).isoformat()

        async with self._lock:
            # 存储到缓冲
            buffer = self._event_buffer.setdefault(job_id, [])
            buffer.append(payload)
            if len(buffer) > MAX_EVENT_BUFFER:
                self._event_buffer[job_id] = buffer[-MAX_EVENT_BUFFER:]

            # 获取当前所有连接
            clients = list(self._connections.get(job_id, set()))

        # 并发广播
        for websocket in clients:
            try:
                await websocket.send_json(payload)
            except Exception as exc:
                logger.warning("ws_send_failed", job_id=job_id, error=str(exc))
                await self.disconnect(job_id, websocket)


ws_hub = WsHub()