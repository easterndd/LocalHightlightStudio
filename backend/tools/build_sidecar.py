# -*- coding: utf-8 -*-
"""
构建 PyInstaller sidecar（ai-clipper-sidecar.exe）。

由 rotate_and_build.py 在轮换 license_hmac_secret 之后、electron-builder 之前调用，
保证冻结进 sidecar 的密钥与本次构建的 generate_license.py 一致。

输出：
    <PROJECT_ROOT>/dist/sidecar_build/ai-clipper-sidecar/ai-clipper-sidecar.exe
    <PROJECT_ROOT>/dist/sidecar_build/ai-clipper-sidecar/_internal/...

用法：
    python backend/tools/build_sidecar.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
VENV_PYTHON = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
SPEC_FILE = BACKEND_DIR / "ai-clipper-sidecar.spec"
DIST_DIR = PROJECT_ROOT / "build" / "pyinstaller_dist" / "sidecar"
WORK_DIR = PROJECT_ROOT / "build" / "sidecar_work"
SIDECAR_EXE = DIST_DIR / "ai-clipper-sidecar" / "ai-clipper-sidecar.exe"


def log(msg: str) -> None:
    print(f"[build-sidecar] {msg}", flush=True)


def resolve_python() -> str:
    if VENV_PYTHON.exists():
        return str(VENV_PYTHON)
    log("[WARN] backend/.venv 不存在，回退到系统 python（可能缺少依赖）")
    return sys.executable


def ensure_pyinstaller(python: str) -> None:
    """确保 venv 中已安装 PyInstaller。"""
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
    if not SPEC_FILE.exists():
        log(f"[ERROR] 找不到 spec: {SPEC_FILE}")
        return 1

    python = resolve_python()
    ensure_pyinstaller(python)

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    cmd = [
        python, "-m", "PyInstaller",
        str(SPEC_FILE),
        "--distpath", str(DIST_DIR),
        "--workpath", str(WORK_DIR),
        "--noconfirm",
    ]
    log(f"执行: {' '.join(cmd)}")
    rc = subprocess.run(cmd, cwd=str(BACKEND_DIR)).returncode
    if rc != 0:
        log(f"[ERROR] PyInstaller 退出码 = {rc}")
        return rc

    if not SIDECAR_EXE.exists():
        log(f"[ERROR] 未找到产物: {SIDECAR_EXE}")
        return 1

    log(f"[OK] sidecar 构建完成: {SIDECAR_EXE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(build())
