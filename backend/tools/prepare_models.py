# -*- coding: utf-8 -*-
"""
预下载全部 AI 模型到打包暂存目录，供 electron-builder extraResources 随包带走。

三个模型：
  - SenseVoice  (iic/SenseVoiceSmall, ~0.9GB) —— ASR 语音识别
  - YOLOv8n     (yolov8n.pt, ~6MB)            —— 目标检测
  - CLIP        (ViT-B-32.pt, ~0.35GB)        —— 语义评分

打包后 sidecar 通过 app.core.model_paths._bundled_models_root() 指向随包路径，
三个模型离线加载，避免测试机联网下载导致"语音识别/视觉分析"卡死。

输出：
    <PROJECT_ROOT>/backend/build_assets/models/{sensevoice,yolo,clip}/...

幂等：各模型目标 .pt 存在则跳过。

用法：
    .venv\\Scripts\\python backend\\tools\\prepare_models.py
"""
from __future__ import annotations

import os
import shutil
import sys
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
MODELS_DIR = BACKEND_DIR / "build_assets" / "models"

# SenseVoice 必须放在 modelscope 缓存结构 <CACHE>/models/iic/SenseVoiceSmall/ 下，
# funasr 用 repo id "iic/SenseVoiceSmall" 加载时才能离线找到（传本地目录路径会失败）。
# MODELSCOPE_CACHE 指向 MODELS_DIR，其下 models/iic/SenseVoiceSmall/ 即模型文件。
SENSEVOICE_DIR = MODELS_DIR / "iic" / "SenseVoiceSmall"
# 旧版平铺目录（兼容迁移用）
SENSEVOICE_LEGACY_DIR = MODELS_DIR / "sensevoice"
YOLO_DIR = MODELS_DIR / "yolo"
YOLO_PT = YOLO_DIR / "yolov8n.pt"
CLIP_DIR = MODELS_DIR / "clip"
CLIP_PT = CLIP_DIR / "ViT-B-32.pt"

YOLO_URL = "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8n.pt"
SENSEVOICE_MODEL_ID = "iic/SenseVoiceSmall"


# SenseVoice 关键文件（缺任一则 modelscope 下载不完整，funasr 加载会失败）
SENSEVOICE_REQUIRED_FILES = [
    "model.pt",
    "chn_jpn_yue_eng_ko_spectok.bpe.model",
    "am.mvn",
    "config.yaml",
    "tokens.json",
]


def _has_sensevoice() -> bool:
    """SenseVoice 模型目录及关键文件齐全才算就绪。"""
    if not SENSEVOICE_DIR.is_dir():
        return False
    return all((SENSEVOICE_DIR / f).is_file() for f in SENSEVOICE_REQUIRED_FILES)


def _sensevoice_incomplete() -> list[str]:
    """返回缺失的关键文件列表。"""
    return [f for f in SENSEVOICE_REQUIRED_FILES if not (SENSEVOICE_DIR / f).is_file()]


def _log(msg: str) -> None:
    print(f"[prepare-models] {msg}", flush=True)


def _migrate_legacy_sensevoice() -> None:
    """把旧版平铺 sensevoice/ 目录迁移到 iic/SenseVoiceSmall/ 结构。"""
    if not SENSEVOICE_LEGACY_DIR.is_dir() or _has_sensevoice():
        return
    if not any(SENSEVOICE_LEGACY_DIR.glob("*.pt")):
        return
    _log(f"migrating legacy sensevoice -> {SENSEVOICE_DIR}")
    SENSEVOICE_DIR.mkdir(parents=True, exist_ok=True)
    for item in SENSEVOICE_LEGACY_DIR.iterdir():
        target = SENSEVOICE_DIR / item.name
        if not target.exists():
            shutil.move(str(item), str(target))
    # 清理空的旧目录
    try:
        if not any(SENSEVOICE_LEGACY_DIR.iterdir()):
            SENSEVOICE_LEGACY_DIR.rmdir()
    except Exception:
        pass


