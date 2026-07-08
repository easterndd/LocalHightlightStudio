"""
根据叙事角色生成 Windows 安全的输出文件名。
v3.0: 新增扁平输出命名 YYYYMMDD-剧名-集号串.mp4。
"""
from __future__ import annotations

import re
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