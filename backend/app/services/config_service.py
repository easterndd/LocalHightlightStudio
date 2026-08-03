"""
应用配置管理（存储在 SQLite 中）。

⚠ 以下配置项已硬编码为固定值，不在 UI 中展示，也忽略用户提交的修改：
  - deepseek_api_key
  - deepseek_base_url
  - deepseek_model
  - enable_sensevoice
  - enable_yolo
  - enable_clip

以下字段保留为可由用户在 UI 配置：
  - enable_drama_overlay（默认 False，需用户手动勾选）
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from app.core.database import get_config_value, set_config_value
from app.core.model_paths import local_models_status
from app.core.settings import settings
from app.media.ffmpeg_utils import ffmpeg_available, ffmpeg_bin_dir
from app.media.gpu_accel import gpu_info
from app.providers.deepseek import normalize_api_key, validate_deepseek_api_key
from shared.protocol.schemas import AppConfig, AppConfigView, UpdateAppConfigRequest


def _load_local_env() -> None:
    """Load ignored local .env files so secrets stay out of source control."""
    try:
        from dotenv import load_dotenv
    except Exception:
        return

    backend_dir = Path(__file__).resolve().parents[2]
    project_root = backend_dir.parent
    env_paths = [project_root / ".env", backend_dir / ".env"]
    # The packaged sidecar runs from <install>/sidecar/_internal while the
    # release-managed runtime configuration is intentionally placed at
    # <install>/.env. Include that location only for the frozen layout.
    if getattr(sys, "frozen", False):
        env_paths.append(project_root.parent / ".env")
    for env_path in env_paths:
        if env_path.exists():
            load_dotenv(env_path, override=False)


_load_local_env()


# ═══════════════════════════════════════════════════════════════
#  硬编码默认值 —— 修改这里即可改变全局配置，无需用户在 UI 中设置
# ═══════════════════════════════════════════════════════════════
_HARDCODED_DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
_HARDCODED_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
_HARDCODED_DEEPSEEK_MODEL = "deepseek-chat"
_HARDCODED_ENABLE_SENSEVOICE = True
_HARDCODED_ENABLE_YOLO = True
_HARDCODED_ENABLE_CLIP = True
# enable_drama_overlay 保留为用户可配置（默认 False），不在硬编码列表里


def _apply_hardcoded_config(config: AppConfig) -> AppConfig:
    """
    将硬编码配置覆盖到 config 对象上。
    deepseek_* 仍硬编码（授权方预设）；enable_sensevoice/yolo/clip 已改为用户可配置
    （通过前端加工配置面板设置，存 DB），不再强制覆盖。
    enable_drama_overlay 也由用户自行配置。
    """
    updates = {
        "deepseek_base_url": _HARDCODED_DEEPSEEK_BASE_URL,
        "deepseek_model": _HARDCODED_DEEPSEEK_MODEL,
    }
    if _HARDCODED_DEEPSEEK_API_KEY:
        updates["deepseek_api_key"] = _HARDCODED_DEEPSEEK_API_KEY
    return config.model_copy(update=updates)


def mask_api_key(key: str) -> str:
    """对 API Key 进行掩码处理。"""
    cleaned = key.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 6:
        return "****"
    return f"{cleaned[:4]}…{cleaned[-4:]}"


def _clamp_abc(a: int, b: int, c: int, total_cap: int = 50) -> tuple[int, int, int]:
    """
    a/b/c 各自不为负，三者之和上限 total_cap（默认 50）；超出时按 c → b → a 顺序裁剪。
    若三者均为 0，兜底 a=1，避免空产出导致流水线异常。
    """
    a = max(0, int(a or 0))
    b = max(0, int(b or 0))
    c = max(0, int(c or 0))
    # 单档上限不超过 total_cap，避免单字段巨大值溢出
    a = min(a, total_cap)
    b = min(b, total_cap)
    c = min(c, total_cap)
    over = a + b + c - total_cap
    if over > 0:
        # 按 c → b → a 顺序裁剪
        cut_c = min(c, over); c -= cut_c; over -= cut_c
        if over > 0:
            cut_b = min(b, over); b -= cut_b; over -= cut_b
        if over > 0:
            cut_a = min(a, over); a -= cut_a
    if a + b + c == 0:
        a = 1
    return a, b, c


def to_config_view(config: AppConfig) -> AppConfigView:
    """将 AppConfig 转换为视图模型（含掩码和状态）。"""
    key = config.deepseek_api_key.strip()
    return AppConfigView(
        **config.model_dump(),
        deepseek_configured=bool(key),
        deepseek_api_key_hint=mask_api_key(key),
        ffmpeg_available=ffmpeg_available(),
        ffmpeg_bin_dir=ffmpeg_bin_dir(),
        local_models=local_models_status(),
        gpu_info=gpu_info(),
    )


async def get_app_config() -> AppConfig:
    """获取当前配置（从数据库读取，若无则使用默认值）。"""
    stored = await get_config_value("app_config")
    if isinstance(stored, dict):
        # 旧配置迁移：如果 DB 有旧的 text_overlays/intro_folder 等扁平字段，迁移到 portrait
        if "text_overlays" in stored and "portrait" not in stored:
            from shared.protocol.schemas import OverlayConfig
            stored["portrait"] = OverlayConfig(
                text_overlays=stored.get("text_overlays", []),
                intro_folder=stored.get("intro_folder"),
                outro_folder=stored.get("outro_folder"),
                image_stickers=stored.get("image_stickers", []),
            )
        # 确保 portrait/landscape 的第一个 text_overlay 有 auto_drama_name 标记
        for oc_key in ("portrait", "landscape"):
            oc_data = stored.get(oc_key)
            if isinstance(oc_data, dict) and oc_data.get("text_overlays"):
                tos = oc_data["text_overlays"]
                if isinstance(tos, list) and len(tos) > 0 and isinstance(tos[0], dict):
                    # 旧配置迁移：第一个文字框设为 auto_drama_name，text 清空
                    tos[0]["auto_drama_name"] = True
                    tos[0]["text"] = ""
        config = AppConfig(**stored)
    else:
        config = AppConfig(
            deepseek_api_key="",  # 由下方 _apply_hardcoded_config 覆盖
            max_concurrency=1,
            mock_fail_rate=settings.default_mock_fail_rate,
            pipeline_mode="ai",
        )
    # ⚠ 关键：始终用硬编码值覆盖，忽略数据库和环境变量中的用户自定义配置
    return _apply_hardcoded_config(config)


async def get_app_config_view() -> AppConfigView:
    """获取带视图信息的配置。"""
    return to_config_view(await get_app_config())


async def update_app_config(payload: AppConfig) -> AppConfig:
    """更新配置并保存（不带校验）。硬编码字段会被强制覆盖。"""
    a, b, c = _clamp_abc(payload.clip_count_a, payload.clip_count_b, payload.clip_count_c)
    total = a + b + c
    config = payload.model_copy(update={
        "max_concurrency": max(1, min(payload.max_concurrency, 4)),
        "mock_fail_rate": max(0.0, min(payload.mock_fail_rate, 1.0)),
        "pipeline_mode": payload.pipeline_mode,
        "transition_duration_sec": max(0.0, min(payload.transition_duration_sec, 2.0)),
        # 切片配置
        "episode_range": max(1, min(payload.episode_range, 50)),
        "episode_start": max(1, min(int(getattr(payload, "episode_start", 1) or 1), 50)),
        "episode_end": max(0, min(int(getattr(payload, "episode_end", 0) or 0), 50)),
        "duration_min": max(0.1, min(float(getattr(payload, "duration_min", 2.0) or 2.0), 60.0)),
        "duration_max": max(
            max(0.1, min(float(getattr(payload, "duration_min", 2.0) or 2.0), 60.0)) + 0.1,
            min(float(getattr(payload, "duration_max", 14.0) or 14.0), 120.0),
        ),
        "output_number": max(1, min(int(getattr(payload, "output_number", total) or total), 50)),
        "clip_count_a": a,
        "clip_count_b": b,
        "clip_count_c": c,
        "first_episode_clips": max(0, min(payload.first_episode_clips, total if total > 0 else 0)),
        "first_episode_random": bool(payload.first_episode_random),
        "tail_probe_seconds": max(5.0, min(float(getattr(payload, "tail_probe_seconds", 30.0) or 30.0), 45.0)),
        "video_bitrate_min_kbps": max(800, min(int(getattr(payload, "video_bitrate_min_kbps", 3000) or 3000), 50000)),
        "video_bitrate_target_kbps": max(800, min(int(getattr(payload, "video_bitrate_target_kbps", 4000) or 4000), 50000)),
        "video_bitrate_max_kbps": max(800, min(int(getattr(payload, "video_bitrate_max_kbps", 5400) or 5400), 50000)),
        "final_video_bitrate_kbps": max(800, min(int(getattr(payload, "final_video_bitrate_kbps", 4000) or 4000), 50000)),
    })
    # 强制覆盖硬编码字段
    config = _apply_hardcoded_config(config)
    await set_config_value("app_config", config.model_dump())
    return config


async def update_app_config_from_request(payload: UpdateAppConfigRequest) -> AppConfigView:
    """
    从请求更新配置，若修改了 DeepSeek API Key 则自动校验。

    ⚠ 已硬编码的字段（deepseek_*）无论用户提交什么都会被静默忽略，
    最终结果由 _apply_hardcoded_config 强制覆盖。
    enable_sensevoice/yolo/clip/max_concurrency 等已改为用户可配置项，
    通过前端加工配置面板设置后存 DB，此处不再覆盖。
    enable_drama_overlay 保留为用户可配置项。
    """
    current = await get_app_config()
    updates = payload.model_dump(exclude_unset=True)

    # 静默剥离硬编码字段——前端即使提交也无效
    # 注：enable_sensevoice/yolo/clip 已改为用户可配置，不再剥离
    if not normalize_api_key(str(updates.get("deepseek_api_key") or "")):
        updates.pop("deepseek_api_key", None)

    merged = current.model_copy(update=updates)
    # 边界值修正
    a, b, c = _clamp_abc(merged.clip_count_a, merged.clip_count_b, merged.clip_count_c)
    total = a + b + c
    merged = merged.model_copy(update={
        "max_concurrency": max(1, min(merged.max_concurrency, 4)),
        "mock_fail_rate": max(0.0, min(merged.mock_fail_rate, 1.0)),
        "transition_duration_sec": max(0.0, min(merged.transition_duration_sec, 2.0)),
        # 切片配置
        "episode_range": max(1, min(merged.episode_range, 50)),
        "episode_start": max(1, min(getattr(merged, "episode_start", 1) or 1, 50)),
        "episode_end": max(0, min(getattr(merged, "episode_end", 0) or 0, 50)),
        "duration_min": max(0.1, min(float(getattr(merged, "duration_min", 2.0) or 2.0), 60.0)),
        "duration_max": max(
            max(0.1, min(float(getattr(merged, "duration_min", 2.0) or 2.0), 60.0)) + 0.1,
            min(float(getattr(merged, "duration_max", 14.0) or 14.0), 120.0),
        ),
        "output_number": max(1, min(int(getattr(merged, "output_number", total) or total), 50)),
        "clip_count_a": a,
        "clip_count_b": b,
        "clip_count_c": c,
        "first_episode_clips": max(0, min(merged.first_episode_clips, total if total > 0 else 0)),
        "first_episode_random": bool(merged.first_episode_random),
        "convert_to_portrait": bool(getattr(merged, "convert_to_portrait", False)),
        "blur_strength": max(0, min(int(getattr(merged, "blur_strength", 10) or 10), 30)),
        "tail_probe_seconds": max(5.0, min(float(getattr(merged, "tail_probe_seconds", 30.0) or 30.0), 45.0)),
        "video_bitrate_min_kbps": max(800, min(int(getattr(merged, "video_bitrate_min_kbps", 3000) or 3000), 50000)),
        "video_bitrate_target_kbps": max(800, min(int(getattr(merged, "video_bitrate_target_kbps", 4000) or 4000), 50000)),
        "video_bitrate_max_kbps": max(800, min(int(getattr(merged, "video_bitrate_max_kbps", 5400) or 5400), 50000)),
        "final_video_bitrate_kbps": max(800, min(int(getattr(merged, "final_video_bitrate_kbps", 4000) or 4000), 50000)),
    })

    # 持久化前再次强制覆盖硬编码字段（防止历史脏数据被写回）
    merged = _apply_hardcoded_config(merged)

    await set_config_value("app_config", merged.model_dump())

    # 动态调整 worker 数（运行时改并发无需重启）。延迟导入避免循环依赖。
    try:
        from app.services.queue import job_queue
        job_queue.resize(merged.max_concurrency)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("queue_resize_failed", error=str(exc))

    return to_config_view(merged)
