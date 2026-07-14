"""
剧文件夹列表组件
"""

import os
from typing import List
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QListWidget, QPushButton, QLabel, QFileDialog,
    QListWidgetItem, QSizePolicy
)
from PyQt6.QtCore import pyqtSignal, Qt, QFileSystemWatcher, QTimer, QEvent
from PyQt6.QtGui import QFont


class DramaFolderWidget(QWidget):
    """剧文件夹列表管理组件"""

    selection_changed = pyqtSignal(list)
    folder_loaded = pyqtSignal(str)
    drop_rejected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.drama_folders: List[str] = []
        self.root_dir = ""
        self._fs_watcher = QFileSystemWatcher()
        self._debounce_timer = QTimer()
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.timeout.connect(self._on_debounce_timeout)
        self.setup_ui()
        self.setAcceptDrops(True)
        for child in self.findChildren(QWidget):
            child.installEventFilter(self)

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(5)

        # 创建字体
        font = QFont("Microsoft YaHei", 9)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)

        # 标题行
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        self.title_label = QLabel("剧文件夹列表")
        self.title_label.setObjectName("titleLabel")
        self.title_label.setFont(font)
        self.count_label = QLabel("0 个文件夹")
        self.count_label.setObjectName("countLabel")
        self.count_label.setFont(font)
        header_layout.addWidget(self.title_label)
        header_layout.addStretch()
        header_layout.addWidget(self.count_label, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addLayout(header_layout)

        # 用户看到的是视频目录；root_dir 仅作为内部变量保留。
        self.root_dir_label = QLabel("未选择视频目录")
        self.root_dir_label.setObjectName("subtitleLabel")
        self.root_dir_label.setFont(font)
        layout.addWidget(self.root_dir_label)

        # 文件夹列表
        self.list_widget = QListWidget()
        self.list_widget.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
        self.list_widget.setAcceptDrops(False)
        self.list_widget.itemSelectionChanged.connect(self._on_selection_changed)
        self.list_widget.setFont(font)

        # 按钮行
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(5)

        self.select_root_btn = QPushButton("选择视频目录")
        self.select_root_btn.setObjectName("dramaRootBtn")
        self.select_root_btn.setFont(font)
        self.select_root_btn.setMinimumHeight(28)
        self.select_root_btn.clicked.connect(self.on_select_root)

        self.select_all_btn = QPushButton("全选")
        self.select_all_btn.setObjectName("dramaSelectBtn")
        self.select_all_btn.setFont(font)
        self.select_all_btn.setMinimumHeight(28)
        self.select_all_btn.clicked.connect(self.on_select_all)

        self.deselect_all_btn = QPushButton("取消全选")
        self.deselect_all_btn.setObjectName("dramaSelectBtn")
        self.deselect_all_btn.setFont(font)
        self.deselect_all_btn.setMinimumHeight(28)
        self.deselect_all_btn.clicked.connect(self.on_deselect_all)

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setObjectName("dramaSelectBtn")
        self.refresh_btn.setFont(font)
        self.refresh_btn.setMinimumHeight(28)
        self.refresh_btn.clicked.connect(self.on_refresh)

        btn_layout.addWidget(self.select_root_btn)
        btn_layout.addWidget(self.select_all_btn)
        btn_layout.addWidget(self.deselect_all_btn)
        btn_layout.addWidget(self.refresh_btn)
        btn_layout.addStretch()
        layout.addLayout(btn_layout)
        layout.addWidget(self.list_widget, 1)

    def on_select_root(self):
        folder = QFileDialog.getExistingDirectory(
            self, "选择视频目录（可包含多个剧文件夹）", "",
            QFileDialog.Option.ShowDirsOnly
        )
        if folder:
            self.load_drama_folders(folder)

    def load_drama_folders(self, root_path: str):
        root_path = os.path.abspath(os.path.expanduser(str(root_path or "")))
        if not os.path.isdir(root_path):
            self.drop_rejected.emit(f"文件夹不存在：{root_path}")
            return
        self.root_dir = root_path
        self.drama_folders.clear()
        self.list_widget.clear()
        self.root_dir_label.setText(f"当前目录: {root_path}")

        video_exts = ('.mp4', '.mov', '.avi', '.mkv', '.flv', '.ts', '.m4v', '.webm')
        skip_folders = {'System Volume Information', 'RECYCLE.BIN', '$RECYCLE.BIN', 'Windows', 'Program Files', 'Program Files (x86)', 'ProgramData', 'MSOCache'}
        
        for item in os.listdir(root_path):
            item_path = os.path.join(root_path, item)
            if not os.path.isdir(item_path):
                continue
            if item.startswith('.') or item in skip_folders or item == 'highlight_output' or item == '高光视频':
                continue
            try:
                has_video = any(
                    f.lower().endswith(video_exts) and '.1.' not in f
                    for f in os.listdir(item_path)
                )
            except PermissionError:
                continue
            if has_video:
                self.drama_folders.append(item_path)

        self.drama_folders.sort(key=self._natural_sort_key)
        for folder in self.drama_folders:
            name = os.path.basename(folder)
            count = self._count_videos(folder)
            item = QListWidgetItem(f"{name}\n共 {count} 集")
            item.setToolTip(folder)
            item.setData(Qt.ItemDataRole.UserRole, folder)
            self.list_widget.addItem(item)

        self.count_label.setText(f"{len(self.drama_folders)} 个剧文件夹")
        
        self._enable_file_watcher(root_path)
        self.folder_loaded.emit(root_path)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            if event.mimeData().hasUrls():
                if event.type() == event.Type.Drop:
                    self._handle_drop(event.mimeData().urls())
                event.acceptProposedAction()
            else:
                event.ignore()
            return True
        return super().eventFilter(watched, event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            self._handle_drop(event.mimeData().urls())
            event.acceptProposedAction()
        else:
            event.ignore()

    def _handle_drop(self, urls):
        paths = []
        for url in urls:
            if not url.isLocalFile():
                continue
            path = os.path.abspath(url.toLocalFile())
            if os.path.isdir(path):
                paths.append(path)
        paths = list(dict.fromkeys(paths))
        if not paths:
            self.drop_rejected.emit("请拖入本地文件夹")
            return

        video_exts = ('.mp4', '.mov', '.avi', '.mkv', '.flv', '.ts', '.m4v', '.webm')

        def is_drama_folder(path):
            try:
                return any(
                    name.lower().endswith(video_exts) and '.1.' not in name
                    for name in os.listdir(path)
                )
            except OSError:
                return False

        # A dropped drama folder is represented by its parent root so the
        # existing list and selection model remain consistent.
        if all(is_drama_folder(path) for path in paths):
            root = os.path.dirname(paths[0]) if len(paths) == 1 else os.path.commonpath(paths)
            if root in paths:
                root = os.path.dirname(root)
            selected_paths = paths
        elif len(paths) == 1:
            root = paths[0]
            selected_paths = []
        else:
            self.drop_rejected.emit("请拖入剧文件夹，或拖入包含多个剧文件夹的目录")
            return

        self.load_drama_folders(root)
        if selected_paths:
            wanted = {os.path.normcase(os.path.abspath(path)) for path in selected_paths}
            self.list_widget.clearSelection()
            for index in range(self.list_widget.count()):
                item = self.list_widget.item(index)
                folder = item.data(Qt.ItemDataRole.UserRole)
                if folder and os.path.normcase(os.path.abspath(folder)) in wanted:
                    item.setSelected(True)

    def _count_videos(self, folder_path: str) -> int:
        video_exts = ('.mp4', '.mov', '.avi', '.mkv', '.flv', '.ts', '.m4v', '.webm')
        try:
            return sum(
                1 for f in os.listdir(folder_path)
                if f.lower().endswith(video_exts) and '.1.' not in f
            )
        except PermissionError:
            return 0

    def on_select_all(self):
        for index in range(self.list_widget.count()):
            self.list_widget.item(index).setSelected(True)

    def on_deselect_all(self):
        self.list_widget.clearSelection()

    def refresh(self):
        if self.root_dir:
            self.load_drama_folders(self.root_dir)

    def on_refresh(self):
        self.refresh()

    def _enable_file_watcher(self, path: str):
        self._fs_watcher.removePaths(self._fs_watcher.directories())
        self._fs_watcher.addPath(path)
        self._fs_watcher.directoryChanged.connect(self._on_directory_changed)

    def _on_directory_changed(self, path: str):
        self._debounce_timer.start(500)

    def _on_debounce_timeout(self):
        if self.root_dir:
            self.load_drama_folders(self.root_dir)

    def _on_selection_changed(self):
        self.selection_changed.emit(self.get_selected_folders())

    def get_selected_folders(self) -> List[str]:
        selected = []
        for item in self.list_widget.selectedItems():
            folder = item.data(Qt.ItemDataRole.UserRole)
            if folder:
                selected.append(folder)
        return selected

    def get_all_folders(self) -> List[str]:
        return self.drama_folders.copy()

    def get_root_directory(self) -> str:
        return self.root_dir

    @staticmethod
    def _natural_sort_key(s: str):
        import re
        return [int(p) if p.isdigit() else p.lower() for p in re.split(r'(\d+)', s)]
