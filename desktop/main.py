"""
高光视频处理工具 - 主程序入口
基于 PyQt6 的桌面前端，用于调用 highlight_pipeline_merged.py
"""

import sys
import os
import warnings
import shutil
from importlib import import_module

warnings.filterwarnings('ignore')

if sys.platform == 'win32':
    
    os.environ['QT_QPA_PLATFORM'] = 'windows:fontengine=freetype'


def get_project_root():
    """获取程序运行根目录"""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    else:
        return os.path.dirname(os.path.abspath(__file__))


PROJECT_ROOT = get_project_root()

def _get_env_paths():
    if getattr(sys, 'frozen', False):
        paths = []
        mei_dir = getattr(sys, '_MEIPASS', None)
        if mei_dir:
            paths.append(os.path.join(mei_dir, '.env'))
        paths.append(os.path.join(PROJECT_ROOT, '.env'))
        return paths
    return [os.path.join(os.path.dirname(PROJECT_ROOT), '.env')]

def _parse_env_file(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if '=' not in line:
                    continue
                key, _, value = line.partition('=')
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except Exception as e:
        print(f"[WARN] 读取.env失败 {path}: {e}")

def _load_dotenv():
    for env_path in _get_env_paths():
        if os.path.isfile(env_path):
            _parse_env_file(env_path)
            print(f"[INFO] 加载环境配置: {env_path}")
            return
    print("[WARN] 未找到.env文件")

_load_dotenv()

def configure_python_paths():
    """Expose frontend and backend packages in development and frozen builds."""
    if getattr(sys, 'frozen', False):
        import_roots = [
            PROJECT_ROOT,
            getattr(sys, '_MEIPASS', PROJECT_ROOT),
        ]
    else:
        import_roots = [
            os.path.dirname(PROJECT_ROOT),
            PROJECT_ROOT,
            os.path.join(PROJECT_ROOT, "core"),
            os.path.join(PROJECT_ROOT, "ui"),
        ]

    for import_root in reversed(import_roots):
        if import_root and import_root not in sys.path:
            sys.path.insert(0, import_root)


configure_python_paths()


def setup_runtime_environment():
    """运行时自动创建目录、配置和解压所需文件到当前目录"""
    config_path = os.path.join(PROJECT_ROOT, 'config.json')
    if not os.path.exists(config_path):
        default_config = '''{
    "api_key": "",
    "client_id": "",
    "auth_config_version": 1,
    "input_dir": "",
    "ending_video": "",
    "duration_max": 12.0,
    "duration_min": 1.1,
    "output_number": 60
}'''
        with open(config_path, 'w', encoding='utf-8') as f:
            f.write(default_config)
        print(f"[INFO] 已创建配置文件: {config_path}")

    ffmpeg_bin = os.path.join(PROJECT_ROOT, 'ffmpeg', 'bin')
    ffmpeg_exe = os.path.join(ffmpeg_bin, 'ffmpeg.exe')
    if not os.path.exists(ffmpeg_exe):
        print(f"[INFO] 正在解压 FFmpeg...")
        extract_from_bundle('ffmpeg/bin/ffmpeg.exe', ffmpeg_bin)
        extract_from_bundle('ffmpeg/bin/ffprobe.exe', ffmpeg_bin)
        extract_from_bundle('ffmpeg/bin/ffplay.exe', ffmpeg_bin)
        print(f"[INFO] FFmpeg 解压完成")

    if getattr(sys, 'frozen', False):
        back_project_dir = os.path.join(PROJECT_ROOT, 'back_project')
        if not os.path.exists(back_project_dir):
            os.makedirs(back_project_dir, exist_ok=True)
        
        backend_files = [
            'back_project/highlight_pipeline_merged.py',
            'back_project/highlight_plan.py',
            'back_project/highlight_extractor.py',
            'back_project/config.py',
            'back_project/coze_api.py',
            'back_project/pipeline.py',
            'back_project/pipeline_events.py',
            'back_project/output_resolution.py',
            'back_project/source_tail_assets.py',
            'back_project/utils.py',
            'back_project/video_utils.py',
            'back_project/__init__.py',
            'back_project/media_probe.py',
            'back_project/bitrate_policy.py',
            'back_project/video_commands.py',
            'back_project/video_compress.py',
            'back_project/video_concat.py',
            'back_project/video_cut.py',
            'back_project/video_watermark.py',
            'back_project/video_ending.py',
            'back_project/video_tail_probe.py',
            'back_project/video_tail_trim.py',
            'back_project/watermark_template.py',
            'back_project/log_server.py',
        ]
        
        for src_path in backend_files:
            dest_path = os.path.join(PROJECT_ROOT, src_path)
            if not os.path.exists(dest_path):
                extract_from_bundle(src_path, os.path.dirname(dest_path))
                print(f"[INFO] 已提取: {src_path}")
    else:
        back_project_dir = os.path.join(os.path.dirname(PROJECT_ROOT), 'back_project')

    os.environ['PATH'] = ffmpeg_bin + os.pathsep + os.environ.get('PATH', '')

    backend_script = os.path.join(back_project_dir, 'highlight_pipeline_merged.py')
    return PROJECT_ROOT, config_path, backend_script


def extract_from_bundle(src_path, dest_dir):
    """从打包资源中提取文件到目标目录"""
    if getattr(sys, 'frozen', False):
        bundle_dir = sys._MEIPASS
        src_full_path = os.path.join(bundle_dir, src_path)
        if os.path.exists(src_full_path):
            os.makedirs(dest_dir, exist_ok=True)
            shutil.copy(src_full_path, dest_dir)
            return True
    return False


def _consume_backend_dir_arg() -> str:
    if '--backend-dir' not in sys.argv:
        return ""
    index = sys.argv.index('--backend-dir')
    if index + 1 >= len(sys.argv):
        raise ValueError("--backend-dir missing directory")
    backend_dir = os.path.abspath(sys.argv[index + 1])
    del sys.argv[index:index + 2]
    return backend_dir


def run_backend_process():
    """在打包后的同一个 exe 内运行后端，避免依赖用户电脑安装 Python。"""
    requested_backend_dir = _consume_backend_dir_arg()
    if requested_backend_dir:
        backend_dir = requested_backend_dir
        if not os.path.isfile(
            os.path.join(backend_dir, 'highlight_pipeline_merged.py')
        ):
            raise FileNotFoundError(f"Invalid external backend: {backend_dir}")
        ffmpeg_bin = os.path.join(
            os.path.dirname(backend_dir),
            'ffmpeg-8.1-essentials_build',
            'bin',
        )
    elif getattr(sys, 'frozen', False):
        bundle_dir = sys._MEIPASS
        backend_dir = os.path.join(bundle_dir, 'back_project')
        ffmpeg_bin = os.path.join(bundle_dir, 'ffmpeg', 'bin')
    else:
        backend_dir = os.path.join(os.path.dirname(PROJECT_ROOT), 'back_project')
        ffmpeg_bin = os.path.join(PROJECT_ROOT, 'ffmpeg', 'bin')
    
    while backend_dir in sys.path:
        sys.path.remove(backend_dir)
    sys.path.insert(0, backend_dir)
    for module_name in (
        'highlight_pipeline_merged',
        'pipeline',
        'coze_api',
        'highlight_plan',
    ):
        sys.modules.pop(module_name, None)

    os.environ['PATH'] = ffmpeg_bin + os.pathsep + os.environ.get('PATH', '')

    backend_module = import_module('highlight_pipeline_merged')
    print(f"[backend-module] highlight_pipeline_merged={backend_module.__file__}")
    backend_module.main()


def cleanup_and_exit(signum=None, frame=None):
    """清理并退出程序"""
    print("[INFO] 正在清理资源并退出...")
    import os
    os._exit(0)


def _preload_font_cache():
    try:
        from core.font_discovery import discover_fonts
        discover_fonts()
    except (ImportError, ModuleNotFoundError):
        pass


def main():
    import signal
    
    signal.signal(signal.SIGINT, cleanup_and_exit)
    signal.signal(signal.SIGTERM, cleanup_and_exit)
    
    version = "1.0.0"
    ver_file = os.path.join(PROJECT_ROOT, 'version_info.txt')
    if os.path.exists(ver_file):
        try:
            with open(ver_file, 'r', encoding='utf-8') as f:
                for line in f:
                    if line.startswith('version='):
                        version = line.strip().split('=')[1]
                        break
        except Exception:
            pass
    print(f"[INFO] 高光视频处理工具 v{version}")
    print(f"[INFO] 程序目录: {PROJECT_ROOT}")
    print(f"[INFO] 初始化运行环境...")

    _, config_path, backend_script = setup_runtime_environment()

    try:
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QFont
    except ImportError:
        print("错误: PyQt6 未安装")
        print("请运行: pip install PyQt6")
        sys.exit(1)

    from ui.main_window import MainWindow
    from ui.styles.theme_manager import ThemeManager

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)

    app = QApplication(sys.argv)
    app.setApplicationName("高光视频处理工具")
    app.setOrganizationName("HighlightEditor")

    font = QFont()
    font.setFamily("Microsoft YaHei")
    font.setPointSize(10)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
    app.setFont(font)

    _preload_font_cache()

    app.setStyleSheet(ThemeManager.get_prototype_light_style())

    window = MainWindow(backend_script, config_path)
    window.show()

    exit_code = app.exec()
    print(f"[INFO] 应用程序退出，退出码: {exit_code}")
    
    import gc
    gc.collect()
    
    import time
    time.sleep(0.1)
    
    os._exit(exit_code)


if __name__ == '__main__':
    if '--backend-worker' in sys.argv:
        sys.argv.remove('--backend-worker')
        setup_runtime_environment()
        run_backend_process()
    else:
        main()
