"""Stable local machine fingerprinting for Windows offline licenses."""
from __future__ import annotations

import hashlib
import os
import platform
import re
import subprocess
from functools import lru_cache

FINGERPRINT_VERSION = 1
MACHINE_CODE_PREFIX = "LHS1-"
_PLACEHOLDERS = {"", "none", "unknown", "default string", "to be filled by o.e.m.", "system serial number"}


def _clean(value: str | None) -> str:
    result = re.sub(r"\s+", " ", (value or "").strip()).upper()
    return "" if result.lower() in _PLACEHOLDERS else result


def _powershell_value(script: str) -> str:
    if os.name != "nt":
        return ""
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=8, check=False,
        )
        return _clean(completed.stdout.splitlines()[0] if completed.stdout.strip() else "")
    except (OSError, subprocess.SubprocessError):
        return ""


def _windows_values() -> list[str]:
    values = [
        _powershell_value("(Get-CimInstance Win32_ComputerSystemProduct).UUID"),
        _powershell_value("(Get-CimInstance Win32_BaseBoard).SerialNumber"),
        _powershell_value("(Get-CimInstance Win32_LogicalDisk -Filter \"DeviceID='C:'\").VolumeSerialNumber"),
    ]
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
            values.append(_clean(winreg.QueryValueEx(key, "MachineGuid")[0]))
    except (ImportError, OSError):
        pass
    return [item for item in values if item]


@lru_cache(maxsize=1)
def get_machine_fingerprint() -> str:
    values = _windows_values() if os.name == "nt" else []
    if not values:
        values = [_clean(platform.node()), _clean(platform.machine()), _clean(platform.system())]
    material = "|".join(value for value in values if value)
    if not material:
        material = "LOCAL-HIGHLIGHT-STUDIO"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def get_machine_code() -> str:
    """Return the complete device binding value in a copy-friendly format.

    The previous short display code could not be used to create a license: the
    issuer still needed a request file to obtain the complete fingerprint.  The
    formatted code below contains all 64 hexadecimal characters, so it can be
    copied directly to the issuer without exposing the underlying hardware IDs.
    """
    value = get_machine_fingerprint().upper()
    return MACHINE_CODE_PREFIX + "-".join(value[index:index + 8] for index in range(0, len(value), 8))
