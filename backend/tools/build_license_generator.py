# -*- coding: utf-8 -*-
"""
将 license_generator_gui.py 打包成独立 GUI exe（LicenseGenerator.exe）。

授权方双击即可运行，无需 Python 环境。单文件 onefile、windowed（无控制台黑窗）。
tkinter 随 Python 自带，无需额外数据文件。

输出：
    <PROJECT_ROOT>/dist/license_generator/LicenseGenerator.exe

用法：
    python backend/tools/build_license_generator.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
VENV_PYTHON = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
GUI_SCRIPT = BACKEND_DIR / "tools" / "license_generator_gui.py"
DIST_DIR = PROJECT_ROOT / "dist" / "license_generator"
WORK_DIR = PROJECT_ROOT / "build" / "license_generator_work"
OUT_EXE = DIST_DIR / "LicenseGenerator.exe"


def log(msg: str) -> None:
    print(f"[build-licensegen] {msg}", flush=True)


def resolve_python() -> str:
    if VENV_PYTHON.exists():
        return str(VENV_PYTHON)
    log("[WARN] backend/.venv 不存在，回退到系统 python")
    return sys.executable


def ensure_pyinstaller(python: str) -> None:
    check = subprocess.run(
        [python, "-c", "import PyInstaller, sys; sys.stdout.write(PyInstaller.__version__)"],
        capture_output=True, text=True,
    )
    if check.returncode == 0 and check.stdout.strip():
        log(f"PyInstaller {check.stdout.strip()} 已安装")
        return
    log("正在安装 PyInstaller ...")
    rc = subprocess.run([python, "-m", "pip", "install", "pyinstaller"]).returncode
    if rc != 0:
        raise RuntimeError("安装 PyInstaller 失败")


def build() -> int:
    if not GUI_SCRIPT.exists():
        log(f"[ERROR] 找不到源码: {GUI_SCRIPT}")
        return 1

    python = resolve_python()
    ensure_pyinstaller(python)

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    cmd = [
        python, "-m", "PyInstaller",
        str(GUI_SCRIPT),
        "--onefile",
        "--windowed",            # 无控制台黑窗
        "--name", "LicenseGenerator",
        "--distpath", str(DIST_DIR),
        "--workpath", str(WORK_DIR),
        "--noconfirm",
        "--clean",
    ]
    log(f"执行: {' '.join(cmd)}")
    rc = subprocess.run(cmd, cwd=str(PROJECT_ROOT)).returncode
    if rc != 0:
        log(f"[ERROR] PyInstaller 退出码 = {rc}")
        return rc

    if not OUT_EXE.exists():
        log(f"[ERROR] 未找到产物: {OUT_EXE}")
        return 1

    log(f"[OK] 注册机构建完成: {OUT_EXE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(build())
