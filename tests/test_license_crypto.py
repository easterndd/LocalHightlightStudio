from __future__ import annotations

import base64
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from app.core import license_crypto


def _signed_license(monkeypatch, **changes):
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setitem(license_crypto.PUBLIC_KEYS, "test-key", base64.urlsafe_b64encode(public).decode().rstrip("="))
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    data = {
        "format": "LHS-LICENSE", "format_version": 1, "key_id": "test-key", "license_id": "lic_test",
        "product_id": "local-highlight-studio", "edition": "pro", "customer_name": "Test",
        "machine_fingerprint_sha256": "a" * 64, "fingerprint_version": 1, "issued_at": now,
        "expires_at": None, "min_app_version": "1.0.4", "max_app_version": None,
        "features": ["highlight_processing"], "issuer_note": "",
    }
    data.update(changes)
    data["signature"] = base64.urlsafe_b64encode(key.sign(license_crypto.canonical_license_bytes(data))).decode().rstrip("=")
    return data


def test_valid_signed_license_and_paste_transport(monkeypatch):
    data = _signed_license(monkeypatch)
    result = license_crypto.validate_license_text(license_crypto.encode_activation_text(data), "a" * 64)
    assert result.active
    assert result.license_data["license_id"] == "lic_test"


def test_tampering_machine_and_expiry_are_rejected(monkeypatch):
    data = _signed_license(monkeypatch)
    data["customer_name"] = "tampered"
    assert license_crypto.validate_license_text(str(data).replace("'", '"'), "a" * 64).state == "invalid"
    valid = _signed_license(monkeypatch, expires_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat().replace("+00:00", "Z"))
    assert license_crypto.validate_license_text(license_crypto.encode_activation_text(valid), "a" * 64).state == "expired"
    assert license_crypto.validate_license_text(license_crypto.encode_activation_text(valid), "b" * 64).state == "invalid"
