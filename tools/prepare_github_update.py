"""Create signed GitHub Release assets containing only changed application files."""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from build_release import DIST, create_update_package, verify_release
from release_common import sha256_file


def prepare(
    release: Path, baselines: list[Path], repository: str, output: Path, key: Ed25519PrivateKey,
    *, bootstrap: bool = False,
) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("expected a GitHub repository in owner/name form")
    target = json.loads((release / "manifest.json").read_text(encoding="utf-8"))
    verify_release(release, target["channel"])
    version = target["product_version"]
    feed = {
        "format": 1, "product": target["product"], "product_version": version,
        "protocol_version": target["protocol_version"], "components": {},
    }
    seen_bases = {}
    output.mkdir(parents=True, exist_ok=False)
    for baseline in baselines:
        base = json.loads(baseline.read_text(encoding="utf-8"))
        if any(base[field] != target[field] for field in ("product", "channel", "platform")):
            raise ValueError("baseline product, channel or platform differs")
        if tuple(map(int, base["product_version"].split("."))) >= tuple(map(int, version.split("."))):
            raise ValueError("target version must be higher than the baseline")
        if bootstrap:
            continue
        for component, record in target["components"].items():
            old = base["components"].get(component)
            if old == record:
                continue
            if component in {"updater", "runtime_env"}:
                raise ValueError(f"{component} changes need a separately distributed bootstrap")
            if not old or old["version"] == record["version"]:
                raise ValueError(f"missing baseline or unchanged version for changed component {component}")
            identity = (component, old["version"])
            if identity in seen_bases:
                if seen_bases[identity] != old["files"]:
                    raise ValueError(f"component version identifies multiple distinct baselines: {component}")
                continue
            package = create_update_package(component, release, baseline, publish_to_feed=False)
            size = package.stat().st_size
            if size >= 2**31:
                raise ValueError(f"asset exceeds GitHub Releases limit: {package.name}")
            digest = sha256_file(package)
            seen_bases[identity] = old["files"]
            destination = output / package.name
            row = feed["components"].setdefault(component, {"version": record["version"], "packages": []})
            shutil.copy2(package, destination)
            row["packages"].append({
                "version": record["version"], "from_version": old["version"],
                "url": f"https://github.com/{repository}/releases/download/v{version}/{package.name}",
                "bytes": size, "sha256": digest,
            })
    if not feed["components"] and not bootstrap:
        raise ValueError("no changed release components")
    payload = json.dumps(feed, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    envelope = {"payload": base64.b64encode(payload).decode(), "signature": base64.b64encode(key.sign(payload)).decode()}
    (output / "release-feed.json").write_text(json.dumps(envelope), encoding="utf-8")
    return feed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--base-manifest", required=True, action="append", type=Path)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--output", default=DIST / "github-update", type=Path)
    parser.add_argument("--bootstrap", action="store_true", help="sign the feed for a bootstrap-only release")
    args = parser.parse_args()
    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(os.environ["LHS_RELEASE_UPDATE_PRIVATE_KEY"]))
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    if public != os.environ["LHS_RELEASE_UPDATE_PUBLIC_KEY"].lower():
        raise ValueError("update signing key does not match the trusted public key")
    prepare(args.release, args.base_manifest, args.repository, args.output, key, bootstrap=args.bootstrap)


if __name__ == "__main__":
    main()
