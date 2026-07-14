"""Software activation dialog."""
from __future__ import annotations

from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QVBoxLayout


class ActivationDialog(QDialog):
    def __init__(self, parent=None, machine_id: str = ""):
        super().__init__(parent)
        self.setWindowTitle("软件激活")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("本机机器码（请发送给软件授权方）："))
        self.machine_edit = QLineEdit(machine_id)
        self.machine_edit.setReadOnly(True)
        layout.addWidget(self.machine_edit)
        layout.addWidget(QLabel("请输入授权方签发的激活码："))
        self.code_edit = QLineEdit()
        self.code_edit.setPlaceholderText("AIHC-XXXX-XXXX-XXXX-XXXX")
        layout.addWidget(self.code_edit)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @property
    def activation_code(self) -> str:
        return self.code_edit.text().strip()
