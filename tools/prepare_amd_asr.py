"""Prepare the optional Windows x64 ROCm Whisper runtime from pinned upstream files."""
from __future__ import annotations

import argparse
import io
import os
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from build_release import BUILD, verified_release_asset


_ROCM_URL = "https://repo.radeon.com/rocm/windows/rocm-rel-7.2/"
_CT2_URL = "https://github.com/OpenNMT/CTranslate2/releases/download/v4.9.2/"
_CT2_ARCHIVE = "rocm-python-wheels-Windows.zip"
_CT2_WHEEL = "temp-windows/ctranslate2-4.9.2-cp311-cp311-win_amd64.whl"
_ASSETS = {
    _CT2_ARCHIVE: (_CT2_URL, 193976433, "7fcd67104e0d36fff10f94cd145af5c686fb6943b1c562173a96c4346cd46b7c"),
    "rocm_sdk_core-7.2.0.dev0-py3-none-win_amd64.whl": (
        _ROCM_URL, 636833391, "f8dac46ea54d570dd73a694e9f6793e80889a8168dd484be57b0d2f65079dde3",
    ),
    "rocm_sdk_libraries_custom-7.2.0.dev0-py3-none-win_amd64.whl": (
        _ROCM_URL, 492439790, "29a155b8f0da7b4ea05481ba665dc08749462a66bfc7cee27a6976bdea41f0cc",
    ),
}
_BLAS_DLLS = {"hipblas.dll", "rocblas.dll", "rocsolver.dll", "libhipblaslt.dll"}


def _rocm_member(path: PurePosixPath) -> bool:
    prefix, name = path.parts[0], path.name.lower()
    if name.startswith(("license", "notice", "copying")):
        return True
    if len(path.parts) < 3 or path.parts[1] != "bin":
        return False
    if prefix == "_rocm_sdk_core":
        return name.endswith(".dll")
    if prefix == "_rocm_sdk_libraries_custom":
        return name in _BLAS_DLLS or path.parts[2] in {"rocblas", "hipblaslt"}
    return False


def _copy_members(archive: zipfile.ZipFile, target: Path, *, is_ctranslate2: bool = False) -> None:
    for entry in archive.infolist():
        path = PurePosixPath(entry.filename)
        if entry.is_dir() or path.is_absolute() or ".." in path.parts or "\\" in entry.filename or ":" in entry.filename:
            continue
        if is_ctranslate2 or _rocm_member(path):
            output = target.joinpath(*path.parts)
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, output.open("wb") as file:
                shutil.copyfileobj(source, file)


def prepare(destination: Path, cache: Path) -> Path:
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError(f"AMD runtime already exists: {destination}")
    for name, (base, size, digest) in _ASSETS.items():
        verified_release_asset(cache / name, size, digest, base + name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".amd-asr-", dir=destination.parent) as work:
        staged = Path(work) / "runtime"
        staged.mkdir()
        for name in _ASSETS:
            with zipfile.ZipFile(cache / name) as archive:
                if name == _CT2_ARCHIVE:
                    with zipfile.ZipFile(io.BytesIO(archive.read(_CT2_WHEEL))) as wheel:
                        _copy_members(wheel, staged, is_ctranslate2=True)
                else:
                    _copy_members(archive, staged)
        required = [
            staged / "ctranslate2" / "_ext.cp311-win_amd64.pyd",
            staged / "_rocm_sdk_core" / "bin" / "amdhip64_7.dll",
            *(staged / "_rocm_sdk_libraries_custom" / "bin" / dll for dll in sorted(_BLAS_DLLS)),
        ]
        if missing := [str(path.relative_to(staged)) for path in required if not path.is_file()]:
            raise ValueError(f"AMD runtime is incomplete: {', '.join(missing)}")
        staged.rename(destination)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    user_root = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    parser.add_argument("--output", type=Path, default=user_root / "LocalHighlightStudio" / "amd-asr")
    parser.add_argument("--cache", type=Path, default=BUILD / "bundle_assets" / "amd-asr")
    args = parser.parse_args()
    print(prepare(args.output, args.cache))


if __name__ == "__main__":
    main()
