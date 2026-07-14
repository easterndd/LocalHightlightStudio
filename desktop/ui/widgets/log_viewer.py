"""
日志查看器组件 - 主题驱动
"""

import os
import sys
import re
from datetime import datetime
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QTextEdit, QSizePolicy
)
from PyQt6.QtGui import QTextCursor, QFont
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer


class LogUploaderThread(QThread):
    """日志上传后台线程"""
    upload_finished = pyqtSignal(bool, str)

    def __init__(self, log_file_path: str):
        super().__init__()
        self.log_file_path = log_file_path

    def run(self):
        try:
            from core.log_uploader import LogUploader
            uploader = LogUploader()
            success = uploader.upload_log_file(self.log_file_path)
            if success:
                self.upload_finished.emit(True, "日志上传成功")
            else:
                self.upload_finished.emit(False, "日志上传失败")
        except Exception as e:
            self.upload_finished.emit(False, f"上传异常: {str(e)}")


class LogViewer(QWidget):
    """日志显示组件"""

    def __init__(self, parent=None, max_lines: int = 1000):
        super().__init__(parent)
        self.max_lines = max_lines
        self.line_count = 0
        self.user_mode = False
        self.log_file_path = None
        self._last_messages = []
        self._max_last_messages = 10
        self._error_count = 0
        self._last_upload_time = None
        self._errors = []
        self._upload_on_exit = True
        self._setup_log_file()
        self.setup_ui()
        self._install_exit_handler()

    def _setup_log_file(self):
        log_dir = os.path.join(os.path.dirname(__file__), '..', '..', 'logs')
        os.makedirs(log_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.log_file_path = os.path.join(log_dir, f"highlight_{timestamp}.log")

    def set_user_mode(self, enabled: bool):
        """设置用户模式（只显示友好信息）"""
        self.user_mode = enabled

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.log_text = QTextEdit()
        self.log_text.setObjectName("logViewer")
        self.log_text.setReadOnly(True)
        self.log_text.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        font = QFont("Microsoft YaHei", 9)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
        self.log_text.setFont(font)
        layout.addWidget(self.log_text)

    def _is_duplicate(self, message: str) -> bool:
        """检查是否为重复消息 - 允许重复显示"""
        return False

    def _is_user_friendly_message(self, message: str) -> bool:
        """判断消息是否对用户友好（普通用户模式下过滤技术细节）"""
        if not message:
            return False

        if re.search(r'\[(?:步骤|STEP)\s*\d+(?:/\d+)?\]', message, re.IGNORECASE):
            return True

        unfriendly_patterns = [
            'ffmpeg version',
            'Copyright',
            'the FFmpeg developers',
            '[FFMPEG]',
            'FFmpeg路径:',
            '执行命令',
            'file_id:',
            '[流式响应]',
            '[SSE]',
            'final_start_time',
            'final_end_time',
            'start_Time',
            'end_Time',
            'video_time_change',
            'weight:',
            'tail probe',
            'tail pause',
            '精确切割成功',
            '快速拼接成功',
            '稳定拼接成功',
            '片段缺少',
            '原片段:',
            '片尾:',
            '有视频=',
            '有音频=',
            '使用GPU:',
            '[压缩]',
            '[REUSE]',
            '原大小:',
            '目标码率',
            '压缩结果',
            '分辨率:',
            '解析到完成标记',
            '上传重新计算任务状态',
            'task_id=',
            '参数配置:',
            '上传中:',
            '上传任务状态',
            '时间轴数据',
            '准备更新任务状态',
        ]
        
        for pattern in unfriendly_patterns:
            if pattern in message:
                return False
        
        friendly_keywords = [
            '任务已完成',
            '选择视频目录',
            '输入目录',
            '输出目录',
            '生成',
            '视频数量',
            '处理完成',
            '开始处理',
            '停止',
            '完成时间',
            '耗时',
            '高光视频',
            '剧文件夹',
            '已选择',
            '就绪',
            '成功',
            '失败',
            '错误',
            '警告',
            '完成',
            '进度',
            '配置',
            '版本',
            '运行环境',
            '环境检测',
            '临时文件清理',
            '所有剧处理完成',
            '片尾添加',
            '长视频拼接',
            '切割完成',
            '上传',
            '预处理完成',
            '水印添加',
            '重新计算',
            '时间轴计算',
            '高光片段',
            '检查运行环境',
            '已加载视频目录',
            'Python:',
            'FFmpeg:',
            'NVENC:',
            'GPU:',
            '已选择',
        ]
        
        for keyword in friendly_keywords:
            if keyword in message:
                return True
        return False

    def _normalize_display_message(self, message: str) -> str:
        """统一用户可见日志文案。"""
        if not message:
            return message
        replacements = {
            "Output:": "输出目录:",
            "Start time:": "开始时间:",
            "Params:": "参数:",
            "Folder:": "文件夹:",
            "Ending added, saved to": "片尾添加完成，保存到",
            "Cut highlights": "裁剪高光片段",
            "Preprocess videos": "预处理视频",
            "Upload videos": "上传视频",
            "Create long video": "合并长视频",
            "Add watermark": "添加水印",
            "Add ending": "添加片尾",
        }
        normalized = message
        for old, new in replacements.items():
            normalized = normalized.replace(old, new)
        return normalized

    def append_log(self, level: str, message: str):
        timestamp = datetime.now().strftime("%H:%M:%S")
        formatted = f"[{timestamp}] {level:8s}  {message}"
        
        self._write_to_file(formatted)
        
        if self._is_duplicate(message):
            return
        
        if self.user_mode:
            if self._is_user_friendly_message(message):
                self.log_text.append(formatted)
                self.line_count += 1
                if self.line_count > self.max_lines:
                    self._trim_lines()
        else:
            self.log_text.append(formatted)
            self.line_count += 1
            if self.line_count > self.max_lines:
                self._trim_lines()

        cursor = self.log_text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.log_text.setTextCursor(cursor)

    def _write_to_file(self, message: str):
        """写入日志文件"""
        try:
            with open(self.log_file_path, 'a', encoding='utf-8') as f:
                f.write(message + '\n')
        except Exception as e:
            pass

    def append_plain(self, message: str):
        timestamp = datetime.now().strftime("%H:%M:%S")
        formatted = f"[{timestamp}] INFO      {message}"
        self._write_to_file(formatted)
        
        if self._is_duplicate(message):
            return
        
        if self.user_mode:
            if self._is_user_friendly_message(message):
                self.log_text.append(message)
                self.line_count += 1
                if self.line_count > self.max_lines:
                    self._trim_lines()
        else:
            self.log_text.append(message)
            self.line_count += 1
            if self.line_count > self.max_lines:
                self._trim_lines()

    def clear(self):
        self.log_text.clear()
        self.line_count = 0
        self._last_messages = []

    def _get_color(self, level: str) -> str:
        colors = {
            'INFO':    '#c0c0e8',
            'WARN':    '#fbbf24',
            'WARNING': '#fbbf24',
            'ERROR':   '#f87171',
            'SUCCESS': '#34d399',
            'DEBUG':   '#7878a8',
        }
        return colors.get(level.upper(), '#c0c0e8')

    def update_theme(self, theme: str):
        """更新主题 - QSS 通过 objectName 自动处理"""
        pass

    def _trim_lines(self):
        cursor = QTextCursor(self.log_text.document())
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
        cursor.removeSelectedText()
        cursor.deleteChar()
        self.line_count -= 1

    def _upload_log_to_server(self):
        """上传日志到服务器（内部方法，无UI反馈）"""
        if not self.log_file_path or not os.path.exists(self.log_file_path):
            return

        try:
            from core.log_uploader import LogUploader
            uploader = LogUploader()
            uploader.upload_log_file(self.log_file_path)
        except Exception:
            pass

    def _install_exit_handler(self):
        """安装退出处理器，程序退出时自动上传日志"""
        import atexit
        atexit.register(self._on_exit)

    def _on_exit(self):
        """程序退出时执行"""
        if self._upload_on_exit:
            self._upload_log_to_server()

    def append_log(self, level: str, message: str, error_code: int = None):
        timestamp = datetime.now().strftime("%H:%M:%S")
        
        # 去掉 message 开头的冗余级别前缀，避免 "[t] INFO  [INFO] xxx" 重复
        message = re.sub(r'^\[(INFO|WARN|WARNING|ERROR|SUCCESS|DEBUG|信息|警告|错误|成功)\]\s*', '', message)
        message = self._normalize_display_message(message)
        
        if error_code:
            detailed_message = self._format_error_with_code(message, error_code)
        else:
            detailed_message = message
        
        formatted = f"[{timestamp}] {level:8s}  {detailed_message}"
        file_formatted = f"[{timestamp}] {level:8s}  {detailed_message}"
        
        self._write_to_file(file_formatted)
        
        if level.upper() == 'ERROR' or level.upper() == 'EXCEPTION':
            self._error_count += 1
            if error_code:
                self._errors.append({'code': error_code, 'message': message, 'time': timestamp})
        
        display_message = message
        if self._is_duplicate(display_message):
            return
        
        normalized_level = level.upper()
        if self.user_mode:
            if normalized_level in ('ERROR', 'EXCEPTION'):
                self.log_text.append(f"[{timestamp}] {level:8s}  {detailed_message}")
                self.line_count += 1
                if self.line_count > self.max_lines:
                    self._trim_lines()
            elif self._is_user_friendly_message(display_message):
                self.log_text.append(f"[{timestamp}] {level:8s}  {display_message}")
                self.line_count += 1
                if self.line_count > self.max_lines:
                    self._trim_lines()
        else:
            self.log_text.append(f"[{timestamp}] {level:8s}  {display_message}")
            self.line_count += 1
            if self.line_count > self.max_lines:
                self._trim_lines()

        cursor = self.log_text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.log_text.setTextCursor(cursor)

    def _format_error_with_code(self, message: str, error_code: int) -> str:
        """格式化带有错误代码的日志消息"""
        try:
            from core.error_codes import get_error_message
            error_msg = get_error_message(error_code)
            return f"[ERROR-{error_code}] {error_msg} | {message}"
        except Exception:
            return f"[ERROR-{error_code}] {message}"

    def log_error(self, error_code: int, detail: str = "", context: dict = None):
        """记录带有错误代码的错误日志"""
        try:
            from core.error_codes import format_error_log
            log_message = format_error_log(error_code, detail, context)
        except Exception:
            log_message = f"[ERROR-{error_code}] {detail}"
        
        self.append_log('ERROR', detail, error_code)
        self._write_to_file(f"[{datetime.now().strftime('%H:%M:%S')}] ERROR    {log_message}")

    def append_visible_log(self, level: str, message: str, error_code: int = None):
        """Append a log line even when user-mode filtering is enabled."""
        previous_user_mode = self.user_mode
        self.user_mode = False
        try:
            self.append_log(level, message, error_code)
        finally:
            self.user_mode = previous_user_mode

    def set_upload_on_exit(self, enabled: bool):
        """设置是否在退出时自动上传日志"""
        self._upload_on_exit = enabled
