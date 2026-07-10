"""Local FastAPI backend lifecycle helpers for the PyQt desktop shell."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import IO, Optional

import requests


class LocalBackendController:
    """Start or reuse the local FastAPI backend used by LocalHighlightStudio."""

    REQUIRED_CAPABILITIES = {
        "output_root_contract",
        "artifact_cleanup",
        "job_user_name_contract",
    }

    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.host = host
        self.port = port
        self.process: Optional[subprocess.Popen] = None
        self._log_handle: Optional[IO[str]] = None
        self._log_path: Optional[Path] = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def ws_base_url(self) -> str:
        return f"ws://{self.host}:{self.port}"

    def ensure_running(self, timeout_sec: float = 90.0) -> str:
        """Return the backend base URL, starting a local sidecar if needed."""
        if self.is_healthy():
            return self.base_url

        self.port = self._find_available_port(self.port)
        backend_dir = self._backend_dir()
        env = os.environ.copy()
        env.setdefault("LICENSE_DEV_SKIP", "on")
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env["PYTHONPATH"] = str(backend_dir.parent)
        build_models_dir = backend_dir / "build_assets" / "models"
        project_models_dir = backend_dir.parent / "models"
        env.setdefault(
            "AICLIP_MODELS_DIR",
            str(build_models_dir if build_models_dir.is_dir() else project_models_dir),
        )
        self._prepare_log_file()

        self.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                self.host,
                "--port",
                str(self.port),
            ],
            cwd=str(backend_dir),
            env=env,
            stdout=self._log_handle or subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            if self.is_healthy():
                return self.base_url
            if self.process and self.process.poll() is not None:
                raise RuntimeError(
                    "Local backend exited during startup"
                    f"{self._format_log_tail()}"
                )
            time.sleep(0.4)

        # Windows can occasionally report transient socket accept failures while
        # uvicorn is already up. Give a live process one longer final probe
        # before failing the first job in a batch.
        if self.process and self.process.poll() is None and self.is_healthy(timeout=10.0):
            return self.base_url

        raise TimeoutError(
            f"Local backend did not become healthy within {timeout_sec:.0f}s"
            f"{self._format_log_tail()}"
        )

    def is_healthy(self, timeout: float = 3.0) -> bool:
        try:
            response = requests.get(f"{self.base_url}/health", timeout=timeout)
            if response.status_code != 200:
                return False
            payload = response.json()
            capabilities = payload.get("capabilities") or {}
            return (
                payload.get("status") == "ok"
                and all(capabilities.get(name) is True for name in self.REQUIRED_CAPABILITIES)
            )
        except requests.RequestException:
            return False
        except ValueError:
            return False

    def stop(self) -> None:
        if not self.process or self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
        finally:
            self._close_log_file()

    @staticmethod
    def _backend_dir() -> Path:
        return Path(__file__).resolve().parents[2] / "backend"

    def _prepare_log_file(self) -> None:
        self._close_log_file()
        log_dir = Path(tempfile.gettempdir()) / "LocalHighlightStudio"
        log_dir.mkdir(parents=True, exist_ok=True)
        self._log_path = log_dir / f"backend-startup-{int(time.time())}.log"
        self._log_handle = self._log_path.open("w", encoding="utf-8", errors="replace")

    def _close_log_file(self) -> None:
        if self._log_handle:
            try:
                self._log_handle.close()
            finally:
                self._log_handle = None

    def _format_log_tail(self, max_lines: int = 40) -> str:
        if self._log_handle:
            self._log_handle.flush()
        if not self._log_path or not self._log_path.exists():
            return ""
        lines = self._log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = "\n".join(lines[-max_lines:]).strip()
        if not tail:
            return f"\nBackend log: {self._log_path}"
        return f"\nBackend log: {self._log_path}\n{tail}"

    @staticmethod
    def _find_available_port(preferred: int) -> int:
        for port in [preferred, *range(8766, 8799)]:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.2)
                if sock.connect_ex(("127.0.0.1", port)) != 0:
                    return port
        raise RuntimeError("No free local backend port found")
