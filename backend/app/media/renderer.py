"""
高光片段渲染器和 manifest 生成器。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from app.core.logging import get_logger
from app.media.ffmpeg_utils import ffmpeg_available, ffmpeg_missing_message, render_clip
from app.media.narrative_naming import build_output_filename, dedupe_output_path
from app.pipeline.types import HighlightCandidate

logger = get_logger(__name__)


async def render_highlights(
    video_path: Path,
    output_dir: Path,
    ranked: list[HighlightCandidate],
) -> tuple[list[HighlightCandidate], list[str]]:
    """
    渲染所有高光片段，并生成 manifest.json。
    返回 (更新后的候选列表, 输出文件路径列表)。
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    if not ffmpeg_available():
        raise RuntimeError(ffmpeg_missing_message())

    updated = []
    rendered_files = []

    for item in ranked:
        filename = build_output_filename(item.rank, item.narrative_role, item.narrative_title)
        target = dedupe_output_path(output_dir, filename)
        await render_clip(video_path, target, item.start, item.end)
        item.output_filename = target.name
        rendered_files.append(str(target))
        updated.append(item)

    # 生成 manifest
    manifest = {
        "source": str(video_path),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "clips": [
            {
                "rank": clip.rank,
                "filename": clip.output_filename,
                "start": clip.start,
                "end": clip.end,
                "score": clip.score,
                "narrative_role": clip.narrative_role.value,
                "narrative_title": clip.narrative_title,
                "rationale": clip.rationale,
            }
            for clip in updated
        ],
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return updated, rendered_files