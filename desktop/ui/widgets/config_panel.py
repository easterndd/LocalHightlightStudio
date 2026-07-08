"""
任务配置面板。
"""

import os

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.api_client import is_api_key_dev_skip_enabled
from ui.design_system import Spacing, FontSize, ControlSize, Radius, Icon


OUTPUT_RESOLUTION_PRESETS = {
    "360p": (360, 640),
    "540p": (540, 960),
    "720p": (720, 1280),
    "1080p": (1080, 1920),
}


class ConfigPanel(QWidget):
    config_changed = pyqtSignal()
    user_type_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.user_type = "user"
        self._is_dark = False
        self._compact_mode = False
        self.watermark_template_id = "default_portrait"
        self.watermark_template_path = ""
        self._suppress_changes = False
        self.api_key = ""
        self.setup_ui()

    def setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(Spacing.SM)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(Spacing.SM)
        grid.setVerticalSpacing(Spacing.SM)
        grid.addWidget(self._build_episode_card(), 0, 0)
        grid.addWidget(self._build_output_card(), 0, 1)
        grid.addWidget(self._build_ending_card(), 0, 2)
        grid.addWidget(self._build_duration_card(), 1, 0)
        grid.addWidget(self._build_resolution_card(), 1, 1)
        grid.addWidget(self._build_watermark_card(), 1, 2)
        grid.addWidget(self._build_mode_card(), 2, 0, 1, 3)
        grid.setColumnStretch(0, 5)
        grid.setColumnStretch(1, 4)
        grid.setColumnStretch(2, 4)
        grid.setRowStretch(0, 0)
        grid.setRowStretch(1, 0)
        grid.setRowStretch(2, 0)
        root.addLayout(grid)
        root.addStretch(1)

        self._refresh_watermark_template_label()
        self._update_watermark_path_label(True)

    def _card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("configCard")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(*Spacing.CARD_PADDING)
        layout.setSpacing(Spacing.CARD_SPACING)
        title_label = QLabel(title)
        title_label.setObjectName("cardTitle")
        title_label.setFont(self._create_font(FontSize.CARD_TITLE, 600))
        title_label.setFixedHeight(18)
        layout.addWidget(title_label)
        return card, layout

    def _row(self, label: str, widget: QWidget, label_width: int = Spacing.FORM_LABEL_WIDTH) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(Spacing.FORM_ROW_SPACING)
        text = QLabel(label)
        text.setObjectName("fieldLabel")
        text.setFixedWidth(label_width)
        text.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        text.setFont(self._create_font(FontSize.BASE, 500))
        row.addWidget(text)
        row.addWidget(widget, 1)
        return row

    def _create_font(self, size: int, weight: int = 400):
        from PyQt6.QtGui import QFont
        font = QFont("Microsoft YaHei", size)
        font.setWeight(weight)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
        return font

    def _build_episode_card(self) -> QFrame:
        card, layout = self._card("集数范围")
        row = QHBoxLayout()
        row.setSpacing(Spacing.SM)
        row.setAlignment(Qt.AlignmentFlag.AlignTop)

        left_col = QVBoxLayout()
        left_col.setSpacing(Spacing.XS)
        left_label = QLabel("起始集")
        left_label.setFont(self._create_font(FontSize.BASE, 500))
        left_label.setFixedHeight(16)
        self.start_episode_spin = QSpinBox()
        self.start_episode_spin.setRange(1, 9999)
        self.start_episode_spin.setValue(1)
        self.start_episode_spin.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.start_episode_spin.setFixedWidth(ControlSize.SPINBOX_DEFAULT)
        self.start_episode_spin.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.start_episode_spin.valueChanged.connect(self._on_value_changed)
        left_col.addWidget(left_label)
        left_col.addWidget(self.start_episode_spin)

        arrow = QLabel(Icon.ARROW_RIGHT)
        arrow.setObjectName("arrowLabel")
        arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        arrow.setFont(self._create_font(FontSize.LG))
        arrow.setFixedWidth(20)

        right_col = QVBoxLayout()
        right_col.setSpacing(Spacing.XS)
        right_label = QLabel("结束集")
        right_label.setFont(self._create_font(FontSize.BASE, 500))
        right_label.setFixedHeight(16)
        self.end_episode_spin = QSpinBox()
        self.end_episode_spin.setRange(0, 9999)
        self.end_episode_spin.setSpecialValueText("当前最新集")
        self.end_episode_spin.setValue(0)
        self.end_episode_spin.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.end_episode_spin.setFixedWidth(104)
        self.end_episode_spin.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.end_episode_spin.valueChanged.connect(self._on_value_changed)
        right_col.addWidget(right_label)
        right_col.addWidget(self.end_episode_spin)

        row.addLayout(left_col, 1)
        row.addWidget(arrow)
        row.addLayout(right_col, 1)
        layout.addLayout(row)

        hint = QLabel("按所选范围处理长视频并分析（包含起始集，不包含结束集+1）")
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        hint.setFont(self._create_font(FontSize.HINT_TEXT))
        hint.setFixedHeight(24)
        layout.addWidget(hint)
        return card

    def _build_output_card(self) -> QFrame:
        card, layout = self._card("输出设置")
        self.output_dir_edit = QLineEdit()
        self.output_dir_edit.setObjectName("pathLineEdit")
        self.output_dir_edit.setPlaceholderText("默认使用根目录下的“高光产出”")
        self.output_dir_edit.setReadOnly(True)
        self.output_dir_edit.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.output_dir_edit.setFont(self._create_font(FontSize.INPUT_TEXT))
        output_btn = QPushButton("选择")
        output_btn.setObjectName("ghostButton")
        output_btn.setFixedHeight(ControlSize.BUTTON_DEFAULT)
        output_btn.setFixedWidth(ControlSize.BUTTON_MIN_WIDTH)
        output_btn.setFont(self._create_font(FontSize.BUTTON_TEXT, 500))
        output_btn.clicked.connect(self.on_select_output_dir)
        output_row = QHBoxLayout()
        output_row.setSpacing(Spacing.FORM_ROW_SPACING)
        output_row.addWidget(self.output_dir_edit, 1)
        output_row.addWidget(output_btn)
        layout.addStretch(1)
        layout.addLayout(self._row("输出目录", self._wrap_layout(output_row)))
        layout.addStretch(1)
        return card

    def _build_duration_card(self) -> QFrame:
        card, layout = self._card("时长与数量")
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(Spacing.GRID_HORIZONTAL_SPACING)
        grid.setVerticalSpacing(Spacing.GRID_VERTICAL_SPACING)

        min_label = QLabel("最短时长")
        min_label.setFont(self._create_font(FontSize.BASE, 500))
        min_label.setFixedHeight(16)
        max_label = QLabel("最长时长")
        max_label.setFont(self._create_font(FontSize.BASE, 500))
        max_label.setFixedHeight(16)
        count_label = QLabel("期望输出数量")
        count_label.setFont(self._create_font(FontSize.BASE, 500))
        count_label.setFixedHeight(16)
        limit_label = QLabel("(上限50)")
        limit_label.setFont(self._create_font(FontSize.HINT_TEXT))
        limit_label.setFixedHeight(FontSize.HINT_TEXT + 4)

        self.duration_min_spin = QSpinBox()
        self.duration_min_spin.setRange(1, 30)
        self.duration_min_spin.setValue(2)
        self.duration_min_spin.setSuffix(" 分钟")
        self.duration_min_spin.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.duration_min_spin.setFixedWidth(ControlSize.SPINBOX_DEFAULT)
        self.duration_min_spin.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.duration_min_spin.valueChanged.connect(self._on_value_changed)

        self.duration_max_spin = QSpinBox()
        self.duration_max_spin.setRange(1, 60)
        self.duration_max_spin.setValue(14)
        self.duration_max_spin.setSuffix(" 分钟")
        self.duration_max_spin.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.duration_max_spin.setFixedWidth(ControlSize.SPINBOX_DEFAULT)
        self.duration_max_spin.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.duration_max_spin.valueChanged.connect(self._on_value_changed)

        self.output_number_spin = QSpinBox()
        self.output_number_spin.setRange(1, 50)
        self.output_number_spin.setValue(18)
        self.output_number_spin.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.output_number_spin.setFixedWidth(ControlSize.SPINBOX_SHORT)
        self.output_number_spin.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.output_number_spin.valueChanged.connect(self._on_value_changed)

        grid.addWidget(min_label, 0, 0)
        grid.addWidget(self.duration_min_spin, 0, 1, alignment=Qt.AlignmentFlag.AlignLeft)
        grid.addWidget(max_label, 0, 2)
        grid.addWidget(self.duration_max_spin, 0, 3, alignment=Qt.AlignmentFlag.AlignLeft)
        grid.addWidget(count_label, 1, 0)
        grid.addWidget(limit_label, 1, 1)
        grid.addWidget(self.output_number_spin, 1, 3, alignment=Qt.AlignmentFlag.AlignLeft)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 0)
        grid.setColumnStretch(2, 0)
        grid.setColumnStretch(3, 1)

        layout.addLayout(grid)

        hint = QLabel("A/B/C 等评分分为：A:3  |  B:9  |  C:6")
        hint.setObjectName("hintLabel")
        hint.setFont(self._create_font(FontSize.HINT_TEXT))
        hint.setFixedHeight(18)
        layout.addWidget(hint)
        return card

    def _build_resolution_card(self) -> QFrame:
        card, layout = self._card("输出分辨率")
        self.resolution_group = QButtonGroup(self)
        self.resolution_source_radio = QRadioButton("原始短视频（推荐）")
        self.resolution_preset_radio = QRadioButton("预设竖屏（1080 × 1920）")
        self.resolution_custom_radio = QRadioButton("自定义宽屏")

        for radio in (self.resolution_source_radio, self.resolution_preset_radio, self.resolution_custom_radio):
            self.resolution_group.addButton(radio)
            radio.setFont(self._create_font(FontSize.BASE))
            layout.addWidget(radio)

        self.resolution_source_radio.setChecked(True)
        self.resolution_group.idClicked.connect(lambda *_: self._on_output_resolution_changed())

        custom_row = QHBoxLayout()
        custom_row.setSpacing(Spacing.XS)
        custom_row.setAlignment(Qt.AlignmentFlag.AlignLeft)

        self.output_width_spin = QSpinBox()
        self.output_width_spin.setRange(180, 2160)
        self.output_width_spin.setSingleStep(2)
        self.output_width_spin.setValue(1080)
        self.output_width_spin.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.output_width_spin.setFixedWidth(78)
        self.output_width_spin.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.output_width_spin.valueChanged.connect(self._on_output_resolution_changed)

        width_label = QLabel("W")
        width_label.setObjectName("fieldLabel")
        width_label.setFont(self._create_font(FontSize.HINT_TEXT, 600))
        width_label.setFixedWidth(14)
        width_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        x_label = QLabel("×")
        x_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        x_label.setFont(self._create_font(FontSize.BASE))

        height_label = QLabel("H")
        height_label.setObjectName("fieldLabel")
        height_label.setFont(self._create_font(FontSize.HINT_TEXT, 600))
        height_label.setFixedWidth(14)
        height_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.output_height_spin = QSpinBox()
        self.output_height_spin.setRange(320, 3840)
        self.output_height_spin.setSingleStep(2)
        self.output_height_spin.setValue(1920)
        self.output_height_spin.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.output_height_spin.setFixedWidth(78)
        self.output_height_spin.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.output_height_spin.valueChanged.connect(self._on_output_resolution_changed)

        custom_row.addSpacing(10)
        custom_row.addWidget(width_label)
        custom_row.addWidget(self.output_width_spin)
        custom_row.addWidget(x_label)
        custom_row.addWidget(height_label)
        custom_row.addWidget(self.output_height_spin)
        layout.addLayout(custom_row)

        self.output_resolution_hint = QLabel()
        self.output_resolution_hint.setObjectName("hintLabel")
        self.output_resolution_hint.setFont(self._create_font(FontSize.HINT_TEXT))
        self.output_resolution_hint.setFixedHeight(18)
        layout.addWidget(self.output_resolution_hint)
        self._on_output_resolution_changed()
        return card

    def _build_mode_card(self) -> QFrame:
        card, layout = self._card("高光处理模式（片段组合方式）")
        self.mode_group = QButtonGroup(self)
        self.mode_buttons = []
        modes = [
            ("高光正文\n+ 原片片尾\n+ 外部片尾", "keep_source_tail_append_ending", QStyle.StandardPixmap.SP_DirLinkIcon),
            ("高光正文\n+ 外部片尾", "trim_source_tail_append_ending", QStyle.StandardPixmap.SP_CommandLink),
            ("高光正文\n+ 强制片尾", "keep_source_tail_only", QStyle.StandardPixmap.SP_FileDialogDetailedView),
            ("仅高光正文", "body_only_to_source_end", QStyle.StandardPixmap.SP_DialogDiscardButton),
            ("保存无正文", "save_no_body", QStyle.StandardPixmap.SP_FileIcon),
        ]
        row = QHBoxLayout()
        row.setSpacing(Spacing.SM)
        for index, (text, _, icon_name) in enumerate(modes):
            button = QToolButton()
            button.setText(text)
            button.setObjectName("modeButton")
            button.setCheckable(True)
            button.setIcon(self.style().standardIcon(icon_name))
            button.setIconSize(QSize(16, 16))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setFixedHeight(64)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setFont(self._create_font(FontSize.SM))
            self.mode_group.addButton(button, index)
            self.mode_buttons.append(button)
            row.addWidget(button)
        self.mode_buttons[0].setChecked(True)
        self.mode_group.idClicked.connect(self._on_highlight_mode_changed)
        layout.addLayout(row)

        self.highlight_mode_hint = QLabel()
        self.highlight_mode_hint.setObjectName("hintLabel")
        self.highlight_mode_hint.setWordWrap(True)
        self.highlight_mode_hint.setFont(self._create_font(FontSize.HINT_TEXT))
        self.highlight_mode_hint.setFixedHeight(18)
        layout.addWidget(self.highlight_mode_hint)

        self.gpu_combo = QSpinBox()
        self.gpu_combo.setRange(0, 2)
        self.gpu_combo.setValue(0)
        self.gpu_combo.hide()
        self.output_variant_combo = QSpinBox()
        self.output_variant_combo.setRange(0, 0)
        self.output_variant_combo.hide()

        self._on_highlight_mode_changed(0)
        return card

    def _build_ending_card(self) -> QFrame:
        card, layout = self._card("外部片尾视频（可选）")
        self.ending_video_edit = QLineEdit()
        self.ending_video_edit.setObjectName("pathLineEdit")
        self.ending_video_edit.setPlaceholderText("未选择文件")
        self.ending_video_edit.setReadOnly(True)
        self.ending_video_edit.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.ending_video_edit.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.ending_video_btn = QPushButton("选择片尾视频")
        self.ending_video_btn.setObjectName("ghostButton")
        self.ending_video_btn.setFixedHeight(ControlSize.BUTTON_DEFAULT)
        self.ending_video_btn.setFont(self._create_font(FontSize.BUTTON_TEXT, 500))
        self.ending_video_btn.clicked.connect(self.on_select_ending_video)
        row = QHBoxLayout()
        row.setSpacing(Spacing.FORM_ROW_SPACING)
        row.addWidget(self.ending_video_btn)
        row.addWidget(self.ending_video_edit, 1)
        layout.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        return card

    def _build_watermark_card(self) -> QFrame:
        card, layout = self._card("水印模板")
        body = QHBoxLayout()
        body.setSpacing(Spacing.SM)

        preview = QLabel("示例")
        preview.setObjectName("watermarkPreview")
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setFixedSize(*ControlSize.WATERMARK_PREVIEW)
        preview.setFont(self._create_font(FontSize.BASE))
        body.addWidget(preview)

        detail = QVBoxLayout()
        detail.setSpacing(Spacing.SM)
        self.watermark_template_path_label = QLabel()
        self.watermark_template_path_label.setObjectName("watermarkTemplateLabel")
        self.watermark_template_path_label.setWordWrap(True)
        self.watermark_template_path_label.setFont(self._create_font(FontSize.BASE))
        self.watermark_template_path_label.mousePressEvent = lambda e: self.on_open_watermark_editor()

        btn_row = QHBoxLayout()
        btn_row.setSpacing(Spacing.SM)
        self.edit_btn = QPushButton("编辑模板")
        self.edit_btn.setObjectName("ghostButton")
        self.edit_btn.setFixedHeight(ControlSize.BUTTON_DEFAULT)
        self.edit_btn.setFont(self._create_font(FontSize.BUTTON_TEXT, 500))
        self.edit_btn.clicked.connect(self.on_open_watermark_editor)
        btn_row.addWidget(self.edit_btn)

        self.watermark_enabled_check = QCheckBox("启用水印")
        self.watermark_enabled_check.setChecked(True)
        self.watermark_enabled_check.setFont(self._create_font(FontSize.BASE))
        self.watermark_enabled_check.stateChanged.connect(lambda *_: self._on_value_changed())
        self.watermark_enabled_check.stateChanged.connect(self._on_watermark_toggle)
        btn_row.addStretch(1)
        btn_row.addWidget(self.watermark_enabled_check)

        self.watermark_status_label = QLabel("")
        self.watermark_status_label.hide()

        detail.addWidget(self.watermark_template_path_label)
        detail.addLayout(btn_row)
        body.addLayout(detail, 1)
        layout.addLayout(body)
        self.watermark_card = card
        return card

    @staticmethod
    def _wrap_layout(layout: QHBoxLayout) -> QWidget:
        widget = QWidget()
        widget.setContentsMargins(0, 0, 0, 0)
        widget.setLayout(layout)
        return widget

    def _on_value_changed(self):
        if not self._suppress_changes:
            self.config_changed.emit()

    def set_compact_mode(self, compact: bool):
        if self._compact_mode == compact:
            return
        self._compact_mode = compact

    def _current_output_resolution_mode(self) -> str:
        if self.resolution_preset_radio.isChecked():
            return "preset"
        if self.resolution_custom_radio.isChecked():
            return "custom"
        return "source"

    def _current_output_resolution_preset(self) -> str:
        return "1080p"

    def _on_output_resolution_changed(self, *_):
        mode = self._current_output_resolution_mode()
        custom_enabled = mode == "custom"
        self.output_width_spin.setEnabled(custom_enabled)
        self.output_height_spin.setEnabled(custom_enabled)
        if mode == "source":
            text = "最终输出：跟随源视频"
        elif mode == "preset":
            text = "最终输出：1080x1920（9:16）"
        else:
            width = self.output_width_spin.value()
            height = self.output_height_spin.value()
            valid = width * 16 == height * 9 and width % 2 == 0 and height % 2 == 0
            text = f"最终输出：{width}x{height}（9:16）" if valid else "自定义分辨率需为 9:16 且宽高为偶数"
        self.output_resolution_hint.setText(text)
        self._on_value_changed()

    def on_select_output_dir(self):
        folder = QFileDialog.getExistingDirectory(self, "选择输出目录", "", QFileDialog.Option.ShowDirsOnly)
        if folder:
            self.output_dir_edit.setText(folder)

    def on_select_ending_video(self):
        file, _ = QFileDialog.getOpenFileName(
            self,
            "选择片尾视频",
            "",
            "视频文件 (*.mp4 *.mov *.avi *.mkv *.flv);;所有文件 (*.*)",
        )
        if file:
            self.ending_video_edit.setText(file)
            self.config_changed.emit()

    def get_config(self) -> dict:
        from core.watermark_template_store import default_storage_path

        mode_map = [
            "keep_source_tail_append_ending",
            "trim_source_tail_append_ending",
            "keep_source_tail_only",
            "body_only_to_source_end",
            "save_no_body",
        ]
        return {
            "api_key": self.api_key,
            "ending_video": self.ending_video_edit.text(),
            "duration_max": float(self.duration_max_spin.value()),
            "duration_min": float(self.duration_min_spin.value()),
            "output_number": self.output_number_spin.value(),
            "encode_mode": self.gpu_combo.value(),
            "watermark_enabled": self.watermark_enabled_check.isChecked(),
            "watermark_template_id": self.watermark_template_id or "default_portrait",
            "watermark_template_path": self.watermark_template_path or default_storage_path(),
            "highlight_mode": mode_map[self.mode_group.checkedId() if self.mode_group.checkedId() >= 0 else 0],
            "output_resolution_mode": self._current_output_resolution_mode(),
            "output_resolution_preset": self._current_output_resolution_preset(),
            "output_width": self.output_width_spin.value(),
            "output_height": self.output_height_spin.value(),
            "output_variant_mode": "normal_only",
        }

    def set_config(self, config: dict):
        self._suppress_changes = True
        try:
            self.api_key = config.get("api_key", "")
            self.ending_video_edit.setText(config.get("ending_video", ""))
            self.duration_max_spin.setValue(int(round(config.get("duration_max", 14.0))))
            self.duration_min_spin.setValue(int(round(config.get("duration_min", 2.0))))
            self.output_number_spin.setValue(min(50, int(config.get("output_number", 18))))
            encode_mode = config.get("encode_mode", config.get("use_gpu", True))
            self.gpu_combo.setValue(0 if isinstance(encode_mode, bool) and encode_mode else int(encode_mode or 0))
            mode_index = {
                "keep_source_tail_append_ending": 0,
                "trim_source_tail_append_ending": 1,
                "keep_source_tail_only": 2,
                "body_only_to_source_end": 3,
                "save_no_body": 4,
                "body_tail": 0,
                "body": 1,
                "body_independent_tail": 2,
            }.get(config.get("highlight_mode", "keep_source_tail_append_ending"), 0)
            self.mode_buttons[mode_index].setChecked(True)
            self._on_highlight_mode_changed(mode_index)
            resolution_mode = config.get("output_resolution_mode", "source")
            self.resolution_source_radio.setChecked(resolution_mode == "source")
            self.resolution_preset_radio.setChecked(resolution_mode == "preset")
            self.resolution_custom_radio.setChecked(resolution_mode == "custom")
            self.output_width_spin.setValue(int(config.get("output_width", 0) or 1080))
            self.output_height_spin.setValue(int(config.get("output_height", 0) or 1920))
            self._on_output_resolution_changed()
            self.watermark_enabled_check.setChecked(config.get("watermark_enabled", True))
            from core.watermark_template_store import DEFAULT_TEMPLATE_ID, default_storage_path

            self.watermark_template_id = config.get("watermark_template_id") or DEFAULT_TEMPLATE_ID
            self.watermark_template_path = config.get("watermark_template_path") or default_storage_path()
            self._refresh_watermark_template_label()
            self._update_watermark_path_label(self.watermark_enabled_check.isChecked())
        finally:
            self._suppress_changes = False

    def _watermark_template_name(self) -> str:
        from core.watermark_template_store import WatermarkTemplateStore

        try:
            store = WatermarkTemplateStore(self.watermark_template_path)
            template = store.get_template(self.watermark_template_id) or store.active_template()
            if template:
                self.watermark_template_id = template.get("id", self.watermark_template_id)
            template_name = (template or {}).get("name") or self.watermark_template_id or "默认模板"
            preset_name = (template or {}).get("source_preset_name", "")
            return f"{template_name} / {preset_name}" if preset_name else template_name
        except Exception:
            return self.watermark_template_id or "默认模板"

    def _refresh_watermark_template_label(self):
        template_name = self._watermark_template_name()
        self.watermark_template_path_label.setText(f"当前模板：{template_name}")
        self.watermark_template_path_label.setToolTip(
            f"当前模板：{template_name}\n模板ID：{self.watermark_template_id}\n存储路径：{self.watermark_template_path}"
        )

    def set_watermark_template(self, template_id: str = "", template_path: str = ""):
        from core.watermark_template_store import DEFAULT_TEMPLATE_ID, default_storage_path

        self.watermark_template_id = template_id or self.watermark_template_id or DEFAULT_TEMPLATE_ID
        self.watermark_template_path = template_path or self.watermark_template_path or default_storage_path()
        self._refresh_watermark_template_label()
        self._update_watermark_path_label(self.watermark_enabled_check.isChecked())

    def _update_watermark_path_label(self, enabled: bool):
        if enabled:
            if not self.watermark_template_path_label.text().strip():
                self._refresh_watermark_template_label()
            self.watermark_template_path_label.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.watermark_template_path_label.setText("自定义水印已关闭")
            self.watermark_template_path_label.setCursor(Qt.CursorShape.ArrowCursor)
        self.edit_btn.setEnabled(enabled)

    def update_theme(self, is_dark: bool):
        self._is_dark = is_dark

    def _on_highlight_mode_changed(self, index):
        hints = [
            "A：高光正文结束后保留原片片尾，并追加外部片尾。",
            "B：高光正文优先使用推荐结束点，并追加外部片尾。",
            "C：高光正文保留对应原集片尾，不使用外部片尾。",
            "D：仅保存高光正文，不追加片尾。",
            "E：保存无正文片段。",
        ]
        self.highlight_mode_hint.setText(hints[index])
        self._on_value_changed()

    def _on_watermark_toggle(self, state):
        enabled = state == Qt.CheckState.Checked.value
        self._update_watermark_path_label(enabled)

    def on_open_watermark_editor(self):
        if not self.watermark_enabled_check.isChecked():
            return
        from ui.dialogs.watermark_template_dialog import WatermarkTemplateDialog

        dialog = WatermarkTemplateDialog(self.window())
        dialog.templateSaved.connect(lambda template_id, path: self.set_watermark_template(template_id, path))
        dialog.templateSaved.connect(lambda *_: self.config_changed.emit())
        dialog.exec()
        self.set_watermark_template(dialog.store.active_template_id(), dialog.store.path)
        self.config_changed.emit()

    def set_user_type(self, user_type: str):
        self.user_type = user_type
        self.user_type_changed.emit(user_type)

    def validate(self) -> tuple:
        if not self.api_key and not is_api_key_dev_skip_enabled():
            return False, "请在顶部菜单配置 API Key"

        mode = self.get_config()["highlight_mode"]
        ending_video = self.ending_video_edit.text()
        requires_external = mode in {
            "keep_source_tail_append_ending",
            "trim_source_tail_append_ending",
        }
        if requires_external and not ending_video:
            return False, "当前高光处理模式需要选择外部片尾视频"
        if requires_external and ending_video and not os.path.exists(ending_video):
            return False, f"外部片尾视频不存在: {ending_video}"
        if self.duration_max_spin.value() <= self.duration_min_spin.value():
            return False, "最长视频时长必须大于最短视频时长"
        if self._current_output_resolution_mode() == "custom":
            width = self.output_width_spin.value()
            height = self.output_height_spin.value()
            if width % 2 or height % 2:
                return False, "输出分辨率宽高必须是偶数"
            if width * 16 != height * 9:
                return False, "输出分辨率必须是 9:16，例如 360x640、540x960、720x1280、1080x1920"
        return True, ""
