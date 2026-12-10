#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""System font discovery and glyph coverage checks for watermark rendering."""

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

CJK_COMPATIBILITY_SAMPLE = "剧情纯属虚构 请勿模仿致命考场"
_CODEPOINT_CACHE: Dict[str, Set[int]] = {}


def _get_display_name_from_registry() -> Dict[str, str]:
    font_map = {}
    try:
        import winreg

        key_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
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
            if start_code <= end_code:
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
            if start_char <= end_char:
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
    except (OSError, struct.error):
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
        with open(CACHE_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return None
        return {name: path for name, path in data.items() if os.path.isfile(path)}
    except (json.JSONDecodeError, OSError):
        return None


def _save_cache(font_map: Dict[str, str]) -> None:
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as handle:
            json.dump(font_map, handle, ensure_ascii=False, indent=2)
    except OSError:
        pass


def discover_fonts(force_scan: bool = False) -> Dict[str, str]:
    if not force_scan:
        cached = _load_cache()
        if cached is not None:
            return cached
    font_map = _build_font_map()
    _save_cache(font_map)
    return font_map


def get_font_path(font_family: str) -> str:
    font_map = discover_fonts()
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
    return font_path_supports_text(get_font_path(font_family), text)


def font_path_supports_text(path: str, text: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    required = {ord(char) for char in unicodedata.normalize("NFC", str(text or ""))
                if not char.isspace() and unicodedata.category(char) != "Cf"}
    if not required:
        return True
    codepoints = _get_codepoints(path)
    return bool(codepoints) and required.issubset(codepoints)


def resolve_font_for_text(font_family: str, text: str) -> Tuple[str, str]:
    requested = font_family or "Microsoft YaHei"
    if font_supports_text(requested, text):
        return requested, get_font_path(requested)
    for candidate in FALLBACK_FONTS:
        if font_supports_text(candidate, text):
            return candidate, get_font_path(candidate)
    return requested, get_font_path(requested)


def title_font_runs(text: str, preferred: str) -> list[tuple[str, str]]:
    """Keep punctuation and script-specific letters in fonts that contain them."""
    if not text or font_path_supports_text(preferred, text):
        return [(text, preferred)]
    system = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    candidates = tuple(dict.fromkeys((preferred, *map(str, (
        system / "tahomabd.ttf", system / "tahoma.ttf", system / "LeelawUI.ttf",
        system / "arial.ttf", system / "msyh.ttc", system / "simhei.ttf",
        system / "simsun.ttc",
    )))))
    candidates = tuple(path for path in candidates if os.path.isfile(path))
    full = next((path for path in candidates if font_path_supports_text(path, text)), None)
    if full:
        return [(text, full)]
    body = text.strip("《》")
    body_font = next((path for path in candidates if font_path_supports_text(path, body)), preferred)
    candidates = (body_font, *candidates)
    clusters: list[str] = []
    for char in text:
        if clusters and unicodedata.category(char)[0] in {"M", "C"}:
            clusters[-1] += char
        else:
            clusters.append(char)
    runs: list[tuple[str, str]] = []
    for cluster in clusters:
        choices = (runs[-1][1], *candidates) if runs and cluster.isspace() else candidates
        path = next((path for path in choices if font_path_supports_text(path, cluster)), preferred)
        if runs and runs[-1][1] == path:
            runs[-1] = (runs[-1][0] + cluster, path)
        else:
            runs.append((cluster, path))
    return runs


def get_font_list(compatible_text: str = "") -> List[str]:
    names = list(discover_fonts().keys())
    if compatible_text:
        names = [name for name in names if font_supports_text(name, compatible_text)]

    def sort_key(name: str) -> Tuple[int, str]:
        has_cjk = 0 if any("\u4e00" <= char <= "\u9fff" for char in name) else 1
        return (has_cjk, name.lower())

    return sorted(names, key=sort_key)


def is_font_available(font_family: str) -> bool:
    font_map = discover_fonts()
    if font_family in font_map:
        return True
    lower_family = (font_family or "").lower()
    return any(name.lower() == lower_family for name in font_map)


__all__ = [
    "CJK_COMPATIBILITY_SAMPLE",
    "discover_fonts",
    "font_supports_text",
    "get_font_list",
    "get_font_path",
    "is_font_available",
    "resolve_font_for_text",
]
