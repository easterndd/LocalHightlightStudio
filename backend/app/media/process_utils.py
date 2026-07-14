"""Shared Windows subprocess options for silent media tool execution."""

from __future__ import annotations

import os
import subprocess


def hidden_process_kwargs() -> dict[str, object]:
    """Return subprocess options that prevent console windows on Windows."""
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    return {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": startupinfo}
