"""Apply hash-verified LocalHighlightStudio component update archives safely."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path
from typing import Callable

from release_common import COMPONENT_ROOTS, safe_extract_zip, sha256_file, verify_file_records


APP_NAME = "LocalHighlightStudio"
ProgressCallback = Callable[[int, str, str], None]


class IncompleteRollback(RuntimeError):
    """The installation still needs recovery from the retained backup."""


class UpdateCancelled(Exception):
    pass


def _emit_progress(
    callback: ProgressCallback | None,
    percent: float,
    status: str,
    detail: str = "",
) -> None:
    if callback is None:
        return
    callback(max(0, min(100, int(round(percent)))), status, detail)


def user_data_root() -> Path:
    configured = os.getenv("LOCALHIGHLIGHTSTUDIO_USER_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    base = Path(os.getenv("LOCALAPPDATA", tempfile.gettempdir()))
    return base / APP_NAME


def wait_for_pid(pid: int, timeout: float = 60.0) -> None:
    if pid <= 0:
        return
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            if ctypes.get_last_error() == 87:  # Process has already exited.
                return
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            status = kernel.WaitForSingleObject(handle, int(timeout * 1000))
            if status == 0:
                return
            if status != 258:
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel.CloseHandle(handle)
        raise TimeoutError(f"process {pid} did not exit within {timeout:.0f} seconds")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.25)
    raise TimeoutError(f"process {pid} did not exit within {timeout:.0f} seconds")


def stop_sidecar() -> None:
    if os.name != "nt":
        return
    subprocess.run(
        ["taskkill", "/IM", "ai-clipper-sidecar.exe", "/T", "/F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _safe_install_path(install_dir: Path, relative: str) -> Path:
    root = install_dir.resolve()
    target = (root / relative).resolve()
    if os.path.commonpath([str(root), str(target)]) != str(root):
        raise ValueError(f"update path escapes installation directory: {relative}")
    return target


def _component_owns_path(component: str, relative: str) -> bool:
    normalized = Path(relative.replace("\\", "/")).as_posix().strip("/")
    for root in COMPONENT_ROOTS.get(component, ()):
        root = Path(root).as_posix().strip("/")
        if normalized == root or normalized.startswith(root + "/"):
            return True
    return False


def _load_package(
    package: Path,
    expected_sha256: str,
    temp_dir: Path,
    progress_callback: Callable[[float, str], None] | None = None,
) -> dict:
    if expected_sha256 and sha256_file(package).lower() != expected_sha256.lower():
        raise ValueError("update package SHA256 does not match")
    with zipfile.ZipFile(package) as archive:
        last_percent = -1

        def on_extract(current: int, total: int, relative: str) -> None:
            nonlocal last_percent
            percent = int(current * 70 / max(total, 1))
            if progress_callback is not None and percent != last_percent:
                last_percent = percent
                progress_callback(percent / 100, f"正在解压：{Path(relative).name}")

        safe_extract_zip(archive, temp_dir, on_extract)
    manifest_path = temp_dir / "update-manifest.json"
    if not manifest_path.is_file():
        raise ValueError("update package has no update-manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") not in {1, 2} or manifest.get("product") != APP_NAME:
        raise ValueError("unsupported update package")
    last_percent = -1

    def on_verify(current: int, total: int, relative: str) -> None:
        nonlocal last_percent
        percent = 70 + int(current * 30 / max(total, 1))
        if progress_callback is not None and percent != last_percent:
            last_percent = percent
            progress_callback(percent / 100, f"正在校验：{Path(relative).name}")

    errors = verify_file_records(
        temp_dir / "payload",
        manifest.get("files", []),
        on_verify,
    )
    if errors:
        raise ValueError("invalid update payload: " + "; ".join(errors[:10]))
    return manifest


def _merge_local_manifest(current: dict, update: dict) -> dict:
    if not current:
        current = {
            "format": 2, "product": APP_NAME, "components": {}
        }
    else:
        current = dict(current)
        current["components"] = dict(current.get("components", {}))
    records = update.get("target_files", update["files"])
    current["product_version"] = update.get("product_version", current.get("product_version"))
    current["protocol_version"] = update.get("protocol_version", current.get("protocol_version", 1))
    current.setdefault("components", {})[update["component"]] = {
        "version": update["component_version"],
        "files": records,
        "file_count": len(records),
        "bytes": sum(int(item["bytes"]) for item in records),
        "sha256": update.get("component_sha256", ""),
    }
    return current


def apply_updates(
    packages: list[tuple[Path, str]],
    install_dir: Path,
    progress_callback: ProgressCallback | None = None,
    *,
    before_install: Callable[[], None] | None = None,
) -> None:
    install_dir = install_dir.resolve()
    _emit_progress(progress_callback, 1, "正在准备更新", "检查软件安装目录")
    if not (install_dir / "LocalHighlightStudio.exe").is_file():
        raise FileNotFoundError(f"invalid installation directory: {install_dir}")
    work_root = user_data_root() / "updates"
    work_root.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="apply-", dir=work_root))
    backup_dir = Path(tempfile.mkdtemp(prefix="backup-", dir=work_root))
    current_manifest_path = install_dir / "manifest.json"
    temporary_manifest = current_manifest_path.with_suffix(".json.new")
    changed: list[tuple[Path, Path | None]] = []
    rollback_errors: list[str] = []
    try:
        extracted: list[tuple[dict, Path]] = []
        current_manifest = json.loads(current_manifest_path.read_text(encoding="utf-8"))
        if current_manifest.get("product") != APP_NAME:
            raise ValueError("installation manifest belongs to another product")
        claimed_paths: set[str] = set()
        seen_components: set[str] = set()
        target_product_version = ""
        target_protocol = None
        for index, (package, expected_sha256) in enumerate(packages):
            package_dir = temp_dir / str(index)
            package_dir.mkdir(parents=True)
            package_start = 3 + index * 32 / max(len(packages), 1)
            package_span = 32 / max(len(packages), 1)
            _emit_progress(
                progress_callback,
                package_start,
                "正在校验更新组件",
                package.name,
            )

            def on_package_progress(
                fraction: float,
                detail: str,
                start: float = package_start,
                span: float = package_span,
            ) -> None:
                _emit_progress(
                    progress_callback,
                    start + span * fraction,
                    "正在校验更新组件",
                    detail,
                )

            update = _load_package(
                package.resolve(),
                expected_sha256,
                package_dir,
                on_package_progress,
            )
            component = str(update["component"])
            if component not in COMPONENT_ROOTS:
                raise ValueError(f"unsupported update component: {component}")
            if component in seen_components:
                raise ValueError(f"duplicate update component: {component}")
            seen_components.add(component)
            package_target = str(update.get("product_version") or "")
            if target_product_version and package_target != target_product_version:
                raise ValueError("component packages target different product versions")
            target_product_version = package_target
            protocol = int(update.get("protocol_version", current_manifest.get("protocol_version", 1)))
            if target_protocol is not None and target_protocol != protocol:
                raise ValueError("component packages target different protocol versions")
            target_protocol = protocol
            installed = current_manifest.get("components", {}).get(component, {})
            current_version = str(installed.get("version", ""))
            required_version = str(update.get("from_version", ""))
            if required_version and required_version != current_version:
                raise ValueError(
                    f"{component} update requires {required_version}, installed version is {current_version or 'unknown'}"
                )
            paths = {str(item["path"]) for item in update["files"]} | {
                str(item) for item in update.get("remove", [])
            }
            if update["format"] == 2:
                if tuple(map(int, package_target.split("."))) <= tuple(
                    map(int, current_manifest["product_version"].split("."))
                ):
                    raise ValueError("incremental update must increase the installed product version")
                base = {item["path"]: item for item in update["base_files"]}
                target = {item["path"]: item for item in update["target_files"]}
                if not required_version or base != {item["path"]: item for item in installed.get("files", [])}:
                    raise ValueError(f"{component} base manifest differs from the installed build")
                expected_payload = {path: item for path, item in target.items() if base.get(path) != item}
                if (expected_payload != {item["path"]: item for item in update["files"]}
                        or set(update.get("remove", [])) != base.keys() - target.keys()):
                    raise ValueError(f"{component} update does not match the declared file differences")
                paths.update(target)
                unchanged = [item for path, item in target.items() if path not in expected_payload]
                errors = verify_file_records(install_dir, unchanged)
                if errors:
                    raise ValueError("installed baseline verification failed: " + "; ".join(errors[:5]))
            invalid_path = next((path for path in paths if not _component_owns_path(component, path)), None)
            if invalid_path:
                raise ValueError(f"{component} update cannot modify path: {invalid_path}")
            duplicate = paths & claimed_paths
            if duplicate:
                raise ValueError(f"multiple update packages modify the same path: {sorted(duplicate)[0]}")
            claimed_paths.update(paths)
            extracted.append((update, package_dir / "payload"))

        if target_protocol != current_manifest.get("protocol_version", 1):
            if not {"desktop", "sidecar"}.issubset(seen_components):
                raise ValueError("protocol change requires a matching desktop and sidecar")
        if before_install is not None:
            before_install()
        total_changes = sum(
            len(update.get("files", [])) + len(update.get("remove", []))
            for update, _payload in extracted
        )
        completed_changes = 0
        for update, payload in extracted:
            component = str(update["component"])
            for record in update["files"]:
                relative = record["path"]
                _emit_progress(
                    progress_callback,
                    35 + completed_changes * 47 / max(total_changes, 1),
                    f"正在安装 {component}",
                    relative,
                )
                source = payload / relative
                target = _safe_install_path(install_dir, relative)
                backup = backup_dir / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                previous: Path | None = None
                if target.exists():
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, backup)
                    previous = backup
                replacement = target.with_name(target.name + ".update-new")
                try:
                    shutil.copy2(source, replacement)
                    os.replace(replacement, target)
                finally:
                    replacement.unlink(missing_ok=True)
                changed.append((target, previous))
                completed_changes += 1

            for relative in update.get("remove", []):
                _emit_progress(
                    progress_callback,
                    35 + completed_changes * 47 / max(total_changes, 1),
                    f"正在清理 {component}",
                    relative,
                )
                target = _safe_install_path(install_dir, relative)
                if target.is_file():
                    backup = backup_dir / relative
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, backup)
                    target.unlink()
                    changed.append((target, backup))
                completed_changes += 1

        total_verify = sum(len(update.get("files", [])) for update, _payload in extracted)
        completed_verify = 0
        for update, _payload in extracted:
            component = str(update["component"])

            def on_installed_verify(
                current: int,
                _total: int,
                relative: str,
                base: int = completed_verify,
                name: str = component,
            ) -> None:
                _emit_progress(
                    progress_callback,
                    82 + (base + current) * 16 / max(total_verify, 1),
                    f"正在验证 {name}",
                    relative,
                )

            errors = verify_file_records(
                install_dir,
                update["files"],
                on_installed_verify,
            )
            if errors:
                raise RuntimeError("installed update verification failed: " + "; ".join(errors[:10]))
            completed_verify += len(update.get("files", []))
            current_manifest = _merge_local_manifest(current_manifest, update)
        _emit_progress(progress_callback, 99, "正在完成更新", "写入新版组件信息")
        temporary_manifest.write_text(
            json.dumps(current_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporary_manifest, current_manifest_path)
    except Exception as exc:
        for target, backup in reversed(changed):
            try:
                if backup is not None:
                    shutil.copy2(backup, target)
                else:
                    target.unlink(missing_ok=True)
            except OSError as rollback_error:
                rollback_errors.append(f"{target}: {rollback_error}")
        if rollback_errors:
            raise IncompleteRollback(
                f"{exc}; rollback incomplete, backup retained at {backup_dir}: "
                + "; ".join(rollback_errors)
            ) from exc
        raise
    finally:
        try:
            temporary_manifest.unlink(missing_ok=True)
        except OSError:
            pass
        shutil.rmtree(temp_dir, ignore_errors=True)
        if not rollback_errors:
            shutil.rmtree(backup_dir, ignore_errors=True)
    _emit_progress(progress_callback, 100, "更新完成", "所有组件均已安装并校验成功")


def apply_update(
    package: Path,
    install_dir: Path,
    expected_sha256: str = "",
    progress_callback: ProgressCallback | None = None,
) -> None:
    apply_updates(
        [(package, expected_sha256)],
        install_dir,
        progress_callback=progress_callback,
    )


def restart_application(install_dir: Path) -> None:
    executable = install_dir / "LocalHighlightStudio.exe"
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    subprocess.Popen([str(executable)], cwd=str(install_dir), close_fds=True, env=env)


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Apply a LocalHighlightStudio component update")
    parser.add_argument("--package", type=Path, action="append", required=True)
    parser.add_argument("--install-dir", type=Path, required=True)
    parser.add_argument("--expected-sha256", action="append", default=[])
    parser.add_argument("--wait-pid", type=int, default=0)
    parser.add_argument("--restart", action="store_true")
    parser.add_argument("--handoff-dir", type=Path)
    return parser


def _confirm_handoff(install_dir: Path, handoff: Path) -> None:
    if (handoff / "cancel").exists():
        raise UpdateCancelled()
    # Probe create/delete access without replacing any installed file.
    with tempfile.NamedTemporaryFile(prefix=".update-check-", dir=install_dir):
        pass
    (handoff / "ready").touch(exist_ok=False)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if (handoff / "cancel").exists():
            raise UpdateCancelled()
        if (handoff / "proceed").exists():
            return
        time.sleep(0.1)
    raise TimeoutError("等待软件确认安装超时，已停止更新。")


def _report_update_error(error: str, *, show_dialog: bool) -> None:
    log_path = user_data_root() / "logs" / "updater-error.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as log:
            log.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {error}\n")
            traceback.print_exc(file=log)
    except OSError:
        pass
    if show_dialog and os.name == "nt":
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None, f"{error}\n\n更新日志：{log_path}", "LocalHighlightStudio 更新失败", 0x10 | 0x10000,
        )


def main(argv: list[str] | None = None) -> int:
    args = make_parser().parse_args(argv)
    handoff = args.handoff_dir
    desktop_exited = False
    installed = False

    def wait_to_install():
        nonlocal desktop_exited
        if handoff is not None:
            _confirm_handoff(args.install_dir, handoff)
        wait_for_pid(args.wait_pid)
        desktop_exited = True

    try:
        hashes = args.expected_sha256
        if hashes and len(hashes) != len(args.package):
            raise ValueError("each --package must have one --expected-sha256")
        if not hashes:
            hashes = [""] * len(args.package)
        if handoff is None:
            wait_to_install()
        apply_updates(
            list(zip(args.package, hashes)), args.install_dir,
            before_install=wait_to_install if handoff is not None else None,
        )
        installed = True
        if args.restart:
            restart_application(args.install_dir)
        return 0
    except UpdateCancelled:
        return 0
    except Exception as exc:
        error = str(exc)
        if desktop_exited and args.restart and not installed and not isinstance(exc, IncompleteRollback):
            try:
                restart_application(args.install_dir)
                error = f"安装失败，已恢复并重新打开原版本。\n{error}"
            except OSError as restart_error:
                error = f"安装失败，原版本已恢复。重新打开软件失败：{restart_error}\n{error}"
        elif installed:
            error = f"更新已安装，自动重新打开失败。请手动打开软件。\n{error}"
        if handoff is not None and not (handoff / "proceed").exists():
            try:
                (handoff / "error.txt").write_text(error, encoding="utf-8")
            except OSError:
                pass
        show_dialog = args.restart and (handoff is None or (handoff / "proceed").exists())
        _report_update_error(error, show_dialog=show_dialog)
        return 1
    finally:
        if handoff is not None and any((handoff / name).exists() for name in ("proceed", "cancel")):
            try:
                for name in ("ready", "proceed", "cancel", "error.txt"):
                    (handoff / name).unlink(missing_ok=True)
                handoff.rmdir()
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
