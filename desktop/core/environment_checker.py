"""Desktop-side checks for the local media runtime."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys


_HIDDEN_PROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class EnvironmentChecker:
    """Check FFmpeg and GPU availability without legacy pipeline imports."""

    @staticmethod
    def check() -> dict:
        ffmpeg_path = EnvironmentChecker._find_ffmpeg()
        encoders = EnvironmentChecker._ffmpeg_encoders(ffmpeg_path)
        return {
            # The backend uses the bundled tools/ffmpeg runtime when present.
            # Keep this desktop diagnostic on the same lookup path so it does
            # not report a false "not installed" result for a portable build.
            "ffmpeg": bool(ffmpeg_path),
            "ffmpeg_path": ffmpeg_path or "",
            "nvenc": "h264_nvenc" in encoders,
            "amf": "h264_amf" in encoders,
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
        exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
        candidates: list[Path | str] = []

        configured_dir = os.getenv("FFMPEG_BIN_DIR", "").strip()
        if configured_dir:
            candidates.append(Path(configured_dir) / exe_name)

        # Source tree: the backend resolves this exact bundled runtime.
        desktop_dir = Path(__file__).resolve().parents[1]
        project_root = desktop_dir.parent
        candidates.extend((
            project_root / "tools" / "ffmpeg" / "bin" / exe_name,
            project_root / "ffmpeg" / "bin" / exe_name,
            desktop_dir / "ffmpeg" / "bin" / exe_name,
            project_root / "ffmpeg-8.1-essentials_build" / "bin" / exe_name,
        ))

        # Packaged builds put data either beside the executable or under
        # PyInstaller's extraction directory.
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            mei_dir = Path(getattr(sys, "_MEIPASS", exe_dir)).resolve()
            for root in (mei_dir, exe_dir):
                candidates.extend((
                    root / "ffmpeg" / "bin" / exe_name,
                    root / "_internal" / "ffmpeg" / "bin" / exe_name,
                    root / "tools" / "ffmpeg" / "bin" / exe_name,
                ))

        on_path = shutil.which(exe_name)
        if on_path:
            candidates.append(on_path)
        candidates.append("ffmpeg")

        # Preserve order (the bundled runtime must win) while removing aliases.
        unique: list[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            value = str(candidate)
            key = os.path.normcase(os.path.normpath(value))
            if key not in seen:
                unique.append(value)
                seen.add(key)
        return unique

    @staticmethod
    def _find_ffmpeg() -> str | None:
        for path in EnvironmentChecker._ffmpeg_candidates():
            try:
                result = subprocess.run(
                    [path, "-version"], capture_output=True, text=True, timeout=5,
                    creationflags=_HIDDEN_PROCESS_FLAGS,
                )
                if result.returncode == 0:
                    return path
            except Exception:
                continue
        return None

    @staticmethod
    def _check_ffmpeg() -> bool:
        return EnvironmentChecker._find_ffmpeg() is not None

    @staticmethod
    def _ffmpeg_encoders(ffmpeg_path: str | None) -> str:
        if not ffmpeg_path:
            return ""
        try:
            result = subprocess.run(
                [ffmpeg_path, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=10,
                creationflags=_HIDDEN_PROCESS_FLAGS,
            )
            return result.stdout.lower() if result.returncode == 0 else ""
        except Exception:
            return ""


def normalize_path(path: str) -> str:
    return path.replace("\\", "/") if path else path
