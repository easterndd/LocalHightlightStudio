"""Public local API for the offline signed-license workflow."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.build_info import LICENSE_FORMAT_VERSION, PRODUCT_ID
from app.services import license_service

router = APIRouter(prefix="/license", tags=["license"])


class ImportLicenseRequest(BaseModel):
    license_text: str = Field(min_length=2, max_length=100_000)


class RemoveLicenseRequest(BaseModel):
    confirmed: bool = False


@router.get("/status")
async def license_status() -> dict:
    return await license_service.get_license_status()


@router.post("/import")
async def import_license(payload: ImportLicenseRequest) -> dict:
    try:
        return await license_service.import_license(payload.license_text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "LICENSE_INVALID", "message": str(exc)}) from exc


@router.post("/remove")
async def remove_license(payload: RemoveLicenseRequest) -> dict:
    if not payload.confirmed:
        raise HTTPException(status_code=400, detail={"code": "CONFIRMATION_REQUIRED", "message": "请确认删除本机许可证"})
    if not await license_service.require_active_license():
        raise HTTPException(status_code=403, detail={"code": "LICENSE_REQUIRED", "message": "软件尚未激活"})
    await license_service.remove_current_license()
    return await license_service.get_license_status()


@router.get("/public-info")
async def public_info() -> dict:
    return {"product_id": PRODUCT_ID, "product_name": "LocalHighlightStudio", "license_format_version": LICENSE_FORMAT_VERSION, "help_url": "docs/LICENSE_ACTIVATION.md"}
