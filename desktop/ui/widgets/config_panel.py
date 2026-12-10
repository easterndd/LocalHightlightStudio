"""
任务配置面板。
"""

import json
import os
import re
from datetime import date

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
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
    QVBoxLayout,
    QWidget,
)

from core.api_client import is_api_key_dev_skip_enabled
from ui.design_system import Spacing, FontSize, ControlSize, Radius, Icon
from ui.widgets.styled_controls import StyledCheckBox, StyledRadioButton


OUTPUT_RESOLUTION_PRESETS = {
    "360p": (360, 640),
    "540p": (540, 960),
    "720p": (720, 1280),
    "1080p": (1080, 1920),
    "portrait_360p": (360, 640),
    "portrait_540p": (540, 960),
    "portrait_720p": (720, 1280),
    "portrait_1080p": (1080, 1920),
    "landscape_360p": (640, 360),
    "landscape_540p": (960, 540),
    "landscape_720p": (1280, 720),
    "landscape_1080p": (1920, 1080),
}

OUTPUT_RESOLUTION_PRESET_OPTIONS = [
    ("竖屏 9:16 · 360 × 640", "portrait_360p"),
    ("竖屏 9:16 · 540 × 960", "portrait_540p"),
    ("竖屏 9:16 · 720 × 1280", "portrait_720p"),
    ("竖屏 9:16 · 1080 × 1920", "portrait_1080p"),
    ("横屏 16:9 · 640 × 360", "landscape_360p"),
    ("横屏 16:9 · 960 × 540", "landscape_540p"),
    ("横屏 16:9 · 1280 × 720", "landscape_720p"),
    ("横屏 16:9 · 1920 × 1080", "landscape_1080p"),
]

FINAL_VIDEO_BITRATE_MIN_KBPS = 800
FINAL_VIDEO_BITRATE_MAX_KBPS = 50000
DEFAULT_FINAL_VIDEO_BITRATE_KBPS = 4000
_USER_NAME_INVALID_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
HIGHLIGHT_MODE_ICON_SIZE = QSize(24, 18)


def _render_highlight_mode_icon(
    mode: str,
    color: str,
    *,
    is_dark: bool = False,
) -> QPixmap:
    """Render a compact timeline icon for one highlight composition mode."""
    mode_parts = {
        "keep_source_tail_append_ending": (True, True),
        "trim_source_tail_append_ending": (False, True),
        "keep_source_tail_only": (True, False),
        "body_only_to_source_end": (False, False),
    }
    if mode not in mode_parts:
        raise ValueError(f"Unknown highlight mode: {mode}")

    has_source_tail, has_external_tail = mode_parts[mode]
    scale = 2
    pixmap = QPixmap(
        HIGHLIGHT_MODE_ICON_SIZE.width() * scale,
        HIGHLIGHT_MODE_ICON_SIZE.height() * scale,
    )
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    stroke = QColor(color)
    pen = QPen(stroke, 1.35)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)

    body_fill = QColor(stroke)
    body_fill.setAlpha(34 if is_dark else 20)
    tail_fill = QColor(stroke)
    tail_fill.setAlpha(70 if is_dark else 44)

    if has_source_tail and has_external_tail:
        body_rect = QRectF(1.25, 3.0, 8.25, 12.0)
        source_rect = QRectF(9.0, 3.0, 6.1, 12.0)
        external_rect = QRectF(17.15, 4.15, 5.6, 9.7)
    elif has_source_tail:
        body_rect = QRectF(2.0, 3.0, 10.4, 12.0)
        source_rect = QRectF(11.95, 3.0, 8.15, 12.0)
        external_rect = None
    elif has_external_tail:
        body_rect = QRectF(1.75, 3.0, 11.0, 12.0)
        source_rect = None
        external_rect = QRectF(16.0, 4.0, 6.3, 10.0)
    else:
        body_rect = QRectF(5.0, 3.0, 14.0, 12.0)
        source_rect = None
        external_rect = None

    # The main highlight clip is always the first segment and carries a play mark.
    painter.setBrush(body_fill)
    painter.drawRoundedRect(body_rect, 2.2, 2.2)
    play_center = body_rect.center()
    play_size = 2.3 if body_rect.width() >= 10 else 1.9
    play = QPolygonF(
        [
            QPointF(play_center.x() - play_size * 0.55, play_center.y() - play_size),
            QPointF(play_center.x() - play_size * 0.55, play_center.y() + play_size),
            QPointF(play_center.x() + play_size, play_center.y()),
        ]
    )
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(stroke)
    painter.drawPolygon(play)

    # A source tail is visually connected to the body and ends with a stop marker.
    painter.setPen(pen)
    if source_rect is not None:
        painter.setBrush(tail_fill)
        painter.drawRoundedRect(source_rect, 1.8, 1.8)
        marker_x = source_rect.right() - 2.15
        painter.drawLine(
            QPointF(marker_x, source_rect.top() + 3.0),
            QPointF(marker_x, source_rect.bottom() - 3.0),
        )

    # An external ending remains detached and uses a plus mark to show insertion.
    if external_rect is not None:
        painter.setBrush(body_fill)
        painter.drawRoundedRect(external_rect, 1.8, 1.8)
        painter.drawLine(
            QPointF(external_rect.center().x() - 1.45, external_rect.center().y()),
            QPointF(external_rect.center().x() + 1.45, external_rect.center().y()),
        )
        painter.drawLine(
            QPointF(external_rect.center().x(), external_rect.center().y() - 1.45),
            QPointF(external_rect.center().x(), external_rect.center().y() + 1.45),
        )

    painter.end()
    return pixmap


