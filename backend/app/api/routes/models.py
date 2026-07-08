"""
模型健康检查接口。
启动后后台预检三个模型加载状态，前端可查询提前发现模型问题。
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional

from app.services.model_health import get_models_health_status

router = APIRouter(prefix="/models", tags=["models"])


class ModelHealthItem(BaseModel):
    ok: bool
    elapsed: Optional[float] = None
    error: Optional[str] = None


class ModelsHealthResponse(BaseModel):
    status: str  # "checking" | "done" | "error"
    sensevoice: Optional[ModelHealthItem] = None
    yolo: Optional[ModelHealthItem] = None
    clip: Optional[ModelHealthItem] = None


@router.get("/health", response_model=ModelsHealthResponse)
async def models_health() -> ModelsHealthResponse:
    """返回三个模型的加载预检结果。"""
    return get_models_health_status()
