"""
重新计算时间轴对话框
"""

import json
import os
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGroupBox,
    QLabel, QLineEdit, QDoubleSpinBox, QSpinBox,
    QPushButton, QFormLayout, QMessageBox, QTextEdit
)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont

from core.api_client import APIClient
from ui.styles.theme_manager import ThemeManager

# 从 coze/highlight_timeline.py 引入的常量和逻辑
DEFAULT_DURATION_MIN = 90.0
DEFAULT_DURATION_MAX = 720.0
EPSILON = 1e-6


class RecalcTimelineDialog(QDialog):
    """重新计算时间轴对话框"""

    recalculate = pyqtSignal(dict)

    def __init__(self, task_data: dict, api_key: str = None, parent=None):
        super().__init__(parent)
        self.task_data = task_data
        self.api_key = api_key
        self.in_time = []
        self.out_time = []
        self.video_time_change = []
        self.weight = []
        self.input_dir = ""
        self.output_dir = ""
        self.existing_start_time = []
        self.existing_end_time = []
        parent_theme = getattr(parent, 'current_theme', ThemeManager.LIGHT)
        self.current_theme = parent_theme
        self.setup_ui()
        self.load_task_data()
        self.apply_theme()

    def apply_theme(self):
        """应用当前窗口主题样式"""
        is_light = self.current_theme == ThemeManager.LIGHT
        base_style = ThemeManager.get_light_style() if is_light else ThemeManager.get_dark_style()
        dialog_style = self._dialog_theme_style(is_light)
        self.setStyleSheet(base_style + dialog_style)

    def _dialog_theme_style(self, is_light: bool) -> str:
        if is_light:
            return """
QDialog#recalcTimelineDialog {
    background-color: #f5f4fa;
}
QDialog#recalcTimelineDialog QGroupBox {
    background-color: #ffffff;
    color: #2a2840;
    border: 1px solid #dedaee;
    border-radius: 12px;
    margin-top: 0;
}
QDialog#recalcTimelineDialog QLabel#sectionTitle {
    color: #4a38c8;
    font-weight: 700;
    padding-left: 24px;
    min-height: 24px;
}
QDialog#recalcTimelineDialog QLabel {
    color: #2a2840;
    background-color: transparent;
}
QDialog#recalcTimelineDialog QLineEdit,
QDialog#recalcTimelineDialog QDoubleSpinBox,
QDialog#recalcTimelineDialog QSpinBox {
    background-color: #faf9ff;
    color: #2a2840;
    border: 1px solid #cfcbea;
    border-radius: 8px;
    padding: 6px 10px;
}
QDialog#recalcTimelineDialog QLineEdit:focus,
QDialog#recalcTimelineDialog QDoubleSpinBox:focus,
QDialog#recalcTimelineDialog QSpinBox:focus {
    border: 2px solid #6d5dfc;
}
"""
        return """
QDialog#recalcTimelineDialog {
    background-color: #0a0a14;
}
QDialog#recalcTimelineDialog QGroupBox {
    background-color: #13132b;
    color: #e0dff0;
    border: 1px solid #2a2a55;
    border-radius: 12px;
    margin-top: 0;
}
QDialog#recalcTimelineDialog QLabel#sectionTitle {
    color: #a997ff;
    font-weight: 700;
    padding-left: 24px;
    min-height: 24px;
}
QDialog#recalcTimelineDialog QLabel {
    color: #e0dff0;
    background-color: transparent;
}
QDialog#recalcTimelineDialog QLineEdit,
QDialog#recalcTimelineDialog QDoubleSpinBox,
QDialog#recalcTimelineDialog QSpinBox {
    background-color: #1a1a3e;
    color: #e0dff0;
    border: 1px solid #3a3a66;
    border-radius: 8px;
    padding: 6px 10px;
}
QDialog#recalcTimelineDialog QLineEdit:focus,
QDialog#recalcTimelineDialog QDoubleSpinBox:focus,
QDialog#recalcTimelineDialog QSpinBox:focus {
    border: 2px solid #7c5cfc;
}
"""

    def setup_ui(self):
        self.setObjectName("recalcTimelineDialog")
        self.setWindowTitle("🔄 重新计算时间轴")
        self.setMinimumWidth(450)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 20)
        layout.setSpacing(10)

        font = QFont("Microsoft YaHei", 10)
        title_font = QFont("Microsoft YaHei", 10, QFont.Weight.Bold)

        def add_section_title(text: str):
            title = QLabel(text)
            title.setObjectName("sectionTitle")
            title.setFont(title_font)
            title.setFixedHeight(28)
            title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            layout.addWidget(title)
            return title

        add_section_title("任务信息")
        info_group = QGroupBox()
        info_group.setFont(font)
        info_layout = QFormLayout(info_group)
        info_layout.setSpacing(10)
        info_layout.setContentsMargins(16, 16, 16, 16)

        self.drama_label = QLabel(self.task_data.get('drama_name', ''))
        self.drama_label.setFont(QFont("Microsoft YaHei", 10, QFont.Weight.Bold))
        info_layout.addRow("剧名:", self.drama_label)

        status_text = {
            'pending': '待处理',
            'running': '处理中',
            'success': '成功',
            'failed': '失败'
        }
        self.status_label = QLabel(status_text.get(self.task_data.get('status'), ''))
        info_layout.addRow("状态:", self.status_label)

        layout.addWidget(info_group)

        add_section_title("参数配置")
        param_group = QGroupBox()
        param_group.setFont(font)
        param_layout = QFormLayout(param_group)
        param_layout.setSpacing(10)
        param_layout.setContentsMargins(16, 16, 16, 16)
        param_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        param_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self.duration_max_spin = QDoubleSpinBox()
        self.duration_max_spin.setFont(font)
        self.duration_max_spin.setRange(1.0, 60.0)
        self.duration_max_spin.setValue(12.0)
        self.duration_max_spin.setSuffix(" 分钟")
        self.duration_max_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        max_label = QLabel("最长视频时长:")
        max_label.setFont(font)
        param_layout.addRow(max_label, self.duration_max_spin)

        self.duration_min_spin = QDoubleSpinBox()
        self.duration_min_spin.setFont(font)
        self.duration_min_spin.setRange(0.1, 30.0)
        self.duration_min_spin.setValue(1.2)
        self.duration_min_spin.setSuffix(" 分钟")
        self.duration_min_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        min_label = QLabel("最短视频时长:")
        min_label.setFont(font)
        param_layout.addRow(min_label, self.duration_min_spin)

        self.output_number_spin = QSpinBox()
        self.output_number_spin.setFont(font)
        self.output_number_spin.setRange(1, 1000)
        self.output_number_spin.setValue(60)
        self.output_number_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        output_label = QLabel("期望输出数量:")
        output_label.setFont(font)
        param_layout.addRow(output_label, self.output_number_spin)

        layout.addWidget(param_group)

        add_section_title("时间轴预览")
        preview_group = QGroupBox()
        preview_group.setFont(font)
        preview_layout = QVBoxLayout(preview_group)
        preview_layout.setContentsMargins(16, 16, 16, 16)

        self.preview_text = QTextEdit()
        self.preview_text.setFont(font)
        self.preview_text.setReadOnly(True)
        self.preview_text.setPlaceholderText("时间轴数据预览...")
        self.preview_text.setMinimumHeight(120)
        preview_layout.addWidget(self.preview_text)

        layout.addWidget(preview_group)

        self.duration_max_spin.valueChanged.connect(self.update_preview)
        self.duration_min_spin.valueChanged.connect(self.update_preview)
        self.output_number_spin.valueChanged.connect(self.update_preview)

        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(12)

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setFont(font)
        self.cancel_btn.clicked.connect(self.reject)

        self.ok_btn = QPushButton("开始重新计算")
        self.ok_btn.setFont(font)
        self.ok_btn.clicked.connect(self.on_ok)

        btn_layout.addWidget(self.cancel_btn)
        btn_layout.addWidget(self.ok_btn)

        layout.addLayout(btn_layout)

    def _parse_timeline_field(self, value):
        print(f"[Recalc] _parse_timeline_field 输入: 类型={type(value)}, 值={str(value)[:200]}")
        
        # 如果已经是列表，直接返回
        if isinstance(value, list):
            print(f"[Recalc] _parse_timeline_field 直接返回列表，长度={len(value)}")
            return value
        
        # 如果是字符串
        if isinstance(value, str) and value:
            # 先尝试解析 JSON
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    print(f"[Recalc] _parse_timeline_field JSON 解析成功，长度={len(parsed)}")
                    return parsed
            except Exception as e:
                print(f"[Recalc] _parse_timeline_field JSON 解析失败: {e}")
                pass
            
            # 尝试逗号分割
            try:
                parts = value.split(',')
                result = []
                for p in parts:
                    p = p.strip()
                    if p:
                        try:
                            result.append(float(p))
                        except ValueError:
                            pass
                if result:
                    print(f"[Recalc] _parse_timeline_field 逗号分割解析成功，长度={len(result)}")
                    return result
            except Exception as e:
                print(f"[Recalc] _parse_timeline_field 逗号分割解析失败: {e}")
                return []
        
        print(f"[Recalc] _parse_timeline_field 返回空列表")
        return []

    def _read_timeline_from_task(self, task: dict):
        in_time_str = task.get('final_start_time') or task.get('start_Time') or task.get('start_time') or task.get('In_Time', '')
        out_time_str = task.get('final_end_time') or task.get('end_Time') or task.get('end_time') or task.get('Out_Time', '')
        video_time_change_str = task.get('video_time_change', '')
        weight_str = task.get('weight', '')
        
        print(f"[Recalc] _read_timeline_from_task - in_time_str type: {type(in_time_str)}, value: {str(in_time_str)[:200] if in_time_str else 'empty'}")
        print(f"[Recalc] _read_timeline_from_task - out_time_str type: {type(out_time_str)}, value: {str(out_time_str)[:200] if out_time_str else 'empty'}")
        print(f"[Recalc] _read_timeline_from_task - video_time_change_str type: {type(video_time_change_str)}, value: {str(video_time_change_str)[:200] if video_time_change_str else 'empty'}")
        
        in_time = self._parse_timeline_field(in_time_str)
        out_time = self._parse_timeline_field(out_time_str)
        video_time_change = self._parse_timeline_field(video_time_change_str)
        weight = self._parse_timeline_field(weight_str)
        input_dir = task.get('input_dir', '')
        output_dir = task.get('output_dir', '')

        print(f"[Recalc] _read_timeline_from_task - 解析后: in_time: {len(in_time)}, out_time: {len(out_time)}, video_time_change: {len(video_time_change)}")
        
        return in_time, out_time, video_time_change, weight, input_dir, output_dir

    def _candidate_config_paths(self):
        project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
        return [
            os.path.join(project_root, 'desktop', 'config.json'),
            os.path.join(project_root, 'config.json'),
        ]

    def _get_config_value(self, key: str, default=''):
        for config_path in self._candidate_config_paths():
            if not os.path.exists(config_path):
                continue
            try:
                with open(config_path, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                value = config.get(key, default)
                if value:
                    return value
            except Exception:
                continue
        return default

    def _candidate_timeline_paths(self):
        project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
        configured = self._get_config_value('timeline_file', '')
        paths = []
        if configured:
            paths.append(configured)
        paths.extend([
            os.path.join(project_root, 'desktop', 'data', 'timeline.txt'),
            os.path.join(project_root, 'desktop', 'data', 'text.txt'),
            os.path.join(project_root, 'desktop', 'data', 'times.txt'),
        ])
        return list(dict.fromkeys(paths))

    def _load_timeline_entries(self, timeline_file: str):
        if not os.path.exists(timeline_file):
            return []

        try:
            with open(timeline_file, 'r', encoding='utf-8') as f:
                content = f.read()
        except Exception as e:
            print(f"[Recalc] 读取本地时间轴文件失败: {e}")
            return []

        entries = []
        decoder = json.JSONDecoder()
        idx = 0
        while idx < len(content):
            while idx < len(content) and content[idx].isspace():
                idx += 1
            if idx >= len(content):
                break
            try:
                entry, end_idx = decoder.raw_decode(content, idx)
                idx = end_idx
                if isinstance(entry, dict):
                    entries.append(entry)
            except json.JSONDecodeError:
                idx += 1
        return entries

    def _fill_dirs_from_config(self):
        drama_name = self.task_data.get('drama_name', '')
        root_dir = self._get_config_value('input_dir', '')
        if not self.input_dir and root_dir:
            drama_dir = os.path.join(root_dir, drama_name)
            self.input_dir = drama_dir if drama_name and os.path.isdir(drama_dir) else root_dir
        if not self.output_dir and self.input_dir:
            self.output_dir = os.path.join(os.path.dirname(self.input_dir), '高光视频', drama_name) if drama_name else os.path.join(self.input_dir, 'output')

    def load_timeline_from_local_file(self):
        drama_name = self.task_data.get('drama_name', '')
        if not drama_name:
            return

        for timeline_file in self._candidate_timeline_paths():
            for entry in self._load_timeline_entries(timeline_file):
                entry_name = entry.get('dram_name') or entry.get('drama_name')
                if entry_name == drama_name:
                    self._apply_task_timeline(entry)
                    self.task_data.update(entry)
                    print(f"[Recalc] 已从本地时间轴文件加载: {timeline_file}")
                    return

    def _apply_task_timeline(self, task: dict):
        in_time, out_time, video_time_change, weight, input_dir, output_dir = self._read_timeline_from_task(task)

        if in_time:
            self.in_time = in_time
        if out_time:
            self.out_time = out_time
        if video_time_change:
            self.video_time_change = video_time_change
        if weight:
            self.weight = weight
        if input_dir:
            self.input_dir = input_dir
        if output_dir:
            self.output_dir = output_dir
        
        final_start = task.get('final_start_time')
        final_end = task.get('final_end_time')
        if final_start:
            self.existing_start_time = self._parse_timeline_field(final_start)
        if final_end:
            self.existing_end_time = self._parse_timeline_field(final_end)

    def load_task_data(self):
        drama_name = self.task_data.get('drama_name', '未知')
        print(f"[Recalc] load_task_data() 开始 - drama_name: {drama_name}")
        print(f"[Recalc] task_data keys: {list(self.task_data.keys())}")
        print(f"[Recalc] task_data: {str(self.task_data)[:500]}")
        
        self._apply_task_timeline(self.task_data)
        print(f"[Recalc] _apply_task_timeline 后 - in_time: {len(self.in_time)}, out_time: {len(self.out_time)}, video_time_change: {len(self.video_time_change)}")

        server_fetched = False
        if self.task_data.get('task_id'):
            print(f"[Recalc] 开始从服务器获取任务详情: {self.task_data.get('task_id')}")
            self.fetch_task_detail_from_server()
            server_fetched = True
            print(f"[Recalc] fetch_task_detail_from_server 后 - in_time: {len(self.in_time)}, out_time: {len(self.out_time)}, video_time_change: {len(self.video_time_change)}")
        
        if not self.in_time or not self.out_time:
            print(f"[Recalc] 时间轴为空，尝试从本地文件加载...")
            self.load_timeline_from_local_file()
            print(f"[Recalc] load_timeline_from_local_file 后 - in_time: {len(self.in_time)}, out_time: {len(self.out_time)}, video_time_change: {len(self.video_time_change)}")
            if server_fetched:
                print(f"[Recalc] 服务器数据为空，已回退到本地文件")
        else:
            print(f"[Recalc] 时间轴不为空，跳过本地文件加载")

        self._fill_dirs_from_config()
        
        print(f"[Recalc] update_preview 前 - in_time: {len(self.in_time)}, out_time: {len(self.out_time)}, video_time_change: {len(self.video_time_change)}")
        self.update_preview()
    
    def fetch_task_detail_from_server(self):
        """从服务器获取任务详情"""
        task_id = self.task_data.get('task_id')
        if not task_id:
            return
        
        try:
            api_client = APIClient(self.api_key)
            result = api_client.get_task_detail(task_id)
            
            if result and result.get('success'):
                task = result.get('task', {})
                self._apply_task_timeline(task)
                self.task_data.update(task)

                count = len(self.in_time)
                self.preview_text.setText(f"共 {count} 个时间轴片段")
                
        except Exception as e:
            print(f"[Recalc] 从服务器获取任务详情失败: {e}")

    def validate(self) -> tuple:
        if not self.in_time or not self.out_time:
            return False, "任务记录中没有时间轴数据"
        
        if len(self.in_time) != len(self.out_time):
            return False, "开始时间和结束时间数量不一致"
        
        if self.duration_max_spin.value() <= self.duration_min_spin.value():
            return False, "最长视频时长必须大于最短视频时长"
        
        return True, ""

    def on_ok(self):
        valid, msg = self.validate()
        if not valid:
            QMessageBox.warning(self, "验证失败", msg)
            return

        params = {
            'task_id': self.task_data.get('task_id'),
            'drama_name': self.task_data.get('drama_name'),
            'start_Time': self.in_time,
            'end_Time': self.out_time,
            'video_time_change': self.video_time_change,
            'weight': self.weight,
            'Duration_min': self.duration_min_spin.value(),
            'Duration_max': self.duration_max_spin.value(),
            'Output_number': self.output_number_spin.value(),
            'input_dir': self.input_dir,
            'output_dir': self.output_dir,
            'existing_start_time': self.existing_start_time,
            'existing_end_time': self.existing_end_time
        }

        self.recalculate.emit(params)
        self.accept()

    def _is_segment_existing(self, start: float, end: float) -> bool:
        """检查片段是否已存在于已有时间轴中（重叠超过80%视为重复）"""
        for existing_start, existing_end in zip(self.existing_start_time, self.existing_end_time):
            overlap_start = max(start, existing_start)
            overlap_end = min(end, existing_end)
            overlap_duration = overlap_end - overlap_start
            if overlap_duration > 0:
                overlap_ratio = overlap_duration / (end - start)
                if overlap_ratio >= 0.8:
                    return True
        return False

    def update_preview(self):
        """根据当前参数实时预览重新计算后的时间轴"""
        if not self.in_time or not self.out_time or not self.video_time_change:
            self.preview_text.setText("⚠️ 缺少时间轴数据，无法预览")
            return

        try:
            start_time = self.in_time
            end_time = self.out_time
            video_time_change = self.video_time_change
            weight_raw = self.weight

            duration_min_input = self.duration_min_spin.value()
            duration_max_input = self.duration_max_spin.value()
            output_number = self.output_number_spin.value()

            duration_min_sec = duration_min_input * 60
            duration_max_sec = duration_max_input * 60

            if duration_min_sec < 0:
                duration_min_sec = DEFAULT_DURATION_MIN
            if duration_max_sec < 0:
                duration_max_sec = DEFAULT_DURATION_MAX
            if duration_min_sec >= duration_max_sec:
                duration_min_sec = DEFAULT_DURATION_MIN
                duration_max_sec = DEFAULT_DURATION_MAX

            weight = weight_raw[:len(start_time)]
            if len(weight) < len(start_time):
                weight += [0.2] * (len(start_time) - len(weight))

            sorted_vtc = sorted(list(set(video_time_change)))

            video_indices = []
            current_video_idx = 0
            for t in start_time:
                while (current_video_idx + 1 < len(sorted_vtc) and
                       t >= sorted_vtc[current_video_idx + 1] - EPSILON):
                    current_video_idx += 1
                video_indices.append(current_video_idx)

            candidates = {}
            for i in range(len(start_time)):
                start = start_time[i]
                original_end = end_time[i]
                original_duration = original_end - start
                w = weight[i]
                vidx = video_indices[i]

                candidates[i] = []

                if w >= 0.9:
                    end_idx = min(vidx + 20, len(sorted_vtc))
                elif w >= 0.7:
                    end_idx = min(vidx + 15, len(sorted_vtc))
                elif w >= 0.4:
                    end_idx = min(vidx + 10, len(sorted_vtc))
                elif w >= 0.2:
                    end_idx = min(vidx + 5, len(sorted_vtc))
                else:
                    end_idx = min(vidx + 3, len(sorted_vtc))

                if duration_min_sec < original_duration <= duration_max_sec:
                    if not self._is_segment_existing(start, original_end):
                        candidates[i].append((start, original_end, True))

                for j in range(vidx, end_idx):
                    cand_end = sorted_vtc[j]
                    if cand_end <= start + EPSILON:
                        continue
                    if abs(cand_end - original_end) < EPSILON:
                        continue

                    new_dur = cand_end - start
                    if duration_min_sec < new_dur <= duration_max_sec:
                        if not self._is_segment_existing(start, cand_end):
                            candidates[i].append((start, cand_end, False))

            final_results = []
            used_quota = 0

            sorted_indices_by_weight = sorted(range(len(start_time)), key=lambda x: -weight[x])

            core_results = []
            for i in sorted_indices_by_weight:
                core_cand = next((c for c in candidates[i] if c[2]), None)
                if core_cand:
                    core_results.append((core_cand[0], core_cand[1], i))

            min_output = len(core_results)
            target_output = max(output_number, min_output) if output_number > 0 else min_output

            final_results.extend(core_results)
            used_quota = len(final_results)

            if used_quota < target_output:
                for i in sorted_indices_by_weight:
                    if used_quota >= target_output:
                        break
                    for cand in candidates[i]:
                        if not cand[2]:
                            if used_quota >= target_output:
                                break
                            if not any(abs(r[0] - cand[0]) < EPSILON and abs(r[1] - cand[1]) < EPSILON for r in final_results):
                                final_results.append((cand[0], cand[1], i))
                                used_quota += 1

            if output_number > 0 and output_number < min_output:
                final_results = core_results[:output_number]

            final_start = [r[0] for r in final_results]
            final_end = [r[1] for r in final_results]

            preview_text = f"📊 参数: 最短={duration_min_input}min, 最长={duration_max_input}min, 期望={output_number}个\n\n"
            preview_text += f"✅ 预计生成 {len(final_start)} 个高光片段\n"
            preview_text += f"📈 核心片段(原始): {min_output} 个\n"
            preview_text += f"🔄 可扩展片段: {sum(len(cands) for cands in candidates.values()) - min_output} 个\n"
            if self.existing_start_time:
                preview_text += f"❌ 已排除重复片段: {len(self.existing_start_time)} 个\n"
            preview_text += "\n"
            preview_text += "──────────────────────────────────────\n"
            
            for i, (s, e) in enumerate(zip(final_start, final_end), 1):
                duration = round(e - s, 2)
                preview_text += f"片段 {i:03d}: {s:.3f} - {e:.3f} (时长: {duration:.2f}秒)\n"
                if i >= 10:
                    remaining = len(final_start) - 10
                    if remaining > 0:
                        preview_text += f"... 还有 {remaining} 个片段..."
                    break

            self.preview_text.setText(preview_text)

        except Exception as e:
            self.preview_text.setText(f"⚠️ 预览计算失败: {str(e)}")
