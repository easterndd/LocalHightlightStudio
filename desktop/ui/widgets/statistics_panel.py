"""
统计面板组件
"""

import os
from datetime import datetime
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QFrame, QSizePolicy, QGridLayout,
    QScrollArea
)
from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal

from core.api_client import APIClient


class StatisticsFetcher(QThread):
    """后台线程用于获取统计数据"""
    data_ready = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(self, api_client):
        super().__init__()
        self.api_client = api_client

    def run(self):
        """后台获取所有任务数据"""
        all_tasks = []
        page = 1
        limit = 100
        max_retries = 2

        try:
            while True:
                success = False
                retry_count = 0

                while retry_count < max_retries and not success:
                    try:
                        result = self.api_client.get_task_list(page=page, limit=limit)
                        if result and result.get('success'):
                            success = True
                        else:
                            retry_count += 1
                    except Exception:
                        retry_count += 1

                if not success:
                    self.error.emit("获取任务列表失败")
                    return

                tasks = result.get('tasks', [])
                if not tasks:
                    break
                all_tasks.extend(tasks)
                if len(tasks) < limit:
                    break
                page += 1

            self.data_ready.emit(all_tasks)
        except Exception as e:
            self.error.emit(str(e))


class StatisticsPanel(QWidget):

    def __init__(self):
        super().__init__()
        self.api_client = None
        self._is_dark = True
        self._connection_status = "unknown"
        self._is_refreshing = False
        self._fetcher = None
        self._cached_tasks = []
        self._last_refresh_time = 0
        self.setup_ui()
        self.timer = QTimer()
        self.timer.timeout.connect(self.schedule_refresh)
        self.timer.start(30000)

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.loading_label = QLabel("⏳ 加载中...")
        self.loading_label.setObjectName("loadingLabel")
        self.loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loading_label.hide()

        self.summary_frame = QFrame()
        self.summary_frame.setObjectName("statSectionFrame")
        summary_layout = QHBoxLayout(self.summary_frame)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_layout.setSpacing(12)

        self.total_video_widget = self._create_stat_card("视频总数", "0", "#63a4ff", "", "info")
        self.success_count_widget = self._create_stat_card("成功任务", "0", "#34d399", "", "success")
        self.failed_count_widget = self._create_stat_card("失败任务", "0", "#f87171", "", "danger")
        self.success_rate_widget = self._create_stat_card("成功率", "0%", "#a78bfa", "", "accent")

        summary_layout.addWidget(self.total_video_widget)
        summary_layout.addWidget(self.success_count_widget)
        summary_layout.addWidget(self.failed_count_widget)
        summary_layout.addWidget(self.success_rate_widget)

        self.refresh_hint = QLabel("自动刷新 30s")
        self.refresh_hint.setObjectName("hintLabel")
        summary_layout.addWidget(self.refresh_hint)

        layout.addWidget(self.loading_label)
        layout.addWidget(self.summary_frame)

    def _create_stat_card(self, label, value, color, unit, role):
        card = QFrame()
        card.setObjectName("statCard")
        card.setProperty("statRole", role)
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 8, 14, 8)
        card_layout.setSpacing(2)

        label_label = QLabel(label)
        label_label.setObjectName("statLabel")
        card_layout.addWidget(label_label)

        value_layout = QHBoxLayout()
        value_layout.setSpacing(4)

        value_label = QLabel(value)
        value_label.setObjectName("statValue")
        value_label.setStyleSheet(f"color: {color};")
        value_layout.addWidget(value_label)

        if unit:
            unit_label = QLabel(unit)
            unit_label.setObjectName("statUnit")
            value_layout.addWidget(unit_label)

        value_layout.addStretch()
        card_layout.addLayout(value_layout)

        return card

    def update_theme(self, is_dark: bool):
        self._is_dark = is_dark

    def set_api_key(self, api_key: str):
        """设置API密钥，重新初始化API客户端"""
        self.api_client = APIClient(api_key)

    def schedule_refresh(self):
        """调度刷新，避免频繁请求"""
        current_time = datetime.now().timestamp()
        if current_time - self._last_refresh_time > 30:
            self.refresh_data()

    def refresh_data(self):
        """异步刷新数据"""
        if not self.api_client:
            return

        if self._is_refreshing:
            return

        self._is_refreshing = True
        self.loading_label.hide()

        self._fetcher = StatisticsFetcher(self.api_client)
        fetcher = self._fetcher
        fetcher.data_ready.connect(self.on_data_fetched)
        fetcher.error.connect(self.on_fetch_error)
        fetcher.finished.connect(
            lambda active=fetcher: self._on_fetcher_thread_finished(active)
        )
        fetcher.start()

    def on_data_fetched(self, all_tasks):
        """数据获取完成，更新UI"""
        self._last_refresh_time = datetime.now().timestamp()
        self._cached_tasks = all_tasks

        self.loading_label.hide()
        self.summary_frame.show()

        if all_tasks:
            total_videos = 0
            total_tasks = 0
            total_success = 0
            total_failed = 0

            for task in all_tasks:
                total_tasks += 1

                clips = task.get('actual_clips', 0)
                if isinstance(clips, int):
                    total_videos += clips

                status = task.get('status', '')
                if status in {'success', 'partial'}:
                    total_success += 1
                elif status == 'failed':
                    total_failed += 1

            self._update_card_value(self.total_video_widget, str(total_videos))
            self._update_card_value(self.success_count_widget, str(total_success))
            self._update_card_value(self.failed_count_widget, str(total_failed))

            success_rate = 0
            if total_tasks > 0:
                success_rate = round((total_success / total_tasks) * 100, 1)
            self._update_card_value(self.success_rate_widget, f"{success_rate}%")

    def on_fetch_error(self, error_msg):
        """数据获取失败"""
        self.loading_label.hide()
        self.summary_frame.show()
        print(f"[ERROR] 统计数据获取失败: {error_msg}")

    def _on_fetcher_thread_finished(self, fetcher):
        if self._fetcher is fetcher:
            self._fetcher = None
            self._is_refreshing = False
        fetcher.deleteLater()

    def _update_card_value(self, card, new_value):
        for label in card.findChildren(QLabel):
            if label.objectName() == "statValue":
                label.setText(new_value)
                break

    def showEvent(self, event):
        super().showEvent(event)
        current_time = datetime.now().timestamp()
        if current_time - self._last_refresh_time > 5:
            self.refresh_data()
        else:
            self.summary_frame.show()
            self.loading_label.hide()

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)

    def cleanup(self):
        self.timer.stop()
        if self._fetcher and self._fetcher.isRunning():
            self._fetcher.wait(5000)
