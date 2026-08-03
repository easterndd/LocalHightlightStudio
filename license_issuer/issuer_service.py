"""Signing and local audit-ledger logic for the internal issuer tool."""
from __future__ import annotations

import base64
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PRODUCT_ID = "local-highlight-studio"
KEY_ID = "ed25519-2026-01"
EXPECTED_PUBLIC_KEY = "-HJkqw7_56f2kxGXqAMf_GLzNTf5vC7BaOeRvGps0pg"


def canonical_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps({k: v for k, v in payload.items() if k != "signature"}, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def load_private_key(path: str | Path, password: str) -> Ed25519PrivateKey:
    data = Path(path).read_bytes()
    key = serialization.load_pem_private_key(data, password=password.encode("utf-8"))
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("选择的不是 Ed25519 私钥")
    public = _b64(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
    if public != EXPECTED_PUBLIC_KEY:
        raise ValueError("私钥与当前客户版内置公钥不匹配；请使用对应受控私钥")
    return key


def machine_fingerprint_from_code(machine_code: str) -> str:
    """Normalize the complete machine code copied from the customer app."""
    compact = re.sub(r"[\s-]+", "", machine_code).upper()
    if compact.startswith("LHS1"):
        compact = compact[4:]
    if not re.fullmatch(r"[0-9A-F]{64}", compact):
        raise ValueError("机器码格式不正确，请粘贴客户软件中复制的完整 LHS1- 机器码")
    return compact.lower()


def make_license(machine_fingerprint: str, private_key: Ed25519PrivateKey, *, customer_name: str, order_no: str, edition: str, expires_at: str | None, min_app_version: str = "1.0.4", note: str = "") -> dict[str, Any]:
    if edition not in {"pro", "trial", "internal"}:
        raise ValueError("许可证类型必须是 pro、trial 或 internal")
    if edition in {"trial", "internal"} and not expires_at:
        raise ValueError("试用版和内部版必须填写到期时间（UTC ISO 8601）")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    license_data = {
        "format": "LHS-LICENSE", "format_version": 1, "key_id": KEY_ID,
        "license_id": "lic_" + uuid.uuid4().hex, "product_id": PRODUCT_ID, "edition": edition,
        "customer_name": customer_name.strip(), "order_no": order_no.strip(),
        "machine_fingerprint_sha256": machine_fingerprint,
        "fingerprint_version": 1, "issued_at": now,
        "expires_at": expires_at or None, "min_app_version": min_app_version,
        "max_app_version": None, "features": ["highlight_processing"], "issuer_note": note.strip(),
    }
    license_data["signature"] = _b64(private_key.sign(canonical_bytes(license_data)))
    return license_data


def activation_text(license_data: dict[str, Any]) -> str:
    return "LHS1." + _b64(json.dumps(license_data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def record_issue(ledger: Path, license_data: dict[str, Any], operator: str = "") -> None:
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(ledger) as db:
        db.execute("CREATE TABLE IF NOT EXISTS issued_licenses (license_id TEXT PRIMARY KEY, issued_at TEXT, customer_name TEXT, order_no TEXT, edition TEXT, expires_at TEXT, machine_fingerprint TEXT, operator TEXT, status TEXT, replacement_of TEXT DEFAULT '')")
        db.execute("INSERT OR REPLACE INTO issued_licenses VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', '')", (license_data["license_id"], license_data["issued_at"], license_data["customer_name"], license_data.get("order_no", ""), license_data["edition"], license_data.get("expires_at"), license_data["machine_fingerprint_sha256"], operator))
        db.commit()
