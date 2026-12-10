"""Load the optional Windows HIP build in an isolated ASR worker."""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

_DLL_HANDLES: list[Any] = []
_NATIVE_LIBRARIES: list[Any] = []


def runtime_root() -> Path:
    configured = os.getenv("LHS_ASR_ROCM_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    user_dir = os.environ.get("LOCALAPPDATA", "").strip()
    return (Path(user_dir) if user_dir else Path.home()) / "LocalHighlightStudio" / "amd-asr"


def load_ctranslate2() -> ModuleType:
    """Load the HIP wheel's DLLs and Python package without importing CUDA CT2."""
    import ctypes

    root = runtime_root()
    package = root / "ctranslate2"
    if not (package / "__init__.py").is_file():
        raise RuntimeError(f"AMD Whisper 组件未安装: {root}")
    if "ctranslate2" in sys.modules:
        raise RuntimeError("无法在同一工作进程中切换 Whisper GPU 后端")
    core = root / "_rocm_sdk_core" / "bin"
    libraries = root / "_rocm_sdk_libraries_custom" / "bin"
    if not (core / "amdhip64_7.dll").is_file() or not (libraries / "hipblas.dll").is_file():
        raise RuntimeError("AMD Whisper 组件缺少匹配的 ROCm 7.2 运行库")

    for directory in (core, libraries, package):
        _DLL_HANDLES.append(os.add_dll_directory(str(directory)))
    os.environ["PATH"] = os.pathsep.join([str(core), str(libraries), os.environ.get("PATH", "")])
    # Load exact paths before the extension resolves dependencies by filename.
    # PyInstaller's own DLL search directory otherwise contains the CUDA build.
    for dll in (core / "amdhip64_7.dll", libraries / "hipblas.dll", package / "libiomp5md.dll", package / "ctranslate2.dll"):
        _NATIVE_LIBRARIES.append(ctypes.WinDLL(str(dll)))

    spec = importlib.util.spec_from_file_location(
        "ctranslate2", package / "__init__.py", submodule_search_locations=[str(package)],
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 AMD Whisper 推理引擎")
    module = importlib.util.module_from_spec(spec)
    # Frozen Python gives its embedded ctranslate2 submodules priority. A
    # filesystem finder must see the HIP package before the frozen finder.
    from importlib.machinery import PathFinder

    sys.meta_path.insert(0, PathFinder)
    sys.modules["ctranslate2"] = module
    try:
        spec.loader.exec_module(module)
        native = sys.modules["ctranslate2._ext"]
        if Path(native.__file__).resolve().parent != package:
            raise RuntimeError("AMD Whisper 扩展路径与运行库不匹配")
    finally:
        sys.meta_path.pop(0)
    return module
