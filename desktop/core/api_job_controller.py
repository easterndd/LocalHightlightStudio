"""QThread controller that drives jobs through FastAPI and WebSocket events."""

from __future__ import annotations

import json
import os
import time
from typing import Any, Dict

import requests
from PyQt6.QtCore import QThread, pyqtSignal

from .local_backend_controller import LocalBackendController


class ApiJobController(QThread):
    progress_updated = pyqtSignal(int, int, int, str)
    log_message = pyqtSignal(str, str)
    processing_finished = pyqtSignal(bool, str)
    output_root_updated = pyqtSignal(str)
    result_details_ready = pyqtSignal(dict)

    STAGE_TOTAL = 11
    STAGE_UI_MAP = {
        "concat": (1, "拼接剧集长视频"),
        "ingest": (2, "读取视频信息"),
        "scene_detect": (3, "场景检测"),
        "asr": (4, "语音识别"),
        "vision": (5, "视觉分析"),
        "audio_peak": (6, "音频峰值分析"),
        "embed": (7, "候选片段生成"),
        "score": (8, "本地评分"),
        "llm_rank": (9, "精排高光"),
        "narrative_naming": (9, "标题命名"),
        "clip_render": (10, "切割渲染与片尾拼接"),
    }

    def __init__(self, config, backend: LocalBackendController | None = None):
        super().__init__()
        self.config = config
        self.backend = backend or LocalBackendController()
        self._current_task_id = None
        self.output_root = ""
        self.summary_path = ""
        self._stop_flag = False
        self._continue_batch_after_exit = False
        self._last_progress_log_stage = ""
        self._last_progress_log_percent = -1
        # ASR、视觉和音频峰值分析是并行阶段。不要把最后到达的完成事件
        # 直接当作“当前阶段”，否则界面会在 4/5/6 三个阶段之间跳动。
        self._stage_progress: dict[str, float] = {}
        self._active_stages: set[str] = set()
        self._completed_stages: set[str] = set()
        self._video_overall_percent = 0

    def run(self) -> None:
        started = time.time()
        try:
            self.progress_updated.emit(0, 0, 0, "正在启动本地后端")
            base_url = self.backend.ensure_running()
            self.log_message.emit("INFO", f"Local backend ready: {base_url}")

            payload = self._build_create_job_payload()
            self.progress_updated.emit(1, 0, 5, "正在创建后端任务")
            response = requests.post(f"{base_url}/api/jobs", json=payload, timeout=30)
            response.raise_for_status()
            data = response.json()
            self._current_task_id = data["job_id"]
            self.output_root = data.get("output_root") or ""
            if not self.output_root:
                status = self._fetch_job_status()
                self.output_root = (status or {}).get("output_root") or ""
            if self.output_root:
                self.output_root_updated.emit(self.output_root)
                self.log_message.emit("INFO", f"输出目录: {self.output_root}")
            total = int(data.get("total") or 1)
            self.log_message.emit("INFO", f"Job created: {self._current_task_id}")

            self._listen_for_progress(total)
        except Exception as exc:
            detail = ""
            response = getattr(exc, "response", None)
            if response is not None:
                try:
                    body = response.json()
                    detail = str(body.get("detail") or "").strip()
                except (ValueError, AttributeError):
                    detail = (getattr(response, "text", "") or "").strip()
            message = f"Backend job failed: {detail or exc}"
            self.log_message.emit("ERROR", message)
            self.processing_finished.emit(False, message)
        finally:
            elapsed = time.time() - started
            self.log_message.emit("INFO", f"Job thread exited after {elapsed:.1f}s")

    def stop(self) -> None:
        self._stop_flag = True
        if not self._current_task_id:
            return
        try:
            requests.post(
                f"{self.backend.base_url}/api/jobs/{self._current_task_id}/cancel",
                timeout=5,
            )
            self.log_message.emit("INFO", f"Cancel requested: {self._current_task_id}")
        except Exception as exc:
            self.log_message.emit("WARN", f"Cancel request failed: {exc}")

    def _build_create_job_payload(self) -> Dict[str, Any]:
        folder_path = getattr(self.config, "drama_folder", "") or getattr(self.config, "input_dir", "")
        output_number = max(1, int(getattr(self.config, "output_number", 30) or 30))
        raw_a = max(0, min(50, int(getattr(self.config, "clip_count_a", 0) or 0)))
        raw_b = max(0, min(50, int(getattr(self.config, "clip_count_b", 0) or 0)))
        raw_c = max(0, min(50, int(getattr(self.config, "clip_count_c", 0) or 0)))
        if raw_a + raw_b + raw_c == output_number:
            a, b, c = raw_a, raw_b, raw_c
        else:
            a = max(0, min(50, round(output_number * 0.30)))
            b = max(0, min(50, round(output_number * 0.50)))
            c = max(0, output_number - a - b)
        while a + b + c > output_number:
            if c > 0:
                c -= 1
            elif b > 0:
                b -= 1
            else:
                a -= 1
        while a + b + c < output_number:
            b += 1

        episode_start = max(1, int(getattr(self.config, "episode_start", 1) or 1))
        episode_end = int(getattr(self.config, "episode_end", 0) or 0)

        output_dir = getattr(self.config, "output_dir", None)
        if not output_dir and folder_path:
            output_dir = os.path.join(os.path.dirname(folder_path), "LocalHighlightStudio_Output")

        payload = {
            "folder_path": folder_path,
            "episode_range": episode_end if episode_end > 0 else 0,
            "episode_start": episode_start,
            "episode_end": episode_end,
            "duration_min": float(getattr(self.config, "duration_min", 2.0) or 2.0),
            "duration_max": float(getattr(self.config, "duration_max", 14.0) or 14.0),
            "output_number": output_number,
            "clip_count_a": a,
            "clip_count_b": b,
            "clip_count_c": c,
            "first_episode_clips": 1,
            "first_episode_random": False,
            "user_name": getattr(self.config, "user_name", "name") or "name",
            "final_video_bitrate_kbps": int(
                getattr(self.config, "final_video_bitrate_kbps", 4000) or 4000
            ),
            "output_dir": output_dir,
            "output_layout_mode": getattr(self.config, "output_layout_mode", "date_flat") or "date_flat",
            "cleanup_intermediate_files": bool(getattr(self.config, "cleanup_intermediate_files", True)),
            "keep_concat_cache": bool(getattr(self.config, "keep_concat_cache", False)),
            "keep_source_tail_cache": bool(getattr(self.config, "keep_source_tail_cache", False)),
            "keep_watermark_cache": bool(getattr(self.config, "keep_watermark_cache", False)),
            "watermark_enabled": bool(getattr(self.config, "watermark_enabled", True)),
            "watermark_template_id": getattr(self.config, "watermark_template_id", "") or "default_portrait",
            "watermark_template_path": getattr(self.config, "watermark_template_path", "") or "",
            "highlight_mode": getattr(self.config, "highlight_mode", "") or "keep_source_tail_only",
            "asr_language": getattr(self.config, "asr_language", "auto"),
            "ending_folder": getattr(self.config, "ending_folder", "") or "",
            "convert_to_portrait": bool(getattr(self.config, "convert_to_portrait", False)),
            "blur_strength": max(0, min(int(getattr(self.config, "blur_strength", 10) or 10), 30)),
            "output_resolution_mode": getattr(self.config, "output_resolution_mode", "") or "source",
            "output_resolution_preset": getattr(self.config, "output_resolution_preset", "") or "portrait_720p",
            "output_width": int(getattr(self.config, "output_width", 0) or 0),
            "output_height": int(getattr(self.config, "output_height", 0) or 0),
            "video_bitrate_min_kbps": int(getattr(self.config, "video_bitrate_min_kbps", 3000) or 3000),
            "video_bitrate_target_kbps": int(getattr(self.config, "video_bitrate_target_kbps", 4000) or 4000),
            "video_bitrate_max_kbps": int(getattr(self.config, "video_bitrate_max_kbps", 5400) or 5400),
        }
        api_key = str(getattr(self.config, "api_key", "") or "").strip()
        if api_key.startswith("sk-"):
            payload["deepseek_api_key"] = api_key
        return payload

    def _listen_for_progress(self, total: int) -> None:
        try:
            import websocket
        except ImportError as exc:
            raise RuntimeError("Missing dependency: websocket-client") from exc

        url = f"{self.backend.ws_base_url}/api/ws/jobs/{self._current_task_id}"
        ws = websocket.create_connection(url, timeout=30)
        done = 0
        failed = 0
        self._stage_progress.clear()
        self._active_stages.clear()
        self._completed_stages.clear()
        self._video_overall_percent = 0
        last_wait_log = 0.0
        try:
            while not self._stop_flag:
                try:
                    raw = ws.recv()
                except websocket.WebSocketTimeoutException:
                    status = self._fetch_job_status()
                    if status:
                        job_status = str(status.get("status") or "").lower()
                        done = int(status.get("done") or done)
                        failed = int(status.get("failed") or failed)
                        self.output_root = status.get("output_root") or self.output_root
                        if self.output_root:
                            self.output_root_updated.emit(self.output_root)
                        if job_status in {"done", "partial", "failed", "cancelled"}:
                            self._finish_job(done, failed, status, job_status)
                            break
                    now = time.time()
                    if now - last_wait_log >= 60:
                        self.log_message.emit("INFO", "Backend is still processing; waiting for the next progress event")
                        last_wait_log = now
                    continue
                if not raw:
                    continue
                event = json.loads(raw)
                done, failed = self._handle_event(event, total, done, failed)
                if event.get("type") in {"job_complete", "error"}:
                    break
        finally:
            ws.close()

    def _fetch_job_status(self) -> Dict[str, Any] | None:
        if not self._current_task_id:
            return None
        try:
            response = requests.get(
                f"{self.backend.base_url}/api/jobs/{self._current_task_id}",
                timeout=5,
            )
            response.raise_for_status()
            return response.json()
        except Exception:
            return None

    def _fetch_job_clips(self) -> Dict[str, Any] | None:
        if not self._current_task_id:
            return None
        try:
            response = requests.get(
                f"{self.backend.base_url}/api/jobs/{self._current_task_id}/clips",
                timeout=10,
            )
            response.raise_for_status()
            data = response.json()
            return data if isinstance(data, dict) else {"clips": data}
        except Exception as exc:
            self.log_message.emit("WARN", f"Fetch clip details failed: {exc}")
            return None

    def _publish_job_result_details(self, status: Dict[str, Any] | None = None) -> Dict[str, Any]:
        status = status or self._fetch_job_status() or {}
        summary = status.get("summary") or {}
        metrics = status.get("output_metrics") or {}
        planned = int(metrics.get("planned_clips") or summary.get("planned_clips") or 0)
        rendered = int(metrics.get("rendered_clips") or summary.get("rendered_clips") or 0)
        failed = int(metrics.get("failed_clips") or summary.get("failed_clips") or 0)
        shortfall = int(
            metrics.get("shortfall_clips")
            or summary.get("shortfall_clips")
            or max(planned - rendered, 0)
        )
        final_status = str(status.get("final_status") or summary.get("final_status") or status.get("status") or "").lower()
        if final_status in {"", "done"} and planned > 0 and rendered == 0:
            final_status = "failed"
        details = self._fetch_job_clips() or {}
        clip_failures = details.get("clip_failures") or []
        output_warnings = details.get("output_warnings") or []
        clips = details.get("clips") or []
        watermark_applied = sum(1 for item in clips if item.get("watermark_status") == "applied")
        external_applied = sum(1 for item in clips if item.get("external_ending_status") == "applied")
        source_tail_applied = sum(1 for item in clips if item.get("source_tail_status") == "applied")
        self.summary_path = status.get("summary_path") or self.summary_path
        payload = {
            "job_id": self._current_task_id or "",
            "status": final_status,
            "summary_path": self.summary_path,
            "output_root": self.output_root,
            "planned": planned,
            "rendered": rendered,
            "failed": failed,
            "shortfall": shortfall,
            "clips": clips,
            "clip_failures": clip_failures,
            "output_warnings": output_warnings,
            "watermark_applied": watermark_applied,
            "external_ending_applied": external_applied,
            "source_tail_applied": source_tail_applied,
            "outputs": details.get("outputs") or status.get("outputs") or [],
        }
        self.result_details_ready.emit(payload)
        if planned or rendered or failed:
            self.log_message.emit(
                "INFO",
                f"Output summary: status={final_status}, requested={planned}, rendered={rendered}, shortfall={shortfall}, failed={failed}",
            )

        for warning in output_warnings:
            message = warning.get("message") or warning.get("reason") or ""
            if message:
                self.log_message.emit("WARN", message)

        if clip_failures:
            self.log_message.emit("WARN", f"Clip failures: {len(clip_failures)}")
            for failure in clip_failures[:5]:
                code = failure.get("error_code") or "clip_failed"
                error = failure.get("error") or failure.get("error_detail") or ""
                self.log_message.emit("WARN", f"{code}: {error}")

        if clips:
            self.log_message.emit(
                "INFO",
                f"Postprocess: watermark={watermark_applied}/{len(clips)}, source_tail={source_tail_applied}/{len(clips)}, external_ending={external_applied}/{len(clips)}",
            )
        return payload

    def _finish_job(
        self, done: int, failed: int, status: Dict[str, Any] | None = None, final_status: str = ""
    ) -> None:
        result = self._publish_job_result_details(status)
        final_status = final_status or result["status"] or "done"
        no_output = result["planned"] > 0 and result["rendered"] == 0 and final_status != "cancelled"
        if no_output:
            final_status = "failed"
        ok = final_status == "done" and failed == 0

        if no_output:
            message = f"任务失败：设置 {result['planned']} 个，实际产出 0 个。"
        elif ok and result["shortfall"]:
            message = (
                f"任务完成：设置 {result['planned']} 个，"
                f"实际产出 {result['rendered']} 个，少 {result['shortfall']} 个。"
            )
        else:
            message = f"Job complete: status={final_status}, done={done}, failed={failed}"
        if no_output or (ok and result["shortfall"]):
            warnings = result.get("output_warnings") or []
            if warnings:
                reason = str(warnings[0].get("reason") or warnings[0].get("message") or "").strip()
                if reason:
                    message += f"原因：{reason}"
        progress_text = {"cancelled": "任务已取消"}.get(final_status, "任务完成" if ok else "任务失败")
        self.progress_updated.emit(self.STAGE_TOTAL, 100, 100, progress_text)
        self.processing_finished.emit(ok, message)

    def _stage_info(self, event: Dict[str, Any]) -> tuple[int, int, str]:
        stage = str(event.get("stage") or "")
        fallback_step, fallback_label = self.STAGE_UI_MAP.get(stage, (0, stage or "处理中"))
        step = int(event.get("stage_index") or fallback_step or 0)
        total = int(event.get("stage_total") or self.STAGE_TOTAL)
        label = str(event.get("stage_name") or fallback_label)
        return step, total, label

    def _stage_sort_key(self, stage: str) -> tuple[int, int]:
        """为并行阶段提供稳定顺序，避免按网络事件到达顺序跳转。"""
        step = self.STAGE_UI_MAP.get(stage, (self.STAGE_TOTAL + 1, ""))[0]
        try:
            sequence = tuple(self.STAGE_UI_MAP)
            order = sequence.index(stage)
        except ValueError:
            order = len(self.STAGE_UI_MAP)
        return int(step), order

    def _select_display_stage(self, preferred_stage: str = "") -> tuple[int, int, str]:
        """选择仍在执行的最早阶段，而不是显示最后收到的完成事件。"""
        active = [stage for stage in self._active_stages if stage not in self._completed_stages]
        if active:
            stage = min(active, key=self._stage_sort_key)
        else:
            pending = [
                stage for stage in self.STAGE_UI_MAP
                if stage not in self._completed_stages
            ]
            # 即使 WebSocket 是中途连接、漏掉了前面的完成事件，也要从刚完成的
            # 阶段之后继续显示，不能突然回到阶段1。
            if pending and preferred_stage in self.STAGE_UI_MAP:
                sequence = tuple(self.STAGE_UI_MAP)
                preferred_index = sequence.index(preferred_stage)
                following = [
                    item for item in pending
                    if sequence.index(item) > preferred_index
                ]
                stage = min(following, key=self._stage_sort_key) if following else preferred_stage
            else:
                stage = min(pending, key=self._stage_sort_key) if pending else preferred_stage

        if not stage:
            return 0, 0, "处理中"
        step, label = self.STAGE_UI_MAP.get(stage, (0, stage or "处理中"))
        percent = int(min(99, max(0, self._stage_progress.get(stage, 0))))
        return step, percent, label

    def _handle_event(self, event: Dict[str, Any], total: int, done: int, failed: int) -> tuple[int, int]:
        event_type = event.get("type", "notice")
        if event_type == "video_progress":
            stage = str(event.get("stage") or "")
            progress = float(event.get("percent") or event.get("progress") or 0)
            overall_value = event.get("overall_percent")
            raw_overall = float(overall_value if overall_value is not None else progress)
            self._video_overall_percent = max(self._video_overall_percent, int(raw_overall))
            overall = int(min(99, max(0, self._video_overall_percent)))
            if stage:
                self._stage_progress[stage] = progress
                if stage not in self._completed_stages:
                    self._active_stages.add(stage)
            step, _stage_total, label = self._stage_info(event)
            message = event.get("message") or label
            display_step, display_percent, display_label = self._select_display_stage(stage)
            # 100% 只保留给整个任务完成；阶段完成后的短暂等待显示为下一阶段0%。
            if display_step:
                step, step_percent = display_step, display_percent
                if step != self.STAGE_UI_MAP.get(stage, (0, ""))[0] and not message:
                    message = f"正在{display_label}"
            else:
                step_percent = int(min(99, max(0, progress)))
            self.progress_updated.emit(step, step_percent, overall, message)
            if (
                stage != self._last_progress_log_stage
                or overall - self._last_progress_log_percent >= 5
                or overall >= 100
            ):
                self.log_message.emit("INFO", f"{message}: {overall}%")
                self._last_progress_log_stage = stage
                self._last_progress_log_percent = overall
        elif event_type == "stage_complete":
            stage = str(event.get("stage") or "")
            step, _stage_total, label = self._stage_info(event)
            duration_ms = int(event.get("duration_ms") or 0)
            overall_value = event.get("overall_percent")
            raw_overall = float(overall_value if overall_value is not None else step * 10)
            self._video_overall_percent = max(self._video_overall_percent, int(raw_overall))
            overall = int(min(99, max(0, self._video_overall_percent)))
            if stage:
                self._stage_progress[stage] = 100
                self._active_stages.discard(stage)
                self._completed_stages.add(stage)
            display_step, display_percent, display_label = self._select_display_stage(stage)
            if display_step:
                self.progress_updated.emit(
                    display_step,
                    display_percent,
                    overall,
                    f"正在{display_label}",
                )
            else:
                self.progress_updated.emit(step, 99, overall, f"{label}已完成，等待下一阶段")
            suffix = f" ({duration_ms / 1000:.1f}s)" if duration_ms else ""
            self.log_message.emit("SUCCESS", f"{label}{suffix}")
        elif event_type in {"candidate_scored", "highlight_scored"}:
            title = event.get("narrative_title") or "Candidate scored"
            self.log_message.emit("INFO", f"{title}: {event.get('score', '')}")
        elif event_type == "clip_rendered":
            self.log_message.emit("SUCCESS", event.get("output_path") or "Clip rendered")
        elif event_type == "video_done":
            done += 1
            overall = int(((done + failed) / max(1, total)) * 100)
            self.progress_updated.emit(self.STAGE_TOTAL, 100, overall, event.get("video_stem") or "单剧处理完成")
            warning = str(event.get("warning") or "").strip()
            if warning:
                self.log_message.emit("WARN", warning)
            # video_done 的 overall 是批次进度；下一条 video_progress 属于新视频，
            # 不能与上一个视频的阶段进度比较。
            self._stage_progress.clear()
            self._active_stages.clear()
            self._completed_stages.clear()
            self._video_overall_percent = 0
        elif event_type == "video_failed":
            failed += 1
            self.log_message.emit("ERROR", event.get("error") or "Video failed")
        elif event_type == "job_complete":
            done = int(event.get("done") or done)
            failed = int(event.get("failed") or failed)
            self.summary_path = event.get("summary_path") or self.summary_path
            self.output_root = event.get("output_root") or self.output_root
            final_status = str(event.get("final_status") or "").lower()
            if self.output_root:
                self.output_root_updated.emit(self.output_root)
            self._finish_job(done, failed, final_status=final_status)
        elif event_type == "error":
            detail = event.get("detail") or ""
            if detail:
                self.log_message.emit("ERROR", f"{event.get('message') or 'Backend job error'}: {detail}")
            self.processing_finished.emit(False, event.get("message") or "Backend job error")
        else:
            level = str(event.get("level") or "info").upper()
            if level not in {"INFO", "WARN", "WARNING", "ERROR", "SUCCESS"}:
                level = "INFO"
            if level == "WARNING":
                level = "WARN"
            self.log_message.emit(level, event.get("message") or json.dumps(event, ensure_ascii=False))
        return done, failed
