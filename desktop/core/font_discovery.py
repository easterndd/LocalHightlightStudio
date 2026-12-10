#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""System font discovery and glyph coverage checks for watermark editor."""

import json
import os
import struct
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple


FONT_DIRS: List[str] = [
    "C:/Windows/Fonts",
]

SUPPORTED_EXTENSIONS = {".ttf", ".ttc", ".otf"}
CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".font_cache.json")

FONT_NAME_ALIASES = {
    "Microsoft YaHei": ["Microsoft YaHei & Microsoft YaHei UI"],
    "YaHei": ["Microsoft YaHei & Microsoft YaHei UI"],
    "SimHei": ["SimHei"],
    "SimSun": ["SimSun & NSimSun"],
    "NSimSun": ["SimSun & NSimSun"],
    "宋体": ["SimSun & NSimSun"],
    "黑体": ["SimHei"],
    "微软雅黑": ["Microsoft YaHei & Microsoft YaHei UI"],
}

FALLBACK_FONTS = (
    "Microsoft YaHei",
    "微软雅黑",
    "SimHei",
    "黑体",
    "SimSun",
    "宋体",
    "Arial",
    "Tahoma",
    "Leelawadee UI",
)

FAST_FALLBACK_FONTS = ["Microsoft YaHei", "SimHei", "SimSun", "Arial"]

CJK_COMPATIBILITY_SAMPLE = "剧情纯属虚构 请勿模仿致命考场"
_CODEPOINT_CACHE: Dict[str, Set[int]] = {}
_FONT_SUPPORT_CACHE: Dict[Tuple[str, int, str], bool] = {}
_FONT_LIST_CACHE: Dict[str, List[str]] = {}
_FONT_PATH_CACHE: Dict[str, str] = {}
# A malformed or intentionally broad cmap range must not expand into millions
# of Python integers while the watermark editor is opening. Normal CJK font
# ranges are far below this limit; oversized ranges are treated as unsupported
# and the caller can select a fallback font.
_MAX_CMAP_RANGE = 200_000


def _get_display_name_from_registry() -> Dict[str, str]:
    font_map = {}
    try:
        import winreg

        font_key_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, font_key_path) as key:
            index = 0
            while True:
                try:
                    name, value, _ = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                if not value or not isinstance(value, str):
                    continue
                if Path(value).suffix.lower() not in SUPPORTED_EXTENSIONS:
                    continue
                display_name = name
                for suffix in (" (TrueType)", " (OpenType)"):
                    if display_name.endswith(suffix):
                        display_name = display_name[: -len(suffix)].strip()
                font_map[display_name] = value
    except (ImportError, OSError):
        pass
    return font_map


def _font_offsets(handle) -> List[int]:
    handle.seek(0)
    header = handle.read(12)
    if len(header) < 12 or header[:4] != b"ttcf":
        return [0]
    try:
        _, _, num_fonts = struct.unpack(">III", header)
        offsets = []
        for _ in range(num_fonts):
            raw = handle.read(4)
            if len(raw) != 4:
                break
            offsets.append(struct.unpack(">I", raw)[0])
        return offsets or [0]
    except struct.error:
        return [0]


def _table_offset(handle, font_offset: int, table_tag: bytes) -> Optional[int]:
    handle.seek(font_offset)
    header = handle.read(12)
    if len(header) < 12:
        return None
    try:
        num_tables = struct.unpack(">H", header[4:6])[0]
    except struct.error:
        return None
    for _ in range(num_tables):
        row = handle.read(16)
        if len(row) < 16:
            break
        if row[:4] == table_tag:
            try:
                return struct.unpack(">I", row[8:12])[0]
            except struct.error:
                return None
    return None


def _parse_font_name_from_file(filepath: str) -> str:
    filename = Path(filepath).stem
    try:
        with open(filepath, "rb") as handle:
            font_offset = _font_offsets(handle)[0]
            name_table_offset = _table_offset(handle, font_offset, b"name")
            if name_table_offset is None:
                return filename
            handle.seek(name_table_offset)
            _, string_count, storage_offset = struct.unpack(">HHH", handle.read(6))
            full_name = None
            family_name = None
            for _ in range(string_count):
                entry = handle.read(12)
                if len(entry) < 12:
                    break
                platform_id, _, _, name_id, length, offset = struct.unpack(">HHHHHH", entry)
                if name_id not in (1, 4):
                    continue
                current = handle.tell()
                handle.seek(name_table_offset + storage_offset + offset)
                raw = handle.read(length)
                handle.seek(current)
                try:
                    name = raw.decode("utf-16-be" if platform_id == 3 else "mac_roman").rstrip("\x00")
                except (UnicodeDecodeError, ValueError):
                    continue
                if name_id == 4 and name:
                    full_name = name
                elif name_id == 1 and name:
                    family_name = name
            return full_name or family_name or filename
    except (OSError, struct.error):
        return filename


