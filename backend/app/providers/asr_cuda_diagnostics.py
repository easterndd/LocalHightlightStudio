"""Read the CUDA driver and loaded Windows DLLs without importing Torch."""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes


def _file_version(path: str) -> str:
    api = ctypes.WinDLL("version", use_last_error=True)
    api.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    api.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    api.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)]
    size = api.GetFileVersionInfoSizeW(path, None)
    if not size:
        return ""
    data = ctypes.create_string_buffer(size)
    if not api.GetFileVersionInfoW(path, 0, size, data):
        return ""
    address, length = ctypes.c_void_p(), wintypes.UINT()
    if not api.VerQueryValueW(data, "\\", ctypes.byref(address), ctypes.byref(length)) or length.value < 52:
        return ""
    words = ctypes.cast(address, ctypes.POINTER(wintypes.DWORD))
    return ".".join(map(str, (words[2] >> 16, words[2] & 65535, words[3] >> 16, words[3] & 65535)))


def cuda_diagnostics(runtime_paths: list[str]) -> dict:
    result = {"cuda_runtime_paths": list(runtime_paths)}
    if os.name != "nt":
        return result
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel.GetModuleHandleW.restype = wintypes.HMODULE
        kernel.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
        libraries = []
        for name in ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn64_9.dll", "nvcuda.dll"):
            handle = kernel.GetModuleHandleW(name)
            if handle:
                path = ctypes.create_unicode_buffer(32768)
                if kernel.GetModuleFileNameW(handle, path, len(path)):
                    libraries.append({"name": name, "path": path.value, "version": _file_version(path.value)})
        result["loaded_cuda_libraries"] = libraries
        driver = ctypes.WinDLL("nvcuda")
        version = ctypes.c_int()
        if driver.cuDriverGetVersion(ctypes.byref(version)) == 0:
            result["cuda_driver_api_version"] = version.value
        if driver.cuInit(0) == 0:
            device, major, minor = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
            if driver.cuDeviceGet(ctypes.byref(device), 0) == 0:
                name = ctypes.create_string_buffer(256)
                driver.cuDeviceGetName(name, len(name), device)
                result["gpu_name"] = name.value.decode("utf-8", "replace")
                if driver.cuDeviceComputeCapability(ctypes.byref(major), ctypes.byref(minor), device) == 0:
                    result["compute_capability"] = f"{major.value}.{minor.value}"
    except (OSError, AttributeError, ValueError) as exc:
        result["diagnostic_error"] = str(exc)
    return result
