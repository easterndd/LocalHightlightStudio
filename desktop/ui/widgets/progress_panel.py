"""
进度面板组件 - 主题驱动风格
"""

import time
import re
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QProgressBar, QLabel, QFrame, QSizePolicy
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QPropertyAnimation, QEasingCurve, QPointF, QRectF
from PyQt6.QtGui import QFont, QColor, QLinearGradient, QPainter, QPen
from ui.styles.theme_manager import ThemeManager
from ui.design_system import Spacing, FontSize, ControlSize, Radius


class SiliconProgressBar(QProgressBar):
    """自定义渐变进度条"""

    def __init__(self, theme: dict = None, parent=None):
        super().__init__(parent)
        self.theme = theme or ThemeManager.get_progress_bar_theme(False)
        self._animation = None
        self.setRange(0, 100)
        self.setValue(0)
        self.setTextVisible(True)
        self.setFormat("%p%")
        self._target_value = 0

    def set_theme(self, theme: dict):
        self.theme = theme
        self.update()

    def setAnimatedValue(self, value: int):
        self._target_value = value
        if self.value() == value:
            self.update()
            return
        if self._animation and self._animation.state() != QPropertyAnimation.State.Stopped:
            self._animation.stop()
        self._animation = QPropertyAnimation(self, b"value")
        self._animation.setDuration(300)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.setStartValue(self.value())
        self._animation.setEndValue(value)
        self._animation.start()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        t = self.theme
        bg_color = QColor(*t['bg_color'])
        border_color = QColor(*t.get('border_color', t['bg_color']))
        gradient_colors = t['gradient_colors']
        glow_colors = t['glow_colors']
        text_color = QColor(*t['text_color'])

        bg_rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        radius = max(3.0, bg_rect.height() / 2)
        painter.setBrush(bg_color)
        painter.setPen(QPen(border_color, 1))
        painter.drawRoundedRect(bg_rect, radius, radius)

        progress = self.value() / 100.0
        progress_width = bg_rect.width() * progress
        if progress_width >= 2:
            progress_rect = QRectF(bg_rect.left(), bg_rect.top(), progress_width, bg_rect.height())
            gradient = QLinearGradient(QPointF(progress_rect.topLeft()), QPointF(progress_rect.topRight()))
            for i, c in enumerate(gradient_colors):
                gradient.setColorAt(i / max(len(gradient_colors) - 1, 1), QColor(*c))
            painter.setBrush(gradient)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(progress_rect, radius, radius)

            if self.value() > 0:
                glow_grad = QLinearGradient(QPointF(progress_rect.topLeft()), QPointF(progress_rect.topRight()))
                for i, c in enumerate(glow_colors):
                    glow_grad.setColorAt(i / max(len(glow_colors) - 1, 1), QColor(*c))
                glow_rect = progress_rect.adjusted(0, -1, 2, 1)
                painter.setBrush(glow_grad)
                painter.drawRoundedRect(glow_rect, radius, radius)

        text = self.format().replace("%p", str(self.value()))
        painter.setPen(text_color)
        font = QFont("Microsoft YaHei", FontSize.BASE, QFont.Weight.Bold)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
        painter.setFont(font)
        painter.drawText(bg_rect, Qt.AlignmentFlag.AlignCenter, text)


