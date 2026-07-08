#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Background batch image import worker."""

import uuid
from typing import List, Tuple, Dict, Any

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from .watermark_asset_store import import_image


class ImportResult:
    def __init__(self, success: bool, source_path: str, asset_name: str = "", 
                 original_size: Tuple[int, int] = (0, 0), error: str = ""):
        self.success = success
        self.source_path = source_path
        self.asset_name = asset_name
        self.original_size = original_size
        self.error = error


class ImportWorker(QRunnable):
    def __init__(self, paths: List[str], templates_path: str, callback):
        super().__init__()
        self.paths = paths
        self.templates_path = templates_path
        self.callback = callback
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        results = []
        for index, path in enumerate(self.paths):
            if self._cancelled:
                break
            ok, msg, asset_name, (orig_w, orig_h) = import_image(path, self.templates_path)
            result = ImportResult(ok, path, asset_name, (orig_w, orig_h), msg)
            results.append(result)
            self.callback(index + 1, len(self.paths), result)
        if not self._cancelled:
            self.callback(len(self.paths), len(self.paths), None)


class WatermarkImportManager(QObject):
    progressChanged = pyqtSignal(int, int, str)
    fileCompleted = pyqtSignal(dict)
    finished = pyqtSignal(list)
    cancelled = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        self._pool = QThreadPool.globalInstance()
        self._results = []

    def start_import(self, paths: List[str], templates_path: str):
        self._results = []
        if not paths:
            self.finished.emit([])
            return

        self._worker = ImportWorker(paths, templates_path, self._on_progress)
        self._pool.start(self._worker)

    def cancel(self):
        if self._worker:
            self._worker.cancel()

    def _on_progress(self, current: int, total: int, result: ImportResult):
        if result is None:
            self.finished.emit(self._results)
            return

        self._results.append({
            "success": result.success,
            "source_path": result.source_path,
            "asset_name": result.asset_name,
            "original_width": result.original_size[0],
            "original_height": result.original_size[1],
            "error": result.error,
        })

        filename = result.source_path.split("/")[-1].split("\\")[-1]
        status = "成功" if result.success else f"失败: {result.error}"
        self.progressChanged.emit(current, total, f"{filename} - {status}")

        if result.success:
            self.fileCompleted.emit({
                "asset_name": result.asset_name,
                "original_width": result.original_size[0],
                "original_height": result.original_size[1],
                "source_path": result.source_path,
            })