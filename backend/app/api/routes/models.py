"""
模型健康检查接口。
启动后后台预检三个模型加载状态，前端可查询提前发现模型问题。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from typing import Optional

from app.core.model_paths import models_root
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


class ModelDownloadRequest(BaseModel):
    model_id: str
    repo_id: str


SENSEVOICE_REQUIRED_FILES = (
    "model.pt",
    "chn_jpn_yue_eng_ko_spectok.bpe.model",
    "am.mvn",
    "config.yaml",
    "tokens.json",
)


@router.get("/health", response_model=ModelsHealthResponse)
async def models_health() -> ModelsHealthResponse:
    """返回三个模型的加载预检结果。"""
    return get_models_health_status()


@router.post("/download")
async def download_model(request: ModelDownloadRequest) -> dict[str, object]:
    """Download SenseVoice through the sidecar's bundled ModelScope runtime."""
    if request.model_id != "sensevoice" or request.repo_id != "iic/SenseVoiceSmall":
        raise HTTPException(status_code=400, detail="不支持的模型下载请求")

    target = models_root() / "iic" / "SenseVoiceSmall"

    def _download() -> None:
        from modelscope import snapshot_download

        target.mkdir(parents=True, exist_ok=True)
        snapshot_download(request.repo_id, local_dir=str(target))
        missing = [name for name in SENSEVOICE_REQUIRED_FILES if not (target / name).is_file()]
        if missing:
            raise RuntimeError(f"SenseVoice 模型下载不完整，缺少：{', '.join(missing)}")

    try:
        await run_in_threadpool(_download)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"SenseVoice 下载失败：{exc}") from exc
    return {"status": "ok", "model_id": request.model_id, "path": str(target)}
