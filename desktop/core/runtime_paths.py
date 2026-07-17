"""Stable locations for user-owned data in development and frozen releases."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


APP_NAME = "LocalHighlightStudio"


def user_data_root() -> Path:
    configured = os.getenv("LOCALHIGHLIGHTSTUDIO_USER_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    base = os.getenv("LOCALAPPDATA", "").strip()
    if base:
        return Path(base) / APP_NAME
    return Path(tempfile.gettempdir()) / APP_NAME


def user_config_path() -> Path:
    return user_data_root() / "config" / "config.json"


def user_models_dir() -> Path:
    configured = os.getenv("LOCALHIGHLIGHTSTUDIO_MODELS_DIR", "").strip()
    return Path(configured).expanduser() if configured else user_data_root() / "models"


def user_cache_dir() -> Path:
    return user_data_root() / "cache"


def user_logs_dir() -> Path:
    return user_data_root() / "logs"
