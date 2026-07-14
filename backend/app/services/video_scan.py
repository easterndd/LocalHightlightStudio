"""
视频文件夹扫描、时长探测和校验。
v2.0: 支持多剧文件夹递归扫描，自动关联剧名、封面、简介和视频集。
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from app.media.ffmpeg_utils import _ffprobe_cmd
from app.media.process_utils import hidden_process_kwargs
from shared.protocol.schemas import MAX_VIDEO_DURATION_SEC, OUTPUT_FOLDER_NAME

VIDEO_EXTENSIONS = {".m4v", ".mp4", ".webm", ".mkv", ".wmv", ".avi", ".flv", ".mov"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
SYNOPSIS_EXTENSIONS = {".txt"}


@dataclass
class ScannedVideo:
    """扫描到的视频文件信息。"""
    path: Path
    stem: str
    duration_sec: float


@dataclass
class ScannedDrama:
    """扫描到的剧集信息。"""
    name: str
    folder_path: Path
    cover_image_path: Path | None
    synopsis: str
    episodes: list[ScannedVideo] = field(default_factory=list)


@dataclass
class ScanResult:
    """扫描结果。"""
    dramas: list[ScannedDrama] = field(default_factory=list)
    total_episodes: int = 0
    total_videos: int = 0


def sanitize_stem(name: str) -> str:
    """清理文件名中的非法字符，用于输出目录名。"""
    stem = Path(name).stem
    cleaned = re.sub(r'[<>:"/\\|?*]', "_", stem).strip()
    return cleaned or "video"


async def probe_duration_sec(video_path: Path) -> float:
    """
    使用 ffprobe 探测视频时长（秒）。
    若失败，则根据文件大小估算（仅用于回退）。
    """
    import subprocess as _sp
    try:
        ffprobe = _ffprobe_cmd()
        try:
            process = await asyncio.create_subprocess_exec(
                ffprobe,
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(video_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **hidden_process_kwargs(),
            )
            stdout, _ = await process.communicate()
            rc = process.returncode
        except NotImplementedError:
            # Windows + ProactorEventLoop fallback
            def _sync():
                r = _sp.run(
                    [ffprobe, "-v", "error", "-show_entries", "format=duration",
                     "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
                    capture_output=True, timeout=30,
                    **hidden_process_kwargs(),
                )
                return r.returncode, r.stdout
            rc, stdout = await asyncio.to_thread(_sync)

        if rc == 0 and stdout:
            return max(float(stdout.decode().strip()), 0.0)
    except (FileNotFoundError, ValueError):
        pass

    # 回退：根据文件大小估算（约 6MB/分钟）
    try:
        size_mb = max(video_path.stat().st_size / 1048576, 1.0)
        return min(size_mb * 6.0, 1080)  # 最多 1080 秒
    except Exception:
        return 0.0


# ============================================================
# v1 兼容：单层扫描
# ============================================================

def scan_videos(folder_path: Path) -> list[ScannedVideo]:
    """
    扫描文件夹下所有支持格式的视频文件（单层，v1 兼容）。
    """
    if not folder_path.exists() or not folder_path.is_dir():
        raise FileNotFoundError(f"Folder not found: {folder_path}")

    videos = []
    for entry in sorted(folder_path.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file():
            continue
        if entry.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        videos.append(ScannedVideo(
            path=entry,
            stem=sanitize_stem(entry.name),
            duration_sec=0.0,  # 稍后异步填充
        ))
    return videos


# ============================================================
# v2.0 多剧扫描
# ============================================================

def scan_drama_folder(folder_path: Path) -> ScanResult:
    """
    递归扫描顶层文件夹，识别多剧结构。

    支持两种结构：
    1. 多剧模式：顶层/剧名A/封面+简介+视频, 顶层/剧名B/...
    2. 单剧模式：顶层/直接含视频文件（视为一部剧）
    """
    if not folder_path.exists() or not folder_path.is_dir():
        raise FileNotFoundError(f"Folder not found: {folder_path}")

    dramas: list[ScannedDrama] = []

    # 检查是否有子目录包含视频（多剧模式）
    sub_dirs_with_videos: list[Path] = []
    direct_videos: list[ScannedVideo] = []

    for entry in sorted(folder_path.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_dir():
            # 检查子目录是否包含视频文件
            if _dir_has_videos(entry):
                sub_dirs_with_videos.append(entry)
        elif entry.is_file() and entry.suffix.lower() in VIDEO_EXTENSIONS:
            direct_videos.append(ScannedVideo(
                path=entry,
                stem=sanitize_stem(entry.name),
                duration_sec=0.0,
            ))

    if sub_dirs_with_videos:
        # 多剧模式：每个子目录是一部剧
        for drama_dir in sub_dirs_with_videos:
            drama = _scan_single_drama(drama_dir)
            if drama and drama.episodes:
                dramas.append(drama)
    elif direct_videos:
        # 单剧模式：顶层目录直接包含视频
        cover = _find_cover(folder_path)
        synopsis = _find_synopsis(folder_path)
        drama_name = folder_path.name
        sorted_videos = _sort_episodes(direct_videos)
        dramas.append(ScannedDrama(
            name=drama_name,
            folder_path=folder_path,
            cover_image_path=cover,
            synopsis=synopsis,
            episodes=sorted_videos,
        ))

    total_episodes = sum(len(d.episodes) for d in dramas)
    return ScanResult(
        dramas=dramas,
        total_episodes=total_episodes,
        total_videos=total_episodes,
    )


def _dir_has_videos(directory: Path) -> bool:
    """检查目录中是否包含视频文件（仅一层）。"""
    for entry in directory.iterdir():
        if entry.is_file() and entry.suffix.lower() in VIDEO_EXTENSIONS:
            return True
    return False


def _scan_single_drama(drama_dir: Path) -> ScannedDrama | None:
    """扫描单个剧集目录，提取封面、简介和视频列表。"""
    videos: list[ScannedVideo] = []

    for entry in sorted(drama_dir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file():
            continue
        if entry.suffix.lower() in VIDEO_EXTENSIONS:
            videos.append(ScannedVideo(
                path=entry,
                stem=sanitize_stem(entry.name),
                duration_sec=0.0,
            ))

    if not videos:
        return None

    cover = _find_cover(drama_dir)
    synopsis = _find_synopsis(drama_dir)
    drama_name = drama_dir.name
    sorted_videos = _sort_episodes(videos)

    return ScannedDrama(
        name=drama_name,
        folder_path=drama_dir,
        cover_image_path=cover,
        synopsis=synopsis,
        episodes=sorted_videos,
    )


def _find_cover(folder: Path) -> Path | None:
    """在文件夹中查找封面图（优先"封面"开头的文件）。"""
    # 优先查找"封面"开头的图片
    for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file():
            continue
        if entry.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        name_lower = entry.stem.lower()
        if name_lower.startswith("封面") or name_lower.startswith("cover"):
            return entry

    # 回退：取第一张图片
    for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_file() and entry.suffix.lower() in IMAGE_EXTENSIONS:
            return entry

    return None


def _find_synopsis(folder: Path) -> str:
    """在文件夹中查找并读取简介文本。"""
    # 优先查找"简介"开头的txt
    for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file():
            continue
        if entry.suffix.lower() not in SYNOPSIS_EXTENSIONS:
            continue
        name_lower = entry.stem.lower()
        if name_lower.startswith("简介") or name_lower.startswith("synopsis") or name_lower.startswith("intro"):
            return _read_text_file(entry)

    # 回退：取第一个txt文件
    for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_file() and entry.suffix.lower() in SYNOPSIS_EXTENSIONS:
            return _read_text_file(entry)

    return ""


def _read_text_file(path: Path) -> str:
    """读取文本文件内容。"""
    try:
        return path.read_text(encoding="utf-8").strip()
    except Exception:
        try:
            return path.read_text(encoding="gbk").strip()
        except Exception:
            return ""


def _sort_episodes(videos: list[ScannedVideo]) -> list[ScannedVideo]:
    """按集号自然排序视频文件。"""
    return sorted(videos, key=lambda v: _natural_sort_key(v.path.name))


def _natural_sort_key(name: str) -> tuple:
    """
    自然排序key：提取文件名中的数字部分用于排序。
    "第01集.mp4" → (0, 1), "第02集.mp4" → (0, 2), "EP10.mp4" → (0, 10)
    """
    # 提取所有连续数字段
    parts = re.findall(r'(\d+|\D+)', name)
    result: list = []
    for part in parts:
        if part.isdigit():
            result.append((0, int(part)))  # 数字排前面
        else:
            result.append((1, part.lower()))  # 非数字排后面
    return tuple(result)


# ============================================================
# 通用工具函数（保留 v1 兼容）
# ============================================================

def is_duration_supported(duration_sec: float) -> bool:
    """检查视频时长是否在允许范围内。"""
    return duration_sec <= MAX_VIDEO_DURATION_SEC


def build_output_root(
    folder_path: Path,
    custom: Optional[str] = None,
    layout_mode: str = "date_flat",
    job_id: Optional[str] = None,
) -> Path:
    """生成输出根目录。

    custom 有值：在用户指定目录下再生成时间戳子目录 YYYYMMDD-HH-MM-AI高光输出
                （与留空时格式一致，避免多次加工覆盖）。
    否则：在源文件夹同级生成时间戳目录 YYYYMMDD-HH-MM-AI高光输出。
    """
    from datetime import datetime
    from shared.protocol.schemas import build_default_output_folder_name

    now = datetime.now()
    ts_name = build_default_output_folder_name()
    date_name = now.strftime("%Y%m%d")
    time_name = now.strftime("%H-%M")
    job_short = (job_id or "").replace("-", "")[:8] or "local"
    mode = (layout_mode or "date_flat").strip().lower()
    if custom:
        base = Path(custom)
        # 相对路径：相对源文件夹父目录解析
        if not base.is_absolute():
            base = folder_path.parent / base
    else:
        base = folder_path.parent

    if mode == "date_batch":
        return base / date_name / f"{time_name}-batch-{job_short}"
    if mode == "date_flat":
        return base / date_name
    return base / ts_name


def assert_valid_job_folder(folder_path: Path) -> None:
    """
    拒绝在输出目录内部提交任务，防止嵌套输出。
    """
    if folder_path.name == OUTPUT_FOLDER_NAME:
        raise ValueError("请在上级文件夹（包含源视频）发起任务，不要直接选择「高光输出结果」目录")
    if OUTPUT_FOLDER_NAME in folder_path.parts:
        raise ValueError(
            f"当前位于输出目录内（{folder_path}），请返回包含源视频的上级文件夹再提交任务"
        )
