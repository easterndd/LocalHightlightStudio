"""Modal offline-license activation dialog."""
from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__" and __package__ is None:
    # Permit opening this dialog directly while developing it, without changing
    # the import path used by the packaged desktop application.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QTextEdit, QVBoxLayout,
)

from core.license_client import LicenseClient, LicenseClientError


class ActivationDialog(QDialog):
    def __init__(self, parent=None, client: LicenseClient | None = None, *, allow_close: bool = True):
        super().__init__(parent)
        self.client = client
        self.allow_close = allow_close
        self.setWindowTitle("软件激活")
        self.setModal(True)
        self.setMinimumWidth(640)
        self.resize(690, 610)
        self._build_ui()
        self.refresh_status()

    def reject(self) -> None:
        """Close the dialog for both optional and required activation flows.

        Startup handles a rejected required-activation dialog by stopping the
        sidecar and returning from ``main``.  Calling ``QApplication.quit()``
        here is unreliable because the application event loop has not started
        yet; only this dialog's nested event loop is running.
        """
        super().reject()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(14)
        title = QLabel("激活 LocalHighlightStudio")
        title.setFont(QFont("Microsoft YaHei", 16, QFont.Weight.Bold))
        root.addWidget(title)
        description = QLabel("复制下方完整机器码并发送给授权方；收到激活文本后粘贴即可。全程无需联网，许可证仅适用于当前设备。")
        description.setWordWrap(True)
        description.setStyleSheet("color:#475569; line-height:1.5;")
        root.addWidget(description)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.machine_code = QLineEdit()
        self.machine_code.setReadOnly(True)
        self.machine_code.setAccessibleName("本机机器码")
        self.copy_button = QPushButton("复制")
        self.copy_button.setAccessibleName("复制本机机器码")
        self.copy_button.clicked.connect(self.copy_machine_code)
        code_row = QHBoxLayout(); code_row.addWidget(self.machine_code, 1); code_row.addWidget(self.copy_button)
        code_widget = QFrame(); code_widget.setLayout(code_row)
        form.addRow("本机机器码：", code_widget)
        self.status_label = QLabel("正在读取状态…")
        self.status_label.setWordWrap(True)
        form.addRow("当前状态：", self.status_label)
        self.info_label = QLabel("-")
        self.info_label.setWordWrap(True)
        form.addRow("许可证信息：", self.info_label)
        root.addLayout(form)

        root.addWidget(QLabel("粘贴授权方发来的激活文本（LHS1. 开头）："))
        self.license_text = QTextEdit()
        self.license_text.setPlaceholderText("LHS1.……")
        self.license_text.setAccessibleName("许可证激活文本")
        self.license_text.setMinimumHeight(130)
        root.addWidget(self.license_text)
        actions = QHBoxLayout()
        activate_button = QPushButton("立即激活")
        activate_button.setObjectName("primaryButton")
        activate_button.setAccessibleName("立即激活许可证")
        activate_button.clicked.connect(self.activate)
        actions.addStretch(); actions.addWidget(activate_button)
        root.addLayout(actions)
        help_label = QLabel("如需换机或续期，请重新复制当前机器码并联系授权方。")
        help_label.setStyleSheet("color:#64748b;")
        root.addWidget(help_label)
        if self.allow_close:
            close = QPushButton("关闭")
            close.clicked.connect(self.reject)
            root.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

    def refresh_status(self) -> None:
        try:
            if not self.client:
                raise LicenseClientError("许可证服务未初始化")
            status = self.client.status()
            self.machine_code.setText(status.get("machine_code", ""))
            self.machine_code.setCursorPosition(0)
            state = status.get("state", "required")
            messages = {"active": "已激活", "dev_bypass": "开发模式已解锁", "expired": "许可证已到期", "invalid": "许可证无效", "required": "尚未激活"}
            self.status_label.setText(messages.get(state, "许可证状态未知") + (f"：{status.get('message')}" if status.get("message") else ""))
            details = [value for value in (status.get("edition"), status.get("customer_name"), status.get("license_id"), status.get("expires_at")) if value]
            self.info_label.setText(" · ".join(details) if details else "尚未导入许可证")
        except LicenseClientError as exc:
            self.status_label.setText(str(exc))

    def copy_machine_code(self) -> None:
        from PyQt6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.machine_code.text())
        self.copy_button.setText("已复制")
        QTimer.singleShot(1200, lambda: self.copy_button.setText("复制"))

    def activate(self) -> None:
        try:
            if not self.client:
                raise LicenseClientError("许可证服务未初始化")
            status = self.client.import_text(self.license_text.toPlainText())
            self.refresh_status()
            QMessageBox.information(self, "激活成功", f"许可证 {status.get('license_id', '')} 已生效。")
            self.accept()
        except LicenseClientError as exc:
            QMessageBox.warning(self, "激活失败", str(exc))


if __name__ == "__main__":
    class _PreviewLicenseClient:
        """Minimal local data source for opening this dialog on its own."""

        def status(self) -> dict:
            return {
                "machine_code": "LHS1-ABCD1234-5678ABCD-90EF1234-5678ABCD-90EF1234-5678ABCD-90EF1234-5678ABCD",
                "state": "required",
                "message": "",
            }

        def import_text(self, _license_text: str) -> dict:
            raise LicenseClientError("当前为界面预览，不能执行真实激活")


    from PyQt6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    dialog = ActivationDialog(client=_PreviewLicenseClient())
    dialog.exec()