def build_highlight_mode_icon(mode: str, *, is_dark: bool = False) -> QIcon:
    """Build a state-aware vector-style icon for a highlight mode button."""
    normal_color = "#A9B7C8" if is_dark else "#5F6F86"
    active_color = "#60A5FA" if is_dark else "#2563EB"
    normal = _render_highlight_mode_icon(mode, normal_color, is_dark=is_dark)
    active = _render_highlight_mode_icon(mode, active_color, is_dark=is_dark)

    icon = QIcon()
    icon.addPixmap(normal, QIcon.Mode.Normal, QIcon.State.Off)
    icon.addPixmap(active, QIcon.Mode.Active, QIcon.State.Off)
    icon.addPixmap(active, QIcon.Mode.Normal, QIcon.State.On)
    icon.addPixmap(active, QIcon.Mode.Active, QIcon.State.On)
    icon.addPixmap(active, QIcon.Mode.Selected, QIcon.State.Off)
    icon.addPixmap(active, QIcon.Mode.Selected, QIcon.State.On)
    return icon


def sanitize_user_name_input(raw: str | None) -> str:
    """Return a Windows-safe value for the delivery filename name field."""
    source = str(raw or "")
    cleaned = _USER_NAME_INVALID_RE.sub("_", source)
    cleaned = re.sub(r"_+", "_", cleaned).strip(" .")
    if cleaned and not cleaned.strip("_") and "_" not in source:
        return "name"
    return cleaned[:32].rstrip(" .") or "name"


