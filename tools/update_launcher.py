"""One-click bridge for applying an offline component update bundle."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

from release_common import sha256_file
from updater import ProgressCallback, apply_updates


APP_NAME = "LocalHighlightStudio"
APP_EXE = "LocalHighlightStudio.exe"
APP_ID = "{8B1D1D27-05C7-4E84-A2EC-5235E1324B2A}_is1"
BUNDLE_MANIFEST = "update-bundle.json"


@dataclass(frozen=True)
class OfflineUpdatePlan:
    target_version: str
    packages: list[tuple[Path, str]]
    package_manifests: list[dict]
    accepted_product_versions: tuple[str, ...]


def _message(text: str, title: str = "LocalHighlightStudio 更新", flags: int = 0x40) -> int:
    if os.name == "nt":
        return int(ctypes.windll.user32.MessageBoxW(None, text, title, flags))
    print(f"{title}: {text}")
    return 1


def _is_install_dir(path: Path) -> bool:
    return (path / APP_EXE).is_file() and (path / "manifest.json").is_file()


def locate_install_dir(explicit: Path | None = None) -> Path:
    """Find the per-user Inno Setup install, including custom install paths."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(explicit)
    configured = os.getenv("LOCALHIGHLIGHTSTUDIO_INSTALL_DIR", "").strip()
    if configured:
        candidates.append(Path(configured))

    if os.name == "nt":
        try:
            import winreg

            roots = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
            views = (0, getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0))
            key_name = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}"
            for root in roots:
                for view in views:
                    try:
                        with winreg.OpenKey(root, key_name, 0, winreg.KEY_READ | view) as key:
                            location, _ = winreg.QueryValueEx(key, "InstallLocation")
                        if str(location).strip():
                            candidates.append(Path(str(location).strip()))
                    except OSError:
                        continue
        except ImportError:
            pass

    local_app_data = os.getenv("LOCALAPPDATA", "").strip()
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / APP_NAME)

    seen: set[str] = set()
    for candidate in candidates:
        resolved = candidate.expanduser().resolve()
        key = os.path.normcase(str(resolved))
        if key in seen:
            continue
        seen.add(key)
        if _is_install_dir(resolved):
            return resolved
    raise FileNotFoundError("未找到 LocalHighlightStudio 安装目录，请重新安装或使用 --install-dir 指定")


def _safe_bundle_path(bundle_dir: Path, relative: str) -> Path:
    root = bundle_dir.resolve()
    target = (root / relative).resolve()
    if os.path.commonpath([str(root), str(target)]) != str(root):
        raise ValueError(f"更新包路径越界: {relative}")
    return target


def _read_package_manifest(package: Path) -> dict:
    with zipfile.ZipFile(package) as archive:
        try:
            payload = archive.read("update-manifest.json")
        except KeyError as exc:
            raise ValueError(f"组件包缺少 update-manifest.json: {package.name}") from exc
    manifest = json.loads(payload.decode("utf-8"))
    if manifest.get("format") not in {1, 2} or manifest.get("product") != APP_NAME:
        raise ValueError(f"不支持的组件更新包: {package.name}")
    return manifest


def load_update_bundle(bundle_dir: Path) -> OfflineUpdatePlan:
    """Validate bundle metadata and every component archive before install lookup."""
    bundle_dir = bundle_dir.resolve()
    manifest_path = bundle_dir / BUNDLE_MANIFEST
    if not manifest_path.is_file():
        raise FileNotFoundError(f"更新目录缺少 {BUNDLE_MANIFEST}")
    bundle = json.loads(manifest_path.read_text(encoding="utf-8"))
    if bundle.get("format") != 1 or bundle.get("product") != APP_NAME:
        raise ValueError("不支持的一键更新包")
    target_version = str(bundle.get("target_version") or "").strip()
    if not target_version:
        raise ValueError("更新包没有目标版本")

    packages: list[tuple[Path, str]] = []
    package_manifests: list[dict] = []
    seen_components: set[str] = set()
    for item in bundle.get("components", []):
        relative = str(item.get("package") or "")
        package = _safe_bundle_path(bundle_dir, relative)
        if not package.is_file():
            raise FileNotFoundError(f"缺少组件更新包: {relative}")
        expected_size = int(item.get("bytes") or -1)
        if package.stat().st_size != expected_size:
            raise ValueError(f"组件包大小校验失败: {package.name}")
        expected_hash = str(item.get("sha256") or "").lower()
        if len(expected_hash) != 64 or sha256_file(package).lower() != expected_hash:
            raise ValueError(f"组件包 SHA256 校验失败: {package.name}")
        package_manifest = _read_package_manifest(package)
        component = str(package_manifest.get("component") or "")
        if component != str(item.get("component") or ""):
            raise ValueError(f"组件名称不一致: {package.name}")
        if component in seen_components:
            raise ValueError(f"更新包重复包含组件: {component}")
        if str(package_manifest.get("component_version") or "") != str(item.get("version") or ""):
            raise ValueError(f"组件版本不一致: {package.name}")
        seen_components.add(component)
        packages.append((package, expected_hash))
        package_manifests.append(package_manifest)

    if not packages:
        raise ValueError("一键更新包中没有组件")
    accepted = tuple(str(item) for item in bundle.get("accepted_product_versions", []) if str(item).strip())
    return OfflineUpdatePlan(target_version, packages, package_manifests, accepted)