class ProgressPanel(QWidget):
    """进度显示面板"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_step = 0
        self.total_steps = 11
        self.stage_names = {
            1: "拼接剧集长视频",
            2: "读取视频信息",
            3: "场景检测",
            4: "语音识别",
            5: "视觉分析",
            6: "音频峰值分析",
            7: "候选片段生成",
            8: "本地评分",
            9: "精排与标题生成",
            10: "切割渲染与片尾拼接",
        }
        self.stage_names.update({
            9: "DeepSeek 语义精排",
            10: "叙事标题整理",
            11: "切割渲染与片尾拼接",
        })
        self.start_time = None
        self.step_start_time = None
        self.step_times = {}
        self.current_theme = ThemeManager.LIGHT_SAPPHIRE
        self._theme_colors = ThemeManager.get_progress_bar_theme(False)
        self._has_completed = False
        self._current_drama_name = ""
        self._current_index = 0
        self._total_count = 0
        self._complete_message = ""
        self._media_eta_seconds = None
        self._media_eta_updated_at = None
        self._media_speed = 0.0
        self.setup_ui()

    def setup_ui(self):
        layout = QGridLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setHorizontalSpacing(Spacing.SM)
        layout.setVerticalSpacing(Spacing.XS)

        self.panel_title = QLabel("处理进度")
        self.panel_title.setObjectName("progressPanelTitle")
        title_font = QFont("Microsoft YaHei", FontSize.BUTTON_TEXT, QFont.Weight.Bold)
        title_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        title_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
        self.panel_title.setFont(title_font)
        self.panel_title.setFixedHeight(16)
        layout.addWidget(self.panel_title, 0, 0)

        self.main_progress_label = QLabel("等待开始处理...")
        self.main_progress_label.setObjectName("progressMainLabel")
        self.main_progress_label.setWordWrap(False)
        main_font = QFont("Microsoft YaHei", FontSize.BUTTON_TEXT, QFont.Weight.Bold)
        main_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        main_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
        self.main_progress_label.setFont(main_font)
        self.main_progress_label.setFixedHeight(18)
        layout.addWidget(self.main_progress_label, 1, 0, 1, 2)

        self.main_progress_bar = SiliconProgressBar(self._theme_colors)
        self.main_progress_bar.setFixedHeight(8)
        self.main_progress_bar.setFormat("")
        total_label = QLabel("总进度:")
        total_label.setObjectName("detailLabel")
        total_label.setFixedWidth(64)
        layout.addWidget(total_label, 0, 2)
        layout.addWidget(self.main_progress_bar, 0, 3)
        self.main_percent_label = QLabel("0%")
        self.main_percent_label.setObjectName("detailLabel")
        self.main_percent_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.main_percent_label.setFixedWidth(34)
        layout.addWidget(self.main_percent_label, 0, 4)

        self.step_progress_label = QLabel("当前状态: 等待开始")
        self.step_progress_label.setObjectName("detailLabel")
        step_font = QFont("Microsoft YaHei", FontSize.BASE)
        step_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        step_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
        self.step_progress_label.setFont(step_font)
        self.step_progress_label.setFixedHeight(16)
        layout.addWidget(self.step_progress_label, 2, 0, 1, 2)

        self.step_progress_bar = SiliconProgressBar(self._theme_colors)
        self.step_progress_bar.setFixedHeight(8)
        self.step_progress_bar.setFormat("")
        step_caption = QLabel("当前阶段:")
        step_caption.setObjectName("detailLabel")
        step_caption.setFixedWidth(64)
        layout.addWidget(step_caption, 1, 2)
        layout.addWidget(self.step_progress_bar, 1, 3)
        self.step_percent_label = QLabel("0%")
        self.step_percent_label.setObjectName("detailLabel")
        self.step_percent_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.step_percent_label.setFixedWidth(34)
        layout.addWidget(self.step_percent_label, 1, 4)

        self.detail_label = QLabel("等待开始...")
        self.detail_label.setObjectName("detailLabel")
        self.detail_label.setWordWrap(False)
        self.detail_label.setTextFormat(Qt.TextFormat.RichText)
        detail_font = QFont("Microsoft YaHei", FontSize.BODY_SM)
        detail_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        detail_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
        self.detail_label.setFont(detail_font)
        self.detail_label.setFixedHeight(16)
        layout.addWidget(self.detail_label, 3, 0, 1, 2)

        self.time_label = QLabel("预计剩余时间: --")
        self.time_label.setObjectName("timeLabel")
        time_font = QFont("Microsoft YaHei", FontSize.BODY_SM)
        time_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        time_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
        self.time_label.setFont(time_font)
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.time_label.setFixedHeight(16)
        layout.addWidget(self.time_label, 2, 2, 1, 3)
        layout.setColumnStretch(0, 1)
        layout.setColumnStretch(1, 1)
        layout.setColumnStretch(2, 0)
        layout.setColumnStretch(3, 4)
        layout.setColumnStretch(4, 0)

        self.timer = QTimer()
        self.timer.timeout.connect(self._update_elapsed_time)

    def _parse_description(self, description: str) -> tuple:
        """解析描述文本，提取剧名、进度和消息"""
        drama_name = self._current_drama_name
        index = self._current_index
        total = self._total_count

        drama_match = re.search(r'\[([^\]]+)\]', description)
        if drama_match:
            content = drama_match.group(1)
            if '处理' in content or '剧' in content or '完成' in content:
                parts = content.split('-')
                if len(parts) > 1:
                    drama_name = parts[0].strip()
                    self._current_drama_name = drama_name

        message = re.sub(r'\s*\[(?:MEDIA|STEP)_ETA[^\]]*\]\s*', ' ', description).strip()
        for pattern in [
            r'\[STEP\s*\d+(?:/\d+)?\]\s*',
            r'\[\d+/\d+\]\s*',
            r'\[[^\]]+\]\s*',
            r'步骤\s*\d+/\d+\s*[:：]?\s*'
        ]:
            message = re.sub(pattern, '', message).strip()

        return drama_name, index, total, message

    def set_overall_progress(self, current_drama: int, total_dramas: int,
                             overall_percent: int, step: int,
                             step_percent: int, description: str = ""):
        is_error_update = bool(description and ('\u274c' in description or '\u9519\u8bef' in description or '\u5931\u8d25' in description or '[ERROR]' in description))
        is_final_complete = bool(
            description and (
                '[COMPLETE]' in description
                or '部分完成' in description
                or '所有剧处理完成' in description
                or '任务已完成' in description
                or (('🎉' in description or '🎊' in description) and '处理完成' in description)
            )
        )
        if hasattr(self, '_has_completed') and self._has_completed and not is_error_update:
            return
        if is_error_update:
            self._has_completed = False

        self.start_time = self.start_time or time.time()
        self.step_start_time = self.step_start_time or time.time()
        self.current_step = step

        media_eta_match = re.search(
            r'\[(?:MEDIA|STEP)_ETA\s+eta=(-?[0-9.]+)(?:\s+speed=([0-9.]+))?\]',
            description or "",
        )
        if media_eta_match:
            reported_eta = float(media_eta_match.group(1))
            self._media_eta_seconds = reported_eta if reported_eta >= 0 else None
            self._media_speed = float(media_eta_match.group(2) or 0)
            self._media_eta_updated_at = time.time()
        else:
            self._media_eta_seconds = None
            self._media_eta_updated_at = None
            self._media_speed = 0.0

        drama_name, _, _, message = self._parse_description(description)
        index = current_drama
        total = total_dramas

        if total_dramas > 0:
            self._current_index = index
            self._total_count = total

        if is_final_complete:
            self._has_completed = True
            self.main_progress_bar.setAnimatedValue(100)
            self.step_progress_bar.setAnimatedValue(100)
            self.main_percent_label.setText("100%")
            self.step_percent_label.setText("100%")
            
            if self.start_time:
                elapsed = time.time() - self.start_time
                m, s = int(elapsed // 60), int(elapsed % 60)
                self.time_label.setText(f"总耗时: {m}分{s}秒")
                time_str = f"{m}分{s}秒"
            else:
                time_str = "--"
            
            clip_count_match = re.search(r'(?:生成|成功|共)\s*(\d+)\s*(?:个|段)\s*高光视频', description)
            if not clip_count_match:
                clip_count_match = re.search(r'(?:完成|成功)\D*(\d+)\s*(?:个|段)\s*视频', description)
            if not clip_count_match:
                clip_count_match = re.search(r'共\s*(\d+)\s*个视频', description)
            if not clip_count_match:
                clip_count_match = re.search(r'成功\s*(\d+)\s*个', description)
            if not clip_count_match:
                clip_count_match = re.search(r'(\d+)\s*个高光视频', description)
            if not clip_count_match:
                clip_count_match = re.search(r'失败\s*(\d+)\s*个', description)
            
            if clip_count_match:
                clip_count = clip_count_match.group(1)
            else:
                clip_count = "0"
            
            drama_name = self._current_drama_name or "未知剧名"
            
            drama_match = re.search(r'(?:剧名|剧|处理|开始处理)\s*[：:]\s*([^|，,\\\n]+)', description)
            if not drama_match:
                drama_match = re.search(r'(?:【|《)([^》】]+)(?:】|》)', description)
            if not drama_match:
                drama_match = re.search(r'([^\s|，,]+)\s*(?:处理完成|高光视频)', description)
            if not drama_match:
                drama_match = re.search(r'\[([^\s\-]+)\s*[-–—]\s*步骤', description)
            if not drama_match:
                drama_match = re.search(r'🎉\s*🎉\s*([^\s|，,]+?)\s*(?:处理完成)', description)
            if not drama_match:
                drama_match = re.search(r'(代号[^，,|\s]+)', description)
            
            if drama_match:
                extracted_name = drama_match.group(1).strip()
                if extracted_name and extracted_name not in ["处理完成", "高光视频", "任务", "所有"]:
                    drama_name = extracted_name
                    self._current_drama_name = drama_name
            
            time_match = re.search(r'(\d{2}:\d{2}:\d{2})', description)
            if time_match:
                complete_time = time_match.group(1)
            else:
                complete_time = time.strftime("%H:%M:%S")
            
            top_message = f"{drama_name} 处理完成，共生成 {clip_count} 个高光视频"
            self.main_progress_label.setText(top_message)
            self._complete_message = top_message
            self.detail_label.setText(f"状态: 已完成 · 生成 <span style='color:#4ade80;'>{clip_count}</span> 个")
            self.time_label.setText(f"总耗时: {time_str} · 完成: {complete_time}")
            
            self.timer.stop()
            return

        if description and ('❌' in description or '错误' in description or '失败' in description or '[ERROR]' in description):
            if total_dramas > 1:
                self.main_progress_label.setText(f"❌ 第 {current_drama}/{total_dramas} 个剧 - {message}")
            else:
                self.main_progress_label.setText(message)
            self.detail_label.setText("状态: 处理失败")
            if self.start_time:
                elapsed = time.time() - self.start_time
                m, s = int(elapsed // 60), int(elapsed % 60)
                self.time_label.setText(f"失败于: {m}分{s}秒")
            self.timer.stop()
            return

        parts = []
        
        if total > 1:
            parts.append(f"[{index}/{total}]")
        
        if step > 0 and step <= self.total_steps:
            parts.append(f"阶段 {step}/{self.total_steps}")
        
        if drama_name:
            parts.append(drama_name)
        
        parts.append(message)
        
        self.main_progress_label.setText(" ".join(parts))

        overall_percent = max(0, min(100, overall_percent))
        step_percent = max(0, min(100, step_percent))
        self.main_progress_bar.setAnimatedValue(overall_percent)
        self.step_progress_bar.setAnimatedValue(step_percent)
        self.main_percent_label.setText(f"{overall_percent}%")
        self.step_percent_label.setText(f"{step_percent}%")
        step_name = self.stage_names.get(step, message or "等待")
        self.step_progress_label.setText(
            f"当前阶段 {step}/{self.total_steps}：{step_name} · {step_percent}%"
            if step
            else "当前阶段进度"
        )
        self._update_detail_info(step, step_percent, description, drama_name)
        self._update_time_estimate(overall_percent)

        if not self.timer.isActive():
            self.timer.start(1000)

    def _update_detail_info(self, step: int, step_percent: int, description: str, drama_name: str = ""):
        if description and ('❌' in description or '错误' in description or '失败' in description or '[ERROR]' in description):
            self.detail_label.setText("状态: 处理失败")
            return

        parts = []

        if self._total_count > 1:
            parts.append(f"剧集 {self._current_index}/{self._total_count}")

        if step > 0 and step <= self.total_steps:
            step_name = self.stage_names.get(step, f"阶段 {step}")
            parts.append(f"当前阶段: {step_name} ({step}/{self.total_steps})")
        else:
            parts.append("当前阶段: 等待")

        if step_percent > 0 and step < self.total_steps:
            parts.append(f"阶段进度 {step_percent}%")

        self.detail_label.setText(" · ".join(parts))

    def _update_time_estimate(self, overall_percent: int):
        if self.start_time and overall_percent > 0:
            elapsed = time.time() - self.start_time
            elapsed_m, elapsed_s = int(elapsed // 60), int(elapsed % 60)

            if overall_percent >= 100:
                self.time_label.setText(f"总耗时: {elapsed_m}分{elapsed_s}秒")
            elif self._media_eta_seconds is not None and self._media_eta_updated_at is not None:
                if self._media_eta_seconds is None or self._media_eta_updated_at is None:
                    self.time_label.setText(
                        f"已用: {elapsed_m}分{elapsed_s}秒 | 剩余: 估算中"
                    )
                    return
                age = max(0.0, time.time() - self._media_eta_updated_at)
                remaining = max(0.0, self._media_eta_seconds - age)
                speed_text = (
                    f" | 处理速度: {self._media_speed:.2f}倍实时"
                    if self._media_speed > 0
                    else ""
                )
                self.time_label.setText(
                    f"已用: {elapsed_m}分{elapsed_s}秒 | "
                    f"剩余: {self._format_eta(remaining)}{speed_text}"
                )
            elif overall_percent > 0:
                self.time_label.setText(
                    f"已用: {elapsed_m}分{elapsed_s}秒 | 剩余: 估算中"
                )
            else:
                self.time_label.setText(f"已用: {elapsed_m}分{elapsed_s}秒")

    @staticmethod
    def _format_eta(seconds: float) -> str:
        seconds = max(0, int(seconds))
        if seconds >= 3600:
            hours, remainder = divmod(seconds, 3600)
            minutes = remainder // 60
            return f"{hours}时{minutes}分"
        if seconds >= 60:
            minutes, secs = divmod(seconds, 60)
            return f"{minutes}分{secs}秒"
        return f"{seconds}秒"

    def _update_elapsed_time(self):
        if self.start_time:
            current_percent = self.main_progress_bar.value()
            if 0 < current_percent < 100:
                self._update_time_estimate(current_percent)
                return

            elapsed = time.time() - self.start_time
            m, s = int(elapsed // 60), int(elapsed % 60)
            self.time_label.setText(f"已用: {m}分{s}秒")

    def reset(self):
        self.timer.stop()
        self.start_time = None
        self.step_start_time = None
        self.current_step = 0
        self.step_times.clear()
        self._has_completed = False
        self._current_drama_name = ""
        self._current_index = 0
        self._total_count = 0
        self._media_eta_seconds = None
        self._media_eta_updated_at = None
        self._media_speed = 0.0
        self.main_progress_label.setText("等待开始处理...")
        self.main_progress_bar.setAnimatedValue(0)
        self.step_progress_bar.setAnimatedValue(0)
        self.main_percent_label.setText("0%")
        self.step_percent_label.setText("0%")
        self.step_progress_label.setText("当前状态: 等待开始")
        self.detail_label.setText("状态: 待开始")
        self.time_label.setText("已用: -- · 剩余: --")

    def set_completed(self):
        self.timer.stop()

        clip_count_match = None
        
        if self.start_time:
            elapsed = time.time() - self.start_time
            m, s = int(elapsed // 60), int(elapsed % 60)
            self.time_label.setText(f"总耗时: {m}分{s}秒")
            time_str = f"{m}分{s}秒"
        else:
            time_str = "--"

        if self._complete_message:
            clip_count_match = re.search(r'(?:生成|成功|共)\s*(\d+)\s*(?:个|段)\s*高光视频', self._complete_message)
            if not clip_count_match:
                clip_count_match = re.search(r'(?:完成|成功)\D*(\d+)\s*(?:个|段)\s*视频', self._complete_message)
            if not clip_count_match:
                clip_count_match = re.search(r'共\s*(\d+)\s*个视频', self._complete_message)
            if not clip_count_match:
                clip_count_match = re.search(r'成功\s*(\d+)\s*个', self._complete_message)
            if not clip_count_match:
                clip_count_match = re.search(r'(\d+)\s*个高光视频', self._complete_message)
            if not clip_count_match:
                clip_count_match = re.search(r'失败\s*(\d+)\s*个', self._complete_message)
            
            drama_name = self._current_drama_name or "未知剧名"
            
            drama_match = re.search(r'(?:剧名|剧|处理|开始处理)\s*[：:]\s*([^|，,\\\n]+)', self._complete_message)
            if not drama_match:
                drama_match = re.search(r'(?:【|《)([^》】]+)(?:】|》)', self._complete_message)
            if not drama_match:
                drama_match = re.search(r'([^\s|，,]+)\s*(?:处理完成|高光视频)', self._complete_message)
            if not drama_match:
                drama_match = re.search(r'\[([^\s\-]+)\s*[-–—]\s*步骤', self._complete_message)
            if not drama_match:
                drama_match = re.search(r'🎉\s*🎉\s*([^\s|，,]+?)\s*(?:处理完成)', self._complete_message)
            if not drama_match:
                drama_match = re.search(r'(代号[^，,|\s]+)', self._complete_message)
            
            if drama_match:
                extracted_name = drama_match.group(1).strip()
                if extracted_name and extracted_name not in ["处理完成", "高光视频", "任务", "所有"]:
                    drama_name = extracted_name
                    self._current_drama_name = drama_name
            
            time_match = re.search(r'(\d{2}:\d{2}:\d{2})', self._complete_message)
            if time_match:
                complete_time = time_match.group(1)
            else:
                complete_time = time.strftime("%H:%M:%S")
            
            if clip_count_match:
                clip_count = clip_count_match.group(1)
            else:
                clip_count = "0"
            
            top_message = f"{drama_name} 处理完成，共生成 {clip_count} 个高光视频"
            self.main_progress_label.setText(top_message)
            self.time_label.setText(f"总耗时: {time_str} · 完成: {complete_time}")
        else:
            self.main_progress_label.setText("所有处理已完成")
            
        self.main_progress_bar.setAnimatedValue(100)
        self.step_progress_bar.setAnimatedValue(100)
        self.main_percent_label.setText("100%")
        self.step_percent_label.setText("100%")

        if clip_count_match:
            clip_count = clip_count_match.group(1)
            self.detail_label.setText(f"状态: 已完成 · 生成 <span style='color:#4ade80;'>{clip_count}</span> 个")
        else:
            self.detail_label.setText("状态: 已完成")

    def set_error(self, error_message: str):
        self.timer.stop()
        self.main_progress_label.setText("处理出错！")
        self.detail_label.setText("状态: 处理失败")
        if self.start_time:
            elapsed = time.time() - self.start_time
            m, s = int(elapsed // 60), int(elapsed % 60)
            self.time_label.setText(f"失败于: {m}分{s}秒")

    def set_step_started(self, step: int, description: str = ""):
        self.step_start_time = time.time()

    def set_step_progress(self, step: int, percent: int, message: str = ""):
        self.current_step = step

    def update_theme(self, theme: str):
        self.current_theme = theme
        is_dark = ThemeManager.is_dark_theme(theme)
        self._theme_colors = ThemeManager.get_progress_bar_theme(is_dark)
        self.main_progress_bar.set_theme(self._theme_colors)
        self.step_progress_bar.set_theme(self._theme_colors)
        self.setStyleSheet("")