def build_output_filename_preview(raw_user_name: str | None, today: date | None = None) -> str:
    """Build the live preview shown by the desktop output settings card."""
    current = today or date.today()
    return (
        "素代-GZXY-示例剧名-原片-"
        f"{current.strftime('%m%d')}-{sanitize_user_name_input(raw_user_name)}-ABCD-接8.mp4"
    )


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

        self.config_grid = QGridLayout()
        self.config_grid.setContentsMargins(0, 0, 0, 0)
        self.config_grid.setHorizontalSpacing(Spacing.SM)
        self.config_grid.setVerticalSpacing(Spacing.SM)
        self.episode_card = self._build_episode_card()
        self.output_card = self._build_output_card()
        self.ending_card = self._build_ending_card()
        self.duration_card = self._build_duration_card()
        self.resolution_card = self._build_resolution_card()
        self.watermark_card = self._build_watermark_card()
        self.mode_card = self._build_mode_card()
        self._config_cards = [
            self.episode_card,
            self.output_card,
            self.ending_card,
            self.duration_card,
            self.resolution_card,
            self.watermark_card,
            self.mode_card,
        ]
        self._layout_config_cards(compact=False)
        root.addLayout(self.config_grid)
        root.addStretch(1)

        self._refresh_watermark_template_label()
        self._update_watermark_path_label(True)

    def _card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("configCard")
        # Keep cards compact.  The grid aligns cards in each row, while the
        # card itself follows its content so the lower mode selector is not
        # pushed behind the process bar on smaller Windows displays.
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(4)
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
        self.output_dir_edit.setPlaceholderText("默认使用当前视频目录下的“高光产出”")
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
        layout.addLayout(
            self._row("输出目录", self._wrap_layout(output_row), label_width=72)
        )

        self.user_name_edit = QLineEdit()
        self.user_name_edit.setObjectName("userNameEdit")
        self.user_name_edit.setPlaceholderText("name")
        self.user_name_edit.setMaxLength(32)
        self.user_name_edit.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.user_name_edit.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.user_name_edit.setAccessibleName("最终视频文件名标识")
        self.user_name_edit.setToolTip("替换最终文件名中的 name 字段；非法文件名字符会自动替换为下划线")
        self.user_name_edit.textChanged.connect(self._refresh_output_filename_preview)
        self.user_name_edit.editingFinished.connect(self._commit_user_name)
        layout.addLayout(
            self._row("文件名标识", self.user_name_edit, label_width=72)
        )

        self.final_video_bitrate_spin = QSpinBox()
        self.final_video_bitrate_spin.setObjectName("finalVideoBitrateSpin")
        self.final_video_bitrate_spin.setRange(
            FINAL_VIDEO_BITRATE_MIN_KBPS,
            FINAL_VIDEO_BITRATE_MAX_KBPS,
        )
        self.final_video_bitrate_spin.setSingleStep(100)
        self.final_video_bitrate_spin.setValue(DEFAULT_FINAL_VIDEO_BITRATE_KBPS)
        self.final_video_bitrate_spin.setSuffix(" kbps")
        self.final_video_bitrate_spin.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.final_video_bitrate_spin.setFixedWidth(132)
        self.final_video_bitrate_spin.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.final_video_bitrate_spin.setAccessibleName("最终视频码率")
        self.final_video_bitrate_spin.setToolTip("在最后的水印编码阶段应用到完整高光视频")
        self.final_video_bitrate_spin.valueChanged.connect(self._on_value_changed)
        layout.addLayout(
            self._row("最终视频码率", self.final_video_bitrate_spin, label_width=72)
        )

        self.output_filename_preview = QLabel()
        self.output_filename_preview.setObjectName("hintLabel")
        self.output_filename_preview.setFont(self._create_font(FontSize.HINT_TEXT))
        self.output_filename_preview.setWordWrap(True)
        self.output_filename_preview.setMinimumHeight(18)
        self.output_filename_preview.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        self.output_filename_preview.setAccessibleName("最终视频文件名实时预览")
        layout.addWidget(self.output_filename_preview)
        self._refresh_output_filename_preview()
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
        count_label = QLabel("准确输出数量")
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
        self.duration_min_spin.valueChanged.connect(lambda *_: self._refresh_duration_bucket_hint())

        self.duration_max_spin = QSpinBox()
        self.duration_max_spin.setRange(1, 60)
        self.duration_max_spin.setValue(14)
        self.duration_max_spin.setSuffix(" 分钟")
        self.duration_max_spin.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.duration_max_spin.setFixedWidth(ControlSize.SPINBOX_DEFAULT)
        self.duration_max_spin.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.duration_max_spin.valueChanged.connect(self._on_value_changed)
        self.duration_max_spin.valueChanged.connect(lambda *_: self._refresh_duration_bucket_hint())

        self.output_number_spin = QSpinBox()
        self.output_number_spin.setRange(1, 50)
        self.output_number_spin.setValue(18)
        self.output_number_spin.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.output_number_spin.setFixedWidth(ControlSize.SPINBOX_SHORT)
        self.output_number_spin.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.output_number_spin.setToolTip("每部剧期望准确生成的最终视频数量；无法补齐时保留实际产出并提示原因")
        self.output_number_spin.valueChanged.connect(self._on_value_changed)
        self.output_number_spin.valueChanged.connect(lambda *_: self._refresh_duration_bucket_hint())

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

        hint = QLabel()
        self.duration_bucket_hint = hint
        hint.setObjectName("hintLabel")
        hint.setFont(self._create_font(FontSize.HINT_TEXT))
        hint.setWordWrap(True)
        hint.setMinimumHeight(34)
        layout.addWidget(hint)
        self._refresh_duration_bucket_hint()
        return card

    def _build_resolution_card(self) -> QFrame:
        card, layout = self._card("输出分辨率")
        self.asr_language_combo = QComboBox()
        self.asr_language_combo.setAccessibleName("对白语种")
        for label, value in (("自动识别", "auto"), ("英语", "en"), ("葡萄牙语", "pt"),
                             ("西班牙语", "es"), ("越南语", "vi"), ("泰语", "th"), ("中文", "zh")):
            self.asr_language_combo.addItem(label, value)
        layout.addWidget(QLabel("对白语种"))
        layout.addWidget(self.asr_language_combo)
        self.resolution_group = QButtonGroup(self)
        self.resolution_source_radio = StyledRadioButton("原始短视频（推荐）")
        self.resolution_preset_radio = StyledRadioButton("预设尺寸")
        self.resolution_custom_radio = StyledRadioButton("自定义尺寸")
        self.resolution_source_radio.setObjectName("resolutionSourceRadio")
        self.resolution_preset_radio.setObjectName("resolutionPresetRadio")
        self.resolution_custom_radio.setObjectName("resolutionCustomRadio")

        for radio in (self.resolution_source_radio, self.resolution_preset_radio, self.resolution_custom_radio):
            self.resolution_group.addButton(radio)
            radio.setFont(self._create_font(FontSize.BASE))
            layout.addWidget(radio)

        self.resolution_source_radio.setChecked(True)
        self.resolution_group.idClicked.connect(lambda *_: self._on_output_resolution_changed())

        self.output_resolution_preset_combo = QComboBox()
        self.output_resolution_preset_combo.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.output_resolution_preset_combo.setFont(self._create_font(FontSize.INPUT_TEXT))
        for label, value in OUTPUT_RESOLUTION_PRESET_OPTIONS:
            self.output_resolution_preset_combo.addItem(label, value)
        default_index = self.output_resolution_preset_combo.findData("portrait_1080p")
        if default_index >= 0:
            self.output_resolution_preset_combo.setCurrentIndex(default_index)
        self.output_resolution_preset_combo.currentIndexChanged.connect(self._on_output_resolution_changed)
        layout.addWidget(self.output_resolution_preset_combo)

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
            ("高光正文\n+ 原片片尾\n+ 外部片尾", "keep_source_tail_append_ending"),
            ("高光正文\n+ 外部片尾", "trim_source_tail_append_ending"),
            ("高光正文\n+ 原片片尾", "keep_source_tail_only"),
            ("仅高光正文", "body_only_to_source_end"),
        ]
        row = QHBoxLayout()
        row.setSpacing(Spacing.SM)
        for index, (text, mode) in enumerate(modes):
            # QPushButton centers its combined icon/text label. QToolButton's
            # TextBesideIcon paint path ignores the stylesheet text alignment
            # and leaves these mode choices visually anchored to the left.
            button = QPushButton()
            button.setText(text)
            button.setObjectName("modeButton")
            button.setCheckable(True)
            button.setProperty("highlightMode", mode)
            button.setIcon(build_highlight_mode_icon(mode, is_dark=self._is_dark))
            button.setIconSize(HIGHLIGHT_MODE_ICON_SIZE)
            button.setAccessibleName(text.replace("\n", " "))
            # Keep the four mode choices fully visible in the compact desktop
            # layout.  The labels are three short lines, so 54px leaves enough
            # breathing room without pushing the card beneath the process bar.
            button.setFixedHeight(54)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setFont(self._create_font(FontSize.SM))
            self.mode_group.addButton(button, index)
            self.mode_buttons.append(button)
            row.addWidget(button)
        self.mode_buttons[2].setChecked(True)
        self.mode_group.idClicked.connect(self._on_highlight_mode_changed)
        layout.addLayout(row)

        self.highlight_mode_hint = QLabel()
        self.highlight_mode_hint.setObjectName("hintLabel")
        self.highlight_mode_hint.setWordWrap(True)
        self.highlight_mode_hint.setFont(self._create_font(FontSize.HINT_TEXT))
        self.highlight_mode_hint.setFixedHeight(16)
        layout.addWidget(self.highlight_mode_hint)

        self.gpu_combo = QSpinBox()
        self.gpu_combo.setRange(0, 2)
        self.gpu_combo.setValue(0)
        self.gpu_combo.hide()
        self.output_variant_combo = QSpinBox()
        self.output_variant_combo.setRange(0, 0)
        self.output_variant_combo.hide()

        self._on_highlight_mode_changed(2)
        return card

    def _build_ending_card(self) -> QFrame:
        card, layout = self._card("外部片尾文件夹（可选）")
        self.ending_folder_edit = QLineEdit()
        self.ending_folder_edit.setObjectName("pathLineEdit")
        self.ending_folder_edit.setPlaceholderText("未选择文件夹")
        self.ending_folder_edit.setReadOnly(True)
        self.ending_folder_edit.setFixedHeight(ControlSize.INPUT_DEFAULT)
        self.ending_folder_edit.setFont(self._create_font(FontSize.INPUT_TEXT))
        self.ending_folder_btn = QPushButton("选择片尾文件夹")
        self.ending_folder_btn.setObjectName("ghostButton")
        self.ending_folder_btn.setFixedHeight(ControlSize.BUTTON_DEFAULT)
        self.ending_folder_btn.setFont(self._create_font(FontSize.BUTTON_TEXT, 500))
        self.ending_folder_btn.clicked.connect(self.on_select_ending_folder)
        folder_row = QHBoxLayout()
        folder_row.setSpacing(Spacing.FORM_ROW_SPACING)
        folder_row.addWidget(self.ending_folder_btn)
        folder_row.addWidget(self.ending_folder_edit, 1)

        hint = QLabel("文件夹内的视频会按输出片段顺序轮询，用于需要外部片尾的高光模式。")
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        hint.setFont(self._create_font(FontSize.HINT_TEXT))
        layout.addStretch(1)
        layout.addLayout(folder_row)
        layout.addWidget(hint)
        layout.addStretch(1)
        return card

    def _build_watermark_card(self) -> QFrame:
        card, layout = self._card("水印模板")
        body = QHBoxLayout()
        body.setSpacing(Spacing.SM)

        preview = QLabel("示例")
        self.watermark_preview = preview
        preview.setObjectName("watermarkPreview")
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setFixedSize(*ControlSize.WATERMARK_PREVIEW)
        preview.setFont(self._create_font(FontSize.BASE))
        preview.setScaledContents(False)
        body.addWidget(preview)

        detail = QVBoxLayout()
        detail.setSpacing(4)
        self.watermark_template_path_label = QLabel()
        self.watermark_template_path_label.setObjectName("watermarkTemplateLabel")
        self.watermark_template_path_label.setWordWrap(True)
        self.watermark_template_path_label.setFont(self._create_font(FontSize.BASE))
        self.watermark_template_path_label.mousePressEvent = lambda e: self.on_open_watermark_editor()

        btn_row = QHBoxLayout()
        btn_row.setSpacing(Spacing.SM)
        self.edit_btn = QPushButton("编辑模板")
        self.edit_btn.setObjectName("ghostButton")
        self.edit_btn.setFixedSize(96, 24)
        self.edit_btn.setFont(self._create_font(FontSize.BUTTON_TEXT, 500))
        self.edit_btn.clicked.connect(self.on_open_watermark_editor)
        btn_row.addWidget(self.edit_btn)

        self.watermark_enabled_check = StyledCheckBox("启用水印")
        self.watermark_enabled_check.setObjectName("watermarkEnabledCheck")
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

    def _refresh_output_filename_preview(self, *_):
        if not hasattr(self, "output_filename_preview"):
            return
        preview = build_output_filename_preview(self.user_name_edit.text())
        self.output_filename_preview.setText(f"预览：{preview}")
        self.output_filename_preview.setToolTip(preview)

    def _commit_user_name(self):
        cleaned = sanitize_user_name_input(self.user_name_edit.text())
        if self.user_name_edit.text() != cleaned:
            self.user_name_edit.setText(cleaned)
        self._refresh_output_filename_preview()
        self._on_value_changed()

    @staticmethod
    def _split_output_count(output_number: int) -> tuple[int, int, int]:
        total = max(1, min(50, int(output_number or 1)))
        a = max(0, min(50, round(total * 0.30)))
        b = max(0, min(50, round(total * 0.50)))
        c = max(0, total - a - b)
        while a + b + c > total:
            if c > 0:
                c -= 1
            elif b > 0:
                b -= 1
            else:
                a -= 1
        while a + b + c < total:
            b += 1
        return a, b, c

    def _refresh_duration_bucket_hint(self):
        if not hasattr(self, "duration_bucket_hint"):
            return
        a, b, c = self._split_output_count(self.output_number_spin.value())
        minimum = float(self.duration_min_spin.value())
        maximum = max(minimum + 0.5, float(self.duration_max_spin.value()))
        span = maximum - minimum
        a_max = minimum + span / 3.0
        b_max = minimum + span * 2.0 / 3.0

        def fmt(value):
            return f"{value:.1f}".rstrip("0").rstrip(".")

        self.duration_bucket_hint.setText(
            f"目标生成 {self.output_number_spin.value()} 个；单片失败自动补位，无法补齐时按实际数量正常产出并提示原因。\n"
            "时长分档（约 30% / 50% / 20%）："
            f"A {a} 个（{fmt(minimum)}–{fmt(a_max)} 分钟）｜"
            f"B {b} 个（{fmt(a_max)}–{fmt(b_max)} 分钟）｜"
            f"C {c} 个（{fmt(b_max)}–{fmt(maximum)} 分钟）"
        )

    def _layout_config_cards(self, compact: bool) -> None:
        for card in getattr(self, "_config_cards", []):
            self.config_grid.removeWidget(card)

        for column in range(3):
            self.config_grid.setColumnStretch(column, 0)

        if compact:
            self.config_grid.addWidget(self.episode_card, 0, 0)
            self.config_grid.addWidget(self.output_card, 0, 1)
            self.config_grid.addWidget(self.duration_card, 1, 0)
            self.config_grid.addWidget(self.resolution_card, 1, 1)
            self.config_grid.addWidget(self.ending_card, 2, 0)
            self.config_grid.addWidget(self.watermark_card, 2, 1)
            self.config_grid.addWidget(self.mode_card, 3, 0, 1, 2)
            self.config_grid.setColumnStretch(0, 1)
            self.config_grid.setColumnStretch(1, 1)
        else:
            self.config_grid.addWidget(self.episode_card, 0, 0)
            self.config_grid.addWidget(self.output_card, 0, 1)
            self.config_grid.addWidget(self.ending_card, 0, 2)
            self.config_grid.addWidget(self.duration_card, 1, 0)
            self.config_grid.addWidget(self.resolution_card, 1, 1)
            self.config_grid.addWidget(self.watermark_card, 1, 2)
            self.config_grid.addWidget(self.mode_card, 2, 0, 1, 3)
            self.config_grid.setColumnStretch(0, 4)
            self.config_grid.setColumnStretch(1, 5)
            self.config_grid.setColumnStretch(2, 4)

        self.config_grid.invalidate()
        self.updateGeometry()

    def set_compact_mode(self, compact: bool):
        if self._compact_mode == compact:
            return
        self._compact_mode = compact
        self._layout_config_cards(compact)

    def _current_output_resolution_mode(self) -> str:
        if self.resolution_preset_radio.isChecked():
            return "preset"
        if self.resolution_custom_radio.isChecked():
            return "custom"
        return "source"

    def _current_output_resolution_preset(self) -> str:
        return self.output_resolution_preset_combo.currentData() or "portrait_1080p"

    def _on_output_resolution_changed(self, *_):
        mode = self._current_output_resolution_mode()
        preset_enabled = mode == "preset"
        custom_enabled = mode == "custom"
        self.output_resolution_preset_combo.setEnabled(preset_enabled)
        self.output_width_spin.setEnabled(custom_enabled)
        self.output_height_spin.setEnabled(custom_enabled)
        if mode == "source":
            text = "实际提交：跟随源视频（处理完成后显示源视频尺寸）"
        elif mode == "preset":
            preset = self._current_output_resolution_preset()
            width, height = OUTPUT_RESOLUTION_PRESETS.get(preset, OUTPUT_RESOLUTION_PRESETS["portrait_1080p"])
            ratio = "9:16" if width < height else "16:9"
            text = f"实际提交：{width}x{height}（{ratio}）"
        else:
            width = self.output_width_spin.value()
            height = self.output_height_spin.value()
            is_portrait = width * 16 == height * 9
            is_landscape = width * 9 == height * 16
            valid = (is_portrait or is_landscape) and width % 2 == 0 and height % 2 == 0
            ratio = "9:16" if is_portrait else "16:9"
            text = f"实际提交：{width}x{height}（{ratio}）" if valid else "自定义分辨率需为 9:16 或 16:9，且宽高为偶数"
        self.output_resolution_hint.setText(text)
        self._on_value_changed()

    def on_select_output_dir(self):
        folder = QFileDialog.getExistingDirectory(self, "选择输出目录", "", QFileDialog.Option.ShowDirsOnly)
        if folder:
            self.output_dir_edit.setText(folder)
            self.config_changed.emit()

    def on_select_ending_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "选择片尾文件夹", "", QFileDialog.Option.ShowDirsOnly)
        if folder:
            self.ending_folder_edit.setText(folder)
            self.config_changed.emit()

    def get_config(self) -> dict:
        from core.watermark_template_store import default_storage_path

        mode_map = [
            "keep_source_tail_append_ending",
            "trim_source_tail_append_ending",
            "keep_source_tail_only",
            "body_only_to_source_end",
        ]
        return {
            "api_key": self.api_key,
            "ending_folder": self.ending_folder_edit.text(),
            "output_dir": self.output_dir_edit.text().strip(),
            "user_name": sanitize_user_name_input(self.user_name_edit.text()),
            "final_video_bitrate_kbps": self.final_video_bitrate_spin.value(),
            "duration_max": float(self.duration_max_spin.value()),
            "duration_min": float(self.duration_min_spin.value()),
            "output_number": self.output_number_spin.value(),
            "clip_count_a": self._split_output_count(self.output_number_spin.value())[0],
            "clip_count_b": self._split_output_count(self.output_number_spin.value())[1],
            "clip_count_c": self._split_output_count(self.output_number_spin.value())[2],
            "episode_start": self.start_episode_spin.value(),
            "episode_end": self.end_episode_spin.value(),
            "encode_mode": self.gpu_combo.value(),
            # GPU encoding is now an explicit backend setting. The legacy
            # numeric field remains only for compatibility with older builds.
            "use_gpu": True,
            "watermark_enabled": self.watermark_enabled_check.isChecked(),
            "watermark_template_id": self.watermark_template_id or "default_portrait",
            "watermark_template_path": self.watermark_template_path or default_storage_path(),
            "highlight_mode": mode_map[self.mode_group.checkedId() if self.mode_group.checkedId() >= 0 else 0],
            "output_resolution_mode": self._current_output_resolution_mode(),
            "asr_language": self.asr_language_combo.currentData() or "auto",
            "output_resolution_preset": self._current_output_resolution_preset(),
            "output_width": self.output_width_spin.value(),
            "output_height": self.output_height_spin.value(),
            "output_variant_mode": "normal_only",
        }

    def set_config(self, config: dict):
        self._suppress_changes = True
        try:
            self.api_key = config.get("api_key", "")
            ending_folder = config.get("ending_folder", "")
            if not ending_folder:
                legacy_ending_video = config.get("ending_video", "")
                if legacy_ending_video and os.path.isfile(legacy_ending_video):
                    ending_folder = os.path.dirname(legacy_ending_video)
            self.ending_folder_edit.setText(ending_folder)
            self.output_dir_edit.setText(str(config.get("output_dir", "") or ""))
            self.user_name_edit.setText(sanitize_user_name_input(config.get("user_name", "name")))
            self.final_video_bitrate_spin.setValue(
                max(
                    FINAL_VIDEO_BITRATE_MIN_KBPS,
                    min(
                        int(
                            config.get(
                                "final_video_bitrate_kbps",
                                config.get("video_bitrate_target_kbps", DEFAULT_FINAL_VIDEO_BITRATE_KBPS),
                            )
                            or DEFAULT_FINAL_VIDEO_BITRATE_KBPS
                        ),
                        FINAL_VIDEO_BITRATE_MAX_KBPS,
                    ),
                )
            )
            self._refresh_output_filename_preview()
            self.duration_max_spin.setValue(int(round(config.get("duration_max", 14.0))))
            self.duration_min_spin.setValue(int(round(config.get("duration_min", 2.0))))
            self.output_number_spin.setValue(min(50, int(config.get("output_number", 18))))
            self._refresh_duration_bucket_hint()
            self.start_episode_spin.setValue(max(1, int(config.get("episode_start", 1) or 1)))
            self.end_episode_spin.setValue(max(0, int(config.get("episode_end", 0) or 0)))
            encode_mode = config.get("encode_mode", config.get("use_gpu", True))
            self.gpu_combo.setValue(0 if isinstance(encode_mode, bool) and encode_mode else int(encode_mode or 0))
            mode_index = {
                "keep_source_tail_append_ending": 0,
                "trim_source_tail_append_ending": 1,
                "keep_source_tail_only": 2,
                "body_only_to_source_end": 3,
                "body_tail": 0,
                "body": 1,
                "body_independent_tail": 2,
            }.get(config.get("highlight_mode", "keep_source_tail_only"), 2)
            self.mode_buttons[mode_index].setChecked(True)
            self._on_highlight_mode_changed(mode_index)
            resolution_mode = config.get("output_resolution_mode", "source")
            self.asr_language_combo.setCurrentIndex(max(0, self.asr_language_combo.findData(config.get("asr_language", "auto"))))
            self.resolution_source_radio.setChecked(resolution_mode == "source")
            self.resolution_preset_radio.setChecked(resolution_mode == "preset")
            self.resolution_custom_radio.setChecked(resolution_mode == "custom")
            preset = config.get("output_resolution_preset", "portrait_1080p")
            legacy_preset_map = {
                "360p": "portrait_360p",
                "540p": "portrait_540p",
                "720p": "portrait_720p",
                "1080p": "portrait_1080p",
            }
            preset = legacy_preset_map.get(preset, preset)
            preset_index = self.output_resolution_preset_combo.findData(preset)
            if preset_index < 0:
                preset_index = self.output_resolution_preset_combo.findData("portrait_1080p")
            if preset_index >= 0:
                self.output_resolution_preset_combo.setCurrentIndex(preset_index)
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

    def _current_watermark_template(self) -> dict:
        from core.watermark_template_store import WatermarkTemplateStore

        try:
            store = WatermarkTemplateStore(self.watermark_template_path)
            template = store.get_template(self.watermark_template_id) or store.active_template()
            if template:
                self.watermark_template_id = template.get("id", self.watermark_template_id)
            return template or {}
        except Exception:
            return {}

    def _refresh_watermark_preview(self, template: dict | None = None) -> None:
        template = template if template is not None else self._current_watermark_template()
        if not template:
            self.watermark_preview.clear()
            self.watermark_preview.setText("示例")
            return
        try:
            from core.watermark_preview_cache import get_preview_cache

            cache = get_preview_cache()
            cache.set_templates_path(self.watermark_template_path)
            pixmap = cache.get_template_thumbnail(template)
            if pixmap and not pixmap.isNull():
                self.watermark_preview.setPixmap(
                    pixmap.scaled(
                        self.watermark_preview.size(),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                return
        except Exception:
            pass
        self.watermark_preview.clear()
        self.watermark_preview.setText("示例")

    def _refresh_watermark_template_label(self):
        template_name = self._watermark_template_name()
        self.watermark_template_path_label.setText(f"当前模板：{template_name}")
        self.watermark_template_path_label.setToolTip(
            f"当前模板：{template_name}\n模板ID：{self.watermark_template_id}\n存储路径：{self.watermark_template_path}"
        )

        self._refresh_watermark_preview()

    def set_watermark_template(self, template_id: str = "", template_path: str = ""):
        from core.watermark_template_store import DEFAULT_TEMPLATE_ID, default_storage_path

        self.watermark_template_id = template_id or self.watermark_template_id or DEFAULT_TEMPLATE_ID
        self.watermark_template_path = template_path or self.watermark_template_path or default_storage_path()
        try:
            from core.watermark_template_store import WatermarkTemplateStore

            store = WatermarkTemplateStore(self.watermark_template_path)
            if store.get_template(self.watermark_template_id):
                store.set_active(self.watermark_template_id)
        except Exception:
            pass
        self._refresh_watermark_template_label()
        self._update_watermark_path_label(self.watermark_enabled_check.isChecked())
        self._on_value_changed()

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
        for button in self.mode_buttons:
            mode = button.property("highlightMode")
            button.setIcon(build_highlight_mode_icon(mode, is_dark=is_dark))

    def _on_highlight_mode_changed(self, index):
        hints = [
            "A：高光正文结束后保留原片片尾，并追加外部片尾。",
            "B：高光正文优先使用推荐结束点，并追加外部片尾。",
            "C：高光正文保留对应原集片尾，不使用外部片尾。",
            "D：仅保存高光正文，不追加片尾。",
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

        dialog = WatermarkTemplateDialog(self.window(), initial_template_id=self.watermark_template_id)
        dialog.templateSaved.connect(lambda template_id, path: self.set_watermark_template(template_id, path))
        dialog.templateSaved.connect(lambda *_: self.config_changed.emit())
        dialog.exec()
        self.set_watermark_template(dialog.store.active_template_id(), dialog.store.path)
        self.config_changed.emit()

    def set_user_type(self, user_type: str):
        self.user_type = user_type
        self.user_type_changed.emit(user_type)

    def validate(self) -> tuple:
        if False and not self.api_key and not is_api_key_dev_skip_enabled():
            return False, "请在顶部菜单配置 API Key"

        mode = self.get_config()["highlight_mode"]
        ending_folder = self.ending_folder_edit.text()
        requires_external = mode in {
            "keep_source_tail_append_ending",
            "trim_source_tail_append_ending",
        }
        if requires_external and not ending_folder:
            return False, "当前高光处理模式需要选择外部片尾文件夹"
        if requires_external:
            if not os.path.isdir(ending_folder):
                return False, f"外部片尾文件夹不存在: {ending_folder}"
            video_exts = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v"}
            if not any(
                os.path.isfile(os.path.join(ending_folder, name))
                and os.path.splitext(name)[1].lower() in video_exts
                for name in os.listdir(ending_folder)
            ):
                return False, f"外部片尾文件夹内没有支持的视频文件: {ending_folder}"
        if self.watermark_enabled_check.isChecked():
            template_path = self.watermark_template_path or ""
            template_id = self.watermark_template_id or ""
            if not template_path:
                return False, "已启用水印，但未选择水印模板文件"
            if not os.path.exists(template_path):
                return False, f"水印模板文件不存在: {template_path}"
            try:
                with open(template_path, "r", encoding="utf-8") as handle:
                    template_data = json.load(handle)
                templates = template_data.get("templates") or []
            except Exception as exc:
                return False, f"水印模板无法读取: {exc}"
            if template_id and not any(item.get("id") == template_id for item in templates):
                return False, f"水印模板不存在: {template_id}"
        if self.duration_max_spin.value() <= self.duration_min_spin.value():
            return False, "最长视频时长必须大于最短视频时长"
        if self._current_output_resolution_mode() == "custom":
            width = self.output_width_spin.value()
            height = self.output_height_spin.value()
            if width % 2 or height % 2:
                return False, "输出分辨率宽高必须是偶数"
            if width * 16 != height * 9 and width * 9 != height * 16:
                return False, "输出分辨率必须是 9:16 或 16:9，例如 1080x1920、1920x1080"
        return True, ""