def validate_installed_version(install_dir: Path, plan: OfflineUpdatePlan) -> dict:
    local = json.loads((install_dir / "manifest.json").read_text(encoding="utf-8"))
    if local.get("product") != APP_NAME:
        raise ValueError("安装目录不是 LocalHighlightStudio")
    product_version = str(local.get("product_version") or "")
    if product_version == plan.target_version:
        raise ValueError(f"当前已经是 {plan.target_version}，无需重复更新")
    if plan.accepted_product_versions and product_version not in plan.accepted_product_versions:
        accepted = "、".join(plan.accepted_product_versions)
        raise ValueError(f"当前版本 {product_version or '未知'} 不能使用此更新包；支持来源版本：{accepted}")

    components = local.get("components", {})
    for package_manifest in plan.package_manifests:
        component = str(package_manifest["component"])
        installed = str(components.get(component, {}).get("version", ""))
        required = str(package_manifest.get("from_version") or "")
        if required and required != installed:
            raise ValueError(f"{component} 需要从 {required} 更新，当前组件版本为 {installed or '未知'}")
    return local


def main_application_running() -> bool:
    if os.name != "nt":
        return False
    result = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {APP_EXE}", "/NH"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    return APP_EXE.lower() in result.stdout.lower()


def apply_bundle(
    install_dir: Path,
    plan: OfflineUpdatePlan,
    *,
    restart: bool = True,
    progress_callback: ProgressCallback | None = None,
) -> None:
    # The bridge owns the update engine instead of invoking the installed
    # updater. This lets the first corrective update replace updater.exe too.
    apply_updates(
        plan.packages,
        install_dir,
        progress_callback=progress_callback,
    )
    if restart:
        subprocess.Popen([str(install_dir / APP_EXE)], cwd=str(install_dir), close_fds=True)


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Apply a LocalHighlightStudio offline update bundle")
    parser.add_argument("--bundle-dir", type=Path)
    parser.add_argument("--install-dir", type=Path)
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--no-restart", action="store_true")
    parser.add_argument("--no-ui", action="store_true", help=argparse.SUPPRESS)
    return parser


def _default_bundle_dir() -> Path:
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


def _progress_icon_path() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        return base / "assets" / "LocalHighlightStudio-Updater.ico"
    return Path(__file__).resolve().parents[1] / "desktop" / "assets" / "icons" / "LocalHighlightStudio-Updater.ico"


def main(argv: list[str] | None = None) -> int:
    args = make_parser().parse_args(argv)
    try:
        bundle_dir = (args.bundle_dir or _default_bundle_dir()).resolve()
        plan = load_update_bundle(bundle_dir)
        install_dir = locate_install_dir(args.install_dir)
        validate_installed_version(install_dir, plan)
        if main_application_running():
            raise RuntimeError("请先等待当前任务结束，并完全退出 LocalHighlightStudio 后再更新")
        if not args.yes:
            answer = _message(
                f"即将把 LocalHighlightStudio 更新到 {plan.target_version}。\n\n"
                "更新期间请勿关机。是否继续？",
                flags=0x24,
            )
            if answer != 6:
                return 2
        if os.name == "nt" and not args.no_ui:
            from update_progress_ui import run_update_progress

            error = run_update_progress(
                plan.target_version,
                len(plan.packages),
                lambda callback: apply_bundle(
                    install_dir,
                    plan,
                    restart=False,
                    progress_callback=callback,
                ),
                icon_path=_progress_icon_path(),
                restart_after=not args.no_restart,
            )
            if error is not None:
                return 1
            if not args.no_restart:
                subprocess.Popen(
                    [str(install_dir / APP_EXE)],
                    cwd=str(install_dir),
                    close_fds=True,
                )
        else:
            apply_bundle(install_dir, plan, restart=not args.no_restart)
            if not args.no_ui:
                _message(f"更新到 {plan.target_version} 成功。")
        return 0
    except Exception as exc:
        if args.no_ui:
            print(str(exc), file=sys.stderr)
        else:
            _message(str(exc), flags=0x10)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
