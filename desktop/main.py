"""LocalHighlightStudio desktop entry point."""

from __future__ import annotations

import os
import shutil
import signal
import sys
import tempfile
import traceback
import warnings

from core.runtime_paths import user_config_path, user_data_root

warnings.filterwarnings("ignore")

if sys.platform == "win32":
    os.environ["QT_QPA_PLATFORM"] = "windows:fontengine=freetype"


def get_project_root() -> str:
    if getattr(sys, "frozen", False):
        # The cached Full launcher starts the onedir desktop executable.  In
        # that layout _MEIPASS points to <release>/_internal, while sidecar,
        # models, ffmpeg and data live beside the executable.
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        if os.path.isdir(os.path.join(exe_dir, "sidecar")):
            return exe_dir
        return getattr(sys, "_MEIPASS", exe_dir)
    return os.path.dirname(os.path.abspath(__file__))


PROJECT_ROOT = get_project_root()


def get_user_dir() -> str:
    """Return the root for user-owned configuration, logs, models and cache."""
    if not getattr(sys, "frozen", False) and not os.getenv("LOCALHIGHLIGHTSTUDIO_USER_DIR", "").strip():
        return PROJECT_ROOT
    return str(user_data_root())


def _parse_env_file(path: str) -> None:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                if key and key not in os.environ:
                    os.environ[key] = value.strip().strip('"').strip("'")
    except Exception as exc:
        print(f"[WARN] failed to read env file {path}: {exc}")


def _load_dotenv() -> None:
    candidates = [os.path.join(get_user_dir(), ".env"), os.path.join(PROJECT_ROOT, ".env")]
    if not getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(PROJECT_ROOT), ".env"))
    for path in candidates:
        if os.path.isfile(path):
            _parse_env_file(path)
            print(f"[INFO] loaded environment: {path}")
            return


def configure_python_paths() -> None:
    roots = [PROJECT_ROOT, os.path.dirname(PROJECT_ROOT)]
    if getattr(sys, "frozen", False):
        roots.append(getattr(sys, "_MEIPASS", PROJECT_ROOT))
    for root in reversed(roots):
        if root and root not in sys.path:
            sys.path.insert(0, root)


def setup_runtime_environment() -> str:
    """Prepare only desktop configuration and FFmpeg; backend is FastAPI sidecar."""
    config_path = str(user_config_path()) if getattr(sys, "frozen", False) else os.path.join(PROJECT_ROOT, "config.json")
    if not os.path.exists(config_path):
        os.makedirs(os.path.dirname(config_path), exist_ok=True)
        legacy_config = os.path.join(PROJECT_ROOT, "config.json")
        if getattr(sys, "frozen", False) and os.path.isfile(legacy_config):
            shutil.copy2(legacy_config, config_path)
        else:
            with open(config_path, "w", encoding="utf-8") as handle:
                handle.write('{"api_key":"","input_dir":"","ending_folder":""}')

    ffmpeg_bin = os.path.join(PROJECT_ROOT, "ffmpeg", "bin")
    os.environ["PATH"] = ffmpeg_bin + os.pathsep + os.environ.get("PATH", "")
    return config_path


def cleanup_and_exit(signum=None, frame=None) -> None:
    print("[INFO] shutting down")
    os._exit(0)


def _write_startup_error() -> str:
    path = os.path.join(tempfile.gettempdir(), "LocalHighlightStudio", "desktop-startup.log")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8", errors="replace") as handle:
        handle.write("\n--- desktop startup failure ---\n")
        traceback.print_exc(file=handle)
    return path


def _startup_trace(stage: str) -> None:
    path = os.path.join(tempfile.gettempdir(), "LocalHighlightStudio", "desktop-startup.log")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8", errors="replace") as handle:
        handle.write(f"[startup] {stage}\n")


def _preload_font_cache() -> None:
    try:
        from core.font_discovery import discover_fonts
        discover_fonts()
    except (ImportError, ModuleNotFoundError):
        pass


def main() -> None:
    signal.signal(signal.SIGINT, cleanup_and_exit)
    signal.signal(signal.SIGTERM, cleanup_and_exit)
    # Never load user .env files for frozen releases: a release must not be
    # able to inherit development-only licensing settings.
    if not getattr(sys, "frozen", False):
        _load_dotenv()
    configure_python_paths()
    config_path = setup_runtime_environment()
    _startup_trace("runtime configured")

    try:
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QFont, QIcon
        from ui.main_window import MainWindow
        from ui.dialogs.activation_dialog import ActivationDialog
        from core.local_backend_controller import LocalBackendController
        from core.license_client import LicenseClient
        from ui.styles.theme_manager import ThemeManager, apply_light_platform_theme
        _startup_trace("imports complete")

        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        app = QApplication(sys.argv)
        _startup_trace("qapplication created")
        app.setApplicationName("LocalHighlightStudio")
        app.setOrganizationName("LocalHighlightStudio")
        asset_root = getattr(sys, "_MEIPASS", PROJECT_ROOT) if getattr(sys, "frozen", False) else PROJECT_ROOT
        icon_path = os.path.join(asset_root, "assets", "LocalHighlightStudio.ico")
        if os.path.isfile(icon_path):
            app.setWindowIcon(QIcon(icon_path))
        apply_light_platform_theme(app)
        font = QFont("Microsoft YaHei", 10)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        app.setFont(font)
        _preload_font_cache()
        _startup_trace("font cache complete")
        app.setStyleSheet(ThemeManager.get_prototype_light_style())
        backend = LocalBackendController()
        base_url = backend.ensure_running()
        license_client = LicenseClient(base_url)
        license_status = license_client.status()
        if license_status.get("state") not in {"active", "dev_bypass"}:
            activation = ActivationDialog(client=license_client, allow_close=False)
            if activation.exec() != activation.DialogCode.Accepted:
                backend.stop()
                return
        window = MainWindow(config_path, backend_controller=backend)
        _startup_trace("main window created")
        window.show()
        _startup_trace("main window shown")
        sys.exit(app.exec())
    except Exception:
        path = _write_startup_error()
        print(f"Desktop startup failed. See {path}", file=sys.stderr)
        raise


if __name__ == "__main__":
    main()
