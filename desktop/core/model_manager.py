"""Local model catalog, availability checks, and resumable downloads."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal

from core.runtime_paths import user_cache_dir, user_models_dir


def has_download_source(spec: "ModelSpec") -> bool:
    """Return whether a model has a direct URL or repository source."""
    return bool(spec.url or (spec.source == "modelscope" and spec.repo_id))


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    name: str
    purpose: str
    relative_path: str
    size_text: str
    url: str = ""
    sha256: str = ""
    archive: bool = False
    source: str = "url"
    repo_id: str = ""


def models_root() -> Path:
    configured = os.environ.get("LOCALHIGHLIGHTSTUDIO_MODELS_DIR", "").strip()
    if configured:
        return Path(configured)
    if getattr(sys, "frozen", False):
        bundled = Path(sys.executable).resolve().parent / "models"
        if bundled.is_dir():
            return bundled
        return user_models_dir()
    return Path(__file__).resolve().parents[2] / "models"


def _catalog_path() -> Path | None:
    configured = os.environ.get("AICLIP_MODEL_CATALOG", "").strip()
    candidates = [Path(configured)] if configured else []
    candidates += [models_root().parent / "model_catalog.json", Path(__file__).resolve().parents[1] / "data" / "model_catalog.json"]
    if getattr(sys, "frozen", False):
        candidates.insert(0, Path(sys.executable).resolve().parent / "data" / "model_catalog.json")
    return next((path for path in candidates if path.is_file()), None)


def model_specs() -> list[ModelSpec]:
    builtins = [
        ModelSpec("sensevoice", "SenseVoice", "语音识别与对白分析", "iic/SenseVoiceSmall", "约 900 MB"),
        ModelSpec("yolo", "YOLO", "画面目标与动作辅助分析", "yolo/yolov8n.pt", "约 6 MB", "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8n.pt"),
        ModelSpec("clip", "CLIP", "画面语义相似度分析", "clip/ViT-B-32.pt", "约 354 MB", "https://openaipublic.azureedge.net/clip/models/40d365715913c9da98579312b702a82c18be219cc2a73407c4526f58eba950af/ViT-B-32.pt"),
    ]
    path = _catalog_path()
    if not path:
        return builtins
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = {str(item.get("id")): item for item in data.get("models", [])}
        result = []
        for default in builtins:
            item = entries.get(default.model_id, {})
            result.append(ModelSpec(
                default.model_id, item.get("name", default.name), item.get("purpose", default.purpose),
                item.get("relative_path", default.relative_path), item.get("size_text", default.size_text),
                item.get("url", default.url), item.get("sha256", ""), bool(item.get("archive", default.archive)),
                item.get("source", default.source), item.get("repo_id", default.repo_id),
            ))
        return result
    except (OSError, ValueError, TypeError):
        return builtins


def model_status() -> dict[str, bool]:
    root = models_root()
    result = {}
    for spec in model_specs():
        target = root / spec.relative_path
        if spec.model_id == "sensevoice":
            result[spec.model_id] = all((target / name).is_file() for name in ("model.pt", "chn_jpn_yue_eng_ko_spectok.bpe.model", "am.mvn", "config.yaml", "tokens.json"))
        else:
            result[spec.model_id] = target.is_file()
    return result


class ModelDownloadWorker(QThread):
    progress = pyqtSignal(str, int, int, str)
    completed = pyqtSignal(str, bool, str)

    def __init__(self, spec: ModelSpec, parent=None):
        super().__init__(parent)
        self.spec = spec
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        if self.spec.source == "modelscope" and self.spec.repo_id:
            self._download_modelscope()
            return
        if not has_download_source(self.spec):
            self.completed.emit(self.spec.model_id, False, "该模型尚未配置下载地址，请在 model_catalog.json 中配置。")
            return
        root = models_root()
        root.mkdir(parents=True, exist_ok=True)
        target = root / self.spec.relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part") if not self.spec.archive else root / (self.spec.model_id + ".zip.part")
        try:
            existing = part.stat().st_size if part.exists() else 0
            request = urllib.request.Request(self.spec.url, headers={"Range": f"bytes={existing}-"} if existing else {})
            with urllib.request.urlopen(request, timeout=30) as response:
                total = int(response.headers.get("Content-Length", "0")) + existing
                mode = "ab" if existing and response.status == 206 else "wb"
                if mode == "wb":
                    existing = 0
                done = existing
                with part.open(mode) as output:
                    while not self._cancelled:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                        done += len(chunk)
                        self.progress.emit(self.spec.model_id, done, total, "正在下载")
            if self._cancelled:
                self.completed.emit(self.spec.model_id, False, "下载已取消，可继续断点下载。")
                return
            if self.spec.archive:
                with zipfile.ZipFile(part) as archive:
                    archive.extractall(root)
                part.unlink(missing_ok=True)
            else:
                if self.spec.sha256:
                    digest = hashlib.sha256(part.read_bytes()).hexdigest()
                    if digest.lower() != self.spec.sha256.lower():
                        raise RuntimeError("文件校验失败，下载内容可能已损坏。")
                part.replace(target)
            self.completed.emit(self.spec.model_id, True, "下载完成")
        except Exception as exc:
            self.completed.emit(self.spec.model_id, False, str(exc)[:240])

    def _download_modelscope(self):
        """Download a complete repository so multi-file models become loadable offline."""
        target = models_root() / self.spec.relative_path
        try:
            cache_root = user_cache_dir()
            os.environ.setdefault("HF_HOME", str(cache_root / "huggingface"))
            os.environ.setdefault("MODELSCOPE_CACHE", str(cache_root / "modelscope"))
            target.mkdir(parents=True, exist_ok=True)
            self.progress.emit(self.spec.model_id, 0, 0, "正在连接 ModelScope")
            if getattr(sys, "frozen", False):
                # The packaged desktop does not carry the large ModelScope
                # runtime. Delegate the download to the bundled sidecar.
                from core.local_backend_controller import LocalBackendController
                import requests

                base_url = LocalBackendController().ensure_running()
                response = requests.post(
                    f"{base_url}/api/models/download",
                    json={"model_id": self.spec.model_id, "repo_id": self.spec.repo_id},
                    timeout=7200,
                )
                response.raise_for_status()
            else:
                from modelscope import snapshot_download

                snapshot_download(self.spec.repo_id, local_dir=str(target))
            if self._cancelled:
                self.completed.emit(self.spec.model_id, False, "下载已取消")
                return
            self.progress.emit(self.spec.model_id, 1, 1, "正在检查模型文件")
            missing = [name for name in ("model.pt", "chn_jpn_yue_eng_ko_spectok.bpe.model", "am.mvn", "config.yaml", "tokens.json") if not (target / name).is_file()]
            if missing:
                raise RuntimeError(f"模型下载不完整，缺少：{', '.join(missing)}")
            self.completed.emit(self.spec.model_id, True, "下载完成，模型文件已检查")
        except Exception as exc:
            self.completed.emit(self.spec.model_id, False, str(exc)[:240])
