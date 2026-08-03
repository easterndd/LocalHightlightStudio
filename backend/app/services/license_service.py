"""Offline signed-license state, import, and business access checks."""
from __future__ import annotations

import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.build_info import APP_VERSION
from app.core.fingerprint import get_machine_code, get_machine_fingerprint
from app.core.license_crypto import LicenseValidation, validate_license_text
from app.core.license_policy import can_skip_license, enforcement
from app.core.license_storage import load_license_text, remove_license, save_license_text, save_state

_cache: tuple[float, LicenseValidation] | None = None


def _status(validation: LicenseValidation) -> dict[str, Any]:
    data = validation.license_data or {}
    return {
        "state": validation.state,
        "enforcement": enforcement(),
        "machine_code": get_machine_code(),
        "license_id": data.get("license_id"),
        "edition": data.get("edition"),
        "customer_name": data.get("customer_name", ""),
        "expires_at": data.get("expires_at"),
        "message": validation.message,
    }


def _validation(*, refresh: bool = False) -> LicenseValidation:
    global _cache
    if can_skip_license():
        return LicenseValidation("dev_bypass", "开发模式已启用许可证旁路")
    now = time.monotonic()
    if not refresh and _cache and now - _cache[0] < 3:
        return _cache[1]
    raw = load_license_text()
    validation = LicenseValidation("required", "软件尚未激活") if not raw else validate_license_text(raw, get_machine_fingerprint())
    _cache = (now, validation)
    return validation


async def get_license_status() -> dict[str, Any]:
    return _status(_validation())


async def import_license(license_text: str) -> dict[str, Any]:
    global _cache
    if license_text.strip().upper().startswith("AIHC-"):
        raise ValueError("旧版激活码不再支持，请向授权方索取新版激活文本")
    validation = validate_license_text(license_text, get_machine_fingerprint())
    if not validation.active:
        raise ValueError(validation.message)
    save_license_text(license_text)
    save_state({"state": "active", "validated_at": datetime.now(timezone.utc).isoformat(), "license_id": validation.license_data.get("license_id")})
    _cache = (time.monotonic(), validation)
    return _status(validation)


async def remove_current_license() -> None:
    global _cache
    remove_license()
    _cache = None


async def require_active_license() -> bool:
    return _validation().state in {"active", "dev_bypass"}


async def migrate_legacy_license_store(database_path: Path) -> None:
    """Preserve legacy HMAC evidence once, but never accept it as a license."""
    backup = database_path.with_name(database_path.name + ".license-v1-backup")
    if database_path.is_file() and not backup.exists():
        # Avoid creating a backup for fresh databases.  SQLite header alone is
        # not enough: this is only a best-effort migration marker.
        import sqlite3
        try:
            with sqlite3.connect(database_path) as db:
                row = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='license_store'").fetchone()
                if row and db.execute("SELECT 1 FROM license_store LIMIT 1").fetchone():
                    shutil.copy2(database_path, backup)
        except sqlite3.Error:
            return
