# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec —— AI Highlight Clipper 后端 sidecar。

产物：onedir 布局
    <distpath>/ai-clipper-sidecar/ai-clipper-sidecar.exe
    <distpath>/ai-clipper-sidecar/_internal/...

构建命令（在 backend/ 目录下，使用项目 venv 的 python）：
    .venv\\Scripts\\python -m PyInstaller ai-clipper-sidecar.spec \
        --distpath ../build/pyinstaller_dist/sidecar --workpath ../build/sidecar_work --noconfirm --clean

随后 electron-builder 通过 package.json 的 extraResources 把
    build/pyinstaller_dist/sidecar/ai-clipper-sidecar
整体拷贝到 resources/sidecar/ai-clipper-sidecar，由
frontend/out/main/index.js::resolvePackagedSidecarExe 定位启动。
"""
import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

# 本地包源码目录（spec 文件位于 backend/ 下，SPECPATH 即 backend/）
BACKEND_DIR = SPECPATH  # noqa: F821  (PyInstaller 注入)
PROJECT_ROOT = os.path.abspath(os.path.join(BACKEND_DIR, os.pardir))

datas = []
binaries = []
hiddenimports = []
runtime_hooks = []

# build_release.py sets this only for the PyInstaller invocation. The hook is
# compiled into the sidecar, not read from mutable runtime configuration.
if os.getenv("LOCALHIGHLIGHTSTUDIO_RELEASE_BUILD", "") == "1":
    runtime_hooks.append(os.path.join(BACKEND_DIR, "app", "core", "release_build_hook.py"))

# ---- 内置 FFmpeg：优先从项目 tools/ffmpeg/bin 随包带走，避免用户手动安装 ----
# FFmpeg is a release-level component.  It is placed once in
# <release>/ffmpeg/bin; ffmpeg_utils already searches the sidecar's parent
# directory, so bundling it here would duplicate roughly 400 MB.

# ---- Runtime data for libraries that load templates/configuration dynamically. ----
for _pkg in ("funasr", "modelscope", "open_clip", "ultralytics", "torchaudio", "faster_whisper"):
    try:
        datas += collect_data_files(_pkg, include_py_files=False)
    except Exception:
        pass

# CTranslate2 registers its own package directory before importing its extension.
# Keep its OpenMP DLL there so the isolated ASR worker can load it without Torch.
binaries += collect_dynamic_libs("ctranslate2")

# Models are a release-level component. Offline releases copy them once from
# the repository-root models/ directory; standard releases download them into
# user data. Only the small SenseVoice repair metadata is also embedded in the
# sidecar, so model_paths.py can restore files removed by antivirus software.
_sv_src = os.path.join(PROJECT_ROOT, "models", "iic", "SenseVoiceSmall")
if os.path.isdir(_sv_src):
    for _f in ("chn_jpn_yue_eng_ko_spectok.bpe.model", "am.mvn", "config.yaml", "tokens.json"):
        _fp = os.path.join(_sv_src, _f)
        if os.path.isfile(_fp):
            datas.append((_fp, "sensevoice_builtin"))

# ---- 本地业务包：显式收集全部子模块，防止动态/字符串导入被漏掉 ----
for _local in ("app", "shared"):
    try:
        hiddenimports += collect_submodules(_local)
    except Exception:
        pass

# ChromaDB imports telemetry and embedding providers dynamically. Collect the
# complete package so frozen builds contain modules such as
# chromadb.telemetry.product.posthog. Runtime also has a no-op fallback when
# an optional ChromaDB component is unavailable.
try:
    hiddenimports += collect_submodules("chromadb")
    datas += collect_data_files("chromadb", include_py_files=False)
except Exception:
    pass

# Runtime provider modules imported dynamically by model loaders. Keep this
# explicit; collecting every submodule also collects training tools and docs.
hiddenimports += [
    "websockets", "wsproto", "multipart", "python_multipart",
    "orjson", "yaml", "regex", "cv2", "PIL", "numpy", "torch",
    "torchvision", "torchaudio", "ultralytics", "lap", "funasr", "modelscope", "open_clip",
    "chromadb", "langgraph", "langchain_core", "scenedetect", "requests",
    "httpx", "cryptography",
    "app.providers.asr_worker", "faster_whisper", "ctranslate2", "av",
    "chromadb.utils.embedding_functions",
    "chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2",
    "onnxruntime", "onnxruntime.capi.onnxruntime_pybind11_state",
]

# ---- regex 模块循环导入修复（CLIP/open_clip 依赖 regex，PyInstaller 打包后 _regex 循环导入）----
for _pkg in ("regex",):
    try:
        hiddenimports += collect_submodules(_pkg)
    except Exception:
        pass

# ---- uvicorn 在运行时按字符串选择 loop/protocol/lifespan 实现，需显式声明 ----
hiddenimports += [
    "uvicorn.logging",
    "uvicorn.loops", "uvicorn.loops.auto", "uvicorn.loops.asyncio",
    "uvicorn.protocols", "uvicorn.protocols.http", "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl", "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto", "uvicorn.protocols.websockets.wsproto_impl",
    "uvicorn.lifespan", "uvicorn.lifespan.on", "uvicorn.lifespan.off",
    "aiosqlite",
]

a = Analysis(
    [os.path.join(BACKEND_DIR, "sidecar_launcher.py")],
    pathex=[BACKEND_DIR],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=runtime_hooks,
    # FunASR's registration decorators inspect the classes' source lines.
    module_collection_mode={"funasr": "pyz+py"},
    excludes=[
        "PyQt5", "PyQt6", "PySide2", "PySide6",
        "sphinx", "IPython", "jupyter", "notebook", "tensorflow",
        "pythoncom", "pywintypes", "win32com",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ai-clipper-sidecar",
    console=False,           # 控制台程序；Electron spawn 时 windowsHide:true 不会弹出黑窗
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# 排除编译期静态库（.lib）和测试数据，运行时不需要，可大幅减小体积（torch 的 dnnl.lib 624MB 等）
def _binary_priority(entry):
    """Prefer package-native DLL locations when hooks collect one source twice."""
    dest = entry[0].replace("\\", "/").lower()
    if dest.startswith(("torch/lib/", "ctranslate2/")):
        return 0
    if "/numpy.libs/" in f"/{dest}" or "/scipy.libs/" in f"/{dest}":
        return 1
    return 2


_binaries_filtered = []
_binary_sources = set()
for _entry in sorted(a.binaries, key=_binary_priority):
    _dest, _src, _kind = _entry
    if _dest.lower().endswith(".lib"):
        continue
    _source_key = os.path.normcase(os.path.realpath(_src))
    if _source_key in _binary_sources:
        continue
    _binary_sources.add(_source_key)
    _binaries_filtered.append(_entry)
_datas_filtered = [
    (dest, src, kind)
    for dest, src, kind in a.datas
    if not any(p in dest.replace("\\", "/").lower() for p in ("tests/", "test_data/", "/tests/"))
]

coll = COLLECT(
    exe,
    _binaries_filtered,
    _datas_filtered,
    a.zipfiles,
    name="ai-clipper-sidecar",
)
