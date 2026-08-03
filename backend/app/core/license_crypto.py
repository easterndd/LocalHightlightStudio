"""Ed25519 validation and transport helpers for offline licenses.

Only public verification keys live in the customer application.  Signing is
implemented by the separately distributed issuer tool.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.core.build_info import APP_VERSION, LICENSE_FORMAT_VERSION, PRODUCT_ID

PUBLIC_KEYS = {
    "ed25519-2026-01": "-HJkqw7_56f2kxGXqAMf_GLzNTf5vC7BaOeRvGps0pg",
}
VALID_EDITIONS = {"pro", "trial", "internal"}


@dataclass(frozen=True)
class LicenseValidation:
    state: str
    message: str = ""
    license_data: dict[str, Any] | None = None

    @property
    def active(self) -> bool:
        return self.state == "active"


def canonical_license_bytes(payload: dict[str, Any]) -> bytes:
    unsigned = {key: value for key, value in payload.items() if key != "signature"}
    return json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _load_license(text: str) -> dict[str, Any]:
    value = text.strip()
    if value.startswith("LHS1."):
        value = _b64decode(value[5:]).decode("utf-8")
    decoded = json.loads(value)
    if not isinstance(decoded, dict):
        raise ValueError("许可证内容不是对象")
    return decoded


def encode_activation_text(license_data: dict[str, Any]) -> str:
    raw = json.dumps(license_data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "LHS1." + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _parse_time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("时间格式不正确")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("时间必须带时区")
    return parsed.astimezone(timezone.utc)


def _version_tuple(value: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in value.split("."))
    except (AttributeError, ValueError) as exc:
        raise ValueError("版本格式不正确") from exc


def validate_license_text(text: str, machine_fingerprint: str, *, app_version: str = APP_VERSION) -> LicenseValidation:
    try:
        license_data = _load_license(text)
        if license_data.get("format") != "LHS-LICENSE" or license_data.get("format_version") != LICENSE_FORMAT_VERSION:
            return LicenseValidation("invalid", "许可证文件已损坏或不属于本产品")
        if license_data.get("product_id") != PRODUCT_ID:
            return LicenseValidation("invalid", "许可证不属于当前产品")
        key_id = license_data.get("key_id")
        public_key = PUBLIC_KEYS.get(key_id)
        if not public_key:
            return LicenseValidation("invalid", "许可证签发密钥不受信任")
        signature = license_data.get("signature")
        if not isinstance(signature, str):
            return LicenseValidation("invalid", "许可证文件已损坏或不属于本产品")
        Ed25519PublicKey.from_public_bytes(_b64decode(public_key)).verify(
            _b64decode(signature), canonical_license_bytes(license_data)
        )
        if license_data.get("edition") not in VALID_EDITIONS:
            return LicenseValidation("invalid", "许可证类型不受支持")
        if license_data.get("machine_fingerprint_sha256") != machine_fingerprint:
            return LicenseValidation("invalid", "此许可证属于另一台设备")
        if license_data.get("fingerprint_version") != 1:
            return LicenseValidation("invalid", "许可证使用了不受支持的机器指纹版本")
        issued = _parse_time(license_data.get("issued_at"))
        now = datetime.now(timezone.utc)
        if issued > now + timedelta(minutes=5):
            return LicenseValidation("invalid", "许可证签发时间无效")
        expires_at = license_data.get("expires_at")
        if expires_at is not None and now > _parse_time(expires_at):
            return LicenseValidation("expired", f"许可证已于 {expires_at[:10]} 到期")
        current = _version_tuple(app_version)
        minimum = license_data.get("min_app_version")
        maximum = license_data.get("max_app_version")
        if minimum and current < _version_tuple(minimum):
            return LicenseValidation("invalid", "当前软件版本低于许可证支持范围")
        if maximum and current > _version_tuple(maximum):
            return LicenseValidation("invalid", "当前软件版本高于许可证支持范围")
        return LicenseValidation("active", "许可证有效", license_data)
    except (ValueError, TypeError, json.JSONDecodeError, InvalidSignature):
        return LicenseValidation("invalid", "许可证文件已损坏或不属于本产品")
