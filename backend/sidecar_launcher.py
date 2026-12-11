# -*- coding: utf-8 -*-
"""
PyInstaller 打包入口：把 FastAPI 后端冻结成单文件 sidecar。

Electron 主进程在打包模式下通过
    ai-clipper-sidecar.exe <port>
启动本进程。本脚本直接在进程内运行 uvicorn，监听 127.0.0.1:<port>，
服务对象为 app.main:app（已在冻结时一并打包）。

设计要点：
- 直接传入 FastAPI app 对象给 uvicorn.run，避免字符串导入路径在冻结环境下的兼容问题；
- 端口优先取命令行第一个参数，兼容 AICLIP_PORT 环境变量，缺省 8000；
- 不启用 --reload（冻结环境无源码可热重载）；
- LICENSE_DEV_SKIP 由 Electron 主进程按打包/开发模式决定是否注入，此处不干预，
  因此打包版默认走一机一码校验。
"""
from __future__ import annotations

import os
import multiprocessing
import sys


def _resolve_port() -> int:
    for candidate in (sys.argv[1] if len(sys.argv) > 1 else "", os.getenv("AICLIP_PORT", "")):
        candidate = (candidate or "").strip()
        if candidate.isdigit():
            return int(candidate)
    return 8000


def main() -> None:
    # PyInstaller executables are also used as the executable for Windows
    # multiprocessing ``spawn`` children.  Without this dispatch, a child
    # launched by Torch/Ultralytics re-enters this file as a normal sidecar,
    # starts a second Uvicorn server (usually on port 8000), and the parent
    # hangs during the first model inference.  This must run before importing
    # FastAPI, Torch, or any application module.
    multiprocessing.freeze_support()

    if sys.argv[1:2] == ["--asr-self-test"]:
        from app.providers.asr_self_test import main as run_asr_self_test

        raise SystemExit(run_asr_self_test(sys.argv[2:]))

    if sys.argv[1:2] == ["--asr-worker"]:
        from app.providers.asr_worker import main as run_asr_worker

        raise SystemExit(run_asr_worker(sys.argv[2:]))

    # 延迟导入：让异常栈更清晰，并确保 stdout 在冻结环境下可用。
    import uvicorn
    from app.main import app

    host = os.getenv("AICLIP_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = _resolve_port()
    # The frozen sidecar is built with console=False, so stdout/stderr may be
    # None. Uvicorn's default formatter calls stream.isatty(), which crashes
    # in that mode. The application already configures logging, so prevent
    # Uvicorn from applying its console-oriented dictConfig again.
    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="info",
        access_log=False,
        log_config=None,
    )


if __name__ == "__main__":
    main()
