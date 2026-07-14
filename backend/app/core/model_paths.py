"""
本地模型文件路径管理。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from app.core.settings import settings


def _bundled_models_root() -> Path | None:
    """
    打包后模型根目录。

    优先级：
      1. 环境变量 AICLIP_MODELS_DIR（main 进程注入，指向 Portable.exe 同级 models/，外置模式）
      2. frozen 内置兼容：sidecar exe 向上三级 resources/models
      3. 开发环境返回 None（走 models_root()）
    """
    env_dir = os.getenv("AICLIP_MODELS_DIR", "").strip()
    if env_dir:
        p = Path(env_dir)
        if p.is_dir():
            return p
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        cand = exe.parent.parent.parent / "models"
        if cand.is_dir():
            return cand
    return None


def models_root() -> Path:
    """模型根目录。"""
    return settings.models_path


def _is_ascii_path(p: Path) -> bool:
    """路径是否纯 ASCII（sentencepiece C 扩展在 Windows 下对中文路径解析失败）。"""
    try:
        str(p).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


# 准备好的 SenseVoice 目录（路径含中文时复制到英文临时目录后的路径），进程级缓存
_prepared_sv_dir: Path | None = None


def _raw_sensevoice_dir() -> Path:
    """原始 SenseVoice 模型目录（外置，可能含中文路径）。"""
    bundled = _bundled_models_root()
    if bundled is not None:
        p = bundled / "iic" / "SenseVoiceSmall"
        if p.is_dir():
            return p
    return models_root() / "iic" / "SenseVoiceSmall"


def _ensure_builtin_files(target_dir: Path) -> None:
    """从 sidecar 内置备份恢复缺失的小文件（防杀毒软件删除外置文件）。"""
    if not getattr(sys, "frozen", False):
        return
    import shutil
    builtin_dir = Path(sys._MEIPASS) / "sensevoice_builtin"  # type: ignore[attr-defined]
    if not builtin_dir.is_dir():
        return
    for f in ("chn_jpn_yue_eng_ko_spectok.bpe.model", "am.mvn", "config.yaml", "tokens.json"):
        target_file = target_dir / f
        if target_file.is_file():
            continue
        builtin_file = builtin_dir / f
        if builtin_file.is_file():
            try:
                shutil.copy2(str(builtin_file), str(target_file))
            except Exception:
                pass


def prepare_sensevoice_dir() -> Path:
    """准备 SenseVoice 模型目录，返回 funasr 可加载的路径。

    关键：sentencepiece C 扩展在 Windows 下对非 ASCII（中文）路径解析失败，报 "Not found"。
    若原始外置路径含中文，将整个 SenseVoice 目录复制到 %TEMP% 下纯英文临时目录，
    让 funasr 从英文路径加载。英文路径直接用原目录。
    进程级缓存，避免重复复制。
    """
    global _prepared_sv_dir
    if _prepared_sv_dir is not None:
        return _prepared_sv_dir

    raw = _raw_sensevoice_dir()
    # 先从内置恢复可能被杀毒软件删除的小文件
    _ensure_builtin_files(raw)

    if _is_ascii_path(raw):
        _prepared_sv_dir = raw
        return raw

    # 路径含中文：复制到纯 ASCII 临时目录（结构 <tmp>/aiclip_sv/models/iic/SenseVoiceSmall，
    # 使 modelscope_cache_dir = <tmp>/aiclip_sv，funasr 在 <CACHE>/models/iic/SenseVoiceSmall 找到）。
    # 注意：%TEMP% 可能含中文用户名（如 C:\Users\蔡老师\...），需选保证纯 ASCII 的目录。
    import os
    import shutil
    import tempfile

    def _ascii_tmp_root() -> Path:
        # 候选：程序所在盘根目录的 aiclip_sv（如 D:\aiclip_sv）→ 纯 ASCII 且通常可写
        candidates = []
        # 模型所在盘根
        try:
            drive = raw.anchor if hasattr(raw, "anchor") and raw.anchor else raw.drive
            if drive:
                candidates.append(Path(drive) / "aiclip_sv")
        except Exception:
            pass
        # C:\Windows\Temp（系统临时，通常纯 ASCII）
        candidates.append(Path("C:/Windows/Temp/aiclip_sv"))
        # tempfile 默认（可能含中文用户名，最后兜底）
        candidates.append(Path(tempfile.gettempdir()) / "aiclip_sv")
        for c in candidates:
            try:
                if _is_ascii_path(c):
                    c.mkdir(parents=True, exist_ok=True)
                    # 测试可写
                    (c / ".wtest").write_text("1", encoding="utf-8")
                    (c / ".wtest").unlink(missing_ok=True)
                    return c
            except Exception:
                continue
        return Path(tempfile.gettempdir()) / "aiclip_sv"

    tmp_root = _ascii_tmp_root()
    target = tmp_root / "models" / "iic" / "SenseVoiceSmall"
    try:
        # 已复制且文件齐全则复用（避免每次启动重复复制 893MB）
        required = ["model.pt", "chn_jpn_yue_eng_ko_spectok.bpe.model", "am.mvn", "config.yaml", "tokens.json"]
        if not (target.is_dir() and all((target / f).is_file() for f in required)):
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            target.mkdir(parents=True, exist_ok=True)
            for item in raw.iterdir():
                if item.is_file():
                    shutil.copy2(str(item), str(target / item.name))
            # logger 在此模块可能未导入，用 print 兜底
            print(f"[sensevoice] copied to ascii temp dir: {target}", flush=True)
        _prepared_sv_dir = target
        return target
    except Exception:
        # 复制失败回退原目录（可能仍失败，但至少不阻断）
        _prepared_sv_dir = raw
        return raw


def sensevoice_dir() -> Path:
    """SenseVoice 模型目录（已处理中文路径问题，funasr 可直接加载）。"""
    return prepare_sensevoice_dir()


def modelscope_cache_dir() -> Path:
    """modelscope 缓存根目录（funasr 离线加载 SenseVoice 用）。

    funasr 在 <CACHE>/models/iic/SenseVoiceSmall/ 找模型。
    返回 sensevoice_dir() 的 parent.parent（即 models/iic 的上两级），
    使 <CACHE>/models/iic/SenseVoiceSmall 指向准备好的目录。
    """
    sv = sensevoice_dir()  # .../models/iic/SenseVoiceSmall
    # ModelScope stores this repository directly below its cache root:
    # <CACHE>/iic/SenseVoiceSmall. Our local layout is <models>/iic/..., so
    # the parent of "iic" is the cache root.
    return sv.parent.parent if sv.name == "SenseVoiceSmall" else sv.parent.parent


def yolo_weights_path() -> Path:
    """YOLOv8 权重文件路径（优先随包资源，其次用户数据目录）。"""
    bundled = _bundled_models_root()
    if bundled is not None:
        p = bundled / "yolo" / "yolov8n.pt"
        if p.is_file():
            return p
    return models_root() / "yolo" / "yolov8n.pt"


def clip_weights_path() -> Path:
    """CLIP 权重文件路径（优先随包资源，其次用户数据目录）。"""
    bundled = _bundled_models_root()
    if bundled is not None:
        p = bundled / "clip" / "ViT-B-32.pt"
        if p.is_file():
            return p
    return models_root() / "clip" / "ViT-B-32.pt"


SENSEVOICE_REQUIRED_FILES = (
    "model.pt",
    "chn_jpn_yue_eng_ko_spectok.bpe.model",
    "am.mvn",
    "config.yaml",
    "tokens.json",
)


def sensevoice_available() -> bool:
    """检查 SenseVoice 本地模型是否完整（关键文件齐全，任一缺失则不可用）。

    注意：只查 model.pt 不够——bpe.model 等文件可能被杀毒软件（如360）删除，
    导致 funasr 加载失败。必须校验全部关键文件。
    """
    directory = sensevoice_dir()
    if not directory.is_dir():
        return False
    return all((directory / f).is_file() for f in SENSEVOICE_REQUIRED_FILES)


def sensevoice_missing_files() -> list[str]:
    """返回 SenseVoice 缺失的关键文件列表（供前端提示）。"""
    directory = sensevoice_dir()
    if not directory.is_dir():
        return list(SENSEVOICE_REQUIRED_FILES)
    return [f for f in SENSEVOICE_REQUIRED_FILES if not (directory / f).is_file()]


def yolo_available() -> bool:
    """检查 YOLO 权重是否存在。"""
    return yolo_weights_path().is_file()


def clip_available() -> bool:
    """检查 CLIP 权重是否存在。"""
    return clip_weights_path().is_file()


def local_models_status() -> dict[str, bool]:
    """返回各模型的可用状态。"""
    return {
        "sensevoice": sensevoice_available(),
        "yolo": yolo_available(),
        "clip": clip_available(),
    }


def check_models_health() -> dict:
    """实际加载三个模型做探针，返回各模型健康状态。

    返回 {"sensevoice": {"ok":bool,"error":str,"elapsed":float}, ...}。
    用于启动预检，提前发现模型加载问题，避免运行时超时。
    """
    import time
    results = {}

    # 预检前准备 SenseVoice 目录（中文路径时复制到英文临时目录，恢复被删小文件）
    try:
        prepare_sensevoice_dir()
    except Exception:
        pass

    # SenseVoice
    t0 = time.perf_counter()
    try:
        from app.providers.sensevoice import _load_model
        _load_model()
        results["sensevoice"] = {"ok": True, "elapsed": round(time.perf_counter() - t0, 1)}
    except Exception as exc:
        results["sensevoice"] = {"ok": False, "error": str(exc)[:200],
                                 "elapsed": round(time.perf_counter() - t0, 1)}

    # YOLO
    t0 = time.perf_counter()
    try:
        from app.providers.yolo_clip import _load_yolo
        yolo = _load_yolo()
        if yolo is not None:
            import numpy as np
            yolo(np.zeros((64, 64, 3), dtype="uint8"), verbose=False)
        results["yolo"] = {"ok": yolo is not None, "elapsed": round(time.perf_counter() - t0, 1)}
    except Exception as exc:
        results["yolo"] = {"ok": False, "error": str(exc)[:200],
                           "elapsed": round(time.perf_counter() - t0, 1)}

    # CLIP
    t0 = time.perf_counter()
    try:
        from app.providers.yolo_clip import _load_clip
        model, _, _ = _load_clip()
        results["clip"] = {"ok": model is not None, "elapsed": round(time.perf_counter() - t0, 1)}
    except Exception as exc:
        results["clip"] = {"ok": False, "error": str(exc)[:200],
                           "elapsed": round(time.perf_counter() - t0, 1)}

    return results
