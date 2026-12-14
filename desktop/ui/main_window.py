"""
主窗口模块
"""

import json
import math
import os
import shutil
import sys
import threading
from concurrent.futures import Future
from pathlib import Path
import requests
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QSplitter, QMenuBar, QMenu, QStatusBar,
    QMessageBox, QFileDialog, QPushButton, QTabWidget,
    QDialog, QProgressBar,
    QSizePolicy, QFrame, QLabel
)
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, QUrl
from PyQt6.QtGui import QAction, QColor, QDesktopServices, QFont, QIcon, QPainter, QPen, QPixmap

from ui.widgets.drama_folder_widget import DramaFolderWidget
from ui.widgets.progress_panel import ProgressPanel
from ui.widgets.log_viewer import LogViewer
from ui.widgets.config_panel import ConfigPanel
from ui.dialogs.watermark_template_dialog import WatermarkTemplateDialog
from ui.dialogs.activation_dialog import ActivationDialog
from core.license_client import LicenseClient
from ui.dialogs.model_manager_dialog import ModelManagerDialog

from core.config_manager import ConfigManager, PipelineConfig, get_default_config
from core.api_job_controller import ApiJobController
from core.local_backend_controller import LocalBackendController
from core.model_manager import model_specs, model_status
from core.environment_checker import EnvironmentChecker, normalize_path
from core.update_manager import (
    available_updates,
    download_updates,
    fetch_update_feed,
    prepare_update_install,
    read_local_manifest,
    resolve_update_feed_url,
)
from ui.styles.theme_manager import ThemeManager
from ui.design_system import Spacing, FontSize, ControlSize


