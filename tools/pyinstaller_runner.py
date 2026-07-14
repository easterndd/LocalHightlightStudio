"""Run PyInstaller while ignoring obsolete backport distributions in Anaconda."""
from __future__ import annotations

import importlib.metadata as metadata
import sys
from pathlib import Path

# PyInstaller 6 can reach base_library.zip creation before it has materialized
# the per-application work directory when --clean is used on Windows. Create
# the deterministic parent/child paths up front so the release build is not
# dependent on that timing detail.
_argv = sys.argv[1:]
if "--workpath" in _argv:
    try:
        _workpath = Path(_argv[_argv.index("--workpath") + 1])
        _name = Path(_argv[_argv.index("--specpath") + 1]).stem if "--specpath" in _argv else Path(_argv[0]).stem
        (_workpath / _name).mkdir(parents=True, exist_ok=True)
    except (IndexError, OSError, ValueError):
        pass

# When Python is started with -S, venv's site initialization is skipped and
# sys.prefix may point at the base interpreter. Resolve the active interpreter
# explicitly so PyInstaller uses the project venv, not the global environment.
interpreter_root = Path(sys.executable).resolve().parents[1]
site_packages = str(interpreter_root / "Lib" / "site-packages")
if site_packages not in sys.path:
    sys.path.insert(0, site_packages)

_distribution = metadata.distribution


def distribution(name: str):
    if name.lower() in {"pathlib", "enum34", "typing"}:
        raise metadata.PackageNotFoundError(name)
    return _distribution(name)


metadata.distribution = distribution

from PyInstaller.__main__ import run  # noqa: E402

if __name__ == "__main__":
    run()
