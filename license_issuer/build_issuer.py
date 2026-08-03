"""Build the internal-only LicenseIssuer.exe; it is never a client artifact."""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
ISSUER_VERSION = "1.1.1"

if __name__ == "__main__":
    output = ROOT / "dist" / "issuer"
    raise SystemExit(subprocess.call([sys.executable, "-m", "PyInstaller", str(HERE / "app.py"), "--onefile", "--windowed", "--name", f"LicenseIssuer-{ISSUER_VERSION}", "--paths", str(HERE), "--hidden-import", "issuer_service", "--distpath", str(output), "--workpath", str(ROOT / "build" / "issuer_work"), "--noconfirm", "--clean"], cwd=ROOT))
