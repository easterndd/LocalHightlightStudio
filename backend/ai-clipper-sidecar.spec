# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec —— AI Highlight Clipper 后端 sidecar。

产物：onedir 布局
    <distpath>/ai-clipper-sidecar/ai-clipper-sidecar.exe
    <distpath>/ai-clipper-sidecar/_internal/...

构建命令（在 backend/ 目录下，使用项目 venv 的 python）：
    .venv\\Scripts\\python -m PyInstaller ai-clipper-sidecar.spec \
        --distpath ../dist/sidecar_build --workpath ../build/sidecar_work --noconfirm --clean

随后 electron-builder 通过 package.json 的 extraResources 把
    dist/sidecar_build/ai-clipper-sidecar
整体拷贝到 resources/sidecar/ai-clipper-sidecar，由
frontend/out/main/index.js::resolvePackagedSidecarExe 定位启动。
"""
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules, collect_data_files

# 本地包源码目录（spec 文件位于 backend/ 下，SPECPATH 即 backend/）
BACKEND_DIR = SPECPATH  # noqa: F821  (PyInstaller 注入)
PROJECT_ROOT = os.path.abspath(os.path.join(BACKEND_DIR, os.pardir))

datas = []
binaries = []
hiddenimports = []

# ---- 内置 FFmpeg：优先从项目 tools/ffmpeg/bin 随包带走，避免用户手动安装 ----
_ffmpeg_bin = os.path.join(PROJECT_ROOT, "tools", "ffmpeg", "bin")
if os.path.isdir(_ffmpeg_bin):
    for _name in ("ffmpeg.exe", "ffprobe.exe", "ffplay.exe"):
        _fp = os.path.join(_ffmpeg_bin, _name)
        if os.path.isfile(_fp):
            datas.append((_fp, os.path.join("ffmpeg", "bin")))

# ---- 重型 / 动态依赖：用 collect_all 收集数据文件、二进制、子模块 ----
# collect_all 对未安装的包会抛异常，统一 try 吞掉，保证 spec 可移植。
_HEAVY_PACKAGES = [
    "uvicorn", "fastapi", "starlette", "pydantic", "pydantic_core",
    "aiosqlite", "structlog", "httpx", "httpcore", "h11", "anyio", "sniffio",
    "numpy", "cv2", "PIL",
    "torch", "torchvision", "torchaudio",
    "ultralytics", "funasr", "open_clip",
    "chromadb", "langgraph", "langchain_core", "langchain_core.language_models",
    "onnxruntime", "tokenizers", "transformers", "huggingface_hub", "safetensors",
    "scenedetect", "multipart", "python_multipart",
    "yaml", "pandas", "requests", "tqdm", "sympy", "networkx",
    "pypika", "tenacity", "bcrypt", "orjson", "posthog", "mmh3",
    "opentelemetry", "cryptography",
]
for _pkg in _HEAVY_PACKAGES:
    try:
        _d, _b, _h = collect_all(_pkg)
        datas += _d
        binaries += _b
        hiddenimports += _h
    except Exception:
        pass

# ---- SenseVoice 关键小文件内置打包（防杀毒软件如360删除外置 .model 文件）----
# model.pt 893MB 不内置（太大且一般不被删）；bpe.model/am.mvn/config.yaml/tokens.json 共~1MB 内置，
# sidecar 启动时若外置目录缺这些文件，从内置自动恢复。
import os as _os
_sv_src = _os.path.join(BACKEND_DIR, "build_assets", "models", "iic", "SenseVoiceSmall")
if _os.path.isdir(_sv_src):
    for _f in ("chn_jpn_yue_eng_ko_spectok.bpe.model", "am.mvn", "config.yaml", "tokens.json"):
        _fp = _os.path.join(_sv_src, _f)
        if _os.path.isfile(_fp):
            datas.append((_fp, "sensevoice_builtin"))

# ---- 本地业务包：显式收集全部子模块，防止动态/字符串导入被漏掉 ----
for _local in ("app", "shared"):
    try:
        hiddenimports += collect_submodules(_local)
    except Exception:
        pass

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
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ai-clipper-sidecar",
    console=True,           # 控制台程序；Electron spawn 时 windowsHide:true 不会弹出黑窗
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# 排除编译期静态库（.lib）和测试数据，运行时不需要，可大幅减小体积（torch 的 dnnl.lib 624MB 等）
_binaries_filtered = [
    (dest, src, kind)
    for dest, src, kind in a.binaries
    if not dest.lower().endswith(".lib")
]
_datas_filtered = [
    (dest, src, kind)
    for dest, src, kind in a.datas
    if not any(p in dest.lower() for p in ("tests/", "test_data/", "/tests/"))
]

coll = COLLECT(
    exe,
    _binaries_filtered,
    _datas_filtered,
    a.zipfiles,
    name="ai-clipper-sidecar",
)
