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

    def __init__(self, config, backend: LocalBackendController | None = None):
        super().__init__()
        self.config = config
        self.backend = backend or LocalBackendController()
        self._current_task_id = None
        self._stop_flag = False
        self._continue_batch_after_exit = False

    def run(self) -> None:
        started = time.time()
        try:
            self.progress_updated.emit(0, 0, 0, "Starting local backend")
            base_url = self.backend.ensure_running()
            self.log_message.emit("INFO", f"Local backend ready: {base_url}")

            payload = self._build_create_job_payload()
            self.progress_updated.emit(1, 0, 5, "Creating backend job")
            response = requests.post(f"{base_url}/api/jobs", json=payload, timeout=30)
            response.raise_for_status()
            data = response.json()
            self._current_task_id = data["job_id"]
            total = int(data.get("total") or 1)
            self.log_message.emit("INFO", f"Job created: {self._current_task_id}")

            self._listen_for_progress(total)
        except Exception as exc:
            self.processing_finished.emit(False, f"Backend job failed: {exc}")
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
        a = max(0, min(50, output_number // 6))
        b = max(0, min(50, output_number // 2))
        c = max(0, min(50, output_number - a - b))
        if a + b + c <= 0:
            b = 1

        output_dir = getattr(self.config, "output_dir", None)
        if not output_dir and folder_path:
            output_dir = os.path.join(os.path.dirname(folder_path), "LocalHighlightStudio_Output")

        return {
            "folder_path": folder_path,
            "episode_range": max(1, int(getattr(self.config, "episode_end", 15) or 15)),
            "episode_start": max(1, int(getattr(self.config, "episode_start", 1) or 1)),
            "episode_end": max(1, int(getattr(self.config, "episode_end", 15) or 15)),
            "clip_count_a": a,
            "clip_count_b": b,
            "clip_count_c": c,
            "first_episode_clips": 1,
            "first_episode_random": False,
            "user_name": getattr(self.config, "user_name", "name") or "name",
            "output_dir": output_dir,
            "watermark_enabled": bool(getattr(self.config, "watermark_enabled", True)),
            "watermark_template_id": getattr(self.config, "watermark_template_id", "") or "default_portrait",
            "watermark_template_path": getattr(self.config, "watermark_template_path", "") or "",
            "highlight_mode": getattr(self.config, "highlight_mode", "") or "keep_source_tail_only",
            "output_resolution_mode": getattr(self.config, "output_resolution_mode", "") or "source",
            "output_resolution_preset": getattr(self.config, "output_resolution_preset", "") or "720p",
            "output_width": int(getattr(self.config, "output_width", 0) or 0),
            "output_height": int(getattr(self.config, "output_height", 0) or 0),
        }

    def _listen_for_progress(self, total: int) -> None:
        try:
            import websocket
        except ImportError as exc:
            raise RuntimeError("Missing dependency: websocket-client") from exc

        url = f"{self.backend.ws_base_url}/api/ws/jobs/{self._current_task_id}"
        ws = websocket.create_connection(url, timeout=10)
        done = 0
        failed = 0
        try:
            while not self._stop_flag:
                raw = ws.recv()
                if not raw:
                    continue
                event = json.loads(raw)
                done, failed = self._handle_event(event, total, done, failed)
                if event.get("type") in {"job_complete", "error"}:
                    break
        finally:
            ws.close()

    def _handle_event(self, event: Dict[str, Any], total: int, done: int, failed: int) -> tuple[int, int]:
        event_type = event.get("type", "notice")
        if event_type == "video_progress":
            progress = float(event.get("percent") or event.get("progress") or 0)
            overall = int(min(99, max(0, progress)))
            self.progress_updated.emit(3, overall, overall, event.get("stage") or "Processing")
        elif event_type == "stage_complete":
            self.log_message.emit("SUCCESS", event.get("stage") or "Stage complete")
        elif event_type in {"candidate_scored", "highlight_scored"}:
            title = event.get("narrative_title") or "Candidate scored"
            self.log_message.emit("INFO", f"{title}: {event.get('score', '')}")
        elif event_type == "clip_rendered":
            self.log_message.emit("SUCCESS", event.get("output_path") or "Clip rendered")
        elif event_type == "video_done":
            done += 1
            overall = int(((done + failed) / max(1, total)) * 100)
            self.progress_updated.emit(9, 100, overall, event.get("video_stem") or "Video done")
        elif event_type == "video_failed":
            failed += 1
            self.log_message.emit("ERROR", event.get("error") or "Video failed")
        elif event_type == "job_complete":
            done = int(event.get("done") or done)
            failed = int(event.get("failed") or failed)
            self.progress_updated.emit(10, 100, 100, "Job complete")
            self.processing_finished.emit(failed == 0, f"Job complete: done={done}, failed={failed}")
        elif event_type == "error":
            self.processing_finished.emit(False, event.get("message") or "Backend job error")
        else:
            self.log_message.emit("INFO", event.get("message") or json.dumps(event, ensure_ascii=False))
        return done, failed
