"""Retired legacy entry point; use license_issuer/build_issuer.py."""
from __future__ import annotations

import sys

if __name__ == "__main__":
    print("Legacy license generator build is retired. Use license_issuer/build_issuer.py.", file=sys.stderr)
    raise SystemExit(2)
