"""
根据叙事角色生成 Windows 安全的输出文件名。
v3.0: 新增扁平输出命名 YYYYMMDD-剧名-集号串.mp4。
"""
from __future__ import annotations

import re
import random
import string
from datetime import date
from pathlib import Path

from shared.protocol.schemas import NarrativeRole

# 中文角色标签
ROLE_LABELS: dict[NarrativeRole, str] = {
    NarrativeRole.HOOK: "开场",
    NarrativeRole.CLIMAX: "高潮",
    NarrativeRole.TRANSITION: "过渡",
    NarrativeRole.OUTRO: "收尾",
}

_INVALID_FILENAME_COMPONENT_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def sanitize_filename_component(
    value: str | None,
    *,
    fallback: str,
    max_len: int,
) -> str:
    """Clean one dynamic filename component without changing the contract."""
    source = str(value or "")
    cleaned = _INVALID_FILENAME_COMPONENT_RE.sub("_", source)
    cleaned = re.sub(r"_+", "_", cleaned).strip(" .")
    cleaned = cleaned[:max_len].rstrip(" .")
    if cleaned and not cleaned.strip("_") and "_" not in source:
        return fallback
    return cleaned or fallback


def sanitize_user_name(value: str | None) -> str:
    """Clean the user-controlled delivery filename field."""
    return sanitize_filename_component(value, fallback="name", max_len=32)


def sanitize_title(title: str, max_len: int = 24) -> str:
    """清理标题中的非法字符，并限制长度。"""
    cleaned = re.sub(r'[<>:"/\\|?*]', "", title).strip()
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned)
    return cleaned[:max_len] or "高光片段"


def build_output_filename(rank: int, role: NarrativeRole, title: str) -> str:
    """生成输出文件名：{序号}_{角色}_{标题}.mp4。"""
    role_label = ROLE_LABELS.get(role, "片段")
    safe_title = sanitize_title(title)
    return f"{rank:02d}_{role_label}_{safe_title}.mp4"


def dedupe_output_path(output_dir: Path, filename: str) -> Path:
    """如果文件已存在，自动添加序号后缀避免覆盖。"""
    candidate = output_dir / filename
    if not candidate.exists():
        return candidate

    stem = Path(filename).stem
    suffix = Path(filename).suffix
    counter = 2
    while True:
        alt = output_dir / f"{stem}_{counter}{suffix}"
        if not alt.exists():
            return alt
        counter += 1


def build_flat_output_filename(
    drama_name: str,
    episode_numbers: list[int],
) -> str:
    """
    生成扁平输出文件名：YYYYMMDD-剧名-集号串.mp4。
    示例：20260619-乡村小神医-12357.mp4
    """
    today = date.today().strftime("%Y%m%d")
    safe_name = sanitize_title(drama_name, max_len=20)
    ep_str = "".join(str(n) for n in sorted(episode_numbers)) if episode_numbers else "0"
    return f"{today}-{safe_name}-{ep_str}.mp4"


def build_delivery_filename(
    drama_name: str,
    user_name: str,
    episode_numbers: list[int],
    *,
    current_date: date | None = None,
    random_code: str | None = None,
) -> str:
    """Build the public delivery filename used by final highlight videos."""
    current = current_date or date.today()
    safe_drama_name = sanitize_filename_component(
        drama_name,
        fallback="未知剧集",
        max_len=80,
    )
    safe_user_name = sanitize_user_name(user_name)
    z_value = max((int(number) for number in episode_numbers), default=0) + 1
    code = sanitize_filename_component(
        random_code
        or "".join(random.choices(string.ascii_uppercase, k=4)),
        fallback="ABCD",
        max_len=4,
    ).upper()
    return (
        f"素代-GZXY-{safe_drama_name}-原片-{current.strftime('%m%d')}-"
        f"{safe_user_name}-{code}-接{z_value}.mp4"
    )
