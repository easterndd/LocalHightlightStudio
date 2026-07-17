"""Update-feed client and launcher for the standalone updater executable."""
from __future__ import annotations

import json
import os
import subprocess
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from core.runtime_paths import user_data_root


@dataclass(frozen=True)
class ComponentUpdate:
    component: str
    version: str
    url: str
    bytes: int
    sha256: str
    from_version: str = ""


def resolve_update_feed_url(install_dir: Path) -> str:
    """Return the configured HTTPS feed URL, if update delivery is enabled."""
    configured = os.getenv("LOCALHIGHLIGHTSTUDIO_UPDATE_FEED_URL", "").strip()
    if configured:
        return configured
    manifest = read_local_manifest(install_dir)
    return str(manifest.get("update_feed_url") or "").strip()


def read_local_manifest(install_dir: Path) -> dict:
    path = install_dir / "manifest.json"
    if not path.is_file():
        return {"format": 2, "components": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def fetch_update_feed(url: str, timeout: float = 15.0) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "LocalHighlightStudio-Updater/1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read(2 * 1024 * 1024 + 1)
    if len(payload) > 2 * 1024 * 1024:
        raise ValueError("update feed is unexpectedly large")
    feed = json.loads(payload.decode("utf-8"))
    if feed.get("format") != 1 or feed.get("product") != "LocalHighlightStudio":
        raise ValueError("unsupported update feed")
    return feed


def available_updates(local: dict, feed: dict) -> list[ComponentUpdate]:
    local_protocol = int(local.get("protocol_version", 1))
    remote_protocol = int(feed.get("protocol_version", local_protocol))
    if remote_protocol != local_protocol:
        offered = set(feed.get("components", {}))
        if not {"desktop", "sidecar"}.issubset(offered):
            raise ValueError("protocol update must publish desktop and sidecar together")
    local_components = local.get("components", {})
    updates: list[ComponentUpdate] = []
    for name, remote in feed.get("components", {}).items():
        # updater.exe cannot replace itself while running. It is upgraded only
        # by the external one-click bridge (or a full installer).
        if name == "updater":
            continue
        local_version = str(local_components.get(name, {}).get("version", ""))
        candidates = list(remote.get("packages", [])) if isinstance(remote, dict) else []
        if not candidates and isinstance(remote, dict):
            candidates = [remote]
        matching = [
            candidate
            for candidate in candidates
            if not str(candidate.get("from_version", ""))
            or str(candidate.get("from_version", "")) == local_version
        ]
        if not matching:
            continue
        selected = matching[-1]
        target_version = str(selected.get("version", remote.get("version", "")))
        required_from = str(selected.get("from_version", ""))
        if not target_version or target_version == local_version:
            continue
        updates.append(ComponentUpdate(
            component=name,
            version=target_version,
            url=str(selected["url"]),
            bytes=int(selected["bytes"]),
            sha256=str(selected["sha256"]),
            from_version=required_from,
        ))
    return updates


def download_update(feed_url: str, update: ComponentUpdate, timeout: float = 120.0) -> Path:
    destination_dir = user_data_root() / "updates" / "downloads"
    destination_dir.mkdir(parents=True, exist_ok=True)
    filename = Path(urllib.parse.urlparse(update.url).path).name
    if not filename:
        raise ValueError("update URL has no filename")
    target = destination_dir / filename
    temporary = target.with_suffix(target.suffix + ".part")
    url = urllib.parse.urljoin(feed_url, update.url)
    request = urllib.request.Request(url, headers={"User-Agent": "LocalHighlightStudio-Updater/1"})
    with urllib.request.urlopen(request, timeout=timeout) as response, temporary.open("wb") as output:
        remaining = update.bytes
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
            remaining -= len(chunk)
            if remaining < 0:
                raise ValueError("download exceeds declared update size")
    if temporary.stat().st_size != update.bytes:
        raise ValueError("downloaded update size does not match feed")
    from hashlib import sha256
    digest = sha256()
    with temporary.open("rb") as handle:
        while chunk := handle.read(4 * 1024 * 1024):
            digest.update(chunk)
    if digest.hexdigest().lower() != update.sha256.lower():
        raise ValueError("downloaded update SHA256 does not match feed")
    os.replace(temporary, target)
    return target


def launch_updater(
    install_dir: Path,
    packages: list[tuple[Path, str]],
    *,
    restart: bool = True,
) -> None:
    if not packages:
        raise ValueError("no update packages were selected")
    updater = install_dir / "updater.exe"
    if not updater.is_file():
        raise FileNotFoundError(f"updater is missing: {updater}")
    command = [str(updater), "--install-dir", str(install_dir), "--wait-pid", str(os.getpid())]
    for package, digest in packages:
        command.extend(["--package", str(package), "--expected-sha256", digest])
    if restart:
        command.append("--restart")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(command, cwd=str(install_dir), creationflags=creationflags, close_fds=True)


def download_updates(feed_url: str, updates: list[ComponentUpdate]) -> list[tuple[Path, str]]:
    """Download and verify all selected components before the app exits."""
    return [(download_update(feed_url, update), update.sha256) for update in updates]
