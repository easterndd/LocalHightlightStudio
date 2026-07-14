# -*- coding: utf-8 -*-
"""
打包流程编排器：预下载模型 → 构建 sidecar → electron-builder 打包。

许可证密钥已永久固定（见 backend/app/core/settings.py::license_hmac_secret
与 backend/tools/generate_license.py::LICENSE_HMAC_SECRET），不再每次打包轮换。
因此：
  - 已激活用户升级后免激活（token 存于 %APPDATA%/app.db，与密钥无关）；
  - 激活码用 LicenseGenerator.exe（backend/tools/license_generator_gui.py 打包）
    或 generate_license.py 签发，对所有版本永久有效。

工作流程：
  1. prepare_models()        —— 预下载全部模型（SenseVoice/YOLO/CLIP）到 build_assets/（随包）
  2. build_sidecar()             —— PyInstaller 冻结后端为 sidecar.exe
  3. run_electron_builder()      —— npm run dist:win 产出便携版 exe

用法：
    python backend/tools/rotate_and_build.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
BUILD_SIDECAR_PY = PROJECT_ROOT / "backend" / "tools" / "build_sidecar.py"
PREPARE_MODELS_PY = PROJECT_ROOT / "backend" / "tools" / "prepare_models.py"
DIST_DIR = PROJECT_ROOT / "dist"


def log(msg: str) -> None:
    print(f"[build-release] {msg}", flush=True)


def prepare_models() -> int:
    """预下载全部模型（SenseVoice/YOLO/CLIP）到 build_assets/，供 extraResources 随包带走。

    必须在 electron-builder 之前执行。幂等，已下载则跳过。
    优先用 venv python（依赖齐全），回退系统 python。
    """
    log("准备全部 AI 模型（随包，离线加载）...")
    venv_python = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
    python = str(venv_python) if venv_python.exists() else sys.executable
    proc = subprocess.run(
        [python, str(PREPARE_MODELS_PY)],
        cwd=str(PROJECT_ROOT),
    )
    return proc.returncode


def build_sidecar() -> int:
    """调用 PyInstaller 构建 ai-clipper-sidecar.exe。"""
    log("开始构建 PyInstaller sidecar（这可能需要数分钟）...")
    proc = subprocess.run(
        [sys.executable, str(BUILD_SIDECAR_PY)],
        cwd=str(PROJECT_ROOT),
    )
    return proc.returncode


def cleanup_sidecar_libs() -> None:
    """删除 sidecar 里的编译期静态库 .lib（运行时不需要，torch 的 dnnl.lib 624MB 等）。

    PyInstaller 的 collect_dynamic_libs 会把 torch/lib 整个复制，含大量 .lib 静态库，
    导致 sidecar 体积 1.9GB，NSIS 打包内存不足。删除后 sidecar ~600MB。
    """
    import glob
    sidecar_dir = PROJECT_ROOT / "build" / "pyinstaller_dist" / "sidecar" / "ai-clipper-sidecar"
    if not sidecar_dir.is_dir():
        return
    removed = 0
    saved = 0
    for lib_file in sidecar_dir.rglob("*.lib"):
        try:
            size = lib_file.stat().st_size
            lib_file.unlink()
            removed += 1
            saved += size
        except Exception:
            pass
    if removed:
        log(f"清理 sidecar .lib 文件 {removed} 个，节省 {saved // (1024*1024)} MB")


def run_electron_builder() -> int:
    """调用 npm run dist:win 进行打包。"""
    log("开始执行 electron-builder 打包...")
    proc = subprocess.run(
        ["npm.cmd" if sys.platform == "win32" else "npm", "run", "dist:win"],
        cwd=str(PROJECT_ROOT),
        shell=False,
    )
    return proc.returncode


def main() -> int:
    log("=== 打包流程开始（固定密钥，不再轮换）===")

    rc_prep = prepare_models()
    if rc_prep != 0:
        log(f"[ERROR] 模型预下载失败，退出码 = {rc_prep}")
        return rc_prep

    rc_sidecar = build_sidecar()
    if rc_sidecar != 0:
        log(f"[ERROR] sidecar 构建失败，退出码 = {rc_sidecar}")
        return rc_sidecar
    # 删除 sidecar 里的 .lib 静态库（运行时不需要，大幅减小体积）
    cleanup_sidecar_libs()

    rc = run_electron_builder()
    if rc != 0:
        log(f"[ERROR] electron-builder 退出码 = {rc}")
        return rc

    # 模型外置：复制 build_assets/models 到 dist/models（与 Portable.exe 同级）。
    # 模型不打进 exe，exe 瘦身 + 打包提速；模型不变则不重打。
    copy_external_models()

    log("electron-builder 打包成功")
    log("=" * 60)
    log("[OK] 打包完成。")
    log(f"  便携版安装包: {DIST_DIR}/*.exe")
    log(f"  外置模型目录: {DIST_DIR}/models/  （分发时与 Portable.exe 同级）")
    log("  激活码签发工具: backend/tools/license_generator_gui.py")
    log("    （用 build_license_generator.py 打成 LicenseGenerator.exe 分发）")
    log("  密钥永久固定，激活码对所有版本永久有效。")
    log("=" * 60)
    return 0


def copy_external_models() -> None:
    """复制 build_assets/models 到 dist/models（外置，与 Portable.exe 同级）。"""
    import shutil
    src = BACKEND_DIR / "build_assets" / "models"
    dst = DIST_DIR / "models"
    if not src.is_dir():
        log(f"[WARN] 模型源目录不存在: {src}")
        return
    log(f"复制外置模型 -> {dst}")
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    log(f"外置模型就绪: {dst}")


if __name__ == "__main__":
    raise SystemExit(main())
