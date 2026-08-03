"""Retired legacy entry point; use license_issuer/app.py."""
from __future__ import annotations

import sys

if __name__ == "__main__":
    print("Legacy HMAC license generator is retired. Use LicenseIssuer.exe.", file=sys.stderr)
    raise SystemExit(2)
