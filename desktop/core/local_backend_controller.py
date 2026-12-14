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

from core.runtime_paths import user_cache_dir, user_data_root, user_logs_dir, user_models_dir


def _hidden_process_kwargs() -> dict[str, object]:
    """Prevent the bundled backend and its console children from flashing."""
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    return {
        "creationflags": subprocess.CREATE_NO_WINDOW,
        "startupinfo": startupinfo,
    }


class LocalBackendController:
    """Start or reuse the local FastAPI backend used by LocalHighlightStudio."""

    REQUIRED_CAPABILITIES = {
        "output_root_contract",
        "artifact_cleanup",
        "job_user_name_contract",
        "model_download",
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
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        if getattr(sys, "frozen", False):
            env.pop("LICENSE_DEV_SKIP", None)
            env["LOCALHIGHLIGHTSTUDIO_BUILD_FLAVOR"] = "release"
            data_root = user_data_root() / "data"
            data_root.mkdir(parents=True, exist_ok=True)
        else:
            data_root = backend_dir.parent / "backend" / "data"
        env.setdefault("AI_CLIPPER_DATA_DIR", str(data_root))
        cache_dir = user_cache_dir()
        env.setdefault("HF_HOME", str(cache_dir / "huggingface"))
        env.setdefault("MODELSCOPE_CACHE", str(cache_dir / "modelscope"))
        env["PYTHONPATH"] = str(backend_dir.parent)
        project_models_dir = backend_dir.parent / "models"
        packaged_models_dir = self._packaged_root() / "models"
        downloaded_models_dir = user_models_dir()
        env.setdefault(
            "AICLIP_MODELS_DIR",
            str(
                packaged_models_dir
                if packaged_models_dir.is_dir()
                else (
                    # Development UI and backend must share the same project-level
                    # models directory. build_assets is a release/build input,
                    # not the user's download destination.
                    project_models_dir if not getattr(sys, "frozen", False) else downloaded_models_dir
                )
            ),
        )
        self._prepare_log_file()

        command = self._backend_command(backend_dir)
        self.process = subprocess.Popen(
            [*command, "--host", self.host, "--port", str(self.port)],
            cwd=str(self._packaged_root() if getattr(sys, "frozen", False) else backend_dir),
            env=env,
            stdout=self._log_handle or subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_hidden_process_kwargs(),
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
            healthy = (
                payload.get("status") == "ok"
                and all(capabilities.get(name) is True for name in self.REQUIRED_CAPABILITIES)
                and (not getattr(sys, "frozen", False) or capabilities.get("license_enforcement") is True)
            )
            if not healthy:
                return False

            # Do not attach a new desktop shell to an older backend that only
            # implements the legacy ``activated/dev_skip`` response. It makes
            # the shell interpret a development backend as an unactivated one.
            license_response = requests.get(f"{self.base_url}/license/status", timeout=timeout)
            if license_response.status_code != 200:
                return False
            license_status = license_response.json()
            return (
                isinstance(license_status, dict)
                and isinstance(license_status.get("state"), str)
                and license_status.get("enforcement") in {"development", "required"}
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
            self.process.wait(timeout=5)
        finally:
            self._close_log_file()

    @staticmethod
    def _backend_dir() -> Path:
        return Path(__file__).resolve().parents[2] / "backend"

    @staticmethod
    def _packaged_root() -> Path:
        """Return the release directory containing the desktop executable."""
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            # PyInstaller onedir keeps _MEIPASS at <release>/_internal, but
            # the application components are siblings of the executable.
            if (exe_dir / "sidecar").is_dir():
                return exe_dir
            return Path(getattr(sys, "_MEIPASS", exe_dir))
        return Path(__file__).resolve().parents[2]

    def _backend_command(self, backend_dir: Path) -> list[str]:
        """Use the bundled sidecar in a frozen release, Python in development."""
        if getattr(sys, "frozen", False):
            sidecar = self._packaged_root() / "sidecar" / "ai-clipper-sidecar.exe"
            if not sidecar.is_file():
                raise FileNotFoundError(f"Bundled backend sidecar not found: {sidecar}")
            return [str(sidecar), str(self.port)]
        return [sys.executable, "-m", "uvicorn", "app.main:app"]

    def _prepare_log_file(self) -> None:
        self._close_log_file()
        log_dir = user_logs_dir()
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
