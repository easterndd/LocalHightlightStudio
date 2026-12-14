"""Update-feed client and launcher for the standalone updater executable."""
from __future__ import annotations

import json
import base64
import http.client
import os
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from hashlib import file_digest
from typing import Callable

from core.runtime_paths import user_data_root


@dataclass(frozen=True)
class ComponentUpdate:
    component: str
    version: str
    url: str
    bytes: int
    sha256: str
    from_version: str = ""


def _update_trust() -> dict:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    path = root / "update_trust.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def resolve_update_feed_url(install_dir: Path) -> str:
    """Return the configured HTTPS feed URL, if update delivery is enabled."""
    configured = os.getenv("LOCALHIGHLIGHTSTUDIO_UPDATE_FEED_URL", "").strip()
    if configured:
        return configured
    if url := _update_trust().get("feed_url"):
        return str(url)
    manifest = read_local_manifest(install_dir)
    return str(manifest.get("update_feed_url") or "").strip()


def read_local_manifest(install_dir: Path) -> dict:
    path = install_dir / "manifest.json"
    if not path.is_file():
        return {"format": 2, "components": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def _retry_network_read(action):
    for attempt in range(3):
        try:
            return action()
        except urllib.error.HTTPError as exc:
            if attempt == 2 or exc.code not in {429, 500, 502, 503, 504}:
                raise
        except (urllib.error.URLError, ConnectionError, TimeoutError, ssl.SSLError, http.client.IncompleteRead):
            if attempt == 2:
                raise
        time.sleep(0.5 * (attempt + 1))


def fetch_update_feed(url: str, timeout: float = 15.0) -> dict:
    if urllib.parse.urlparse(url).scheme != "https":
        raise ValueError("更新服务必须使用 HTTPS")
    public_key = _update_trust().get("public_key")
    if not public_key:
        raise ValueError("此版本尚未配置更新签名公钥")
    request = urllib.request.Request(url, headers={"User-Agent": "LocalHighlightStudio-Updater/1"})
    def read_feed() -> bytes:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if urllib.parse.urlparse(response.geturl()).scheme != "https":
                raise ValueError("更新服务重定向到了非 HTTPS 地址")
            return response.read(2 * 1024 * 1024 + 1)

    payload = _retry_network_read(read_feed)
    if len(payload) > 2 * 1024 * 1024:
        raise ValueError("update feed is unexpectedly large")
    envelope = json.loads(payload.decode("utf-8"))
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        signed = base64.b64decode(envelope["payload"], validate=True)
        signature = base64.b64decode(envelope["signature"], validate=True)
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key)).verify(signature, signed)
    except (KeyError, TypeError, ValueError, InvalidSignature) as exc:
        raise ValueError("更新清单签名无效") from exc
    feed = json.loads(signed)
    if feed.get("format") != 1 or feed.get("product") != "LocalHighlightStudio":
        raise ValueError("unsupported update feed")
    return feed


def _version(value: str) -> tuple[int, int, int]:
    parts = value.split(".")
    if len(parts) != 3 or not all(part.isascii() and part.isdecimal() for part in parts):
        raise ValueError(f"无效的更新版本：{value}")
    return tuple(map(int, parts))


def available_updates(local: dict, feed: dict) -> list[ComponentUpdate]:
    source, target = local.get("product_version"), feed.get("product_version")
    if source and target and _version(str(target)) <= _version(str(source)):
        return []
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
            advertised = str(remote.get("version") or "")
            if advertised and local_version and _version(advertised) > _version(local_version):
                raise ValueError(f"{name} 缺少从 {local_version} 升级的增量包")
            continue
        selected = matching[-1]
        target_version = str(selected.get("version", remote.get("version", "")))
        required_from = str(selected.get("from_version", ""))
        if not target_version or (local_version and _version(target_version) <= _version(local_version)):
            continue
        updates.append(ComponentUpdate(
            component=name,
            version=target_version,
            url=str(selected["url"]),
            bytes=int(selected["bytes"]),
            sha256=str(selected["sha256"]),
            from_version=required_from,
        ))
    if remote_protocol != local_protocol and not {"desktop", "sidecar"}.issubset(
        update.component for update in updates
    ):
        raise ValueError("当前安装缺少配套的桌面端和后端协议更新")
    return updates


