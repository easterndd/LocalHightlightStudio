"""
生成硬件指纹（用于许可证绑定）。
由于反编译的 WMIC 代码不可用，此处使用 platform 模块生成跨平台标识。
"""
from __future__ import annotations

import hashlib
import platform
from functools import lru_cache


@lru_cache(maxsize=1)
def get_machine_id() -> str:
    """
    生成机器唯一标识（基于主机名、系统架构、处理器信息）。
    在 Windows 下可考虑使用 WMIC 获取更稳定的硬件 ID，但为简化且跨平台，采用现有信息。
    """
    # 收集多个系统信息片段
    parts = [
        platform.node(),          # 主机名
        platform.machine(),       # 架构（如 AMD64）
        platform.processor(),     # 处理器型号（可能为空）
        platform.system(),        # Windows/Linux/Darwin
        platform.release(),       # 系统版本号
    ]
    raw = "|".join((p.strip() for p in parts if p and p.strip()))
    # 如果 raw 为空（罕见），使用随机数作为后备（但会导致每次不同，不适合生产）
    if not raw:
        raw = platform.node() or "unknown"

    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    # 格式化：XXXX-XXXX-XXXX-XXXX
    value = digest[:16].upper()
    return f"{value[0:4]}-{value[4:8]}-{value[8:12]}-{value[12:16]}"