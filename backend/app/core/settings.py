"""
全局配置类，从环境变量或默认值读取。
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path


def _data_root() -> Path:
    """确定应用数据根目录（存储数据库、模型、中间文件等）。"""
    override = os.getenv("AI_CLIPPER_DATA_DIR", "").strip()
    if override:
        return Path(override)

    # 如果是打包后的可执行文件，使用 %APPDATA%
    if getattr(sys, "frozen", False):
        appdata = os.getenv("APPDATA", "").strip()
        if appdata:
            return Path(appdata) / "AIHighlightClipper"

    # 开发环境默认使用项目根目录的父级（即 backend/ 的上级）
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    """应用配置（不可变）。"""

    app_name: str = "AI Highlight Clipper API"
    api_version: str = "0.1.0"

    # 许可证相关
    # 永久固定的 HMAC 密钥：所有打包版本共用同一密钥，不再每次打包轮换。
    # 这样已激活用户升级后免激活（token 存于 %APPDATA%/app.db，与密钥无关）；
    # 即使 app.db 丢失需重新激活，旧激活码仍有效。注册机使用相同密钥签发。
    license_hmac_secret: str = "AI-HIGHLIGHT-CLIPPER-DEV-SECRET-2026"
    license_dev_skip: bool = False  # 将在 __post_init__ 中根据环境变量计算

    # Mock 流水线参数
    default_mock_fail_rate: float = 0.08
    pipeline_stage_delay_sec: float = 0.15

    def __post_init__(self):
        # 由于 dataclass(frozen=True)，我们不能直接修改，但可以添加属性
        object.__setattr__(self, "license_dev_skip", self._calc_license_dev_skip())

    def _calc_license_dev_skip(self) -> bool:
        env = os.getenv("LICENSE_DEV_SKIP", "").strip().lower()
        return env in {"on", "yes", "1", "true"}

    @property
    def data_root(self) -> Path:
        return _data_root()

    @property
    def database_path(self) -> Path:
        return self.data_root / "data" / "app.db"

    @property
    def chroma_path(self) -> Path:
        return self.data_root / "data" / "chromadb"

    @property
    def models_path(self) -> Path:
        return self.data_root / "models"


settings = Settings()