def prepare_sensevoice() -> bool:
    _migrate_legacy_sensevoice()
    if _has_sensevoice():
        _log(f"skip sensevoice, already exists: {SENSEVOICE_DIR}")
        return True
    # 目录存在但文件不完整（modelscope 下载被截断）：删除重下
    if SENSEVOICE_DIR.is_dir():
        missing = _sensevoice_incomplete()
        if missing:
            _log(f"sensevoice incomplete, missing {missing}, re-downloading")
            shutil.rmtree(SENSEVOICE_DIR, ignore_errors=True)
    _log(f"downloading SenseVoice {SENSEVOICE_MODEL_ID} -> {SENSEVOICE_DIR}")
    SENSEVOICE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        from modelscope import snapshot_download
    except ImportError as exc:
        _log(f"modelscope not installed: {exc}")
        return False
    try:
        snapshot_download(SENSEVOICE_MODEL_ID, local_dir=str(SENSEVOICE_DIR))
    except Exception as exc:
        _log(f"sensevoice download failed: {exc}")
        return False
    if not _has_sensevoice():
        _log(f"sensevoice finished but still missing: {_sensevoice_incomplete()}")
        return False
    _log(f"sensevoice ok: {SENSEVOICE_DIR}")
    return True


def prepare_yolo() -> bool:
    if YOLO_PT.is_file():
        _log(f"skip yolo, already exists: {YOLO_PT}")
        return True
    _log(f"downloading YOLOv8n -> {YOLO_PT}")
    YOLO_DIR.mkdir(parents=True, exist_ok=True)
    tmp = YOLO_PT.with_suffix(".pt.tmp")
    try:
        # 用 urllib 直接下载，超时可控，避免 ultralytics 下载逻辑的不确定性
        req = urllib.request.Request(YOLO_URL, headers={"User-Agent": "prepare-models/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as f:
            shutil.copyfileobj(resp, f)
        tmp.replace(YOLO_PT)
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        _log(f"yolo download failed: {exc}")
        return False
    if not YOLO_PT.is_file():
        _log(f"yolo finished but {YOLO_PT} missing")
        return False
    _log(f"yolo ok: {YOLO_PT} ({YOLO_PT.stat().st_size // 1024} KB)")
    return True


def prepare_clip() -> bool:
    if CLIP_PT.is_file():
        _log(f"skip clip, already exists: {CLIP_PT}")
        return True
    _log(f"preparing CLIP ViT-B-32 -> {CLIP_PT}")
    CLIP_DIR.mkdir(parents=True, exist_ok=True)
    cache_dir = CLIP_DIR / "_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    # 1. 优先从 open_clip 缓存拷贝（~/.cache/clip/ViT-B-32.pt）
    candidates = []
    home = Path(os.path.expanduser("~"))
    candidates.append(home / ".cache" / "clip" / "ViT-B-32.pt")
    candidates.append(cache_dir / "ViT-B-32.pt")
    env_cache = os.getenv("HF_HOME", "")
    if env_cache:
        candidates.append(Path(env_cache) / "clip" / "ViT-B-32.pt")

    for cand in candidates:
        if cand.is_file():
            _log(f"copying clip from cache: {cand}")
            try:
                shutil.copy2(cand, CLIP_PT)
                if CLIP_PT.is_file():
                    _log(f"clip ok (from cache): {CLIP_PT}")
                    return True
            except Exception as exc:
                _log(f"copy cache failed: {exc}")

    # 2. 缓存没有，用 open_clip 触发下载（会落到 ~/.cache/clip/）
    _log("clip cache miss, triggering open_clip download ...")
    try:
        import open_clip  # noqa: F401
        import torch  # noqa: F401
        model, _, _ = open_clip.create_model_and_transforms(
            "ViT-B-32",
            pretrained="openai",
            cache_dir=str(cache_dir),
        )
        # 下载后缓存应出现，再拷贝
        downloaded_candidates = [*candidates, *cache_dir.rglob("*.pt")]
        for cand in downloaded_candidates:
            if cand.is_file():
                shutil.copy2(cand, CLIP_PT)
                if CLIP_PT.is_file():
                    _log(f"clip ok (after download): {CLIP_PT}")
                    return True
    except Exception as exc:
        _log(f"open_clip download failed: {exc}")

    _log(f"clip prepare failed, no {CLIP_PT}")
    return False


def main() -> int:
    ok = True
    ok = prepare_sensevoice() and ok
    ok = prepare_yolo() and ok
    ok = prepare_clip() and ok
    if not ok:
        _log("[ERROR] 部分模型下载失败，详见上方日志")
        return 1
    _log(f"[OK] all models ready under {MODELS_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
