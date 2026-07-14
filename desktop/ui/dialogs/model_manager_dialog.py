"""Accessible model center for first-run and offline model management."""
from __future__ import annotations

import os
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QMessageBox,
    QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from core.model_manager import ModelDownloadWorker, has_download_source, model_specs, model_status, models_root


class ModelManagerDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("模型中心")
        self.setMinimumSize(720, 560)
        self.resize(780, 620)
        self._workers = {}
        self._buttons = {}
        self._status_labels = {}
        self._progress = {}
        self._build()
        self.refresh()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 18)
        root.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("模型中心")
        title.setStyleSheet("font-size: 22px; font-weight: 700;")
        header.addWidget(title)
        header.addStretch()
        self.summary = QLabel()
        self.summary.setObjectName("modelSummary")
        header.addWidget(self.summary)
        root.addLayout(header)
        intro = QLabel("模型只保存在本机模型目录。首次下载后，后续任务可离线运行。")
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #70665A;")
        root.addWidget(intro)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.list_widget = QWidget()
        self.list_layout = QVBoxLayout(self.list_widget)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(10)
        scroll.setWidget(self.list_widget)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        self.path_label = QLabel()
        self.path_label.setWordWrap(True)
        self.path_label.setStyleSheet("color: #70665A; font-size: 11px;")
        footer.addWidget(self.path_label, 1)
        open_btn = QPushButton("打开模型目录")
        open_btn.setMinimumHeight(36)
        open_btn.clicked.connect(self.open_models_folder)
        footer.addWidget(open_btn)
        root.addLayout(footer)
    def refresh(self):
        status = model_status()
        for index in reversed(range(self.list_layout.count())):
            item = self.list_layout.takeAt(index)
            if item.widget():
                item.widget().deleteLater()
        self._buttons.clear()
        self._status_labels.clear()
        self._progress.clear()
        ready = sum(1 for value in status.values() if value)
        self.summary.setText(f"AI 能力 · {ready}/3 已就绪")
        self.path_label.setText(f"模型目录：{models_root()}")
        for spec in model_specs():
            card = QFrame()
            card.setObjectName("modelCard")
            card.setStyleSheet("QFrame#modelCard { border: 1px solid #D8CDBD; border-radius: 8px; background: #FFFDF8; }")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(16, 12, 16, 12)
            top = QHBoxLayout()
            name = QLabel(spec.name)
            name.setStyleSheet("font-size: 16px; font-weight: 650;")
            top.addWidget(name)
            top.addWidget(QLabel(f" · {spec.size_text}"))
            top.addStretch()
            state = QLabel()
            state.setMinimumWidth(92)
            state.setAlignment(Qt.AlignmentFlag.AlignCenter)
            top.addWidget(state)
            button = QPushButton()
            button.setMinimumHeight(36)
            button.setMinimumWidth(96)
            button.clicked.connect(lambda _checked=False, model_id=spec.model_id: self.verify_or_download(model_id))
            top.addWidget(button)
            layout.addLayout(top)
            detail = QLabel(spec.purpose)
            detail.setStyleSheet("color: #70665A;")
            layout.addWidget(detail)
            progress = QProgressBar()
            progress.setRange(0, 100)
            progress.setTextVisible(True)
            progress.setVisible(False)
            layout.addWidget(progress)
            self._buttons[spec.model_id] = button
            self._status_labels[spec.model_id] = state
            self._progress[spec.model_id] = progress
            self._set_row_state(spec.model_id, status.get(spec.model_id, False), "")
            self.list_layout.addWidget(card)
        self.list_layout.addStretch()

    def _set_row_state(self, model_id, ready, message):
        state = self._status_labels.get(model_id)
        button = self._buttons.get(model_id)
        if not state or not button:
            return
        spec = next(item for item in model_specs() if item.model_id == model_id)
        if ready:
            state.setText("已就绪")
            state.setStyleSheet("color: #059669; font-weight: 600;")
            button.setText("重新检查")
            button.setEnabled(True)
        elif not has_download_source(spec):
            state.setText("待配置下载源")
            state.setStyleSheet("color: #D97706; font-weight: 600;")
            button.setText("查看配置")
            button.setEnabled(True)
        else:
            state.setText(message or "未安装")
            state.setStyleSheet("color: #70665A;")
            button.setText("下载")
            button.setEnabled(True)

    def verify_or_download(self, model_id):
        """Re-check local files when installed; only download when they are absent."""
        if model_status().get(model_id, False):
            self._set_row_state(model_id, True, "已检查，本地文件完整")
            return
        self.download(model_id)

    def download(self, model_id):
        spec = next(item for item in model_specs() if item.model_id == model_id)
        if not has_download_source(spec):
            QMessageBox.information(self, "下载源未配置", "请在 model_catalog.json 中配置下载地址或 ModelScope repo_id 后重试。")
            return
        if model_id in self._workers:
            return
        worker = ModelDownloadWorker(spec, self)
        self._workers[model_id] = worker
        self._buttons[model_id].setText("下载中…")
        self._buttons[model_id].setEnabled(False)
        self._progress[model_id].setVisible(True)
        worker.progress.connect(self.on_progress)
        worker.completed.connect(self.on_completed)
        worker.start()

    def on_progress(self, model_id, done, total, message):
        progress = self._progress.get(model_id)
        if progress:
            progress.setValue(int(done * 100 / total) if total else 0)
            progress.setFormat(f"{done / 1024 / 1024:.1f} MB" + (f" / {total / 1024 / 1024:.1f} MB" if total else ""))
        if model_id in self._status_labels:
            self._status_labels[model_id].setText(message)

    def on_completed(self, model_id, ok, message):
        worker = self._workers.pop(model_id, None)
        if worker:
            worker.deleteLater()
        if ok:
            self.refresh()
        else:
            self._set_row_state(model_id, False, "下载失败")
            QMessageBox.warning(self, "模型下载失败", message)

    def open_models_folder(self):
        path = models_root()
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def closeEvent(self, event):
        for worker in self._workers.values():
            worker.cancel()
            worker.wait(3000)
        super().closeEvent(event)
