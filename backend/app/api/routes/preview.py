# -*- coding: utf-8 -*-
"""
视频加工预览接口。
取输入文件夹第一部剧第一个视频的前几秒，按预览类型+方向应用文字/片头片尾/贴纸，生成预览视频。
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.core.logging import get_logger
from app.media.ffmpeg_utils import (
    concat_intro_outro,
    probe_video,
    render_clip,
)
from app.services.video_scan import scan_drama_folder
from shared.protocol.schemas import OverlayConfig

logger = get_logger(__name__)
router = APIRouter(prefix="/preview", tags=["preview"])

_VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v"}


class PreviewRequest(BaseModel):
    video_path: str | None = None       # 直接指定视频文件（优先）
    folder_path: str | None = None      # 文件夹（兼容旧版，取第一部剧第一个视频）
    portrait: OverlayConfig | None = None
    landscape: OverlayConfig | None = None
    duration_sec: float = 5.0
    preview_type: str = "all"       # "text" | "intro_outro" | "sticker" | "all"
    orientation: str = "auto"       # "auto" | "portrait" | "landscape"


def _first_video(folder_path: str | None) -> Path | None:
    if not folder_path:
        return None
    d = Path(folder_path)
    if not d.is_dir():
        return None
    files = sorted([p for p in d.iterdir() if p.suffix.lower() in _VIDEO_EXTS and p.is_file()])
    return files[0] if files else None


@router.post("/render")
async def render_preview(payload: PreviewRequest):
    """生成预览视频：取视频前 N 秒，按 preview_type + orientation 应用效果。"""
    # 确定源视频：优先 video_path，其次 folder_path 扫描
    if payload.video_path:
        src_video = Path(payload.video_path)
        if not src_video.is_file():
            raise HTTPException(status_code=404, detail=f"视频文件不存在: {payload.video_path}")
    elif payload.folder_path:
        folder = Path(payload.folder_path)
        if not folder.is_dir():
            raise HTTPException(status_code=404, detail=f"文件夹不存在: {payload.folder_path}")
        try:
            scan_result = scan_drama_folder(folder)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"扫描失败: {exc}") from exc
        if not scan_result.dramas or scan_result.total_videos == 0:
            raise HTTPException(status_code=400, detail="未找到视频文件")
        first_drama = scan_result.dramas[0]
        if not first_drama.episodes:
            raise HTTPException(status_code=400, detail="第一部剧无视频")
        src_video = first_drama.episodes[0].path
    else:
        raise HTTPException(status_code=400, detail="需提供 video_path 或 folder_path")

    try:
        meta = await probe_video(src_video)
        vid_w, vid_h = meta.width or 720, meta.height or 1280
    except Exception:
        vid_w, vid_h = 720, 1280

    # 确定方向
    orient = (payload.orientation or "auto").lower()
    if orient == "auto":
        orient = "portrait" if vid_h > vid_w else "landscape"

    # 选对应 OverlayConfig
    oc = payload.portrait if orient == "portrait" else payload.landscape
    if oc is None:
        oc = OverlayConfig()

    preview_dur = min(float(payload.duration_sec or 5.0), 10.0)
    ptype = (payload.preview_type or "all").lower()

    tmp_dir = Path(tempfile.mkdtemp(prefix="aiclip_preview_"))
    main_preview = tmp_dir / "preview_main.mp4"
    final_preview = tmp_dir / "preview.mp4"

    text_dicts = None
    sticker_dicts = None
    intro_path = None
    outro_path = None

    if ptype in ("text", "all"):
        text_dicts = [t.model_dump() for t in (oc.text_overlays or [])
                      if getattr(t, "enabled", True) and (t.text or "").strip()]
        text_dicts = text_dicts or None

    if ptype in ("sticker", "all"):
        sticker_dicts = [s.model_dump() for s in (oc.image_stickers or [])
                         if getattr(s, "enabled", True) and (s.folder or "").strip()]
        sticker_dicts = sticker_dicts or None

    if ptype in ("intro_outro", "all"):
        intro_path = _first_video(oc.intro_folder)
        outro_path = _first_video(oc.outro_folder)

    try:
        await render_clip(
            src_video, main_preview,
            0.0, preview_dur,
            text_overlays=text_dicts,
            image_stickers=sticker_dicts,
        )
        if intro_path or outro_path:
            await concat_intro_outro(
                main_preview, final_preview,
                intro_path=intro_path, outro_path=outro_path,
                width=vid_w, height=vid_h,
            )
        else:
            import shutil
            shutil.copy2(str(main_preview), str(final_preview))
    except Exception as exc:
        logger.exception("preview_render_failed", error=str(exc))
        raise HTTPException(status_code=500, detail=f"预览生成失败: {exc}") from exc

    if not final_preview.exists():
        raise HTTPException(status_code=500, detail="预览生成失败")

    return FileResponse(
        path=str(final_preview),
        media_type="video/mp4",
        filename="preview.mp4",
    )
