"""Retired legacy entry point. Use license_issuer/build_issuer.py instead."""
from __future__ import annotations

import sys


def main() -> int:
    print("旧版 HMAC 发码器已停用。请使用独立的 LicenseIssuer.exe。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
