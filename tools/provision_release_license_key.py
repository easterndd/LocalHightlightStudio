"""Create the initial encrypted Ed25519 signing key outside the repository."""
from __future__ import annotations

import argparse
import base64
import secrets
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="external encrypted PKCS#8 PEM destination")
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit(f"refusing to overwrite existing key: {args.output}")
    password = "xykj" + secrets.token_urlsafe(28)
    key = Ed25519PrivateKey.generate()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(password.encode("utf-8")),
    ))
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    print("PRIVATE_KEY_PATH=" + str(args.output))
    print("PRIVATE_KEY_PASSWORD=" + password)
    print("PUBLIC_KEY_BASE64URL=" + base64.urlsafe_b64encode(public).decode("ascii").rstrip("="))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
