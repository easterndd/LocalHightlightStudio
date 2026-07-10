"""
Pipeline 控制器模块
负责与后端 highlight_pipeline_merged.py 的交互
"""

import sys
import os
import re
import json
import subprocess
import shutil
import time
from datetime import datetime
from typing import Optional, Dict, List
from PyQt6.QtCore import QThread, pyqtSignal

from .api_client import APIClient
from .error_codes import ErrorCode

PIPELINE_STEPS = [
    (1, "收集视频文件", 5),
    (2, "预处理视频", 15),
    (3, "上传到大模型", 25),
    (4, "获取时间轴", 35),
    (5, "写入时间轴", 45),
    (6, "拼接长视频", 58),
    (7, "添加水印", 70),
    (8, "切割高光片段", 82),
    (9, "添加片尾", 92),
    (10, "清理临时文件", 96),
]

STEP_DESCRIPTIONS = {
    1: "🔍 正在扫描文件夹，收集视频文件...",
    2: "⚡ 正在预处理视频，压缩大文件...",
    3: "☁️ 正在上传视频到大模型...",
    4: "🧠 等待大模型分析，获取高光时间轴...",
    5: "📝 正在写入时间轴文件...",
    6: "🔗 正在拼接所有视频为长视频...",
    7: "🎨 正在给视频添加水印和字幕...",
    8: "✂️ 正在根据时间轴切割高光片段...",
    9: "🎬 正在为每个片段添加片尾...",
    10: "🧹 正在清理临时文件...",
}


def normalize_path(path: str) -> str:
    """统一路径格式为正斜杠"""
    if not path:
        return path
    return path.replace('\\', '/')