def _read_cmap_format_4(data: bytes) -> Set[int]:
    if len(data) < 16:
        return set()
    try:
        seg_count = struct.unpack(">H", data[6:8])[0] // 2
        end_base = 14
        start_base = end_base + 2 + seg_count * 2
        delta_base = start_base + seg_count * 2
        range_base = delta_base + seg_count * 2
        codepoints: Set[int] = set()
        for idx in range(seg_count):
            end_code = struct.unpack(">H", data[end_base + idx * 2 : end_base + idx * 2 + 2])[0]
            start_code = struct.unpack(">H", data[start_base + idx * 2 : start_base + idx * 2 + 2])[0]
            delta = struct.unpack(">h", data[delta_base + idx * 2 : delta_base + idx * 2 + 2])[0]
            range_offset = struct.unpack(">H", data[range_base + idx * 2 : range_base + idx * 2 + 2])[0]
            if start_code == 0xFFFF and end_code == 0xFFFF:
                continue
            if range_offset == 0 and delta == 0:
                continue
            if start_code <= end_code and end_code - start_code <= _MAX_CMAP_RANGE:
                codepoints.update(range(start_code, end_code + 1))
        return codepoints
    except (struct.error, ValueError):
        return set()


def _read_cmap_format_12(data: bytes) -> Set[int]:
    if len(data) < 16:
        return set()
    try:
        group_count = struct.unpack(">I", data[12:16])[0]
        codepoints: Set[int] = set()
        cursor = 16
        for _ in range(group_count):
            if cursor + 12 > len(data):
                break
            start_char, end_char, _ = struct.unpack(">III", data[cursor : cursor + 12])
            cursor += 12
            if start_char <= end_char and end_char - start_char <= _MAX_CMAP_RANGE:
                codepoints.update(range(start_char, end_char + 1))
        return codepoints
    except (struct.error, ValueError):
        return set()


def _font_codepoints(filepath: str) -> Set[int]:
    codepoints: Set[int] = set()
    try:
        with open(filepath, "rb") as handle:
            for font_offset in _font_offsets(handle)[:1]:
                cmap_offset = _table_offset(handle, font_offset, b"cmap")
                if cmap_offset is None:
                    continue
                handle.seek(cmap_offset)
                header = handle.read(4)
                if len(header) < 4:
                    continue
                _, table_count = struct.unpack(">HH", header)
                records = []
                for _ in range(table_count):
                    row = handle.read(8)
                    if len(row) < 8:
                        break
                    _, _, offset = struct.unpack(">HHI", row)
                    records.append(offset)
                for offset in records:
                    handle.seek(cmap_offset + offset)
                    raw_format = handle.read(2)
                    if len(raw_format) < 2:
                        continue
                    fmt = struct.unpack(">H", raw_format)[0]
                    handle.seek(cmap_offset + offset)
                    if fmt == 4:
                        raw_len = handle.read(4)
                        if len(raw_len) < 4:
                            continue
                        length = struct.unpack(">H", raw_len[2:4])[0]
                        handle.seek(cmap_offset + offset)
                        codepoints.update(_read_cmap_format_4(handle.read(length)))
                    elif fmt == 12:
                        raw_header = handle.read(8)
                        if len(raw_header) < 8:
                            continue
                        length = struct.unpack(">I", raw_header[4:8])[0]
                        handle.seek(cmap_offset + offset)
                        codepoints.update(_read_cmap_format_12(handle.read(length)))
    except (OSError, struct.error, MemoryError):
        return set()
    return codepoints


def _get_codepoints(filepath: str) -> Set[int]:
    if filepath not in _CODEPOINT_CACHE:
        _CODEPOINT_CACHE[filepath] = _font_codepoints(filepath)
    return _CODEPOINT_CACHE[filepath]


def _build_font_map() -> Dict[str, str]:
    font_map: Dict[str, str] = {}
    registry_map = _get_display_name_from_registry()
    for font_dir in FONT_DIRS:
        if not os.path.isdir(font_dir):
            continue
        for filename in os.listdir(font_dir):
            ext = Path(filename).suffix.lower()
            if ext not in SUPPORTED_EXTENSIONS:
                continue
            filepath = os.path.join(font_dir, filename)
            if not os.path.isfile(filepath):
                continue
            display_name = None
            for reg_name, reg_path in registry_map.items():
                if Path(reg_path).name.lower() == filename.lower():
                    display_name = reg_name
                    break
            display_name = display_name or _parse_font_name_from_file(filepath)
            if display_name and display_name not in font_map:
                font_map[display_name] = filepath
                for alias, canonical_names in FONT_NAME_ALIASES.items():
                    if display_name in canonical_names and alias not in font_map:
                        font_map[alias] = filepath
    return font_map


