"""Retired: asymmetric signing keys are managed outside the client repository."""
from __future__ import annotations
import sys

if __name__ == "__main__":
    print("Retired. Manage the encrypted Ed25519 key with LicenseIssuer.exe.", file=sys.stderr)
    raise SystemExit(2)