def download_update(
    feed_url: str,
    update: ComponentUpdate,
    timeout: float = 120.0,
    *,
    progress: Callable[[int], None] | None = None,
) -> Path:
    destination_dir = user_data_root() / "updates" / "downloads"
    destination_dir.mkdir(parents=True, exist_ok=True)
    filename = Path(urllib.parse.urlparse(update.url).path).name
    if not filename:
        raise ValueError("update URL has no filename")
    target = destination_dir / filename
    temporary = target.with_suffix(target.suffix + ".part")
    url = urllib.parse.urljoin(feed_url, update.url)
    if urllib.parse.urlparse(url).scheme != "https":
        raise ValueError("更新文件必须通过 HTTPS 下载")
    request = urllib.request.Request(url, headers={"User-Agent": "LocalHighlightStudio-Updater/1"})
    def matches(path: Path) -> bool:
        if not path.is_file() or path.stat().st_size != update.bytes:
            return False
        with path.open("rb") as handle:
            return file_digest(handle, "sha256").hexdigest() == update.sha256.lower()

    if matches(target):
        if progress is not None:
            progress(update.bytes)
        return target
    def transfer() -> None:
        with urllib.request.urlopen(request, timeout=timeout) as response, temporary.open("wb") as output:
            if urllib.parse.urlparse(response.geturl()).scheme != "https":
                raise ValueError("更新文件重定向到了非 HTTPS 地址")
            remaining = update.bytes
            while chunk := response.read(1024 * 1024):
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError("download exceeds declared update size")
                output.write(chunk)
                if progress is not None:
                    progress(update.bytes - remaining)

    try:
        _retry_network_read(transfer)
        if not matches(temporary):
            raise ValueError("downloaded update size or SHA256 does not match feed")
        os.replace(temporary, target)
        return target
    finally:
        temporary.unlink(missing_ok=True)


def launch_updater(
    install_dir: Path,
    packages: list[tuple[Path, str]],
    *,
    restart: bool = True,
    handoff_dir: Path | None = None,
) -> subprocess.Popen:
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
    if handoff_dir is not None:
        command.extend(["--handoff-dir", str(handoff_dir)])
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    return subprocess.Popen(
        command, cwd=str(install_dir), creationflags=creationflags, close_fds=True, env=env,
    )


def prepare_update_install(
    install_dir: Path, packages: list[tuple[Path, str]],
) -> tuple[Path, subprocess.Popen]:
    manifest = read_local_manifest(install_dir)
    updater_version = str(manifest.get("components", {}).get("updater", {}).get("version", "0.0.0"))
    if _version(updater_version) < (1, 0, 4):
        raise ValueError("当前更新器不支持安全重启，请先使用包含更新器的离线升级包。")
    handoff_root = user_data_root().resolve() / "updates"
    handoff_root.mkdir(parents=True, exist_ok=True)
    handoff_dir = Path(tempfile.mkdtemp(prefix="handoff-", dir=handoff_root))
    try:
        return handoff_dir, launch_updater(install_dir, packages, handoff_dir=handoff_dir)
    except Exception:
        handoff_dir.rmdir()
        raise


def download_updates(
    feed_url: str,
    updates: list[ComponentUpdate],
    *,
    progress: Callable[[int], None] | None = None,
) -> list[tuple[Path, str]]:
    """Download and verify all selected components before the app exits."""
    completed = 0
    packages = []
    for update in updates:
        def report(received: int, offset: int = completed) -> None:
            if progress is not None:
                progress(offset + received)

        package = download_update(feed_url, update, progress=report if progress is not None else None)
        packages.append((package, update.sha256))
        completed += update.bytes
    return packages
