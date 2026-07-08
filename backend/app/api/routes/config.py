"""
应用配置的 REST API。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.services.config_service import get_app_config_view, update_app_config_from_request
from shared.protocol.schemas import AppConfigView, UpdateAppConfigRequest

router = APIRouter(prefix="/config", tags=["config"])


@router.get("", response_model=AppConfigView)
async def read_config() -> AppConfigView:
    """获取当前应用配置（含 API Key 掩码）。"""
    return await get_app_config_view()


@router.put("", response_model=AppConfigView)
async def write_config(payload: UpdateAppConfigRequest) -> AppConfigView:
    """更新应用配置，若修改了 DeepSeek API Key 则会实时校验。"""
    try:
        return await update_app_config_from_request(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc