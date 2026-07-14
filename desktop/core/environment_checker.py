"""Desktop-side checks for the local media runtime."""

from __future__ import annotations

import os
import subprocess
import sys


_HIDDEN_PROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class EnvironmentChecker:
    """Check FFmpeg and GPU availability without legacy pipeline imports."""

    @staticmethod
    def check() -> dict:
        return {
            "ffmpeg": EnvironmentChecker._check_ffmpeg(),
            "nvenc": EnvironmentChecker._check_nvenc(),
            "cuda": EnvironmentChecker._check_cuda(),
        }

    @staticmethod
    def _check_cuda() -> bool:
        try:
            result = subprocess.run(
                ["nvidia-smi"], capture_output=True, text=True, timeout=5,
                creationflags=_HIDDEN_PROCESS_FLAGS,
            )
            return result.returncode == 0
        except Exception:
            return False

    @staticmethod
    def get_system_info() -> dict:
        info = {"python_version": sys.version, "platform": sys.platform,
                "gpu_name": "N/A", "gpu_memory": "N/A"}
        try:
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=5,
                creationflags=_HIDDEN_PROCESS_FLAGS,
            )
            if result.returncode == 0 and result.stdout.strip():
                info["gpu_name"] = result.stdout.strip()
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5,
                creationflags=_HIDDEN_PROCESS_FLAGS,
            )
            if result.returncode == 0 and result.stdout.strip():
                info["gpu_memory"] = result.stdout.strip() + " MB"
        except Exception:
            pass
        return info

    @staticmethod
    def _ffmpeg_candidates() -> list[str]:
        project_root = os.path.dirname(os.path.dirname(__file__))
        return [
            "ffmpeg",
            os.path.join(project_root, "ffmpeg", "bin", "ffmpeg.exe"),
            os.path.join(os.path.dirname(project_root), "ffmpeg-8.1-essentials_build", "bin", "ffmpeg.exe"),
        ]

    @staticmethod
    def _check_ffmpeg() -> bool:
        for path in EnvironmentChecker._ffmpeg_candidates():
            try:
                result = subprocess.run(
                    [path, "-version"], capture_output=True, text=True, timeout=5,
                    creationflags=_HIDDEN_PROCESS_FLAGS,
                )
                if result.returncode == 0:
                    return True
            except Exception:
                continue
        return False

    @staticmethod
    def _check_nvenc() -> bool:
        for path in EnvironmentChecker._ffmpeg_candidates():
            try:
                result = subprocess.run(
                    [path, "-encoders"], capture_output=True, text=True, timeout=10,
                    creationflags=_HIDDEN_PROCESS_FLAGS,
                )
                if result.returncode == 0 and "nvenc" in result.stdout.lower():
                    return True
            except Exception:
                continue
        return False


def normalize_path(path: str) -> str:
    return path.replace("\\", "/") if path else path
