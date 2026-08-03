from __future__ import annotations

import sys
import base64
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from app.core import fingerprint
from app.core import license_crypto

_issuer_spec = spec_from_file_location("issuer_service_for_test", ROOT / "license_issuer" / "issuer_service.py")
assert _issuer_spec and _issuer_spec.loader
_issuer_service = module_from_spec(_issuer_spec)
_issuer_spec.loader.exec_module(_issuer_service)
machine_fingerprint_from_code = _issuer_service.machine_fingerprint_from_code


def test_machine_code_contains_the_complete_fingerprint(monkeypatch):
    monkeypatch.setattr(fingerprint, "get_machine_fingerprint", lambda: "ab" * 32)
    assert fingerprint.get_machine_code() == "LHS1-ABABABAB-ABABABAB-ABABABAB-ABABABAB-ABABABAB-ABABABAB-ABABABAB-ABABABAB"


@pytest.mark.parametrize("value", ["LHS1-" + "ABCD1234-" * 7 + "ABCD1234", "abcd1234" * 8])
def test_issuer_accepts_formatted_or_plain_complete_machine_code(value):
    assert machine_fingerprint_from_code(value) == "abcd1234" * 8


@pytest.mark.parametrize("value", ["LHS1-ABCD", "LHS1-" + "Z" * 64])
def test_issuer_rejects_incomplete_or_invalid_machine_code(value):
    with pytest.raises(ValueError, match="机器码格式不正确"):
        machine_fingerprint_from_code(value)


def test_machine_code_can_be_signed_and_activated(monkeypatch):
    key = Ed25519PrivateKey.generate()
    public_key = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setattr(_issuer_service, "KEY_ID", "test-machine-code-key")
    monkeypatch.setitem(
        license_crypto.PUBLIC_KEYS,
        "test-machine-code-key",
        base64.urlsafe_b64encode(public_key).decode("ascii").rstrip("="),
    )
    code = "LHS1-" + "ABCD1234-" * 7 + "ABCD1234"
    issued = _issuer_service.make_license(
        machine_fingerprint_from_code(code),
        key,
        customer_name="Test",
        order_no="order-1",
        edition="pro",
        expires_at=None,
    )

    result = license_crypto.validate_license_text(_issuer_service.activation_text(issued), "abcd1234" * 8)
    assert result.active