def _load_cache() -> Optional[Dict[str, str]]:
    if not os.path.exists(CACHE_FILE):
        return None
    try:
        cache_mtime = os.path.getmtime(CACHE_FILE)
        latest_font_mtime = 0.0
        for font_dir in FONT_DIRS:
            if not os.path.isdir(font_dir):
                continue
            for filename in os.listdir(font_dir):
                if Path(filename).suffix.lower() not in SUPPORTED_EXTENSIONS:
                    continue
                filepath = os.path.join(font_dir, filename)
                try:
                    latest_font_mtime = max(latest_font_mtime, os.path.getmtime(filepath))
                except OSError:
                    continue
        if latest_font_mtime > cache_mtime:
            return None
        with open(CACHE_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return None
        return {name: path for name, path in data.items() if os.path.isfile(path)}
    except (json.JSONDecodeError, OSError):
        return None


def _save_cache(font_map: Dict[str, str]):
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as handle:
            json.dump(font_map, handle, ensure_ascii=False, indent=2)
    except OSError:
        pass


def discover_fonts(force_scan: bool = False) -> Dict[str, str]:
    global _FONT_PATH_CACHE
    if not force_scan:
        cached = _load_cache()
        if cached is not None:
            _FONT_PATH_CACHE = cached
            return cached
    font_map = _build_font_map()
    _save_cache(font_map)
    _FONT_PATH_CACHE = font_map
    _FONT_LIST_CACHE.clear()
    _FONT_SUPPORT_CACHE.clear()
    return font_map


def get_font_path(font_family: str) -> str:
    if not _FONT_PATH_CACHE:
        discover_fonts()
    font_map = _FONT_PATH_CACHE
    if font_family in font_map:
        return font_map[font_family]
    lower_family = (font_family or "").lower()
    for name, path in font_map.items():
        if name.lower() == lower_family:
            return path
    for alias, canonical_names in FONT_NAME_ALIASES.items():
        if lower_family == alias.lower():
            for canonical in canonical_names:
                if canonical in font_map:
                    return font_map[canonical]
    for path in (
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/simsun.ttc",
        "C:/Windows/Fonts/arial.ttf",
    ):
        if os.path.exists(path):
            return path
    return "arial"


def font_supports_text(font_family: str, text: str) -> bool:
    path = get_font_path(font_family)
    if not path or not os.path.isfile(path):
        return False
    text_value = unicodedata.normalize("NFC", str(text or ""))
    required = {ord(char) for char in text_value if not char.isspace() and unicodedata.category(char) != "Cf"}
    if not required:
        return True
    try:
        mtime = int(os.path.getmtime(path))
    except OSError:
        mtime = 0
    cache_key = (path, mtime, text_value)
    if cache_key in _FONT_SUPPORT_CACHE:
        return _FONT_SUPPORT_CACHE[cache_key]
    codepoints = _get_codepoints(path)
    result = bool(codepoints) and required.issubset(codepoints)
    _FONT_SUPPORT_CACHE[cache_key] = result
    return result


def resolve_font_for_text(font_family: str, text: str) -> Tuple[str, str]:
    requested = font_family or "Microsoft YaHei"
    if font_supports_text(requested, text):
        return requested, get_font_path(requested)
    for candidate in FALLBACK_FONTS:
        if font_supports_text(candidate, text):
            return candidate, get_font_path(candidate)
    return requested, get_font_path(requested)


def get_font_list(compatible_text: str = "") -> List[str]:
    cache_key = str(compatible_text or "")
    if cache_key in _FONT_LIST_CACHE:
        return list(_FONT_LIST_CACHE[cache_key])
    names = list(discover_fonts().keys())
    if compatible_text:
        names = [name for name in names if font_supports_text(name, compatible_text)]

    def sort_key(name: str) -> Tuple[int, str]:
        has_cjk = 0 if any("\u4e00" <= char <= "\u9fff" for char in name) else 1
        return (has_cjk, name.lower())

    result = sorted(names, key=sort_key)
    _FONT_LIST_CACHE[cache_key] = result
    return list(result)


def get_fast_font_list() -> List[str]:
    """Return editor-ready font names without parsing cmap tables."""
    if _FONT_PATH_CACHE:
        names = list(_FONT_PATH_CACHE)
    else:
        cached = _load_cache()
        if cached is not None:
            _FONT_PATH_CACHE.update(cached)
            names = list(cached)
        else:
            names = list(FAST_FALLBACK_FONTS)
    return sorted(set(names), key=lambda name: name.lower())


def clear_runtime_caches() -> None:
    """Clear in-memory font matching caches without deleting the disk cache."""
    _CODEPOINT_CACHE.clear()
    _FONT_SUPPORT_CACHE.clear()
    _FONT_LIST_CACHE.clear()


def refresh_fonts() -> Dict[str, str]:
    """Force a system font scan and invalidate derived in-memory results."""
    clear_runtime_caches()
    return discover_fonts(force_scan=True)


def is_font_available(font_family: str) -> bool:
    font_map = discover_fonts()
    if font_family in font_map:
        return True
    lower_family = (font_family or "").lower()
    return any(name.lower() == lower_family for name in font_map)


__all__ = [
    "CJK_COMPATIBILITY_SAMPLE",
    "discover_fonts",
    "clear_runtime_caches",
    "font_supports_text",
    "get_font_list",
    "get_fast_font_list",
    "get_font_path",
    "is_font_available",
    "resolve_font_for_text",
    "refresh_fonts",
]
