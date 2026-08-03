"""Internal PyQt6 GUI for signing LocalHighlightStudio offline licenses."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QWidget

from issuer_service import activation_text, load_private_key, machine_fingerprint_from_code, make_license, record_issue


class LicenseIssuerWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.license_data: dict = {}
        self.setWindowTitle("LocalHighlightStudio License Issuer（内部工具）")
        self.resize(760, 610)
        self._build()

    def _build(self) -> None:
        root = QWidget(); layout = QVBoxLayout(root); layout.setContentsMargins(24, 22, 24, 22); layout.setSpacing(12)
        layout.addWidget(QLabel("仅限授权方受控电脑使用。私钥不会写入此程序、台账或客户文件。"))
        key_row = QHBoxLayout(); self.key_path = QLineEdit(); self.key_path.setPlaceholderText("加密 PKCS#8 Ed25519 私钥 .pem")
        default_key = Path(os.environ.get("LOCALAPPDATA", "")) / "LocalHighlightStudioIssuer" / "keys" / "ed25519-2026-01-private.pem"
        if default_key.is_file():
            self.key_path.setText(str(default_key))
        key_btn = QPushButton("选择私钥"); key_btn.clicked.connect(self.choose_key); key_row.addWidget(self.key_path, 1); key_row.addWidget(key_btn); layout.addLayout(key_row)
        self.password = QLineEdit(); self.password.setEchoMode(QLineEdit.EchoMode.Password); self.password.setPlaceholderText("每次签发时输入私钥口令")
        self.machine_code = QLineEdit(); self.machine_code.setPlaceholderText("粘贴客户提供的完整 LHS1- 机器码"); self.machine_code.setClearButtonEnabled(True); self.machine_code.setAccessibleName("客户机器码")
        machine_hint = QLabel("客户在软件激活页点击“复制机器码”后，将完整机器码粘贴到这里即可，无需申请文件。")
        machine_hint.setWordWrap(True); machine_hint.setStyleSheet("color:#64748b;")
        form = QFormLayout(); form.addRow("私钥口令：", self.password); form.addRow("机器码：", self.machine_code)
        layout.addLayout(form); layout.addWidget(machine_hint)
        self.customer = QLineEdit(); self.order = QLineEdit(); self.edition = QComboBox(); self.edition.addItems(["pro", "trial", "internal"]); self.expires = QLineEdit(); self.expires.setPlaceholderText("永久版留空；例如 2027-07-29T00:00:00Z")
        self.note = QLineEdit(); details = QFormLayout(); details.addRow("客户名称：", self.customer); details.addRow("订单号：", self.order); details.addRow("许可证类型：", self.edition); details.addRow("到期时间：", self.expires); details.addRow("内部备注：", self.note); layout.addLayout(details)
        actions = QHBoxLayout(); preview = QPushButton("预览许可证"); preview.clicked.connect(self.preview); issue = QPushButton("签发并复制激活文本"); issue.setDefault(True); issue.clicked.connect(self.issue_and_copy); actions.addWidget(preview); actions.addStretch(); actions.addWidget(issue); layout.addLayout(actions)
        self.output = QTextEdit(); self.output.setReadOnly(True); self.output.setMinimumHeight(150); layout.addWidget(self.output); self.setCentralWidget(root)

    def choose_key(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择受控私钥", "", "PEM 私钥 (*.pem)")
        if path: self.key_path.setText(path)

    def _issue(self) -> dict:
        machine_fingerprint = machine_fingerprint_from_code(self.machine_code.text())
        key_path = self.key_path.text().strip()
        password = self.password.text()
        if not key_path:
            raise ValueError("请先选择授权私钥 .pem 文件")
        if not password:
            raise ValueError("请输入私钥口令")
        key = load_private_key(key_path, password)
        return make_license(machine_fingerprint, key, customer_name=self.customer.text(), order_no=self.order.text(), edition=self.edition.currentText(), expires_at=self.expires.text().strip() or None, note=self.note.text())

    def preview(self) -> None:
        try:
            self.license_data = self._issue(); self.output.setPlainText(activation_text(self.license_data))
        except Exception as exc: QMessageBox.warning(self, "无法签发", str(exc))

    def issue_and_copy(self) -> None:
        try:
            data = self._issue(); text = activation_text(data); record_issue(Path(__file__).with_name("issuer-ledger.sqlite"), data); self.license_data = data; self.output.setPlainText(text); QApplication.clipboard().setText(text); QMessageBox.information(self, "签发完成", "激活文本已复制到剪贴板，并已记录到本地签发台账。")
        except Exception as exc: QMessageBox.warning(self, "签发失败", str(exc))


if __name__ == "__main__":
    app = QApplication(sys.argv); window = LicenseIssuerWindow(); window.show(); raise SystemExit(app.exec())
