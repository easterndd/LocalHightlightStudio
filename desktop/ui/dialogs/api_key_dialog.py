"""
API Key 配置对话框。
"""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from core.api_client import is_api_key_dev_skip_enabled


class ApiKeyDialog(QDialog):
    def __init__(self, parent=None, api_key: str = ""):
        super().__init__(parent)
        self.setWindowTitle("配置 API Key")
        self.setObjectName("apiKeyDialog")
        self.setFixedSize(520, 340)
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowTitleHint
        )
        self._api_key = api_key
        self.setup_ui()

    def setup_ui(self):
        font = QFont("Microsoft YaHei", 9)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(0)

        panel = QFrame()
        panel.setObjectName("apiKeyDialogPanel")
        panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        root.addWidget(panel)

        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(24, 22, 24, 20)
        panel_layout.setSpacing(14)

        title_label = QLabel("配置 API Key")
        title_label.setObjectName("dialogTitle")
        title_label.setFont(QFont("Microsoft YaHei", 15, QFont.Weight.Bold))
        title_label.setFixedHeight(30)
        panel_layout.addWidget(title_label)

        subtitle_label = QLabel("用于识别当前客户端身份。密钥会保存在本机配置中，请避免泄露。")
        subtitle_label.setObjectName("dialogSubtitle")
        subtitle_label.setWordWrap(True)
        subtitle_label.setFixedHeight(38)
        subtitle_label.setFont(font)
        panel_layout.addWidget(subtitle_label)

        form = QVBoxLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)

        label = QLabel("API Key")
        label.setObjectName("fieldLabel")
        label.setFixedHeight(18)
        label.setFont(font)
        form.addWidget(label)

        self.api_key_edit = QLineEdit()
        self.api_key_edit.setObjectName("apiKeyEdit")
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setText(self._api_key)
        self.api_key_edit.setFixedHeight(38)
        self.api_key_edit.setPlaceholderText("请输入 API Key")
        form.addWidget(self.api_key_edit)

        hint_text = "开发模式已启用：可以留空继续测试。后续正式发布时请填写发行方签发的 API Key。"
        if not is_api_key_dev_skip_enabled():
            hint_text = "请输入发行方签发的 API Key。若忘记或丢失，请联系管理员重新签发。"
        hint_label = QLabel(hint_text)
        hint_label.setObjectName("apiKeyNotice")
        hint_label.setWordWrap(True)
        hint_label.setFixedHeight(42)
        hint_label.setFont(font)
        form.addWidget(hint_label)

        panel_layout.addLayout(form)

        toggle_btn = QPushButton("显示/隐藏")
        toggle_btn.setObjectName("apiVisibilityButton")
        toggle_btn.setFixedSize(96, 32)
        toggle_btn.clicked.connect(self._toggle_visibility)
        toggle_row = QHBoxLayout()
        toggle_row.setContentsMargins(0, 0, 0, 0)
        toggle_row.addWidget(toggle_btn)
        toggle_row.addStretch(1)
        panel_layout.addLayout(toggle_row)
        panel_layout.addStretch(1)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 4, 0, 0)
        action_row.setSpacing(10)
        action_row.addStretch(1)

        cancel_btn = QPushButton("取消")
        cancel_btn.setObjectName("dialogSecondaryButton")
        cancel_btn.setFixedSize(88, 34)
        cancel_btn.clicked.connect(self.reject)

        ok_btn = QPushButton("保存")
        ok_btn.setObjectName("dialogPrimaryButton")
        ok_btn.setFixedSize(88, 34)
        ok_btn.clicked.connect(self.accept)

        action_row.addWidget(cancel_btn)
        action_row.addWidget(ok_btn)
        panel_layout.addLayout(action_row)

    def _toggle_visibility(self):
        if self.api_key_edit.echoMode() == QLineEdit.EchoMode.Password:
            self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Normal)
        else:
            self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)

    def get_api_key(self) -> str:
        return self.api_key_edit.text().strip()
