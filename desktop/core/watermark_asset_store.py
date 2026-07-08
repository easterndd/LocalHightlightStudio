#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Watermark image asset management."""

import hashlib
import os
import sys
from typing import Optional, Tuple, List, Dict


SUPPORTED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_DIMENSION = 8192


def project_root() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def assets_directory(templates_path: str = "") -> str:
    if templates_path:
        templates_dir = os.path.dirname(os.path.abspath(templates_path))
    else:
        templates_dir = os.path.join(project_root(), "data")
    return os.path.join(templates_dir, "watermark_assets")


def validate_image(path: str) -> Tuple[bool, str]:
    if not os.path.exists(path):
        return False, "文件不存在"
    if not os.path.isfile(path):
        return False, "不是有效的文件"

    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        return False, f"不支持的格式，请选择 PNG、JPG、JPEG 或 WebP"

    size = os.path.getsize(path)
    if size > MAX_FILE_SIZE:
        return False, f"文件过大，最大支持 {MAX_FILE_SIZE // 1024 // 1024} MB"

    try:
        from PyQt6.QtGui import QImageReader
        reader = QImageReader(path)
        if not reader.canRead():
            return False, "无法读取图片文件，可能已损坏"
        size = reader.size()
        if size.width() > MAX_DIMENSION or size.height() > MAX_DIMENSION:
            return False, f"图片尺寸过大，最大支持 {MAX_DIMENSION} × {MAX_DIMENSION}"
        return True, ""
    except Exception as e:
        return False, f"图片校验失败: {str(e)}"


def compute_file_sha256(path: str) -> str:
    sha256 = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def import_image(source_path: str, templates_path: str = "") -> Tuple[bool, str, str, Tuple[int, int]]:
    ok, msg = validate_image(source_path)
    if not ok:
        return False, msg, "", (0, 0)

    assets_dir = assets_directory(templates_path)
    os.makedirs(assets_dir, exist_ok=True)

    sha_hash = compute_file_sha256(source_path)
    ext = os.path.splitext(source_path)[1].lower()
    file_name = f"{sha_hash[:16]}{ext}"
    target_path = os.path.join(assets_dir, file_name)

    if os.path.exists(target_path):
        stored_hash = compute_file_sha256(target_path)
        if stored_hash == sha_hash:
            return True, "", file_name, _get_image_size(source_path)

    try:
        from PyQt6.QtGui import QImageReader
        reader = QImageReader(source_path)
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            return False, "无法读取图片", "", (0, 0)
        image.save(target_path)
        return True, "", file_name, (image.width(), image.height())
    except Exception as e:
        return False, f"图片保存失败: {str(e)}", "", (0, 0)


def _get_image_size(path: str) -> Tuple[int, int]:
    try:
        from PyQt6.QtGui import QImageReader
        reader = QImageReader(path)
        size = reader.size()
        return (size.width(), size.height())
    except Exception:
        return (0, 0)


def resolve_asset_path(relative_path: str, templates_path: str = "") -> str:
    assets_dir = assets_directory(templates_path)
    return os.path.normpath(os.path.join(assets_dir, relative_path))


def is_asset_exists(relative_path: str, templates_path: str = "") -> bool:
    abs_path = resolve_asset_path(relative_path, templates_path)
    return os.path.isfile(abs_path)


def get_asset_info(relative_path: str, templates_path: str = "") -> Optional[dict]:
    abs_path = resolve_asset_path(relative_path, templates_path)
    if not os.path.isfile(abs_path):
        return None
    try:
        from PyQt6.QtGui import QImageReader
        reader = QImageReader(abs_path)
        size = reader.size()
        return {
            "width": size.width(),
            "height": size.height(),
            "path": abs_path,
            "size_bytes": os.path.getsize(abs_path),
        }
    except Exception:
        return None


def clean_unused_assets(templates: list, templates_path: str = "") -> int:
    assets_dir = assets_directory(templates_path)
    if not os.path.isdir(assets_dir):
        return 0

    referenced = set()
    for template in templates:
        for layer in template.get("layers", []):
            if layer.get("type") == "image":
                source = layer.get("source", "")
                if source:
                    referenced.add(source)

    deleted = 0
    for entry in os.listdir(assets_dir):
        entry_path = os.path.join(assets_dir, entry)
        if os.path.isfile(entry_path) and entry not in referenced:
            try:
                os.remove(entry_path)
                deleted += 1
            except Exception:
                pass

    return deleted


def batch_import_images(paths: List[str], templates_path: str = "") -> List[Dict]:
    results = []
    for path in paths:
        ok, msg, asset_name, (orig_w, orig_h) = import_image(path, templates_path)
        results.append({
            "success": ok,
            "source_path": path,
            "asset_name": asset_name,
            "original_width": orig_w,
            "original_height": orig_h,
            "error": msg,
        })
    return results


def get_all_referenced_assets(templates: list) -> set:
    referenced = set()
    for template in templates:
        for layer in template.get("layers", []):
            if layer.get("type") == "image":
                source = layer.get("source", "")
                if source:
                    referenced.add(source)
    return referenced