class MainWindow(QMainWindow):
    """主窗口"""

    def __init__(self, config_path: str = "config.json", backend_controller: LocalBackendController | None = None):
        super().__init__()
        self.config_manager = ConfigManager(config_path)
        
        self.project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if getattr(sys, 'frozen', False):
            exe_dir = os.path.dirname(os.path.abspath(sys.executable))
            self.project_root = (
                exe_dir
                if os.path.isdir(os.path.join(exe_dir, 'sidecar'))
                else getattr(sys, '_MEIPASS', exe_dir)
            )
        
        self.timeline_file = os.path.join(self.project_root, 'data', 'text.txt')
        self.pipeline_controller = None
        self.is_processing = False
        self.is_paused = False
        self.resume_from_checkpoint = False
        self._resume_requested_after_thread_exit = False
        self.current_drama_index = 0
        self.drama_folders_to_process = []
        self._api_backend_controller = backend_controller
        self._last_output_root = ""
        self._environment_check_result = None
        self._environment_check_thread = None
        self._update_busy = False
        self._update_handoff = None
        self._update_committed = False
        self.current_theme = ThemeManager.LIGHT_SAPPHIRE
        self._layout_breakpoint = None
        self._right_min_sizes = [292, 170]
        self._right_fallback_sizes = [306, 226]

        self.setup_ui()
        self.load_config()
        if self.config_manager.credentials_reset:
            QTimer.singleShot(300, self._show_api_key_reset_notice)
        # Environment probes are informational; do not block the first UI paint.
        QTimer.singleShot(0, self.check_environment)
        QTimer.singleShot(2000, lambda: self.check_for_updates(silent=True))

    def setup_ui(self):
        """初始化 UI"""
        version = "1.0.1"
        version_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'version_info.txt')
        if os.path.exists(version_file):
            try:
                with open(version_file, 'r', encoding='utf-8') as f:
                    for line in f:
                        if line.startswith('version='):
                            version = line.strip().split('=')[1]
                            break
            except Exception:
                pass
        self.app_version = version
        self.setWindowTitle(f"高光自动剪辑工具")
        self.setMinimumSize(1360, 820)
        self.resize(1680, 940)

        central_widget = QWidget()
        central_widget.setObjectName("appRoot")
        self.setCentralWidget(central_widget)

        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(*Spacing.PAGE_MARGIN)
        main_layout.setSpacing(Spacing.SM)
        self.setup_menu_bar()
        self.menuBar().hide()
        main_layout.addWidget(self._build_header(version))

        self.drama_folder_widget = DramaFolderWidget()
        self.drama_folder_widget.drop_rejected.connect(
            lambda message: QMessageBox.warning(self, "拖放文件夹失败", message)
        )
        self.drama_folder_widget.setObjectName("dramaPanel")
        self.drama_folder_widget.setMinimumSize(410, 400)

        self.config_panel = ConfigPanel()
        self.config_panel.setMinimumWidth(820)
        self.config_panel.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )

        self.progress_panel = ProgressPanel()
        self.progress_panel.setObjectName("progressPanel")
        self.progress_panel.setMinimumSize(560, 68)

        self.log_viewer = LogViewer()
        self.log_viewer.setMinimumHeight(112)

        config_frame = self._wrap_panel("任务配置", self.config_panel)
        log_frame = self._wrap_panel("运行日志", self.log_viewer)
        self._responsive_frames = {
            "config": config_frame,
            "log": log_frame,
        }

        workspace_frame = QFrame()
        workspace_frame.setObjectName("workspaceFrame")
        workspace_layout = QVBoxLayout(workspace_frame)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(Spacing.SM)

        top_splitter = QSplitter(Qt.Orientation.Horizontal)
        top_splitter.setObjectName("contentSplitter")
        top_splitter.addWidget(self.drama_folder_widget)
        top_splitter.addWidget(config_frame)
        top_splitter.setStretchFactor(0, 3)
        top_splitter.setStretchFactor(1, 7)
        top_splitter.setChildrenCollapsible(False)
        top_splitter.setCollapsible(0, False)
        top_splitter.setCollapsible(1, False)
        top_splitter.setSizes([460, 1160])
        top_splitter.splitterMoved.connect(lambda *_: self._guard_splitter(top_splitter, [420, 820], [460, 1160]))

        process_row = QFrame()
        process_row.setObjectName("processRow")
        process_layout = QHBoxLayout(process_row)
        process_layout.setContentsMargins(0, 0, 0, 0)
        process_layout.setSpacing(Spacing.SM)
        self.setup_bottom_buttons(process_layout)
        process_layout.addWidget(self.progress_panel, 1)

        workspace_layout.addWidget(top_splitter, 7)
        workspace_layout.addWidget(process_row, 0)
        workspace_layout.addWidget(log_frame, 2)

        self._layout_splitters = {"top": top_splitter}
        self._layout_default_sizes = {"top": [460, 1160]}

        main_layout.addWidget(workspace_frame, 1)

        status_bar = self.statusBar()
        status_bar.showMessage("就绪")
        status_font = QFont("Microsoft YaHei", 9)
        status_bar.setFont(status_font)
        self._update_progress = QProgressBar(self)
        self._update_progress.setMinimumWidth(220)
        status_bar.addPermanentWidget(self._update_progress)
        self._update_progress.hide()

        self.setup_connections()
        self.setStyleSheet(ThemeManager.get_prototype_light_style())
        self.log_viewer.update_theme(ThemeManager.LIGHT_SAPPHIRE)
        self.progress_panel.update_theme(ThemeManager.LIGHT_SAPPHIRE)
        self.config_panel.update_theme(False)
        QTimer.singleShot(0, lambda: self._apply_responsive_layout(force=True))

    def _build_header(self, version: str) -> QFrame:
        """构建原型图顶部栏。"""
        header = QFrame()
        header.setObjectName("appHeader")
        header.setFixedHeight(32)

        layout = QHBoxLayout(header)
        layout.setContentsMargins(Spacing.MD, 0, Spacing.MD, 0)
        layout.setSpacing(Spacing.SM)

        logo = QLabel("")
        logo.setObjectName("appLogo")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setFixedSize(16, 16)
        layout.addWidget(logo)

        title = QLabel("高光自动剪辑工具")
        title.setObjectName("appTitle")
        title_font = QFont("Microsoft YaHei", FontSize.XL, QFont.Weight.Bold)
        title_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        title_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
        title.setFont(title_font)
        
        layout.addWidget(title)

        layout.addStretch()

        api_btn = QPushButton("配置 API Key")
        api_btn.setObjectName("titleActionButton")
        api_btn.setText("许可证")
        api_btn.setIcon(self._make_header_icon("key"))
        api_btn.setIconSize(QSize(14, 14))
        api_btn.setFixedHeight(24)
        api_btn.setFont(QFont("Microsoft YaHei", FontSize.BUTTON_TEXT))
        api_btn.clicked.connect(self.on_open_activation_dialog)
        layout.addWidget(api_btn)
        model_btn = QPushButton("模型中心")
        model_btn.setObjectName("titleActionButton")
        model_btn.setIcon(self._make_header_icon("model"))
        model_btn.setIconSize(QSize(14, 14))
        model_btn.setFixedHeight(24)
        model_btn.setFont(QFont("Microsoft YaHei", FontSize.BUTTON_TEXT))
        model_btn.clicked.connect(self.on_model_manager)
        layout.addWidget(model_btn)

        settings_btn = QPushButton("设置")
        settings_btn.setObjectName("titleActionButton")
        settings_btn.setIcon(self._make_header_icon("settings"))
        settings_btn.setIconSize(QSize(14, 14))
        settings_btn.setFixedHeight(24)
        settings_btn.setFont(QFont("Microsoft YaHei", FontSize.BUTTON_TEXT))
        settings_menu = QMenu(settings_btn)
        settings_menu.addAction(self.reset_config_action)
        settings_menu.addAction(self.watermark_action)
        settings_btn.clicked.connect(lambda: self._show_header_menu(settings_btn, settings_menu))
        layout.addWidget(settings_btn)

        help_btn = QPushButton("帮助")
        help_btn.setObjectName("titleActionButton")
        help_btn.setIcon(self._make_header_icon("help"))
        help_btn.setIconSize(QSize(14, 14))
        help_btn.setFixedHeight(24)
        help_btn.setFont(QFont("Microsoft YaHei", FontSize.BUTTON_TEXT))
        help_menu = QMenu(help_btn)
        help_menu.addAction(self.check_update_action)
        help_menu.addAction(self.env_info_action)
        help_menu.addAction(self.about_action)
        help_btn.clicked.connect(lambda: self._show_header_menu(help_btn, help_menu))
        layout.addWidget(help_btn)
        return header

    def _show_header_menu(self, button: QPushButton, menu: QMenu):
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))

    def _make_header_icon(self, name: str) -> QIcon:
        pixmap = QPixmap(16, 16)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor("#2563eb")
        pen = QPen(color, 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        if name == "key":
            painter.drawEllipse(QPointF(5.0, 5.0), 2.6, 2.6)
            painter.drawLine(QPointF(7.0, 7.0), QPointF(12.4, 12.4))
            painter.drawLine(QPointF(10.0, 10.0), QPointF(12.8, 7.2))
            painter.drawLine(QPointF(11.8, 11.8), QPointF(13.8, 9.8))
        elif name == "settings":
            center = QPointF(8.0, 8.0)
            painter.drawEllipse(center, 2.7, 2.7)
            for index in range(8):
                angle = math.radians(index * 45)
                inner = QPointF(8.0 + math.cos(angle) * 5.1, 8.0 + math.sin(angle) * 5.1)
                outer = QPointF(8.0 + math.cos(angle) * 6.4, 8.0 + math.sin(angle) * 6.4)
                painter.drawLine(inner, outer)
        elif name == "help":
            painter.drawEllipse(QRectF(2.5, 2.5, 11.0, 11.0))
            font = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.drawText(QRectF(2.0, 1.4, 12.0, 12.0), Qt.AlignmentFlag.AlignCenter, "?")
        elif name == "model":
            # Two stacked layers: a compact vector “model stack” mark that stays
            # legible at 14–16 px and matches the existing outline icon family.
            painter.drawRoundedRect(QRectF(2.5, 3.0, 11.0, 3.3), 1.0, 1.0)
            painter.drawRoundedRect(QRectF(2.5, 8.0, 11.0, 3.3), 1.0, 1.0)
            painter.drawLine(QPointF(5.0, 6.3), QPointF(5.0, 8.0))
            painter.drawLine(QPointF(11.0, 6.3), QPointF(11.0, 8.0))

        painter.end()
        return QIcon(pixmap)

    def _wrap_panel(self, title: str, widget: QWidget, action_widget: QWidget = None) -> QFrame:
        """把功能组件包装成统一的工作台面板。"""
        panel = QFrame()
        panel.setObjectName("sectionFrame")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(8, 6, 8, 6)
        panel_layout.setSpacing(Spacing.SM)

        title_bar = QHBoxLayout()
        title_bar.setContentsMargins(0, 0, 0, 0)
        title_bar.setSpacing(Spacing.SM)
        title_label = QLabel(title)
        title_label.setObjectName("panelTitle")
        title_font = QFont("Microsoft YaHei", FontSize.PAGE_TITLE, QFont.Weight.Bold)
        title_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        title_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
        title_label.setFont(title_font)
        title_bar.addWidget(title_label)
        title_bar.addStretch(1)
        if action_widget is not None:
            title_bar.addWidget(action_widget)
        panel_layout.addLayout(title_bar)
        panel_layout.addWidget(widget, 1)
        return panel

    def _build_sidebar(self) -> QFrame:
        """构建左侧功能导航。"""
        sidebar = QFrame()
        sidebar.setObjectName("sideNav")
        sidebar.setFixedWidth(132)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(8, 10, 8, 10)
        layout.setSpacing(8)

        self._nav_buttons = {}
        self._add_nav_button(layout, "任务列表", "☰", lambda: self._focus_folders())
        self._add_nav_button(layout, "文件夹", "▣", self.on_select_root)
        self._add_nav_button(layout, "设置", "⚙", lambda: self._focus_section(self.config_panel, "设置"))
        self._add_nav_button(layout, "日志", "≡", lambda: self._focus_logs())
        layout.addStretch()
        self._add_nav_button(layout, "帮助", "?", self.on_about)
        return sidebar

    def _add_nav_button(self, layout: QVBoxLayout, text: str, icon: str, handler):
        button = QPushButton(f"{icon}  {text}")
        button.setObjectName("sideNavButton")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setMinimumHeight(42)
        button.clicked.connect(handler)
        layout.addWidget(button)
        self._nav_buttons[text] = button

    def _set_active_nav(self, active_text: str):
        if not hasattr(self, "_nav_buttons"):
            return
        for text, button in self._nav_buttons.items():
            button.setProperty("active", text == active_text)
            button.style().unpolish(button)
            button.style().polish(button)

    def _focus_section(self, widget: QWidget, active_text: str):
        widget.setFocus()
        self._set_active_nav(active_text)

    def _focus_folders(self):
        self.drama_folder_widget.list_widget.setFocus()
        self._set_active_nav("任务列表")

    def _focus_logs(self):
        self.log_viewer.log_text.setFocus()
        self._set_active_nav("日志")

    def _guard_splitter(self, splitter: QSplitter, minimum_sizes: list[int], fallback_sizes: list[int]):
        sizes = splitter.sizes()
        if len(sizes) != len(minimum_sizes):
            return

        if all(size >= minimum for size, minimum in zip(sizes, minimum_sizes)):
            return

        total = max(sum(sizes), sum(minimum_sizes))
        repaired = [max(size, minimum) for size, minimum in zip(sizes, minimum_sizes)]
        extra = total - sum(repaired)
        if extra > 0:
            repaired[-1] += extra
        elif extra < 0:
            repaired = fallback_sizes

        splitter.blockSignals(True)
        splitter.setSizes(repaired)
        splitter.blockSignals(False)
        self.statusBar().showMessage("已保留面板最小高度，可通过 查看 > 重置布局 恢复默认", 3000)

    def _apply_responsive_layout(self, force: bool = False):
        if not hasattr(self, "_layout_splitters"):
            return

        height = self.height()
        width = self.width()
        if height <= 840 or width <= 1360:
            breakpoint = "compact"
            right_min = [520, 120]
            right_sizes = [540, 130]
        elif height <= 980 or width <= 1600:
            breakpoint = "medium"
            right_min = [540, 130]
            right_sizes = [590, 150]
        else:
            breakpoint = "large"
            right_min = [600, 150]
            right_sizes = [660, 180]
        compact_config = False

        if not force and breakpoint == self._layout_breakpoint:
            return

        self._layout_breakpoint = breakpoint
        self._right_min_sizes = right_min
        self._right_fallback_sizes = right_sizes
        self.config_panel.set_compact_mode(compact_config)

        frames = self._responsive_frames
        frames["config"].setMinimumHeight(right_min[0])
        frames["log"].setMinimumHeight(right_min[1])

        self._layout_default_sizes["top"] = [460, 1160]
        self._layout_splitters["top"].setSizes([460, 1160])
        self.statusBar().showMessage("布局已按当前窗口尺寸适配", 1800)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._apply_responsive_layout)

    def reset_workspace_layout(self):
        if not hasattr(self, "_layout_splitters"):
            return

        for name, splitter in self._layout_splitters.items():
            splitter.setSizes(self._layout_default_sizes[name])
        self._apply_responsive_layout(force=True)
        self.statusBar().showMessage("布局已重置", 2500)

    def setup_bottom_buttons(self, layout: QVBoxLayout):
        """设置底部按钮"""
        transport = QFrame()
        transport.setObjectName("transportBar")
        transport.setMinimumWidth(500)
        transport.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn_layout = QHBoxLayout(transport)
        btn_layout.setContentsMargins(10, 6, 10, 6)
        btn_layout.setSpacing(Spacing.SM)

        btn_font = QFont("Microsoft YaHei", FontSize.BUTTON_TEXT, QFont.Weight.Bold)
        btn_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        btn_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)

        self.start_btn = QPushButton("▶ 开始处理")
        self.start_btn.setObjectName("startBtn")
        self.start_btn.setFixedHeight(30)
        self.start_btn.setFixedWidth(160)
        self.start_btn.setFont(btn_font)
        self.start_btn.clicked.connect(self.on_start)

        self.stop_btn = QPushButton("■ 停止任务")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setFixedHeight(30)
        self.stop_btn.setFixedWidth(160)
        self.stop_btn.setFont(btn_font)
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.on_stop)

        self.open_output_btn = QPushButton("打开输出目录")
        self.open_output_btn.setObjectName("openOutputBtn")
        self.open_output_btn.setFixedHeight(30)
        self.open_output_btn.setFixedWidth(160)
        self.open_output_btn.setFont(btn_font)
        self.open_output_btn.clicked.connect(self.on_open_output)

        title_label = QLabel("处理任务")
        title_label.setObjectName("processTitle")
        title_label.setFixedWidth(78)
        title_label.setFont(QFont("Microsoft YaHei", FontSize.BUTTON_TEXT, QFont.Weight.Bold))

        btn_layout.addWidget(title_label)
        btn_layout.addWidget(self.start_btn)
        btn_layout.addWidget(self.stop_btn)
        btn_layout.addWidget(self.open_output_btn)

        layout.addWidget(transport, 1)

    def setup_menu_bar(self):
        """设置菜单栏"""
        menubar = self.menuBar()

        file_menu = menubar.addMenu("文件")

        self.select_root_action = QAction("选择视频目录", self)
        self.select_root_action.setShortcut("Ctrl+R")
        self.select_root_action.triggered.connect(self.on_select_root)
        file_menu.addAction(self.select_root_action)

        file_menu.addSeparator()

        self.exit_action = QAction("退出", self)
        self.exit_action.setShortcut("Ctrl+Q")
        self.exit_action.triggered.connect(self.close)
        file_menu.addAction(self.exit_action)

        settings_menu = menubar.addMenu("设置")

        self.reset_config_action = QAction("重置配置", self)
        self.reset_config_action.triggered.connect(self.on_reset_config)
        settings_menu.addAction(self.reset_config_action)

        view_menu = menubar.addMenu("查看")

        self.reset_layout_action = QAction("重置布局", self)
        self.reset_layout_action.setShortcut("Ctrl+0")
        self.reset_layout_action.triggered.connect(self.reset_workspace_layout)
        view_menu.addAction(self.reset_layout_action)

        tools_menu = menubar.addMenu("工具")
        
        self.watermark_action = QAction("水印模板编辑器", self)
        self.watermark_action.setShortcut("Ctrl+W")
        self.watermark_action.triggered.connect(self.on_watermark_template)
        tools_menu.addAction(self.watermark_action)

        self.model_manager_action = QAction("模型中心", self)
        self.model_manager_action.setShortcut("Ctrl+M")
        self.model_manager_action.triggered.connect(self.on_model_manager)
        tools_menu.addAction(self.model_manager_action)

        help_menu = menubar.addMenu("帮助")

        self.about_action = QAction("关于", self)
        self.check_update_action = QAction("检查更新", self)
        self.check_update_action.triggered.connect(lambda: self.check_for_updates(silent=False))
        help_menu.addAction(self.check_update_action)

        self.about_action.triggered.connect(self.on_about)
        help_menu.addAction(self.about_action)

        self.env_info_action = QAction("环境信息", self)
        self.env_info_action.triggered.connect(self.on_show_env_info)
        help_menu.addAction(self.env_info_action)

    def setup_connections(self):
        """连接信号槽"""
        self.drama_folder_widget.selection_changed.connect(self.on_folder_selection_changed)
        self.drama_folder_widget.folder_loaded.connect(self.on_folder_loaded)
        self.config_panel.config_changed.connect(self.on_config_changed)

    def _refresh_optional_panels(self):
        if hasattr(self, 'statistics_panel'):
            self.statistics_panel.refresh_data()
        if hasattr(self, 'task_history'):
            self.task_history.refresh_data()

    def load_config(self):
        """加载配置"""
        config = self.config_manager.load()
        if not config.input_dir:
            config = get_default_config()
            self.config_manager.config = config

        self.config_panel.set_config({
            'api_key': config.api_key,
            'ending_folder': getattr(config, 'ending_folder', ''),
            'output_dir': getattr(config, 'output_dir', ''),
            'user_name': getattr(config, 'user_name', 'name'),
            'final_video_bitrate_kbps': getattr(config, 'final_video_bitrate_kbps', 4000),
            'duration_max': config.duration_max,
            'duration_min': config.duration_min,
            'output_number': config.output_number,
            # Keep the legacy field for old sidecars, but send an explicit
            # backend contract so an update cannot silently disable NVENC.
            'encode_mode': 0,
            'use_gpu': bool(getattr(config, 'use_gpu', True)),
            'watermark_enabled': getattr(config, 'watermark_enabled', True),
            'watermark_template_id': getattr(config, 'watermark_template_id', ''),
            'watermark_template_path': getattr(config, 'watermark_template_path', ''),
            'highlight_mode': getattr(
                config,
                'highlight_mode',
                'trim_source_tail_append_ending',
            ),
            'output_resolution_mode': getattr(config, 'output_resolution_mode', 'source'),
            'asr_language': getattr(config, 'asr_language', 'auto'),
            'output_resolution_preset': getattr(config, 'output_resolution_preset', 'portrait_720p'),
            'output_width': getattr(config, 'output_width', 0),
            'output_height': getattr(config, 'output_height', 0),
        })


        if config.input_dir and os.path.exists(config.input_dir):
            if os.path.isdir(config.input_dir):
                self.drama_folder_widget.load_drama_folders(config.input_dir)
    
    def _detect_user_type(self, api_key):
        """根据API密钥检测用户类型"""
        if api_key:
            api_client = APIClient(api_key)
            user_type = api_client.get_user_type()
            self.config_panel.set_user_type(user_type)
            if user_type == 'admin':
                self.log_viewer.set_user_mode(False)
            else:
                self.log_viewer.set_user_mode(True)
        elif is_api_key_dev_skip_enabled():
            self.config_panel.set_user_type("dev")
            self.log_viewer.set_user_mode(True)
        else:
            self.config_panel.set_user_type("unknown")

    def _show_api_key_reset_notice(self):
        QMessageBox.information(
            self,
            "需要重新填写 API 密钥",
            "为修复旧版本可能泄露管理员密钥的问题，本次更新已清除旧认证信息。\n\n"
            "请重新填写您自己的 API 密钥。保存成功后，后续启动无需重复填写。",
        )

    def save_config(self):
        """保存配置"""
        config_dict = self.config_panel.get_config()
        config_dict['input_dir'] = self.drama_folder_widget.get_root_directory()
        config_dict['timeline_file'] = self.timeline_file

        if self.config_manager.config:
            config_dict['client_id'] = self.config_manager.config.client_id
            config_dict['auth_config_version'] = self.config_manager.config.auth_config_version

        config = PipelineConfig(**config_dict)
        return self.config_manager.save(config)

    def check_environment(self):
        """检查运行环境"""
        self.log_viewer.append_log("INFO", "检查运行环境...")

        if self._environment_check_thread is not None:
            return
        self._environment_check_thread = threading.Thread(
            target=self._check_environment_worker,
            name="environment-check",
            daemon=True,
        )
        self._environment_check_thread.start()
        QTimer.singleShot(50, self._finish_environment_check)

    def _check_environment_worker(self):
        self._environment_check_result = (
            EnvironmentChecker.check(),
            EnvironmentChecker.get_system_info(),
        )

    def _finish_environment_check(self):
        if self._environment_check_result is None:
            QTimer.singleShot(50, self._finish_environment_check)
            return
        results, info = self._environment_check_result

        self.log_viewer.append_log("INFO", f"Python: {info['python_version'].split()[0]}")
        self.log_viewer.append_log("INFO", f"FFmpeg: {'已找到' if results['ffmpeg'] else '未找到'}")
        self.log_viewer.append_log("INFO", f"FFmpeg 编码器 NVENC: {'已包含' if results['nvenc'] else '缺失'}")
        self.log_viewer.append_log("INFO", f"FFmpeg 编码器 AMD AMF: {'已包含' if results['amf'] else '缺失'}")

        if 'gpu_name' in info:
            self.log_viewer.append_log("INFO", f"GPU: {info['gpu_name']}")

    def on_select_root(self):
        """选择视频目录"""
        folder = QFileDialog.getExistingDirectory(
            self,
            "选择视频目录（可包含多个剧文件夹）",
            "",
            QFileDialog.Option.ShowDirsOnly
        )
        if folder:
            self.drama_folder_widget.load_drama_folders(folder)
            self.save_config()

    def on_reset_config(self):
        """重置配置"""
        reply = QMessageBox.question(
            self,
            "确认重置",
            "确定要重置所有配置吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            config = get_default_config()
            self.config_manager.config = config
            self.config_panel.set_config({
                'duration_max': config.duration_max,
                'duration_min': config.duration_min,
                'output_number': config.output_number,
                'user_name': config.user_name,
                'final_video_bitrate_kbps': config.final_video_bitrate_kbps,
                'watermark_enabled': config.watermark_enabled,
                'watermark_template_id': config.watermark_template_id,
                'watermark_template_path': config.watermark_template_path,
                'highlight_mode': config.highlight_mode,
                'output_resolution_mode': config.output_resolution_mode,
                'asr_language': config.asr_language,
                'output_resolution_preset': config.output_resolution_preset,
                'output_width': config.output_width,
                'output_height': config.output_height,
            })
            self.log_viewer.append_log("INFO", "配置已重置")

    def on_config_changed(self):
        """配置发生变化"""
        config_dict = self.config_panel.get_config()
        self.save_config()

    def on_folder_selection_changed(self, selected_folders):
        """文件夹选择改变"""
        self.log_viewer.append_log("INFO", f"已选择 {len(selected_folders)} 个剧文件夹")

    def on_folder_loaded(self, root_dir):
        """文件夹加载完成"""
        count = len(self.drama_folder_widget.drama_folders)
        self.log_viewer.append_log("INFO", f"已加载 {count} 个剧文件夹")
        self.log_viewer.append_log("INFO", f"已加载视频目录: {root_dir}")
        self.save_config()

    def on_drama_clicked(self, task_data):
        QMessageBox.information(self, "功能已移除", "旧时间轴重算链路已移除，请使用新的本地 AI 任务流程。")
        return
        """点击任务历史中的剧名"""
        api_key = self.config_panel.api_key_edit.text()
        dialog = RecalcTimelineDialog(task_data, api_key, self)
        dialog.recalculate.connect(self.on_recalc_timeline)
        dialog.exec()

    def _load_task_result_manifest(self, task_data):
        manifest_path = (
            task_data.get("result_manifest")
            or task_data.get("result_manifest_path")
            or task_data.get("manifest_path")
            or ""
        )
        if not manifest_path:
            return None, ""
        candidates = [manifest_path]
        output_dir = task_data.get("output_dir") or task_data.get("output_path") or ""
        if output_dir and not os.path.isabs(manifest_path):
            candidates.insert(0, os.path.join(output_dir, manifest_path))
        for candidate in candidates:
            if candidate and os.path.isfile(candidate):
                try:
                    with open(candidate, "r", encoding="utf-8") as handle:
                        return json.load(handle), candidate
                except Exception as exc:
                    self.log_viewer.append_log("WARN", f"结果清单读取失败: {normalize_path(candidate)} - {exc}")
                    return None, candidate
        return None, manifest_path
    def on_recalc_timeline(self, params):
        self.log_viewer.append_log("INFO", "旧时间轴重算链路已移除，请使用新的本地 AI 任务流程。")
        return
        """重新计算时间轴并生成高光片段"""
        drama_name = params.get('drama_name', '')
        self.log_viewer.append_log("INFO", f"🔄 开始重新计算时间轴: {drama_name}")
        
        result = {}
        
        if result.get('success'):
            count = result.get('count', 0)
            self.log_viewer.append_log("SUCCESS", f"✅ 时间轴计算完成，共生成 {count} 个高光片段")
            self.log_viewer.append_log("INFO", f"📊 参数: 最短={params.get('Duration_min')}min, 最长={params.get('Duration_max')}min, 期望={params.get('Output_number')}个")
            
            start_times = result.get('final_start_time', [])
            end_times = result.get('final_end_time', [])
            
            self._removed_start_recalc_processing(params, start_times, end_times)
        else:
            error = result.get('error', '未知错误')
            self.log_viewer.append_log("ERROR", f"❌ 时间轴计算失败: {error}")
            QMessageBox.warning(self, "计算失败", f"时间轴计算失败: {error}")
    
    def _removed_start_recalc_processing(self, params, start_times, end_times):
        self.log_viewer.append_log("INFO", "旧时间轴重算链路已移除，请使用新的本地 AI 任务流程。")
        return
        """启动重新计算后的高光片段生成流程"""
        drama_name = params.get('drama_name', '')
        input_dir = params.get('input_dir', '')
        output_dir = params.get('output_dir', '')
        
        if not input_dir:
            input_dir = self.drama_folder_widget.get_root_directory()
        
        if not output_dir:
            output_dir = os.path.join(input_dir, 'output')
        
        config_dict = self.config_panel.get_config()
        config_dict['input_dir'] = input_dir
        config_dict['drama_folder'] = input_dir
        config_dict['timeline_file'] = self.timeline_file
        
        config = PipelineConfig(**config_dict)
        
        self._set_running_state("重新计算处理中...")
        self.progress_panel.reset()
        
        self.log_viewer.append_log("INFO", "=" * 60)
        self.log_viewer.append_log("INFO", f"🚀 开始生成高光片段: {drama_name}")
        self.log_viewer.append_log("INFO", f"📂 输入目录: {normalize_path(input_dir)}")
        self.log_viewer.append_log("INFO", f"📤 输出目录: {normalize_path(output_dir)}")
        self.log_viewer.append_log("INFO", "=" * 60)
        
        self.pipeline_controller = ApiJobController(config, backend=self._api_backend_controller)
        self.pipeline_controller.progress_updated.connect(self.on_progress_updated)
        self.pipeline_controller.log_message.connect(self.on_log_message)
        self.pipeline_controller.processing_finished.connect(self.on_recalc_finished)
        
        self.pipeline_controller.start()

    def on_start(self):
        """开始处理"""
        selected_folders = self._get_folders_for_new_run()
        if not selected_folders:
            return

        valid, msg = self.config_panel.validate()
        if not valid:
            QMessageBox.warning(self, "配置错误", msg)
            return

        self._cancel_current_task("开始新任务")
        if not self._confirm_missing_models():
            return
        self._resume_task_id = None

        config_dict = self.config_panel.get_config()
        config_dict['input_dir'] = self.drama_folder_widget.get_root_directory()
        config_dict['timeline_file'] = self.timeline_file

        config = PipelineConfig(**config_dict)
        self.config_manager.config = config
        self.save_config()

        self._set_running_state("处理中...")

        self.log_viewer.clear()
        self.progress_panel.reset()
        self.log_viewer.append_visible_log("INFO", "任务已启动，详细步骤将在运行日志中持续更新")

        self.drama_folders_to_process = selected_folders
        self.current_drama_index = 0
        self._batch_failed_count = 0
        self._batch_output_warnings = []
        if self._api_backend_controller is not None:
            self._api_backend_controller.stop()
        self._api_backend_controller = LocalBackendController()

        self.process_next_drama()

    def _confirm_missing_models(self) -> bool:
        status = model_status()
        missing = [spec for spec in model_specs() if not status.get(spec.model_id, False)]
        if not missing:
            return True
        lines = "\n".join(f"• {item.name}：{item.purpose}" for item in missing)
        box = QMessageBox(self)
        box.setWindowTitle("需要安装 AI 模型")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("当前任务依赖的本地模型尚未全部就绪。")
        box.setInformativeText(f"缺少：\n{lines}\n\n可以打开模型中心下载，也可以继续并使用降级分析。")
        open_button = box.addButton("打开模型中心", QMessageBox.ButtonRole.AcceptRole)
        continue_button = box.addButton("继续处理", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is open_button:
            self.on_model_manager()
            return False
        if box.clickedButton() is continue_button:
            self.log_viewer.append_visible_log("WARNING", "部分 AI 模型未安装，当前任务将使用降级分析。")
            return True
        return False

    def on_model_manager(self):
        ModelManagerDialog(self).exec()

    def _get_folders_for_new_run(self):
        """获取新任务要处理的剧文件夹"""
        selected_folders = self.drama_folder_widget.get_selected_folders()
        
        if not selected_folders:
            selected_folders = self.drama_folder_widget.get_all_folders()
        
        if not selected_folders:
            QMessageBox.warning(self, "错误", "请先选择视频目录，并确保其中包含剧文件夹")
            return []
        return selected_folders

    def _get_folders_for_resume(self):
        """继续时允许用户用当前选择覆盖剩余队列"""
        selected_folders = self.drama_folder_widget.get_selected_folders()
        if selected_folders:
            self.current_drama_index = 0
            return selected_folders

        remaining_folders = self.drama_folders_to_process[self.current_drama_index:]
        if remaining_folders:
            return remaining_folders

        return self.drama_folder_widget.get_all_folders()

    def _set_running_state(self, status_message="处理中..."):
        self.is_processing = True
        self.is_paused = False
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.stop_btn.setText("■ 停止任务")
        self.statusBar().showMessage(status_message)

    def _set_paused_state(self):
        self.is_processing = False
        self.is_paused = True
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.stop_btn.setText("▶ 继续")
        self.statusBar().showMessage("已暂停，可重新选择剧文件夹并调整参数")
        
        self._save_current_task_id()
        self._update_task_status_paused()
    
    def _save_current_task_id(self):
        """保存当前任务ID，用于继续时复用"""
        if self.pipeline_controller and hasattr(self.pipeline_controller, '_current_task_id'):
            self._resume_task_id = self.pipeline_controller._current_task_id
        else:
            self._resume_task_id = None

    def _set_idle_state(self, status_message="就绪"):
        self.is_processing = False
        self.is_paused = False
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.stop_btn.setText("■ 停止任务")
        self.statusBar().showMessage(status_message)

    def _update_task_status_paused(self):
        """更新任务状态为暂停（不是取消）"""
        if self.pipeline_controller and hasattr(self.pipeline_controller, '_current_task_id'):
            task_id = self.pipeline_controller._current_task_id
            if task_id:
                try:
                    self.pipeline_controller._api_client.update_task_status(
                        task_id=task_id,
                        status='paused',
                        stop_reason="任务已暂停，等待继续"
                    )
                except Exception as e:
                    pass

    def _cancel_current_task(self, reason: str = "用户取消"):
        """取消当前任务，避免数据库资源浪费"""
        if self.pipeline_controller and hasattr(self.pipeline_controller, '_current_task_id'):
            task_id = self.pipeline_controller._current_task_id
            if task_id:
                try:
                    self.pipeline_controller._api_client.update_task_status(
                        task_id=task_id,
                        status='cancelled',
                        stop_reason=f"任务已取消: {reason}"
                    )
                    self.log_viewer.append_log("INFO", f"📋 已取消任务: {task_id}")
                except Exception as e:
                    self.log_viewer.append_log("WARN", f"⚠️ 取消任务失败: {e}")

    def on_resume(self):
        """继续处理"""
        if not self.is_paused:
            return

        valid, msg = self.config_panel.validate()
        if not valid:
            QMessageBox.warning(self, "配置错误", msg)
            return

        folders_to_resume = self._get_folders_for_resume()
        if not folders_to_resume:
            QMessageBox.warning(self, "错误", "没有可继续处理的剧文件夹")
            return

        config_dict = self.config_panel.get_config()
        config_dict['input_dir'] = self.drama_folder_widget.get_root_directory()
        config_dict['timeline_file'] = self.timeline_file
        self.config_manager.config = PipelineConfig(**config_dict)
        self.save_config()

        self.drama_folders_to_process = folders_to_resume
        self.resume_from_checkpoint = True
        self._batch_failed_count = 0
        self._batch_output_warnings = []
        if self.current_drama_index >= len(self.drama_folders_to_process):
            self.current_drama_index = 0

        self.log_viewer.append_log("INFO", "▶ 继续处理，已应用当前选择和参数")
        self._set_running_state("继续处理中...")
        if self.pipeline_controller and self.pipeline_controller.isRunning():
            self._resume_requested_after_thread_exit = True
            self.log_viewer.append_log("INFO", "正在等待上一个处理线程安全退出...")
            return
        self.process_next_drama()

    def process_next_drama(self):
        """处理下一个剧文件夹"""
        if self.current_drama_index >= len(self.drama_folders_to_process):
            self.on_all_dramas_completed()
            return

        current_folder = self.drama_folders_to_process[self.current_drama_index]
        drama_name = os.path.basename(current_folder)

        root_dir = self.drama_folder_widget.get_root_directory()

        self.log_viewer.append_log("INFO", "=" * 60)
        self.log_viewer.append_log("INFO", f"📺 开始处理: {drama_name}")
        self.log_viewer.append_log("INFO", f"📂 文件夹: {normalize_path(current_folder)}")
        self.log_viewer.append_log("INFO", f"📊 进度: {self.current_drama_index + 1}/{len(self.drama_folders_to_process)}")
        self.log_viewer.append_log("INFO", "=" * 60)

        config_dict = self.config_panel.get_config()
        config_dict['input_dir'] = root_dir
        config_dict['drama_folder'] = current_folder
        config_dict['timeline_file'] = self.timeline_file
        config_dict['resume'] = self.resume_from_checkpoint

        config = PipelineConfig(**config_dict)
        self.resume_from_checkpoint = False

        if self._api_backend_controller is None:
            self._api_backend_controller = LocalBackendController()

        controller = ApiJobController(config, backend=self._api_backend_controller)
        self.pipeline_controller = controller
        
        if hasattr(self, '_resume_task_id') and self._resume_task_id:
            controller._resume_task_id = self._resume_task_id
            self.log_viewer.append_log("INFO", f"🔄 继续原任务: {self._resume_task_id}")
        
        controller.progress_updated.connect(self.on_progress_updated)
        controller.log_message.connect(self.on_log_message)
        controller.output_root_updated.connect(self.on_output_root_updated)
        controller.result_details_ready.connect(self.on_result_details_ready)
        controller.processing_finished.connect(
            lambda success, message, active=controller: self.on_drama_finished(
                active, success, message
            )
        )
        controller.finished.connect(
            lambda active=controller: self.on_pipeline_thread_finished(active)
        )
        controller.start()

    def on_drama_finished(
        self,
        controller: ApiJobController,
        success: bool,
        message: str,
    ):
        """单个剧处理完成"""
        was_stopped = bool(controller._stop_flag)
        controller._continue_batch_after_exit = False

        if was_stopped and self.is_paused:
            self.log_viewer.append_log("INFO", "⏸️ 当前处理已暂停，等待继续")
            return

        if success:
            self.log_viewer.append_log("SUCCESS", message)
            self.current_drama_index += 1
        else:
            self._batch_failed_count = getattr(self, '_batch_failed_count', 0) + 1
            self.log_viewer.append_log("ERROR", f"❌ {message}")
            self.current_drama_index += 1

        controller._continue_batch_after_exit = self.is_processing and not was_stopped
    def on_pipeline_thread_finished(self, controller: ApiJobController):
        """在线程真正退出后释放控制器并决定是否启动下一集。"""
        should_continue = bool(
            getattr(controller, "_continue_batch_after_exit", False)
        )
        resume_requested = self._resume_requested_after_thread_exit
        self._resume_requested_after_thread_exit = False

        if self.pipeline_controller is controller:
            self.pipeline_controller = None
        controller.deleteLater()
        if resume_requested or should_continue:
            QTimer.singleShot(0, self.process_next_drama)

    def on_recalc_finished(self, success: bool, message: str):
        """重新计算流程完成"""
        if self.pipeline_controller and self.pipeline_controller._stop_flag and self.is_paused:
            self.log_viewer.append_log("INFO", "⏸️ 重新计算处理已暂停，等待继续")
            return

        if success:
            self.log_viewer.append_log("SUCCESS", message)
            self._set_idle_state("重新计算完成")
            self.progress_panel.set_completed()
        else:
            self.log_viewer.append_log("ERROR", message)
            self._set_idle_state("重新计算失败")

        self._refresh_optional_panels()

    def on_all_dramas_completed(self):
        """所有剧处理完成"""
        if self._api_backend_controller is not None:
            self._api_backend_controller.stop()
            self._api_backend_controller = None

        failed_count = getattr(self, '_batch_failed_count', 0)
        if failed_count:
            self._set_idle_state("处理结束，有失败")
            total = len(self.drama_folders_to_process)
            success_count = max(0, total - failed_count)
            message = f"❌ 处理结束：成功 {success_count} 个，失败 {failed_count} 个。请查看运行日志中的 error_detail。"
            self.progress_panel.set_overall_progress(total, total, 99, 0, 0, message)
            self.log_viewer.append_log("ERROR", message)
            self._refresh_optional_panels()
            QMessageBox.warning(self, "处理结束，有失败", message)
            return

        self._set_idle_state("处理完成")

        self.progress_panel.set_completed()

        total = len(self.drama_folders_to_process)
        self.log_viewer.append_log("INFO", "=" * 60)
        self.log_viewer.append_log("SUCCESS", f"🎉 🎉 所有剧处理完成！共 {total} 个")
        self.log_viewer.append_log("INFO", "=" * 60)

        self._refresh_optional_panels()

        output_warnings = getattr(self, "_batch_output_warnings", [])
        if output_warnings:
            warning_lines = []
            for item in output_warnings[:10]:
                warning_lines.append(
                    f"• {item.get('video_stem') or '当前剧'}：设置 {item.get('planned', 0)} 个，"
                    f"实际 {item.get('rendered', 0)} 个，少 {item.get('shortfall', 0)} 个。"
                    f"{item.get('reason') or ''}"
                )
            if len(output_warnings) > 10:
                warning_lines.append(f"• 另有 {len(output_warnings) - 10} 个产出不足提示，请查看运行日志。")
            message = (
                f"已完成 {total} 个剧文件夹的处理，但部分剧未达到设置的准确输出数量。\n\n"
                + "\n".join(warning_lines)
                + "\n\n已有视频均已正常保留。是否打开输出目录？"
            )
            reply = QMessageBox.warning(
                self,
                "处理完成（产出数量不足）",
                message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
        else:
            reply = QMessageBox.information(
                self,
                "处理完成",
                f"已完成 {total} 个剧文件夹的处理！\n\n是否打开输出目录？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
        if reply == QMessageBox.StandardButton.Yes:
            self.on_open_output()

    def on_stop(self):
        """暂停当前处理，保留继续入口"""
        if self.is_paused:
            self.on_resume()
            return

        if self.pipeline_controller and self.is_processing:
            reply = QMessageBox.question(
                self,
                "确认暂停",
                "确定要暂停当前处理吗？\n\n暂停会停止当前正在处理的剧，之后可重新选择剧文件夹并调整参数，再点击继续。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.log_viewer.append_log("INFO", "⏸️ 正在暂停当前处理...")
                self.pipeline_controller.stop()
                self._set_paused_state()

    def _legacy_on_open_output(self):
        """打开输出目录"""
        root_dir = self.drama_folder_widget.get_root_directory()
        if not root_dir:
            return

        output_dir = os.path.join(root_dir, "高光视频")
        if os.path.exists(output_dir):
            self._open_local_path(output_dir)
        else:
            output_dir = os.path.join(root_dir, "highlight_output")
            if os.path.exists(output_dir):
                self._open_local_path(output_dir)
            else:
                QMessageBox.information(self, "提示", "输出目录不存在")

    def on_open_output(self):
        candidates = []
        configured_output = ""
        try:
            config_dict = self.config_panel.get_config()
            configured_output = config_dict.get("output_dir") or ""
            if configured_output:
                # The user-selected directory is the authoritative target.
                # Do not let a previous task's output subdirectory win.
                candidates.append(configured_output)
                latest = self._find_latest_output_child(configured_output)
                if latest and latest != configured_output:
                    candidates.append(latest)
        except Exception:
            pass

        if self._last_output_root:
            candidates.append(self._last_output_root)

        root_dir = self.drama_folder_widget.get_root_directory()
        if root_dir:
            default_roots = [
                os.path.join(root_dir, "LocalHighlightStudio_Output"),
                os.path.join(os.path.dirname(root_dir), "LocalHighlightStudio_Output"),
            ]
            for default_root in default_roots:
                latest = self._find_latest_output_child(default_root)
                if latest:
                    candidates.append(latest)
                candidates.append(default_root)
            candidates.extend([
                os.path.join(root_dir, "高光视频"),
                os.path.join(root_dir, "highlight_output"),
            ])

        for output_dir in candidates:
            if output_dir and os.path.exists(output_dir):
                self._open_local_path(output_dir)
                return

        QMessageBox.information(self, "提示", "输出目录不存在")

    def _open_local_path(self, path: str) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(path)))

    def on_output_root_updated(self, output_root: str):
        if output_root:
            self._last_output_root = output_root

    def on_result_details_ready(self, payload: dict):
        if not payload:
            return
        output_root = payload.get("output_root") or ""
        if output_root:
            self._last_output_root = output_root
        shortfall = int(payload.get("shortfall") or 0)
        if shortfall:
            warnings = payload.get("output_warnings") or []
            first_warning = warnings[0] if warnings else {}
            entry = {
                "job_id": payload.get("job_id") or "",
                "video_stem": first_warning.get("drama_name") or "当前剧",
                "planned": int(payload.get("planned") or 0),
                "rendered": int(payload.get("rendered") or 0),
                "shortfall": shortfall,
                "reason": first_warning.get("reason") or first_warning.get("message") or "",
            }
            batch_warnings = getattr(self, "_batch_output_warnings", [])
            if not any(item.get("job_id") == entry["job_id"] for item in batch_warnings):
                batch_warnings.append(entry)
            self._batch_output_warnings = batch_warnings
        self._append_result_details_to_log(payload)

    def _append_result_details_to_log(self, payload: dict):
        log = self.log_viewer.append_visible_log
        status_map = {
            "done": "完成",
            "partial": "部分完成",
            "failed": "失败",
            "cancelled": "已取消",
            "running": "处理中",
        }
        status = str(payload.get("status") or "").lower()
        status_text = status_map.get(status, status or "完成")
        planned = int(payload.get("planned") or 0)
        rendered = int(payload.get("rendered") or 0)
        failed = int(payload.get("failed") or 0)
        shortfall = int(payload.get("shortfall") or max(planned - rendered, 0))
        clips = payload.get("clips") or []
        clip_total = len(clips) or rendered or 0
        watermark = int(payload.get("watermark_applied") or 0)
        source_tail = int(payload.get("source_tail_applied") or 0)
        external_tail = int(payload.get("external_ending_applied") or 0)
        output_root = payload.get("output_root") or ""

        log("INFO", "-" * 60)
        log(
            "SUCCESS" if failed == 0 and shortfall == 0 and status in {"done", ""} else "WARN",
            f"任务结果：{status_text}，设置 {planned} 个，实际产出 {rendered or clip_total} 个，缺少 {shortfall} 个，失败 {failed} 个",
        )
        log(
            "INFO",
            f"后处理：水印 {watermark}/{clip_total}，原片片尾 {source_tail}/{clip_total}，外部片尾 {external_tail}/{clip_total}",
        )

        if output_root:
            log("INFO", f"输出目录：{normalize_path(output_root)}")
        summary_path = payload.get("summary_path") or ""
        if summary_path:
            log("INFO", f"结果清单：{normalize_path(summary_path)}")

        for warning in payload.get("output_warnings") or []:
            message = warning.get("message") or warning.get("reason") or ""
            if message:
                log("WARN", f"产出数量提示：{message}")

        failures = payload.get("clip_failures") or []
        if failures:
            log("WARN", f"失败片段：{len(failures)} 个")
            for index, failure in enumerate(failures[:10], 1):
                code = failure.get("error_code") or "clip_failed"
                error = failure.get("error") or failure.get("error_detail") or ""
                clip_name = failure.get("clip_name") or failure.get("output_name") or failure.get("video_stem") or f"片段 {index}"
                log("WARN", f"{index}. {clip_name}：{code} {error}".strip())
            if len(failures) > 10:
                log("WARN", f"还有 {len(failures) - 10} 个失败片段未展开，请查看结果清单")
        elif clip_total:
            log("INFO", "失败片段：无")

        for index, clip in enumerate(clips[:20], 1):
            output_path = clip.get("output_path") or clip.get("path") or clip.get("file_path") or ""
            title = clip.get("narrative_title") or clip.get("title") or os.path.basename(output_path) or f"片段 {index}"
            watermark_status = clip.get("watermark_status") or "-"
            source_tail_status = clip.get("source_tail_status") or "-"
            external_status = clip.get("external_ending_status") or "-"
            log(
                "INFO",
                f"{index}. {title}｜水印 {watermark_status}｜原片片尾 {source_tail_status}｜外部片尾 {external_status}",
            )
        if len(clips) > 20:
            log("INFO", f"还有 {len(clips) - 20} 个片段未展开，请查看结果清单")
        log("INFO", "-" * 60)

    def _find_latest_output_child(self, output_root: str) -> str:
        if not output_root or not os.path.isdir(output_root):
            return ""
        try:
            children = [
                os.path.join(output_root, name)
                for name in os.listdir(output_root)
                if os.path.isdir(os.path.join(output_root, name))
            ]
            if not children:
                return output_root
            return max(children, key=lambda path: os.path.getmtime(path))
        except Exception:
            return ""

    def on_progress_updated(self, step: int, step_percent: int, overall_percent: int, description: str):
        """进度更新"""
        total_dramas = len(self.drama_folders_to_process)
        current_drama = self.current_drama_index

        is_final_complete = bool(
            description and (
                '[COMPLETE]' in description
                or '部分完成' in description
                or '所有剧处理完成' in description
                or '任务已完成' in description
                or (('🎉' in description or '🎊' in description) and '处理完成' in description)
            )
        )

        if is_final_complete:
            final_overall_percent = 100
        elif total_dramas > 1:
            per_drama_weight = 100.0 / total_dramas
            drama_base = current_drama * per_drama_weight
            drama_progress = (overall_percent / 100.0) * per_drama_weight
            final_overall_percent = int(drama_base + drama_progress)
        else:
            final_overall_percent = overall_percent

        self.progress_panel.set_overall_progress(
            current_drama + 1,
            total_dramas,
            final_overall_percent,
            step,
            step_percent,
            description
        )

    def on_log_message(self, level: str, message: str):
        """日志消息"""
        self.log_viewer.append_log(level, message)

    def on_finished(self, success: bool, message: str):
        """处理完成（旧方法，保持兼容性）"""
        # 任务完成后自动刷新任务历史
        self._refresh_optional_panels()

    def on_video_selection_changed(self, selected_files):
        """视频选择改变（旧方法，保持兼容性）"""
        pass

    def on_toggle_theme(self, theme: str):
        """切换主题"""
        self.current_theme = ThemeManager.LIGHT_SAPPHIRE
        self.setStyleSheet(ThemeManager.get_prototype_light_style())
        self.log_viewer.update_theme(ThemeManager.LIGHT_SAPPHIRE)
        self.progress_panel.update_theme(ThemeManager.LIGHT_SAPPHIRE)
        self.config_panel.update_theme(False)
        if hasattr(self, 'statistics_panel'):
            self.statistics_panel.update_theme(False)
        if hasattr(self, 'task_history'):
            self.task_history.update_theme(False)

    def check_for_updates(self, *, silent: bool = False):
        if self._update_busy:
            if not silent:
                self.statusBar().showMessage("更新流程进行中，请稍候", 3000)
            return
        if self._update_has_active_job():
            if not silent:
                QMessageBox.warning(self, "暂时无法更新", "请等待当前处理任务结束后再检查更新。")
            return

        self._set_update_busy(True)
        install_dir = Path(self.project_root)

        def worker():
            feed_url = resolve_update_feed_url(install_dir)
            if feed_url:
                local = read_local_manifest(install_dir)
                feed = fetch_update_feed(feed_url)
                return feed_url, available_updates(local, feed)
            return "", []

        def finish(result):
            self.statusBar().clearMessage()
            try:
                feed_url, updates = result.result()
            except Exception as exc:
                self._set_update_busy(False)
                self.log_viewer.append_log("WARN", f"检查更新失败：{exc}")
                if not silent:
                    QMessageBox.warning(self, "检查更新失败", str(exc))
                return
            if not updates:
                self._set_update_busy(False)
                if not silent:
                    message = (
                        f"当前已是最新版本 {self.app_version}。" if feed_url
                        else "当前版本尚未配置更新服务器。"
                    )
                    QMessageBox.information(self, "检查更新", message)
                return
            self._offer_update_download(feed_url, updates)

        if not silent:
            self.statusBar().showMessage("正在检查更新…")
        self._run_update_worker("update-check", worker, finish)

    def _offer_update_download(self, feed_url, updates):
        total_mb = sum(item.bytes for item in updates) / (1024 * 1024)
        details = "\n".join(f"• {item.component}: {item.from_version or '当前版本'} → {item.version}" for item in updates)
        reply = QMessageBox.question(
            self,
            "发现新版本",
            f"发现以下组件更新（约 {total_mb:.1f} MB）：\n\n{details}\n\n"
            "是否在后台下载？下载校验完成后可选择何时重启安装。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._download_component_updates(feed_url, updates)
        else:
            self._set_update_busy(False)

    def _set_update_busy(self, busy: bool):
        self._update_busy = busy
        self.check_update_action.setEnabled(not busy)

    def _run_update_worker(self, name, work, finish, refresh=None):
        result = Future()

        def run():
            try:
                result.set_result(work())
            except Exception as exc:
                result.set_exception(exc)

        def poll():
            if result.done():
                finish(result)
            else:
                if refresh is not None:
                    refresh()
                QTimer.singleShot(100, poll)

        try:
            threading.Thread(target=run, name=name, daemon=True).start()
        except RuntimeError as exc:
            result.set_exception(exc)
        QTimer.singleShot(100, poll)

    def _download_component_updates(self, feed_url, updates):
        total_bytes = sum(item.bytes for item in updates)
        received = 0
        self._update_progress.setRange(0, 100)
        self._update_progress.setValue(0)
        self._update_progress.setFormat("下载更新 %p%")
        self._update_progress.show()
        self.log_viewer.append_log("INFO", "开始后台下载增量更新")

        def report(byte_count):
            nonlocal received
            received = byte_count

        def refresh():
            self._update_progress.setValue(min(99, received * 100 // max(1, total_bytes)))

        def finish(result):
            self._update_progress.hide()
            try:
                packages = result.result()
            except Exception as exc:
                self._update_failed("更新下载失败", exc)
                return
            self._confirm_update_install(packages)

        self._run_update_worker("update-download", lambda: download_updates(
            feed_url, updates, progress=report,
        ), finish, refresh)

    def _update_has_active_job(self) -> bool:
        return self.is_processing or (
            self.pipeline_controller is not None and self.pipeline_controller.isRunning()
        )

    def _confirm_update_install(self, packages):
        self.log_viewer.append_log("INFO", "增量更新已下载并通过校验")
        if self._update_has_active_job():
            self._set_update_busy(False)
            QMessageBox.information(self, "更新已下载", "请在当前任务结束后再次检查更新并安装。")
            return
        reply = QMessageBox.question(
            self, "重启并安装更新",
            "增量包已下载并通过校验。是否现在重启并安装？\n"
            "选择「否」可继续使用，稍后再次检查更新时会复用已下载的包。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            self._set_update_busy(False)
            return
        try:
            self._update_handoff = prepare_update_install(Path(self.project_root), packages)
        except Exception as exc:
            self._update_failed("无法准备安装更新", exc)
            return
        self.statusBar().showMessage("正在验证更新组件和安装目录…")
        QTimer.singleShot(100, self._finish_update_install)

    def _finish_update_install(self):
        if self._update_handoff is None:
            return
        handoff, process = self._update_handoff
        exit_code = process.poll()
        if exit_code is not None:
            self._update_handoff = None
            try:
                error = (handoff / "error.txt").read_text(encoding="utf-8")
            except OSError:
                error = f"更新程序提前退出（退出码 {exit_code}）。"
            shutil.rmtree(handoff, ignore_errors=True)
            self._update_failed("无法准备安装更新", error)
            return
        if not (handoff / "ready").is_file():
            QTimer.singleShot(100, self._finish_update_install)
            return
        if self._update_has_active_job():
            self._cancel_update_install()
            self._set_update_busy(False)
            self.statusBar().showMessage("更新已下载，请在当前任务完成后再次检查更新并安装。", 10000)
            return
        try:
            if not self.save_config():
                raise OSError("无法保存当前设置，请检查配置文件的写入权限。")
            if self._api_backend_controller is not None:
                self._api_backend_controller.stop()
            (handoff / "proceed").touch(exist_ok=False)
        except Exception as exc:
            self._cancel_update_install()
            self._update_failed("无法重启安装更新", exc)
            return
        self._update_handoff = None
        self._update_committed = True
        self.statusBar().showMessage("正在退出并安装，完成后将自动重启…")
        QApplication.instance().quit()

    def _cancel_update_install(self):
        if self._update_handoff is not None:
            handoff, _ = self._update_handoff
            self._update_handoff = None
            try:
                (handoff / "cancel").touch()
            except OSError as exc:
                self.log_viewer.append_log("WARN", f"无法通知更新程序取消：{exc}")

    def _update_failed(self, title, error):
        self._set_update_busy(False)
        self.statusBar().clearMessage()
        self.log_viewer.append_log("ERROR", f"{title}：{error}")
        QMessageBox.critical(self, title, str(error))

    def on_about(self):
        """关于"""
        version = getattr(self, "app_version", "1.0.1")
        
        QMessageBox.about(
            self,
            "关于",
            f"高光视频处理工具 v{version}\n\n"
            "基于 PyQt6 + FFmpeg + CUDA 的高光视频自动剪辑工具\n\n"
            "功能:\n"
            "• 批量处理多个剧文件夹\n"
            "• 大模型 API 视觉理解\n"
            "• 自动时间轴提取\n"
            "• 视频拼接与水印\n"
            "• GPU 加速编码"
        )   

    def on_show_env_info(self):
        """显示环境信息"""
        results = EnvironmentChecker.check()
        info = EnvironmentChecker.get_system_info()

        msg = f"""环境信息:

Python: {info['python_version'].split()[0]}
平台: {info['platform']}

FFmpeg: {'已安装' if results['ffmpeg'] else '未安装'}
路径: {results.get('ffmpeg_path') or 'N/A'}
FFmpeg 编码器 NVENC: {'已包含' if results['nvenc'] else '缺失'}
FFmpeg 编码器 AMD AMF: {'已包含' if results['amf'] else '缺失'}
CUDA: {'可用' if results['cuda'] else '不可用'}

GPU: {info.get('gpu_name', 'N/A')}
显存: {info.get('gpu_memory', 'N/A')}
"""
        QMessageBox.information(self, "环境信息", msg)

    def on_refresh_stats(self):
        """刷新统计"""
        self._refresh_optional_panels()
        self.log_viewer.append_log("INFO", "已刷新统计数据")

    def on_refresh_history(self):
        """刷新任务历史"""
        self._refresh_optional_panels()
        self.log_viewer.append_log("INFO", "已刷新任务历史")

    def on_watermark_template(self):
        """打开水印模板编辑器"""
        from PyQt6.QtWidgets import QApplication

        original_style = QApplication.instance().styleSheet()
        QApplication.instance().setStyleSheet("")
        try:
            dialog = WatermarkTemplateDialog(
                self,
                initial_template_id=getattr(self.config_panel, "watermark_template_id", ""),
            )
            dialog.templateSaved.connect(lambda template_id, path: self.config_panel.set_watermark_template(template_id, path))
            dialog.templateSaved.connect(lambda *_: self.save_config())
            dialog.exec()
            self.config_panel.set_watermark_template(dialog.store.active_template_id(), dialog.store.path)
            self.save_config()
        finally:
            QApplication.instance().setStyleSheet(original_style)

    def on_open_activation_dialog(self):
        """Open current license status and replacement flow."""
        try:
            backend = self._api_backend_controller or LocalBackendController()
            self._api_backend_controller = backend
            base_url = backend.ensure_running()
            dialog = ActivationDialog(self, LicenseClient(base_url))
            dialog.exec()
        except Exception as exc:
            QMessageBox.critical(self, "激活失败", str(exc))

    def on_open_api_key_dialog(self):
        """打开 API Key 配置对话框"""
        config = self.config_panel.get_config()
        api_key = config.get('api_key', '')
        dialog = ApiKeyDialog(self, api_key)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_api_key = dialog.get_api_key()
            self.config_panel.api_key = new_api_key
            self._detect_user_type(new_api_key)
            self.save_config()
            self.statusBar().showMessage("API Key 已保存", 2000)

    def closeEvent(self, event):
        """关闭事件"""
        if self._update_committed:
            event.accept()
            return
        if self.is_processing:
            reply = QMessageBox.question(
                self,
                "确认退出",
                "正在处理中，确定要退出吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if reply == QMessageBox.StandardButton.No:
                event.ignore()
                return

            if self.pipeline_controller:
                self.pipeline_controller.stop()
                self.pipeline_controller.quit()
                if not self.pipeline_controller.wait(10000):
                    self.pipeline_controller.terminate()
                    self.pipeline_controller.wait(2000)

        if hasattr(self, 'statistics_panel'):
            self.statistics_panel.cleanup()
        if hasattr(self, 'task_history'):
            self.task_history.cleanup()
        self._cancel_update_install()
        if self._api_backend_controller is not None:
            self._api_backend_controller.stop()
            self._api_backend_controller = None
        self.save_config()
        event.accept()
