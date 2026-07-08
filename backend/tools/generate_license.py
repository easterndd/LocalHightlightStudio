# -*- coding: utf-8 -*-
"""Generate one-machine-one-code activation codes.

This tool is for the license owner only. Do not ship it to end users together
with the app secret.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import sys
from datetime import datetime, timezone


LICENSE_HMAC_SECRET = "AI-HIGHLIGHT-CLIPPER-DEV-SECRET-2026"
VALID_EDITIONS = ("pro", "trial", "dev")


def normalize_machine_id(machine_id: str) -> str:
    normalized = (machine_id or "").strip().upper().replace(" ", "")
    if not normalized:
        raise ValueError("machine_id cannot be empty")
    return normalized


def generate_code(machine_id: str, edition: str = "pro", issued_date: str | None = None) -> str:
    normalized = normalize_machine_id(machine_id)
    if edition not in VALID_EDITIONS:
        raise ValueError(f"edition must be one of: {', '.join(VALID_EDITIONS)}")
    issued = issued_date or datetime.now(timezone.utc).date().isoformat()
    payload = f"{normalized}|{edition}|{issued}"
    digest = hmac.new(
        LICENSE_HMAC_SECRET.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest().upper()
    return f"AIHC-{digest[0:4]}-{digest[4:8]}-{digest[8:12]}-{digest[12:16]}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a LocalHighlightStudio activation code.")
    parser.add_argument("machine_id", help="Machine code shown by the client, e.g. 1A2B-3C4D-5E6F-7890")
    parser.add_argument("--edition", default="pro", choices=VALID_EDITIONS)
    parser.add_argument("--date", default=None, help="Issue date in YYYY-MM-DD. Defaults to today in UTC.")
    args = parser.parse_args(argv)

    try:
        normalized = normalize_machine_id(args.machine_id)
        issued = args.date or datetime.now(timezone.utc).date().isoformat()
        code = generate_code(normalized, edition=args.edition, issued_date=issued)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print("========================================")
    print("  LocalHighlightStudio Activation Code")
    print("========================================")
    print(f"Machine ID : {normalized}")
    print(f"Edition    : {args.edition}")
    print(f"Issued Date: {issued}")
    print(f"Code       : {code}")
    print("----------------------------------------")
    print("Send only the activation code to the customer.")
    print("Keep this generator and LICENSE_HMAC_SECRET private.")
    print("========================================")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