class EnvironmentChecker:
    """环境检查器"""

    @staticmethod
    def check() -> dict:
        """检查环境依赖"""
        results = {
            'ffmpeg': EnvironmentChecker._check_ffmpeg(),
            'nvenc': EnvironmentChecker._check_nvenc(),
            'cuda': EnvironmentChecker._check_cuda()
        }
        return results

    @staticmethod
    def _check_cuda() -> bool:
        """检查 CUDA 是否可用"""
        try:
            import subprocess
            result = subprocess.run(
                ['nvidia-smi'],
                capture_output=True, text=True, timeout=5
            )
            return result.returncode == 0
        except Exception:
            return False

    @staticmethod
    def get_system_info() -> dict:
        """获取系统信息"""
        info = {
            'python_version': sys.version,
            'platform': sys.platform,
            'gpu_name': 'N/A',
            'gpu_memory': 'N/A'
        }

        try:
            import subprocess
            result = subprocess.run(
                ['nvidia-smi', '--query-gpu=name', '--format=csv,noheader'],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0 and result.stdout.strip():
                info['gpu_name'] = result.stdout.strip()

            result = subprocess.run(
                ['nvidia-smi', '--query-gpu=memory.total', '--format=csv,noheader,nounits'],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0 and result.stdout.strip():
                info['gpu_memory'] = result.stdout.strip() + ' MB'
        except Exception:
            pass

        return info

    @staticmethod
    def _check_ffmpeg() -> bool:
        """检查 FFmpeg 是否可用"""
        try:
            import subprocess

            project_root = os.path.dirname(os.path.dirname(__file__))
            possible_paths = [
                'ffmpeg',
                os.path.join(project_root, 'ffmpeg', 'bin', 'ffmpeg.exe'),
                os.path.join(os.path.dirname(project_root), 'ffmpeg-8.1-essentials_build', 'bin', 'ffmpeg.exe'),
            ]

            for ffmpeg_path in possible_paths:
                try:
                    result = subprocess.run(
                        [ffmpeg_path, '-version'],
                        capture_output=True, text=True, timeout=5
                    )
                    if result.returncode == 0:
                        return True
                except Exception:
                    continue

        except Exception as e:
            print(f"[FFmpeg Check] Error: {e}")
        return False

    @staticmethod
    def _check_nvenc() -> bool:
        """检查是否支持 NVENC"""
        try:
            import subprocess

            project_root = os.path.dirname(os.path.dirname(__file__))
            possible_paths = [
                'ffmpeg',
                os.path.join(project_root, 'ffmpeg', 'bin', 'ffmpeg.exe'),
                os.path.join(os.path.dirname(project_root), 'ffmpeg-8.1-essentials_build', 'bin', 'ffmpeg.exe'),
            ]

            for ffmpeg_path in possible_paths:
                try:
                    result = subprocess.run(
                        [ffmpeg_path, '-encoders'],
                        capture_output=True, text=True, timeout=10
                    )
                    if result.returncode == 0 and 'nvenc' in result.stdout.lower():
                        return True
                except Exception:
                    continue

        except Exception as e:
            print(f"[NVENC Check] Error: {e}")
        return False


class PipelineController(QThread):
    """Pipeline 控制器，在独立线程中运行"""

    progress_updated = pyqtSignal(int, int, int, str)
    log_message = pyqtSignal(str, str)
    processing_finished = pyqtSignal(bool, str)

    def __init__(self, config, backend_script_path: str):
        super().__init__()
        self.config = config
        self.backend_script_path = backend_script_path
        self._stop_flag = False
        self._process: Optional[subprocess.Popen] = None
        self._last_output_line = ""
        self._recent_output_lines = []
        self._recent_error_lines = []
        self._fatal_error_seen = False
        self._last_error_message = ""
        self._has_completed = False
        self._completion_marker_seen = False
        self._complete_message_sent = False
        self._current_step = 0
        self._current_step_percent = 0
        self._api_client = APIClient(api_key=getattr(config, 'api_key', None))
        self._current_task_id = None
        self._current_drama_name = ""
        self._output_video_count = 0
        self._pipeline_result = None
        self._structured_failure = None
        self._current_total_count = 0
        self._current_index = 0
        self._start_time = None
        self._step_start_time = {}
        self._in_time = []
        self._out_time = []
        self._final_start_time = []
        self._final_end_time = []
        self._preprocess_start_time = []
        self._preprocess_end_time = []
        self._video_time_change = []
        self._weight = []

    def _get_local_timeline_file(self) -> str:
        timeline_file = getattr(self.config, 'timeline_file', '')
        if timeline_file:
            return os.path.join(os.path.dirname(timeline_file), 'text.txt')
        return 'text.txt'

    def _load_local_timeline_entries(self) -> List[Dict]:
        timeline_file = self._get_local_timeline_file()
        if not os.path.exists(timeline_file):
            return []

        try:
            with open(timeline_file, 'r', encoding='utf-8') as f:
                content = f.read()
        except Exception as e:
            self.log_message.emit("WARN", f"⚠️ 读取本地时间轴文件失败: {e}")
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

    def _find_local_timeline_data(self, drama_name: str) -> Optional[Dict]:
        for entry in self._load_local_timeline_entries():
            entry_name = str(entry.get('dram_name', entry.get('drama_name', '')))
            if entry_name == drama_name or drama_name in entry_name:
                return entry
        return None

    def _extract_timeline_fields(self, timeline_data: Dict) -> Dict:
        return {
            'final_start': timeline_data.get('final_start_time') or timeline_data.get('start_Time') or timeline_data.get('start_time') or timeline_data.get('In_Time', []),
            'final_end': timeline_data.get('final_end_time') or timeline_data.get('end_Time') or timeline_data.get('end_time') or timeline_data.get('Out_Time', []),
            'video_time_change': timeline_data.get('video_time_change', []),
            'weight': timeline_data.get('weight', []),
            'preprocess_start': timeline_data.get('start_Time') or timeline_data.get('start_time') or timeline_data.get('In_Time', []),
            'preprocess_end': timeline_data.get('end_Time') or timeline_data.get('end_time') or timeline_data.get('Out_Time', [])
        }

    def run(self):
        """执行 Pipeline"""
        try:
            self._start_time = datetime.now()
            self.progress_updated.emit(0, 0, 0, "初始化...")

            if hasattr(self.config, 'drama_folder') and self.config.drama_folder:
                self._current_drama_name = os.path.basename(self.config.drama_folder)
            else:
                self._current_drama_name = os.path.basename(self.config.input_dir) if self.config.input_dir else "未知"

            if hasattr(self, '_resume_task_id') and self._resume_task_id:
                self._current_task_id = self._resume_task_id
                self.log_message.emit("INFO", f"🔄 继续原任务: {self._current_task_id}")
            else:
                task_info = self._api_client.create_task(
                    drama_name=self._current_drama_name,
                    max_clips=self.config.output_number,
                    input_dir=self.config.input_dir
                )
                self._current_task_id = task_info.get('task_id')

            self._api_client.update_task_status(self._current_task_id, 'running')

            self.progress_updated.emit(1, 0, 15, "启动进程")
            cmd = self._build_command()

            self.progress_updated.emit(0, 0, 15, "初始化处理...")

            self._process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                encoding='utf-8',
                errors='replace',
                env={**os.environ, "PYTHONUNBUFFERED": "1"},
            )

            self._read_output()

            if self._stop_flag:
                finish_msg = f"⏸️ 当前处理已暂停，等待继续 | 耗时: {self._format_time((datetime.now() - self._start_time).total_seconds())}"
                self.log_message.emit("INFO", finish_msg)
                self.processing_finished.emit(True, finish_msg)
                return

            self._process.wait()
            return_code = self._process.returncode

            end_time = datetime.now()
            elapsed = (end_time - self._start_time).total_seconds()

            if not self._pipeline_result:
                error_msg = "后端进程结束，但没有返回可信的管线结果"
                self._structured_failure = self._structured_failure or {
                    "step": self._current_step or 0,
                    "step_name": self._current_error_step_label(),
                    "code": "PIPELINE_RESULT_MISSING",
                    "message": error_msg,
                }
                self._fail_current_task(error_msg, return_code)
                return

            result_status = self._pipeline_result.get("status")
            expected_return_codes = {0} if result_status == "success" else {0, 2}
            if result_status == "failed":
                error_msg = self._pipeline_result.get("error_detail") or "后端处理失败"
                self._fail_current_task(error_msg, return_code)
                return
            if result_status not in {"success", "partial"}:
                self._fail_current_task(f"未知管线结果状态: {result_status}", return_code)
                return
            if return_code not in expected_return_codes:
                self._fail_current_task(
                    f"管线结果为 {result_status}，但进程返回码异常: {return_code}",
                    return_code,
                )
                return

            self._finalize_pipeline_result(result_status, elapsed, end_time)
            return

            if return_code == 0:

                if not self._final_start_time or not self._final_end_time:
                    timeline_data = self._find_local_timeline_data(self._current_drama_name)
                    if timeline_data:
                        fields = self._extract_timeline_fields(timeline_data)
                        self._final_start_time = fields['final_start']
                        self._final_end_time = fields['final_end']
                        self._video_time_change = fields['video_time_change']
                        self._weight = fields['weight']
                        self._preprocess_start_time = fields['preprocess_start']
                        self._preprocess_end_time = fields['preprocess_end']
                        self._in_time = self._preprocess_start_time
                        self._out_time = self._preprocess_end_time

                final_start = self._final_start_time if self._final_start_time else self._preprocess_start_time if self._preprocess_start_time else self._in_time
                final_end = self._final_end_time if self._final_end_time else self._preprocess_end_time if self._preprocess_end_time else self._out_time

                if not final_start or not final_end:
                    timeline_data = self._find_local_timeline_data(self._current_drama_name)
                    if timeline_data:
                        fields = self._extract_timeline_fields(timeline_data)
                        final_start = fields['final_start']
                        final_end = fields['final_end']
                        self._video_time_change = fields['video_time_change']
                        self._weight = fields['weight']

                self._api_client.update_task_status(
                    task_id=self._current_task_id,
                    status='success',
                    actual_clips=self._output_video_count,
                    in_time=self._preprocess_start_time or self._in_time,
                    out_time=self._preprocess_end_time or self._out_time,
                    preprocess_start_time=self._preprocess_start_time or self._in_time,
                    preprocess_end_time=self._preprocess_end_time or self._out_time,
                    final_start_time=final_start,
                    final_end_time=final_end,
                    video_time_change=self._video_time_change,
                    weight=self._weight
                )

                if not self._complete_message_sent:
                    finish_msg = f"🎉 🎉 {self._current_drama_name} 处理完成！"
                    if self._output_video_count > 0:
                        finish_msg += f" 共生成 {self._output_video_count} 个高光视频"
                    finish_msg += f" | 耗时: {self._format_time(elapsed)}"
                    finish_msg += f" | 完成时间: {end_time.strftime('%H:%M:%S')}"
                    self.processing_finished.emit(True, finish_msg)

                    summary_msg = f"任务已完成！总耗时{self._format_time(elapsed)}，共生成{self._output_video_count}个高光视频"
                    self.log_message.emit("SUCCESS", summary_msg)
            elif return_code == -15 or return_code == -9:
                finish_msg = f"⏸️ 当前处理已暂停，等待继续 | 耗时: {self._format_time(elapsed)}"
                self.log_message.emit("INFO", finish_msg)
                self.processing_finished.emit(True, finish_msg)
            elif self._has_completed:
                self.log_message.emit("WARN", f"⚠️ 进程返回码: {return_code}，但检测到处理完成标记")

                self._api_client.update_task_status(
                    task_id=self._current_task_id,
                    status='success',
                    actual_clips=self._output_video_count,
                    in_time=self._preprocess_start_time or self._in_time,
                    out_time=self._preprocess_end_time or self._out_time,
                    preprocess_start_time=self._preprocess_start_time or self._in_time,
                    preprocess_end_time=self._preprocess_end_time or self._out_time,
                    final_start_time=self._final_start_time or self._in_time,
                    final_end_time=self._final_end_time or self._out_time,
                    video_time_change=self._video_time_change,
                    weight=self._weight
                )
                finish_msg = f"🎉 🎉 {self._current_drama_name} 处理完成！"
                if self._output_video_count > 0:
                    finish_msg += f" 共生成 {self._output_video_count} 个高光视频"
                finish_msg += f" | 耗时: {self._format_time(elapsed)}"
                finish_msg += f" | 完成时间: {end_time.strftime('%H:%M:%S')}"
                self.progress_updated.emit(10, 100, 100, finish_msg)
                self.processing_finished.emit(True, finish_msg)

                summary_msg = f"任务已完成！总耗时{self._format_time(elapsed)}，共生成{self._output_video_count}个高光视频"
                self.log_message.emit("SUCCESS", summary_msg)
            else:
                error_msg = f"❌ {self._current_drama_name} 处理失败"
                if self._current_step > 0:
                    step_name = PIPELINE_STEPS[self._current_step - 1][1]
                    error_msg += f"（步骤 {self._current_step}: {step_name}）"
                error_msg += f"\n请查看日志了解详细错误信息"
                self.progress_updated.emit(0, 0, self._current_step * 10, f"❌ {error_msg}")

                self._remember_error_line(error_msg, error_msg)
                self._fail_current_task(error_msg, return_code)

        except FileNotFoundError as e:
            error_msg = f"❌ 未找到文件: {e.filename}\n请检查输入目录和片尾视频路径是否正确"
            self.log_message.emit("ERROR", f"[ERROR-{ErrorCode.FILE_NOT_FOUND}] {error_msg}")
            self._report_failure(error_msg, '文件操作')
            self.processing_finished.emit(False, error_msg)
        except PermissionError as e:
            error_msg = f"❌ 权限错误: {e}\n请以管理员身份运行或检查文件权限"
            self.log_message.emit("ERROR", f"[ERROR-{ErrorCode.PERMISSION_DENIED}] {error_msg}")
            self._report_failure(error_msg, '权限')
            self.processing_finished.emit(False, error_msg)
        except subprocess.TimeoutExpired:
            error_msg = "❌ 执行超时，请检查视频文件是否过大或尝试重新处理"
            self.log_message.emit("ERROR", f"[ERROR-{ErrorCode.TIMEOUT}] {error_msg}")
            self._report_failure(error_msg, '超时')
            self.processing_finished.emit(False, error_msg)
        except json.JSONDecodeError:
            error_msg = "❌ JSON解析错误，响应格式不正确"
            self.log_message.emit("ERROR", f"[ERROR-{ErrorCode.PARSE_ERROR}] {error_msg}")
            self._report_failure(error_msg, '解析')
            self.processing_finished.emit(False, error_msg)
        except Exception as e:
            error_msg = f"❌ 执行出错: {str(e)}"
            self.log_message.emit("ERROR", f"[ERROR-{ErrorCode.UNKNOWN_ERROR}] {error_msg}")
            self._report_failure(error_msg, '未知')
            self.processing_finished.emit(False, error_msg)
        finally:
            if self._process and self._process.poll() is None:
                try:
                    self._process.terminate()
                    self._process.wait(timeout=2)
                except Exception:
                    try:
                        self._process.kill()
                        self._process.wait(timeout=1)
                    except Exception:
                        pass

    def _format_time(self, seconds: float) -> str:
        """格式化时间显示"""
        if seconds < 60:
            return f"{int(seconds)}秒"
        elif seconds < 3600:
            minutes = int(seconds // 60)
            secs = int(seconds % 60)
            return f"{minutes}分{secs}秒"
        else:
            hours = int(seconds // 3600)
            minutes = int((seconds % 3600) // 60)
            secs = int(seconds % 60)
            return f"{hours}时{minutes}分{secs}秒"

    def _remember_output_line(self, line: str):
        line = (line or "").strip()
        if not line:
            return
        self._last_output_line = line
        self._recent_output_lines.append(line)
        if len(self._recent_output_lines) > 80:
            self._recent_output_lines = self._recent_output_lines[-80:]

    def _remember_error_line(self, line: str, parsed_message: str = ""):
        text = parsed_message or line
        if not text:
            return
        self._fatal_error_seen = True
        self._last_error_message = text
        self._recent_error_lines.append(text)
        if len(self._recent_error_lines) > 20:
            self._recent_error_lines = self._recent_error_lines[-20:]

    def _clear_transient_error_state(self):
        self._fatal_error_seen = False
        self._last_error_message = ""
        self._recent_error_lines = []

    def _current_error_step_label(self) -> str:
        if self._structured_failure:
            step = int(self._structured_failure.get("step") or 0)
            name = self._structured_failure.get("step_name") or ""
            if step:
                return f"步骤{step}: {name}" if name else f"步骤{step}"
        step = getattr(self, "_current_step", 0) or 0
        if step > 0:
            try:
                step_name = PIPELINE_STEPS[step - 1][1]
            except Exception:
                step_name = ""
            return f"步骤{step}: {step_name}" if step_name else f"步骤{step}"
        return "未知步骤"

    def _finalize_pipeline_result(self, status: str, elapsed: float, end_time: datetime):
        result = self._pipeline_result or {}
        self._output_video_count = int(result.get("actual_clips") or 0)
        warnings = result.get("warnings") or []
        partial_steps = result.get("partial_steps") or []
        partial_step = int(partial_steps[0]) if partial_steps else None
        partial_step_name = (
            PIPELINE_STEPS[partial_step - 1][1]
            if partial_step and 1 <= partial_step <= len(PIPELINE_STEPS)
            else None
        )

        final_start = (
            self._final_start_time
            or self._preprocess_start_time
            or self._in_time
        )
        final_end = (
            self._final_end_time
            or self._preprocess_end_time
            or self._out_time
        )
        self._api_client.update_task_status(
            task_id=self._current_task_id,
            status=status,
            actual_clips=self._output_video_count,
            error_step=(
                f"步骤{partial_step}: {partial_step_name}"
                if status == "partial" and partial_step
                else None
            ),
            error_detail="\n".join(warnings) if warnings else None,
            final_start_time=final_start,
            final_end_time=final_end,
            start_Time=self._preprocess_start_time or self._in_time,
            end_Time=self._preprocess_end_time or self._out_time,
            video_time_change=self._video_time_change,
            weight=self._weight,
            result_manifest=result.get("manifest_path"),
            expected_clips=result.get("expected_clips"),
            warnings=warnings,
        )

        label = "处理完成" if status == "success" else "部分完成"
        icon = "🎉" if status == "success" else "⚠️"
        finish_msg = (
            f"{icon} {self._current_drama_name} {label}！"
            f" 共生成 {self._output_video_count} 个高光视频"
            f" | 耗时: {self._format_time(elapsed)}"
            f" | 完成时间: {end_time.strftime('%H:%M:%S')}"
        )
        self.progress_updated.emit(10, 100, 100, finish_msg)
        self._has_completed = True
        self.processing_finished.emit(True, finish_msg)
        self.log_message.emit(
            "SUCCESS" if status == "success" else "WARN",
            finish_msg,
        )

    def _fail_current_task(self, error_msg: str, return_code=None):
        step_label = self._current_error_step_label()
        detail = self._build_full_error_detail(error_msg, step_label, return_code=return_code)
        self._api_client.update_task_status(
            task_id=self._current_task_id,
            status='failed',
            error_step=step_label,
            error_detail=detail
        )
        display_msg = f"❌ {self._current_drama_name or '当前任务'} 处理失败（{step_label}）\n{error_msg}"
        percent = max(0, min(99, (getattr(self, "_current_step", 0) or 0) * 10))
        self.progress_updated.emit(0, 0, percent, display_msg)
        self.log_message.emit("ERROR", display_msg)
        self.processing_finished.emit(False, display_msg)

    def _report_failure(self, error_msg, error_step):
        """上报失败信息，将详细错误日志存储到数据库"""
        if self._current_task_id:
            full_error_detail = self._build_full_error_detail(error_msg, error_step)
            self._api_client.update_task_status(
                task_id=self._current_task_id,
                status='failed',
                error_step=error_step,
                error_detail=full_error_detail
            )

    def _build_full_error_detail(self, error_msg, error_step, return_code=None) -> str:
        """构建完整的错误详情，包含最近的日志内容"""
        parts = []

        parts.append(f"【错误步骤】{error_step}")
        parts.append(f"【错误消息】{error_msg}")
        parts.append(f"【剧名】{getattr(self, '_current_drama_name', '未知')}")
        parts.append(f"【处理步骤】{getattr(self, '_current_step', 0)}")
        if return_code is not None:
            parts.append(f"【进程返回码】{return_code}")
        parts.append(f"【任务ID】{getattr(self, '_current_task_id', '未知')}")
        parts.append(f"【输入目录】{getattr(self.config, 'input_dir', '') or getattr(self, '_input_dir', '未知')}")
        parts.append(f"【剧目录】{getattr(self.config, 'drama_folder', '') or '未知'}")
        parts.append(f"【输出目录】{getattr(self, '_output_dir', '未知')}")

        if hasattr(self, '_last_output_line') and self._last_output_line:
            parts.append(f"【最后输出】{self._last_output_line}")

        if getattr(self, '_recent_error_lines', None):
            parts.append("\n【最近错误】")
            parts.extend(self._recent_error_lines[-20:])

        if getattr(self, '_recent_output_lines', None):
            parts.append("\n【最近输出】")
            parts.extend(self._recent_output_lines[-50:])

        recent_logs = self._get_recent_logs()
        if recent_logs:
            parts.append("\n【最近日志】")
            parts.extend(recent_logs)

        return "\n".join(parts)

    def _get_recent_logs(self) -> list:
        """获取最近的日志内容（用于错误报告）"""
        log_lines = []
        log_dir = os.path.join(os.path.dirname(__file__), '..', 'logs')
        if os.path.exists(log_dir):
            log_files = sorted(
                [f for f in os.listdir(log_dir) if f.startswith('highlight_') and f.endswith('.log')],
                reverse=True
            )
            if log_files:
                log_path = os.path.join(log_dir, log_files[0])
                try:
                    with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
                        lines = f.readlines()
                        recent_lines = lines[-30:]
                        for line in recent_lines:
                            if '[ERROR]' in line or '[EXCEPTION]' in line:
                                log_lines.append(line.strip())
                except Exception:
                    pass
        return log_lines

    def stop(self):
        """停止 Pipeline"""
        self._stop_flag = True
        if self._process and self._process.poll() is None:
            try:
                self._process.terminate()
                try:
                    self._process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait(timeout=2)
            finally:
                if self._process.stdout:
                    try:
                        self._process.stdout.close()
                    except Exception:
                        pass
            self.log_message.emit("INFO", "已停止处理")

    def _check_ffmpeg(self):
        """检查 FFmpeg 是否可用"""
        ffmpeg_path = self.config.ffmpeg_path if self.config.ffmpeg_path else None

        if not ffmpeg_path:
            ffmpeg_path = shutil.which('ffmpeg')

        if not ffmpeg_path:
            if getattr(sys, 'frozen', False):
                bundle_dir = sys._MEIPASS
                ffmpeg_bin = os.path.join(bundle_dir, 'ffmpeg', 'bin')
                if os.path.exists(os.path.join(ffmpeg_bin, 'ffmpeg.exe')):
                    ffmpeg_path = ffmpeg_bin
            else:
                project_root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
                for ffmpeg_dir in ['ffmpeg-8.1-essentials_build', 'ffmpeg', 'thirdparty']:
                    ffmpeg_bin = os.path.join(project_root, ffmpeg_dir, 'bin')
                    if os.path.exists(os.path.join(ffmpeg_bin, 'ffmpeg.exe')):
                        ffmpeg_path = ffmpeg_bin
                        break

        if ffmpeg_path:
            os.environ['PATH'] = ffmpeg_path + os.pathsep + os.environ.get('PATH', '')
            self.log_message.emit("INFO", f"✅ FFmpeg 路径: {normalize_path(ffmpeg_path)}")
        else:
            self.log_message.emit("WARN", "⚠️ 未找到 FFmpeg，将尝试系统 PATH")

    def _find_backend_script(self) -> str:
        """查找后端脚本路径"""
        possible_paths = []

        if getattr(sys, 'frozen', False):
            bundle_dir = sys._MEIPASS
            possible_paths.append(os.path.join(bundle_dir, 'back_project', 'highlight_pipeline_merged.py'))
            possible_paths.append(os.path.join(bundle_dir, 'highlight_pipeline_merged.py'))

        possible_paths.extend([
            self.backend_script_path,
            os.path.join(os.path.dirname(os.path.dirname(__file__)), 'back_project', 'highlight_pipeline_merged.py'),
            os.path.join(os.path.dirname(__file__), '..', 'back_project', 'highlight_pipeline_merged.py'),
            '../back_project/highlight_pipeline_merged.py',
            './back_project/highlight_pipeline_merged.py',
        ])

        for path in possible_paths:
            abs_path = os.path.abspath(path)
            if os.path.exists(abs_path):
                self.log_message.emit("INFO", f"📁 后端脚本路径: {abs_path}")
                return abs_path

        self.log_message.emit("ERROR", f"❌ 未找到后端脚本！尝试的路径: {possible_paths}")
        return self.backend_script_path

    def _build_command(self) -> List[str]:
        """构建后端命令"""
        backend_script = self._find_backend_script()

        if getattr(sys, 'frozen', False):
            python_path = sys.executable
            cmd = [
                python_path,
                '--backend-worker',
                '--backend-dir', os.path.dirname(backend_script),
                '-i', self.config.input_dir,
                '--duration-max', str(self.config.duration_max),
                '--duration-min', str(self.config.duration_min),
                '--output-number', str(self.config.output_number),
            ]
        else:
            python_path = sys.executable
            cmd = [
                python_path,
                backend_script,
                '-i', self.config.input_dir,
                '--duration-max', str(self.config.duration_max),
                '--duration-min', str(self.config.duration_min),
                '--output-number', str(self.config.output_number),
            ]

        if hasattr(self.config, 'drama_folder') and self.config.drama_folder:
            cmd.extend(['-d', self.config.drama_folder])

        if getattr(self.config, 'resume', False):
            cmd.append('--resume')

        highlight_mode = getattr(
            self.config,
            'highlight_mode',
            'trim_source_tail_append_ending',
        )
        cmd.extend(['--highlight-mode', highlight_mode])
        self._append_output_resolution_args(cmd)
        self._append_output_variant_args(cmd)

        self._append_watermark_args(cmd)

        encode_mode = getattr(self.config, 'encode_mode', 0)

        if encode_mode == 2:
            cmd.append('--cpu-only')
        elif encode_mode == 1:
            cmd.append('--use-gpu')
        elif encode_mode == 0:
            import subprocess
            try:
                ffmpeg_bin_path = self._find_ffmpeg_bin_path()
                ffmpeg_exe = os.path.join(ffmpeg_bin_path, 'ffmpeg.exe') if ffmpeg_bin_path else 'ffmpeg'

                result = subprocess.run(
                    [ffmpeg_exe, '-hwaccels'],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                if 'cuda' not in result.stdout.lower() and 'nvenc' not in result.stdout.lower():
                    cmd.append('--cpu-only')
            except:
                cmd.append('--cpu-only')

        backend_dir = os.path.dirname(backend_script)
        ffmpeg_bin_path = None

        ffmpeg_bin_path = self._find_ffmpeg_bin_path(backend_dir)

        if ffmpeg_bin_path and os.path.exists(ffmpeg_bin_path):
            cmd.extend(['--ffmpeg-path', ffmpeg_bin_path])
            os.environ['PATH'] = ffmpeg_bin_path + os.pathsep + os.environ.get('PATH', '')

        return cmd

    def _find_ffmpeg_bin_path(self, backend_dir: str = "") -> str:
        roots = []
        if getattr(sys, 'frozen', False):
            roots.extend([getattr(sys, '_MEIPASS', ''), os.path.dirname(sys.executable)])
        current = os.path.abspath(os.path.dirname(__file__))
        roots.extend([
            os.path.dirname(os.path.dirname(current)),
            os.path.dirname(current),
            os.path.dirname(os.path.dirname(os.path.dirname(current))),
            os.getcwd(),
            backend_dir,
        ])
        seen = []
        for root in roots:
            if root and root not in seen:
                seen.append(root)
        for root in seen:
            for ffmpeg_dir in ['ffmpeg-8.1-essentials_build', 'ffmpeg', 'thirdparty', '']:
                candidate = os.path.join(root, ffmpeg_dir, 'bin')
                if os.path.exists(os.path.join(candidate, 'ffmpeg.exe')) and os.path.exists(os.path.join(candidate, 'ffprobe.exe')):
                    return candidate
                candidate = os.path.join(root, ffmpeg_dir)
                if os.path.exists(os.path.join(candidate, 'ffmpeg.exe')) and os.path.exists(os.path.join(candidate, 'ffprobe.exe')):
                    return candidate
        return ""

    def _default_watermark_template_path(self) -> str:
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(project_root, "data", "watermark_templates.json")

    def _append_watermark_args(self, cmd: List[str]) -> None:
        if getattr(self.config, "watermark_enabled", True):
            cmd.append("--watermark-enabled")
            template_path = getattr(self.config, "watermark_template_path", "") or self._default_watermark_template_path()
            if os.path.exists(template_path):
                cmd.extend(["--watermark-template-path", template_path])
            template_id = getattr(self.config, "watermark_template_id", "") or "default_portrait"
            cmd.extend(["--watermark-template-id", template_id])
        else:
            cmd.append("--no-watermark")

    def _append_output_resolution_args(self, cmd: List[str]) -> None:
        mode = getattr(self.config, "output_resolution_mode", "source") or "source"
        presets = {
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
        if mode == "preset":
            preset = getattr(self.config, "output_resolution_preset", "portrait_720p") or "portrait_720p"
            width, height = presets.get(preset, presets["portrait_720p"])
            value = f"{width}x{height}"
        elif mode == "custom":
            width = int(getattr(self.config, "output_width", 0) or 0)
            height = int(getattr(self.config, "output_height", 0) or 0)
            value = f"{width}x{height}" if width and height else "source"
        else:
            value = "source"
        cmd.extend(["--output-resolution", value])

    def _append_output_variant_args(self, cmd: List[str]) -> None:
        mode = getattr(self.config, "output_variant_mode", "normal_only") or "normal_only"
        cmd.extend(["--output-variant-mode", mode])

    def _read_output(self):
        """读取子进程输出并解析"""
        current_step = 0
        video_count = 0
        self._output_video_count = 0

        for line in self._process.stdout:
            if self._stop_flag:
                break

            # 如果已经完成，跳过所有后续处理
            line = line.strip()
            if not line:
                continue
            self._remember_output_line(line)

            if line.startswith("[PIPELINE_EVENT]"):
                if self._handle_pipeline_event(line):
                    continue

            watermark_progress = re.match(
                r'^\[WATERMARK_PROGRESS\]\s+'
                r'percent=([0-9.]+)\s+'
                r'out_time=([0-9.]+)\s+'
                r'duration=([0-9.]+)\s+'
                r'speed=([0-9.]+)\s+'
                r'eta=(-?[0-9.]+)',
                line,
            )
            if watermark_progress:
                current_step = 7
                self._current_step = 7
                direct_percent = max(0, min(100, int(float(watermark_progress.group(1)))))
                self._current_step_percent = direct_percent
                speed = float(watermark_progress.group(4))
                eta = float(watermark_progress.group(5))
                step_info = self._get_step_info(7)
                next_step_info = self._get_step_info(8)
                overall_percent = int(
                    step_info[2]
                    + (direct_percent / 100.0) * (next_step_info[2] - step_info[2])
                )
                description = (
                    f"{self._current_drama_name} - {STEP_DESCRIPTIONS[7]} "
                    f"{direct_percent}% [MEDIA_ETA eta={eta:.1f} speed={speed:.3f}]"
                )
                self.progress_updated.emit(7, direct_percent, overall_percent, description)
                continue

            if self._has_completed and not self._is_error_line(line):
                continue

            if re.match(r'\[(?:out|in)#\d+/\w+\s+@\s+[0-9a-f]+\]', line):
                continue
            if line.startswith('frame=') or line.startswith('size=') or line.startswith('time=') or line.startswith('bitrate='):
                continue
            if line.startswith('out='):
                continue

            complete_match = re.search(r'^\[COMPLETE\]\s*([^|]*)\|(\d+)', line)
            partial_match = re.search(r'^\[PARTIAL\]\s*([^|]*)\|(\d+)', line)
            failed_match = re.search(r'^\[FAILED\]\s*([^|]*)\|(\d+)', line)

            custom_complete_match = None
            if not complete_match and not partial_match and not failed_match:
                custom_complete_match = re.search(r'^\[FINAL_DONE\]\s*([^|]*)\|(\d+)', line)

            if complete_match:
                drama_name = complete_match.group(1).strip()
                video_count = int(complete_match.group(2))
                if drama_name:
                    self._current_drama_name = drama_name
                self._output_video_count = video_count
                self._completion_marker_seen = True
                continue
            elif partial_match:
                drama_name = partial_match.group(1).strip()
                video_count = int(partial_match.group(2))
                if drama_name:
                    self._current_drama_name = drama_name
                self._output_video_count = video_count
                self._completion_marker_seen = True
                self._fatal_error_seen = True
                continue
            elif failed_match:
                drama_name = failed_match.group(1).strip()
                video_count = int(failed_match.group(2))
                if drama_name:
                    self._current_drama_name = drama_name
                self._output_video_count = video_count
                self._completion_marker_seen = True
                self._fatal_error_seen = True
                continue
            elif custom_complete_match:
                drama_name = custom_complete_match.group(1).strip()
                if drama_name:
                    self._current_drama_name = drama_name
                video_count = int(custom_complete_match.group(2))
                self._output_video_count = video_count
                self._completion_marker_seen = True
                continue

            success_match = re.search(r'所有剧处理完成.*共\s*(\d+)\s*个', line)
            if success_match:
                if self._has_completed or self._completion_marker_seen:
                    continue

                drama_count = int(success_match.group(1))
                self._output_video_count = drama_count
                self._completion_marker_seen = True
                continue

            partial_match = re.search(r'部分剧处理完成.*成功\s*(\d+)\s*个', line)
            if partial_match:
                if self._has_completed or self._completion_marker_seen:
                    continue

                success_count = int(partial_match.group(1))
                self._output_video_count = success_count
                self._completion_marker_seen = True
                self._fatal_error_seen = True
                continue

            failed_match = re.search(r'所有剧处理失败', line)
            if failed_match:
                if self._has_completed or self._completion_marker_seen:
                    continue

                self._output_video_count = 0
                self._completion_marker_seen = True
                self._fatal_error_seen = True
                continue

            if self._is_error_line(line):
                step_match = re.search(r'步骤\s*(\d+)', line)
                if step_match:
                    current_step = int(step_match.group(1))
                    self._current_step = current_step
                error_msg = self._parse_error_message(line, self._current_drama_name, current_step)
                self._remember_error_line(line, error_msg)
                self.log_message.emit("ERROR", error_msg)
                self.progress_updated.emit(0, 0, current_step * 10, f"❌ {error_msg}")

                if not self._has_completed:
                    output_match = re.search(r'(?:成功|生成|输出)[^\d]*(\d+)\s*(?:个|段|视频)', line)
                    if output_match:
                        self._output_video_count = int(output_match.group(1))
                continue

            # 常规日志处理 - 只在没有特殊匹配时 emit
            level = self._detect_log_level(line)
            clean_line = self._clean_log_line(line)
            self.log_message.emit(level, clean_line)

            drama_match = re.search(r'处理剧[:：]\s*([^,，\n]+)', line)
            if drama_match:
                self._current_drama_name = drama_match.group(1).strip()
                self.log_message.emit("INFO", f"📺 当前处理: {self._current_drama_name}")

            if not self._current_drama_name:
                drama_match2 = re.search(r'开始处理[:：]\s*([^,，\n]+)', line)
                if drama_match2:
                    self._current_drama_name = drama_match2.group(1).strip()

            if not self._current_drama_name:
                drama_match3 = re.search(r'\[([^\s\-]+)\s*[-–—]\s*步骤', line)
                if drama_match3:
                    self._current_drama_name = drama_match3.group(1).strip()

            if not self._current_drama_name:
                drama_match4 = re.search(r'(代号：[^,，\s\]\)]+)', line)
                if drama_match4:
                    self._current_drama_name = drama_match4.group(1).strip()

            step_match = re.search(r'步骤(\d+)[:：]', line)
            if step_match:
                error_step = int(step_match.group(1))
                if error_step > 0 and error_step <= 10:
                    self._current_step = error_step

            total_match = re.search(r'共\s*(\d+)\s*个视频', line)
            if total_match:
                self._current_total_count = int(total_match.group(1))

            if not self._completion_marker_seen and (not hasattr(self, '_output_video_count') or self._output_video_count == 0):
                success_match = re.search(r'成功\s*(\d+)\s*个', line)
                if success_match:
                    self._output_video_count = int(success_match.group(1))

            if not self._completion_marker_seen and (not hasattr(self, '_output_video_count') or self._output_video_count == 0):
                video_count_match = re.search(r'(\d+)\s*个高光视频', line)
                if video_count_match:
                    self._output_video_count = int(video_count_match.group(1))

            final_start_match = re.search(r'final_start_time:\s*\[(.+?)\]', line)
            if final_start_match:
                try:
                    self._final_start_time = eval(final_start_match.group(1))
                except:
                    pass

            final_end_match = re.search(r'final_end_time:\s*\[(.+?)\]', line)
            if final_end_match:
                try:
                    self._final_end_time = eval(final_end_match.group(1))
                except:
                    pass

            in_time_match = re.search(r'(?:start_Time|start_time|In_Time):\s*\[(.+?)\]', line)
            if in_time_match:
                try:
                    self._preprocess_start_time = eval(in_time_match.group(1))
                    self._in_time = self._preprocess_start_time
                    self.log_message.emit("INFO", f"📥 解析到预处理开始时间轴: {len(self._preprocess_start_time)} 个时间点")
                except:
                    pass

            out_time_match = re.search(r'(?:end_Time|end_time|Out_Time):\s*\[(.+?)\]', line)
            if out_time_match:
                try:
                    self._preprocess_end_time = eval(out_time_match.group(1))
                    self._out_time = self._preprocess_end_time
                    self.log_message.emit("INFO", f"📥 解析到预处理结束时间轴: {len(self._preprocess_end_time)} 个时间点")
                except:
                    pass

            vtc_match = re.search(r'video_time_change:\s*\[(.+?)\]', line)
            if vtc_match:
                try:
                    self._video_time_change = eval(vtc_match.group(1))
                except:
                    pass

            weight_match = re.search(r'weight:\s*\[(.+?)\]', line)
            if weight_match:
                try:
                    self._weight = eval(weight_match.group(1))
                except:
                    pass

            progress_match = re.search(r'\[(\d+)/(\d+)\]', line)
            if progress_match:
                self._current_index = int(progress_match.group(1))
                self._current_total_count = int(progress_match.group(2))

            # 只有在还没解析到 [COMPLETE] 标记时，才通过输出信息更新视频数量
            if not self._has_completed and not self._completion_marker_seen:
                output_match = re.search(r'(?:生成|输出|成功|产生)[^\d]*(\d+)\s*(?:个|段|视频)', line)
                if output_match:
                    self._output_video_count = int(output_match.group(1))

            step_match = re.search(r'\[STEP\s*(\d+)(?:/\d+)?\]', line)
            if step_match:
                step = int(step_match.group(1))
                description = re.sub(r'\[STEP\s*\d+(?:/\d+)?\]\s*', '', line).strip()

                if step != current_step:
                    current_step = step
                    self._current_step = step
                    self._step_start_time[step] = datetime.now()
                    self._current_step_percent = 0

                step_info = self._get_step_info(step)
                step_desc = description if description else STEP_DESCRIPTIONS.get(step, step_info[1])

                if self._current_drama_name:
                    display_msg = f"{self._current_drama_name} - {step_desc}"
                else:
                    display_msg = step_desc

                if self._current_total_count > 0:
                    display_msg = f"[{self._current_index}/{self._current_total_count}] {display_msg}"

                self.progress_updated.emit(step, 0, step_info[2], display_msg)
                continue

            percent_match = re.search(r'(\d{1,3})%', line)
            if percent_match:
                direct_percent = int(percent_match.group(1))
                if 0 <= direct_percent <= 100:
                    self._current_step_percent = direct_percent
                    step_info = self._get_step_info(current_step)
                    next_step_info = self._get_step_info(current_step + 1) if current_step < 10 else step_info

                    current_base = step_info[2]
                    next_base = next_step_info[2] if current_step < 10 else 100
                    step_range = next_base - current_base
                    overall_percent = int(current_base + (direct_percent / 100.0) * step_range)

                    step_desc = STEP_DESCRIPTIONS.get(current_step, step_info[1])
                    if self._current_drama_name:
                        display_msg = f"[{self._current_index}/{self._current_total_count}] {self._current_drama_name} - {step_desc} {direct_percent}%"
                    else:
                        display_msg = f"{step_desc} {direct_percent}%"

                    self.progress_updated.emit(current_step, direct_percent, overall_percent, display_msg)
                    continue

            step_match = re.search(r'\[(?:STEP|步骤)\s*(\d+)/(\d+)\]', line, re.IGNORECASE)
            if step_match:
                new_step = int(step_match.group(1))
                if new_step != current_step and 1 <= new_step <= 10:
                    current_step = new_step
                    self._current_step = new_step
                    self._step_start_time[new_step] = datetime.now()
                    self._current_step_percent = 0

                processed = int(step_match.group(1))
                total = int(step_match.group(2))
                if total > 0 and current_step > 0:
                    step_info = self._get_step_info(current_step)
                    next_step_info = self._get_step_info(current_step + 1) if current_step < 10 else step_info

                    step_progress = (processed / total) * 100
                    self._current_step_percent = int(step_progress)
                    current_base = step_info[2]
                    next_base = next_step_info[2] if current_step < 10 else 100
                    step_range = next_base - current_base
                    overall_percent = int(current_base + (step_progress / 100.0) * step_range)

                    step_desc = STEP_DESCRIPTIONS.get(current_step, step_info[1])
                    if self._current_drama_name:
                        display_msg = f"[{processed}/{total}] {self._current_drama_name} - {step_desc}"
                    else:
                        display_msg = f"[{processed}/{total}] {step_desc}"

                    self.progress_updated.emit(current_step, int(step_progress), overall_percent, display_msg)
                    continue

            if '收集视频' in line or '扫描文件夹' in line:
                if current_step != 1 and current_step > 1:
                    pass
                elif current_step != 1:
                    current_step = 1
                    self._current_step = 1
                    self._step_start_time[1] = datetime.now()
                    self._current_step_percent = 0
                    self._update_progress_with_drama(current_step, STEP_DESCRIPTIONS[1])
            elif '预处理' in line or '压缩' in line:
                if current_step != 2 and current_step > 2:
                    pass
                elif current_step != 2:
                    current_step = 2
                    self._current_step = 2
                    self._step_start_time[2] = datetime.now()
                    self._current_step_percent = 0
                    self._update_progress_with_drama(current_step, STEP_DESCRIPTIONS[2])
            elif '上传' in line and ('大模型' in line or 'API' in line):
                if current_step != 3 and current_step > 3:
                    pass
                elif current_step != 3:
                    current_step = 3
                    self._current_step = 3
                    self._step_start_time[3] = datetime.now()
                    self._current_step_percent = 0
                    self._update_progress_with_drama(current_step, STEP_DESCRIPTIONS[3])
            elif '工作流' in line and '片尾' not in line or '时间轴' in line:
                if current_step != 4 and current_step > 4:
                    pass
                elif current_step != 4:
                    current_step = 4
                    self._current_step = 4
                    self._step_start_time[4] = datetime.now()
                    self._current_step_percent = 0
                    self._update_progress_with_drama(current_step, STEP_DESCRIPTIONS[4])
            elif '拼接' in line or '长视频' in line:
                if current_step != 6 and current_step > 6:
                    pass
                elif current_step != 6:
                    current_step = 6
                    self._current_step = 6
                    self._step_start_time[6] = datetime.now()
                    self._current_step_percent = 0
                    self._update_progress_with_drama(current_step, STEP_DESCRIPTIONS[6])
            elif '水印' in line:
                if current_step != 7 and current_step > 7:
                    pass
                elif current_step != 7:
                    current_step = 7
                    self._current_step = 7
                    self._step_start_time[7] = datetime.now()
                    self._current_step_percent = 0
                    self._update_progress_with_drama(current_step, STEP_DESCRIPTIONS[7])
            elif '切割' in line or ('高光' in line and '片段' in line):
                if current_step != 8 and current_step > 8:
                    pass
                elif current_step != 8:
                    current_step = 8
                    self._current_step = 8
                    self._step_start_time[8] = datetime.now()
                    self._current_step_percent = 0
                    self._update_progress_with_drama(current_step, STEP_DESCRIPTIONS[8])
            elif '片尾' in line and '添加' in line:
                if current_step != 9 and current_step > 9:
                    pass
                elif current_step != 9:
                    current_step = 9
                    self._current_step = 9
                    self._step_start_time[9] = datetime.now()
                    self._current_step_percent = 0

                if not self._has_completed:
                    output_match = re.search(r'(?:成功|共)[^\d]*(\d+)\s*(?:个|段)', line)
                    if output_match:
                        self._output_video_count = int(output_match.group(1))

                self._update_progress_with_drama(current_step, STEP_DESCRIPTIONS[9])
            elif '清理' in line:
                if current_step != 10:
                    current_step = 10
                    self._current_step = 10
                    self._step_start_time[10] = datetime.now()
                    self._current_step_percent = 0
                self._update_progress_with_drama(current_step, STEP_DESCRIPTIONS[10])

            self._last_output_line = line

            drama_complete_match = re.search(r'(?:成功|完成).*(?:处理|生成).*(\d+).*视频', line)
            if drama_complete_match and self._current_drama_name and not self._has_completed:
                count = int(drama_complete_match.group(1))
                self._output_video_count = count
                end_time = datetime.now()
                elapsed = (end_time - self._start_time).total_seconds()
                msg = f"✅ {self._current_drama_name} 处理完成！生成 {count} 个高光视频 | 耗时: {self._format_time(elapsed)}"
                self.log_message.emit("SUCCESS", msg)

            # 注意：SUCCESS/WARN 已由 _detect_log_level + emit(level, line) 处理
            # 不再重复 emit，避免日志重复显示
            if re.search(r'^\[COMPLETE\]', line):
                self._completion_marker_seen = True

            # V3-specific log patterns for richer display.
            if '候选]' in line or '去重' in line:
                self.log_message.emit("INFO", f"📊 {clean_line}")
            if '边界=' in line and 'status=' in line:
                self.log_message.emit("INFO", f"🔍 {clean_line}")
            if '计划]' in line:
                self.log_message.emit("INFO", f"📋 {clean_line}")

    def _handle_pipeline_event(self, line: str) -> bool:
        try:
            payload = json.loads(line[len("[PIPELINE_EVENT]"):].strip())
        except (TypeError, json.JSONDecodeError):
            self.log_message.emit("WARN", "收到无法解析的管线事件")
            return True

        event = payload.get("event")
        if event == "step_progress":
            step = max(1, min(10, int(payload.get("step") or 1)))
            step_percent = max(
                0,
                min(100, int(round(float(payload.get("percent") or 0)))),
            )
            overall = max(
                0,
                min(100, int(round(float(payload.get("overall_percent") or 0)))),
            )
            self._current_step = step
            self._current_step_percent = step_percent
            description = payload.get("message") or STEP_DESCRIPTIONS.get(step, "")
            eta = payload.get("eta_seconds")
            if eta is not None:
                description += f" [STEP_ETA eta={float(eta):.1f}]"
            self.progress_updated.emit(step, step_percent, overall, description)
            return True

        if event == "step_warning":
            self.log_message.emit("WARN", payload.get("message") or "步骤已降级")
            return True

        if event == "step_failed":
            self._structured_failure = payload
            self._current_step = int(payload.get("step") or self._current_step or 0)
            self._last_error_message = payload.get("message") or "步骤执行失败"
            self.log_message.emit("ERROR", self._last_error_message)
            return True

        if event == "pipeline_result":
            self._pipeline_result = payload
            self._output_video_count = int(payload.get("actual_clips") or 0)
            self._completion_marker_seen = True
            return True

        return True

    def _update_progress_with_drama(self, step, description):
        """更新进度时包含剧名信息"""
        step_info = self._get_step_info(step)

        if self._current_drama_name:
            display_msg = f"[{self._current_index}/{self._current_total_count}] {self._current_drama_name} - {description}"
        else:
            display_msg = description

        self.progress_updated.emit(step, self._current_step_percent, step_info[2], display_msg)

    def _parse_error_message(self, line: str, drama_name: str = "", step: int = 0) -> str:
        """解析错误消息，生成用户友好的错误描述"""
        error_msg = line

        if 'PermissionError' in line or '拒绝访问' in line:
            error_msg = f"权限不足！无法访问文件或目录"
        elif 'FileNotFoundError' in line or '未找到文件' in line:
            error_msg = f"文件不存在！请检查输入路径是否正确"
        elif '编码' in line or 'codec' in line:
            error_msg = f"编码错误！视频格式不支持或文件损坏"
        elif '内存' in line or 'memory' in line:
            error_msg = f"内存不足！请关闭其他程序后重试"
        elif '网络' in line or 'network' in line or 'Connection' in line:
            error_msg = f"网络错误！请检查网络连接"
        elif 'FFmpeg' in line or 'ffmpeg' in line:
            error_msg = f"FFmpeg 执行失败！请检查视频文件是否损坏"
        elif '返回非零' in line or 'non-zero exit' in line:
            error_msg = f"处理失败！视频处理过程中出现错误"
        elif 'utf-8' in line and 'decode' in line:
            error_msg = f"编码错误！文件名包含特殊字符，请使用中文或英文文件名"

        error_msg = self._clean_log_line(error_msg)

        prefix = ""
        if drama_name:
            prefix = f"[{drama_name}] "
        if step > 0:
            step_name = PIPELINE_STEPS[step - 1][1]
            prefix = f"[{drama_name} - 步骤{step}: {step_name}] " if drama_name else f"[步骤{step}: {step_name}] "

        return f"{prefix}{error_msg}"

    def _is_error_line(self, line: str) -> bool:
        """判断一行后端输出是否是真错误，避免“失败 0 个”被误判。"""
        if not line:
            return False
        if '[DONE]' in line and ('成功' in line or '完成' in line):
            failed_match = re.search(r'失败\s*(\d+)\s*个', line)
            return bool(failed_match and int(failed_match.group(1)) > 0)
        if re.search(r'失败\s*0\s*个', line):
            return False
        if '[ERROR]' in line or '[错误]' in line or '[EXCEPTION]' in line:
            return True
        python_error_keywords = (
            'Traceback',
            'Exception',
            'ModuleNotFoundError',
            'UnboundLocalError',
            'TypeError',
            'ValueError',
            'PermissionError',
            'FileNotFoundError',
            'cannot access',
        )
        if any(keyword in line for keyword in python_error_keywords):
            return True
        if '异常' in line or '错误' in line:
            return True
        if '失败' in line and '成功' not in line and '完成' not in line:
            return True
        return False

    def _get_step_info(self, step: int) -> tuple:
        """获取步骤信息 (step_num, description, base_percent)"""
        step_map = {
            1: (1, "收集视频文件", 0),
            2: (2, "预处理视频", 5),
            3: (3, "上传到大模型", 15),
            4: (4, "获取时间轴", 25),
            5: (5, "写入时间轴", 35),
            6: (6, "拼接长视频", 50),
            7: (7, "添加水印", 65),
            8: (8, "切割高光片段", 80),
            9: (9, "添加片尾", 90),
            10: (10, "清理临时文件", 96),
        }
        return step_map.get(step, (step, f"步骤 {step}", 0))

    def _detect_log_level(self, line: str) -> str:
        """检测日志级别"""
        if re.search(r'^\[COMPLETE\]', line):
            return 'SUCCESS'
        elif '[SUCCESS]' in line or '[成功]' in line:
            return 'SUCCESS'
        elif self._is_error_line(line):
            return 'ERROR'
        elif '[WARN]' in line or '警告' in line or '未找到' in line:
            return 'WARN'
        elif '[DEBUG]' in line:
            return 'DEBUG'
        elif '[INFO]' in line or '[STEP' in line or '[PIPELINE]' in line:
            return 'INFO'
        elif '错误' in line or ('失败' in line and '成功' not in line):
            return 'ERROR'
        else:
            return 'INFO'

    def _clean_log_line(self, line: str) -> str:
        """清理日志行中的重复前缀，避免日志显示时重复"""
        if not line:
            return line

        patterns_to_remove = [
            r'^\[INFO\]\s*',
            r'^\[WARN\]\s*',
            r'^\[ERROR\]\s*',
            r'^\[DEBUG\]\s*',
            r'^\[SUCCESS\]\s*',
            r'^\[信息\]\s*',
            r'^\[警告\]\s*',
            r'^\[错误\]\s*',
            r'^\[成功\]\s*',
        ]

        cleaned = line
        # 循环移除所有前缀（可能有多个连续的）
        changed = True
        while changed:
            changed = False
            for pattern in patterns_to_remove:
                original = cleaned
                cleaned = re.sub(pattern, '', cleaned)
                if cleaned != original:
                    changed = True
                    break

        return cleaned.strip()

    def start_recalc_process(self, start_times, end_times, drama_name, output_dir):
        """启动重新计算后的高光片段生成流程（跳过预处理和上传步骤）"""
        import threading
        thread = threading.Thread(
            target=self._run_recalc_process,
            args=(start_times, end_times, drama_name, output_dir),
            daemon=True
        )
        thread.start()

    def _run_recalc_process(self, start_times, end_times, drama_name, output_dir):
        """在后台线程中执行重新计算流程"""
        self._start_time = datetime.now()
        self._current_drama_name = drama_name
        self._in_time = start_times
        self._out_time = end_times
        self._final_start_time = start_times
        self._final_end_time = end_times
        self._output_video_count = len(start_times)

        task_info = self._api_client.create_task(
            drama_name=drama_name,
            max_clips=self.config.output_number,
            input_dir=self.config.input_dir,
            output_dir=output_dir
        )
        self._current_task_id = task_info.get('task_id')
        self.log_message.emit("INFO", f"📋 重新计算任务ID: {self._current_task_id}")

        self._api_client.update_task_status(self._current_task_id, 'running')

        self.progress_updated.emit(5, 0, 35, "开始重新计算流程...")
        self.log_message.emit("INFO", "=" * 60)
        self.log_message.emit("INFO", f"🔄 开始重新计算处理: {drama_name}")
        self.log_message.emit("INFO", f"⏰ 开始时间: {self._start_time.strftime('%Y-%m-%d %H:%M:%S')}")
        self.log_message.emit("INFO", f"📊 时间轴片段: {len(start_times)} 个")
        self.log_message.emit("INFO", "=" * 60)

        cmd = self._build_recalc_command(start_times, end_times, output_dir)
        self.log_message.emit("INFO", "🚀 启动重新计算进程...")

        self._process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            encoding='utf-8',
            errors='replace',
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )

        self._read_output()

        self._process.wait()
        return_code = self._process.returncode

        end_time = datetime.now()
        elapsed = (end_time - self._start_time).total_seconds()

        if return_code == 0 or self._has_completed:
            self.log_message.emit("INFO", f"📤 上传重新计算任务状态: task_id={self._current_task_id}, status=success, actual_clips={self._output_video_count}")

            final_start = self._final_start_time if self._final_start_time else start_times
            final_end = self._final_end_time if self._final_end_time else end_times

            self.log_message.emit("INFO", f"📥 重新计算时间轴数据: final_start={len(final_start)}, final_end={len(final_end)}")

            if not final_start or not final_end:
                timeline_data = self._find_local_timeline_data(drama_name)
                if timeline_data:
                    fields = self._extract_timeline_fields(timeline_data)
                    final_start = fields['final_start']
                    final_end = fields['final_end']
                    self._video_time_change = fields['video_time_change']
                    self._weight = fields['weight']
                    pass  # 补充时间轴数据（静默处理）

            self._api_client.update_task_status(
                task_id=self._current_task_id,
                status='success',
                actual_clips=self._output_video_count,
                in_time=self._preprocess_start_time or self._in_time,
                out_time=self._preprocess_end_time or self._out_time,
                preprocess_start_time=self._preprocess_start_time or self._in_time,
                preprocess_end_time=self._preprocess_end_time or self._out_time,
                final_start_time=final_start,
                final_end_time=final_end,
                video_time_change=self._video_time_change,
                weight=self._weight
            )
            finish_msg = f"🎉 {drama_name} 重新计算完成！"
            if self._output_video_count > 0:
                finish_msg += f" 共生成 {self._output_video_count} 个高光视频"
            finish_msg += f" | 耗时: {self._format_time(elapsed)}"
            finish_msg += f" | 完成时间: {end_time.strftime('%H:%M:%S')}"
            self.processing_finished.emit(True, finish_msg)
        else:
            error_msg = f"❌ {drama_name} 重新计算失败"
            self._api_client.update_task_status(
                task_id=self._current_task_id,
                status='failed',
                error_step='重新计算',
                error_detail=error_msg
            )
            self.processing_finished.emit(False, error_msg)

    def _build_recalc_command(self, start_times, end_times, output_dir) -> List[str]:
        """构建重新计算命令（跳过预处理和上传）"""
        backend_script = self._find_backend_script()

        start_times_str = ','.join(map(str, start_times))
        end_times_str = ','.join(map(str, end_times))

        if getattr(sys, 'frozen', False):
            python_path = sys.executable
            cmd = [
                python_path,
                '--backend-worker',
                '-i', self.config.input_dir,
                '--duration-max', str(self.config.duration_max),
                '--duration-min', str(self.config.duration_min),
                '--output-number', str(self.config.output_number),
                '--recalc',
                '--start-times', start_times_str,
                '--end-times', end_times_str,
                '--output-dir', output_dir,
            ]
        else:
            python_path = sys.executable
            cmd = [
                python_path,
                backend_script,
                '-i', self.config.input_dir,
                '--duration-max', str(self.config.duration_max),
                '--duration-min', str(self.config.duration_min),
                '--output-number', str(self.config.output_number),
                '--recalc',
                '--start-times', start_times_str,
                '--end-times', end_times_str,
                '--output-dir', output_dir,
            ]

        if hasattr(self.config, 'drama_folder') and self.config.drama_folder:
            cmd.extend(['-d', self.config.drama_folder])

        self._append_output_resolution_args(cmd)
        self._append_watermark_args(cmd)

        encode_mode = getattr(self.config, 'encode_mode', 0)

        if encode_mode == 2:
            cmd.append('--cpu-only')
        elif encode_mode == 1:
            cmd.append('--use-gpu')

        return cmd
