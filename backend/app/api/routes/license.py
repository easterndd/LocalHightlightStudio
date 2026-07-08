"""
许可证激活与状态查询。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional

from app.core.fingerprint import get_machine_id
from app.services import license_service
from shared.protocol.schemas import ActivateLicenseRequest, ActivateLicenseResponse, LicenseStatusResponse

router = APIRouter(prefix="/license", tags=["license"])


class MachineIdResponse(BaseModel):
    """本机机器码。"""
    machine_id: str


@router.get("/machine-id", response_model=MachineIdResponse)
async def machine_id() -> MachineIdResponse:
    """返回本机机器码（由后端统一生成，稳定且跨 Windows 版本一致）。"""
    return MachineIdResponse(machine_id=get_machine_id())


@router.get("/status", response_model=LicenseStatusResponse)
async def license_status() -> LicenseStatusResponse:
    """获取当前许可证状态。"""
    return await license_service.get_license_status()


class ActiveTokenResponse(BaseModel):
    """当前激活 token（供 main 进程启动时恢复，仅本地调用）。"""
    token: Optional[str] = None


@router.get("/active-token", response_model=ActiveTokenResponse)
async def active_token() -> ActiveTokenResponse:
    """返回 DB 中当前激活 token。

    main 进程启动时调用：若 /license/status 显示已激活，用此接口拿 DB token
    注入主窗口 localStorage，避免 portable 每次解压到不同临时目录导致 token 丢失。
    """
    return ActiveTokenResponse(token=await license_service.get_active_token())


@router.post("/activate", response_model=ActivateLicenseResponse)
async def activate_license(payload: ActivateLicenseRequest) -> ActivateLicenseResponse:
    """
    激活许可证：校验激活码，生成 token 并存储。
    """
    activated, token = await license_service.activate_license(payload)
    if not activated:
        raise HTTPException(status_code=400, detail="Invalid activation code")
    return ActivateLicenseResponse(activated=True, token=token)