#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""System font discovery for watermark editor.

Scans Windows system font directories, extracts display names from TTF/OTF fonts,
and provides a name-to-path mapping for FFmpeg drawtext filter generation.
"""

import os
import json
import hashlib
import struct
from pathlib import Path
from typing import Dict, List, Optional, Tuple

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


def _get_display_name_from_registry() -> Dict[str, str]:
    font_map = {}
    try:
        import winreg

        font_key_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, font_key_path) as key:
                i = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(key, i)
                        if value and isinstance(value, str):
                            ext = Path(value).suffix.lower()
                            if ext in SUPPORTED_EXTENSIONS:
                                display_name = name
                                if display_name.endswith(" (TrueType)"):
                                    display_name = display_name[:-11].strip()
                                elif display_name.endswith(" (OpenType)"):
                                    display_name = display_name[:-12].strip()
                                font_map[display_name] = value
                        i += 1
                    except OSError:
                        break
        except OSError:
            pass
    except ImportError:
        pass
    return font_map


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

            if not display_name:
                for reg_name, reg_path in registry_map.items():
                    if filename.lower() in reg_path.lower():
                        display_name = reg_name
                        break

            if not display_name:
                display_name = _parse_font_name_from_file(filepath)

            if display_name and display_name not in font_map:
                font_map[display_name] = filepath

                for alias, canonical_names in FONT_NAME_ALIASES.items():
                    if display_name in canonical_names and alias not in font_map:
                        font_map[alias] = filepath

    return font_map


def _parse_font_name_from_file(filepath: str) -> str:
    filename = Path(filepath).stem
    try:
        with open(filepath, "rb") as f:
            header = f.read(12)
            if len(header) < 12:
                return filename

            sfnt_version = header[:4]
            font_offset = 0

            if sfnt_version == b"ttcf":
                try:
                    major_version = struct.unpack(">I", header[4:8])[0]
                    if major_version == 1:
                        num_fonts = struct.unpack(">I", f.read(4))[0]
                        if num_fonts > 0:
                            font_offset = struct.unpack(">I", f.read(4))[0]
                            f.seek(font_offset)
                            header = f.read(12)
                    elif major_version == 2:
                        dword_count = struct.unpack(">I", f.read(4))[0]
                        table_dir_offset = struct.unpack(">I", f.read(4))[0]
                        font_offset = table_dir_offset
                        f.seek(font_offset)
                        header = f.read(12)
                except (struct.error, OSError):
                    return filename

            num_tables = struct.unpack(">H", header[4:6])[0]

            name_table_offset = None
            for _ in range(num_tables):
                table_header = f.read(16)
                if len(table_header) < 16:
                    break
                table_name = table_header[:4].decode("ascii", errors="replace")
                table_offset_val = struct.unpack(">I", table_header[4:8])[0]
                if table_name == "name":
                    name_table_offset = font_offset + table_offset_val
                    break

            if name_table_offset is None:
                return filename

            f.seek(name_table_offset)
            format_type, string_count = struct.unpack(">HH", f.read(4))
            storage_offset = struct.unpack(">H", f.read(2))[0]

            full_name = None
            family_name = None

            for _ in range(string_count):
                entry_data = f.read(12)
                if len(entry_data) < 12:
                    break
                platform_id, plat_enc_id, lang_id, name_id, length, offset = struct.unpack(">HHHHHH", entry_data)

                if name_id not in (1, 4):
                    continue

                string_pos = name_table_offset + storage_offset + offset
                f.seek(string_pos)
                string_data = f.read(length)

                if platform_id == 3:
                    try:
                        name = string_data.decode("utf-16-be").rstrip("\x00")
                        if name:
                            if name_id == 4:
                                full_name = name
                            else:
                                family_name = name
                    except (UnicodeDecodeError, ValueError):
                        pass
                elif platform_id == 1:
                    try:
                        name = string_data.decode("mac_roman").rstrip("\x00")
                        if name:
                            if name_id == 4:
                                full_name = name
                            else:
                                family_name = name
                    except (UnicodeDecodeError, ValueError):
                        pass

            if full_name:
                return full_name
            if family_name:
                return family_name
            return filename
    except (OSError, struct.error, Exception):
        return filename


def _file_hash(filepath: str) -> str:
    h = hashlib.md5()
    try:
        with open(filepath, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def _load_cache() -> Optional[Dict[str, str]]:
    if not os.path.exists(CACHE_FILE):
        return None
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        valid = {}
        for name, path in data.items():
            if os.path.isfile(path):
                valid[name] = path
        return valid
    except (json.JSONDecodeError, OSError):
        return None


def _save_cache(font_map: Dict[str, str]):
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(font_map, f, ensure_ascii=False, indent=2)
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
    lower_family = font_family.lower()
    for name, path in font_map.items():
        if name.lower() == lower_family:
            return path
    for alias, canonical_names in FONT_NAME_ALIASES.items():
        if font_family == alias or lower_family == alias.lower():
            for canonical in canonical_names:
                if canonical in font_map:
                    return font_map[canonical]
    fallbacks = [
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/simsun.ttc",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for path in fallbacks:
        if os.path.exists(path):
            return path
    return "arial"


def get_font_list() -> List[str]:
    font_map = discover_fonts()
    names = list(font_map.keys())

    def sort_key(name: str) -> Tuple[int, str]:
        has_cjk = 1 if any("一" <= c <= "鿿" for c in name) else 0
        return (has_cjk, name.lower())

    return sorted(names, key=sort_key)


def is_font_available(font_family: str) -> bool:
    font_map = discover_fonts()
    if font_family in font_map:
        return True
    lower_family = font_family.lower()
    for name in font_map.keys():
        if name.lower() == lower_family:
            return True
    for alias, canonical_names in FONT_NAME_ALIASES.items():
        if font_family == alias or lower_family == alias.lower():
            for canonical in canonical_names:
                if canonical in font_map:
                    return True
    return False


__all__ = [
    "discover_fonts",
    "get_font_path",
    "get_font_list",
    "is_font_available",
]