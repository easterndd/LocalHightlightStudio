"""
任务历史记录组件
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTableWidget,
    QTableWidgetItem, QPushButton, QLabel, QScrollArea,
    QFrame, QHeaderView, QSizePolicy
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QThread, QEvent
from PyQt6.QtGui import QColor, QBrush, QFont

from core.api_client import APIClient


class TaskHistoryFetcher(QThread):
    result_ready = pyqtSignal(int, int, dict, float, bool)
    error = pyqtSignal(int, int, str, bool)

    def __init__(self, api_client, page, limit, request_id, background=False):
        super().__init__()
        self.api_client = api_client
        self.page = page
        self.limit = limit
        self.request_id = request_id
        self.background = background

    def run(self):
        import time

        start = time.perf_counter()
        try:
            result = self.api_client.get_task_list(page=self.page, limit=self.limit)
            elapsed_ms = (time.perf_counter() - start) * 1000
            self.result_ready.emit(
                self.request_id,
                self.page,
                result or {},
                elapsed_ms,
                self.background
            )
        except Exception as e:
            self.error.emit(self.request_id, self.page, str(e), self.background)


class TaskHistoryWidget(QWidget):
    drama_clicked = pyqtSignal(dict)

    def __init__(self):
        super().__init__()
        self.api_client = None
        self.tasks = []
        self.current_page = 1
        self.total_pages = 1
        self.page_size = 8

        self._is_dark = True
        self._is_loading = False
        self._last_refresh_time = 0
        self._request_id = 0
        self._foreground_request_id = 0
        self._active_fetchers = {}
        self._page_cache = {}
        self._cache_ttl = 120
        self._total_tasks = 0
        self._pending_page_size_sync = False

        self.setup_ui()
        self.table.viewport().installEventFilter(self)
        self.timer = QTimer()
        self.timer.timeout.connect(self._scheduled_refresh)
        self.timer.start(30000)
        self.table.cellDoubleClicked.connect(self.on_drama_double_click)

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setStyleSheet(
            "QScrollArea { background: transparent; border: none; } "
            "QScrollArea > QWidget > QWidget { background: transparent; }"
        )

        scroll_content = QWidget()
        scroll_content.setStyleSheet("background: transparent;")
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setContentsMargins(8, 4, 8, 6)
        scroll_layout.setSpacing(4)

        header_layout = QHBoxLayout()
        self.title_label = QLabel("任务历史记录")
        self.title_label.setObjectName("titleLabel")
        self.title_label.hide()
        header_layout.addWidget(self.title_label)

        self.loading_label = QLabel("")
        self.loading_label.setObjectName("loadingLabel")
        self.loading_label.setStyleSheet("color: #9ca3af;")
        header_layout.addWidget(self.loading_label)
        header_layout.addStretch()

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setObjectName("refreshBtn")
        self.refresh_btn.setFixedWidth(52)
        self.refresh_btn.setMinimumHeight(24)
        self.refresh_btn.clicked.connect(lambda: self.refresh_data(force=True))
        header_layout.addWidget(self.refresh_btn)
        self.header_layout = header_layout

        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels([
            "任务ID", "剧名", "视频数量", "状态", "错误信息", "创建时间"
        ])

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionsMovable(False)
        header.setMinimumHeight(24)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.table.setColumnHidden(4, True)

        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.table.setMinimumHeight(120)
        self.table.verticalHeader().setDefaultSectionSize(23)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        header_font = QFont("Microsoft YaHei", 9, QFont.Weight.Bold)
        self.table.horizontalHeader().setFont(header_font)
        scroll_layout.addWidget(self.table, 1)

        self.prev_btn = QPushButton("‹")
        self.prev_btn.setObjectName("pageBtn")
        self.prev_btn.setFixedWidth(28)
        self.prev_btn.setMinimumHeight(24)
        self.prev_btn.clicked.connect(self.prev_page)
        self.prev_btn.setEnabled(False)

        self.page_label = QLabel("第 1 / 1 页")
        self.page_label.setObjectName("pageLabel")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_label.setMinimumWidth(78)

        self.next_btn = QPushButton("›")
        self.next_btn.setObjectName("pageBtn")
        self.next_btn.setFixedWidth(28)
        self.next_btn.setMinimumHeight(24)
        self.next_btn.clicked.connect(self.next_page)
        self.next_btn.setEnabled(False)

        self.header_actions = QFrame()
        self.header_actions.setObjectName("historyHeaderActions")
        actions_layout = QHBoxLayout(self.header_actions)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        actions_layout.setSpacing(6)
        actions_layout.addWidget(self.prev_btn)
        actions_layout.addWidget(self.page_label)
        actions_layout.addWidget(self.next_btn)
        actions_layout.addWidget(self.refresh_btn)

        scroll_area.setWidget(scroll_content)
        layout.addWidget(scroll_area)
        self.update_theme(self._is_dark)

    def update_theme(self, is_dark: bool):
        self._is_dark = is_dark
        if is_dark:
            table_bg = "#08111C"
            alt_bg = "#0C1724"
            header_bg = "#101D2B"
            header_text = "#8FB7E8"
            grid = "#1D3145"
            text = "#D5DFEC"
            hover = "#122235"
            selected = "#143456"
            stats_bg = "#101D2B"
            stats_border = "#1D3145"
        else:
            table_bg = "#FFFFFF"
            alt_bg = "#F8FAFC"
            header_bg = "#EEF2FF"
            header_text = "#334155"
            grid = "#CBD5E1"
            text = "#1E293B"
            hover = "#F1F5F9"
            selected = "#DBEAFE"
            stats_bg = "#FFFFFF"
            stats_border = "#CBD5E1"

        self.table.setStyleSheet(f"""
            QTableWidget {{
                background-color: {table_bg};
                alternate-background-color: {alt_bg};
                color: {text};
                border: 1px solid rgba(99, 164, 255, 0.16);
                border-radius: 0px;
                gridline-color: {grid};
                selection-background-color: {selected};
                selection-color: {text};
                outline: none;
            }}
            QTableWidget::viewport {{
                background-color: {table_bg};
            }}
            QTableWidget QWidget {{
                background-color: {table_bg};
            }}
            QTableWidget::item {{
                padding: 1px 7px;
                border-bottom: 1px solid {grid};
            }}
            QTableWidget::item:hover {{
                background-color: {hover};
            }}
            QTableWidget::item:selected {{
                background-color: {selected};
                color: {text};
            }}
            QHeaderView::section {{
                background-color: {header_bg};
                color: {header_text};
                border: none;
                border-right: 1px solid {grid};
                border-bottom: 1px solid {grid};
                padding: 2px 7px;
                font-weight: 600;
            }}
            QTableCornerButton::section {{
                background-color: {header_bg};
                border: 1px solid {grid};
            }}
        """)

    def set_api_key(self, api_key: str):
        self.api_client = APIClient(api_key)
        self._page_cache.clear()

    def _set_loading(self, loading: bool, text: str = None):
        self._is_loading = loading
        self.refresh_btn.setEnabled(not loading)
        self.loading_label.setText(text if text is not None else ("加载中..." if loading else ""))
        self.prev_btn.setEnabled(self.current_page > 1)
        self.next_btn.setEnabled(self.current_page < self.total_pages)

    def _scheduled_refresh(self):
        import time

        current_time = time.time()
        if current_time - self._last_refresh_time >= 5:
            self.refresh_data(force=True, background=True)

    def refresh_data(self, force=True, background=False):
        if not self.api_client:
            return

        import time

        current_time = time.time()
        if not force and current_time - self._last_refresh_time < 2:
            return

        self._last_refresh_time = current_time
        self._load_page(self.current_page, force=force, background=background)

    def _load_page(self, page, force=False, background=False):
        if page < 1 or (self.total_pages and page > self.total_pages):
            return

        import time

        cached = self._page_cache.get(page)
        if cached and not force and time.time() - cached["cached_at"] <= self._cache_ttl:
            self.current_page = page
            self._apply_result(cached["result"])
            self._set_loading(False)
            self._prefetch_adjacent_pages()
            return

        self.current_page = page
        self.update_pagination()
        if not background:
            self._set_loading(True, "加载中...")

        self._request_id += 1
        request_id = self._request_id
        if not background:
            self._foreground_request_id = request_id
        fetcher = TaskHistoryFetcher(self.api_client, page, self.page_size, request_id, background)
        self._active_fetchers[request_id] = fetcher
        fetcher.result_ready.connect(self._on_fetch_finished)
        fetcher.error.connect(self._on_fetch_error)
        fetcher.finished.connect(
            lambda active=fetcher, active_request_id=request_id: self._release_fetcher(
                active_request_id, active
            )
        )
        fetcher.start()

    def _release_fetcher(self, request_id, fetcher):
        if self._active_fetchers.get(request_id) is fetcher:
            self._active_fetchers.pop(request_id, None)
        fetcher.deleteLater()

    def _on_fetch_finished(self, request_id, page, result, elapsed_ms, background):
        import time

        if not result or not result.get('success'):
            if not background and request_id == self._foreground_request_id:
                self._set_loading(False)
            return

        self._page_cache[page] = {
            "result": result,
            "cached_at": time.time()
        }

        if background:
            if page == self.current_page:
                self._apply_result(result)
            return

        if page != self.current_page or request_id != self._foreground_request_id:
            return

        self._set_loading(False)
        self._apply_result(result)
        self.loading_label.setText(f"{elapsed_ms:.0f} ms")
        QTimer.singleShot(1500, lambda: self.loading_label.setText(""))
        self._prefetch_adjacent_pages()

    def _on_fetch_error(self, request_id, page, error_msg, background):
        if not background and request_id == self._foreground_request_id:
            self._set_loading(False)
        print(f"任务历史加载失败: {error_msg}")

    def _apply_result(self, result):
        self.tasks = result.get('tasks', [])
        total = result.get('total', 0)
        self._total_tasks = total
        self.total_pages = max(1, (total + self.page_size - 1) // self.page_size)
        self.update_stats(result.get('summary'))
        self.populate_table()
        self.update_pagination()

    def _prefetch_adjacent_pages(self):
        for page in (self.current_page - 1, self.current_page + 1):
            if page < 1 or page > self.total_pages or page in self._page_cache:
                continue
            if any(fetcher.page == page for fetcher in self._active_fetchers.values()):
                continue
            self._load_page(page, force=False, background=True)

    def update_stats(self, summary=None):
        return

    def eventFilter(self, obj, event):
        if obj is self.table.viewport() and event.type() == QEvent.Type.Resize:
            if not self._pending_page_size_sync:
                self._pending_page_size_sync = True
                QTimer.singleShot(120, self._sync_page_size_to_table)
        return super().eventFilter(obj, event)

    def _sync_page_size_to_table(self):
        self._pending_page_size_sync = False
        row_height = max(22, self.table.verticalHeader().defaultSectionSize())
        viewport_height = max(0, self.table.viewport().height())
        visible_rows = max(4, viewport_height // row_height)
        if viewport_height % row_height >= row_height * 0.35:
            visible_rows += 1

        if visible_rows == self.page_size:
            return

        old_first_item = (self.current_page - 1) * self.page_size
        self.page_size = visible_rows
        self.current_page = max(1, old_first_item // self.page_size + 1)
        self._page_cache.clear()
        if self.api_client:
            self.refresh_data(force=True, background=True)

    def populate_table(self):
        self.table.setRowCount(0)
        font = QFont("Microsoft YaHei", 9)

        for task in self.tasks:
            row = self.table.rowCount()
            self.table.insertRow(row)

            task_id = task.get('task_id', '')
            display_id = task_id if len(task_id) <= 24 else task_id[:24] + '...'
            task_id_item = QTableWidgetItem(display_id)
            task_id_item.setFont(font)
            task_id_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if len(task_id) > 24:
                task_id_item.setToolTip(task_id)
            self.table.setItem(row, 0, task_id_item)

            drama_name = task.get('drama_name', '')
            name_item = QTableWidgetItem(drama_name)
            name_item.setForeground(QBrush(QColor('#60a5fa')))
            underline_font = QFont(font)
            underline_font.setUnderline(True)
            name_item.setFont(underline_font)
            name_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 1, name_item)

            actual_clips = task.get('actual_clips')
            clips_item = QTableWidgetItem(
                str(actual_clips) if actual_clips is not None else "-"
            )
            clips_item.setFont(font)
            clips_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 2, clips_item)

            status = task.get('status', '')
            status_item = QTableWidgetItem(self._get_status_text(status))
            status_item.setFont(font)
            status_item.setForeground(QBrush(QColor(self._get_status_color(status))))
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 3, status_item)

            error_detail = task.get('error_detail', '') or ''
            if len(error_detail) > 50:
                error_detail = error_detail[:50] + '...'
            error_item = QTableWidgetItem(error_detail)
            error_item.setFont(font)
            error_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 4, error_item)

            created_at = task.get('created_at', '')
            if created_at:
                created_at = created_at[:19]
            time_item = QTableWidgetItem(created_at)
            time_item.setFont(font)
            time_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 5, time_item)

    def _get_status_text(self, status):
        status_map = {
            'pending': '待处理',
            'running': '处理中',
            'success': '成功',
            'partial': '部分完成',
            'paused': '已暂停',
            'cancelled': '已取消',
            'failed': '失败'
        }
        return status_map.get(status, status)

    def _get_status_color(self, status):
        color_map = {
            'pending': '#9ca3af',
            'running': '#60a5fa',
            'success': '#34d399',
            'partial': '#fbbf24',
            'paused': '#a78bfa',
            'cancelled': '#9ca3af',
            'failed': '#f87171'
        }
        return color_map.get(status, '#9ca3af')

    def prev_page(self):
        if self.current_page > 1:
            self._load_page(self.current_page - 1)

    def next_page(self):
        if self.current_page < self.total_pages:
            self._load_page(self.current_page + 1)

    def update_pagination(self):
        self.page_label.setText(f"第 {self.current_page} / {self.total_pages} 页")
        self.prev_btn.setEnabled(self.current_page > 1)
        self.next_btn.setEnabled(self.current_page < self.total_pages)

    def on_drama_double_click(self, row, col):
        if col == 1 and 0 <= row < len(self.tasks):
            self.drama_clicked.emit(self.tasks[row])

    def showEvent(self, event):
        super().showEvent(event)
        self.schedule_refresh()

    def schedule_refresh(self):
        if not self._is_loading:
            QTimer.singleShot(100, lambda: self.refresh_data(force=False))

    def cleanup(self):
        self.timer.stop()
        for fetcher in list(self._active_fetchers.values()):
            if fetcher.isRunning():
                fetcher.wait(5000)
        self._active_fetchers.clear()
