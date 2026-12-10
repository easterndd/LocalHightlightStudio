"""
SQLite 数据库初始化、连接和基本 CRUD 操作。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import aiosqlite

from app.core.settings import settings

# 数据库建表语句
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    folder_path TEXT NOT NULL,
    output_root TEXT NOT NULL,
    status TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    summary_path TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    user_name TEXT NOT NULL DEFAULT 'name',
    final_video_bitrate_kbps INTEGER NOT NULL DEFAULT 4000,
    asr_language TEXT NOT NULL DEFAULT 'auto',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS video_tasks (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    video_path TEXT NOT NULL,
    video_stem TEXT NOT NULL,
    output_dir TEXT NOT NULL,
    duration_sec REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    progress REAL NOT NULL DEFAULT 0,
    error TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(id)
);

CREATE TABLE IF NOT EXISTS highlights (
    id TEXT PRIMARY KEY,
    video_task_id TEXT NOT NULL,
    start_sec REAL NOT NULL,
    end_sec REAL NOT NULL,
    score REAL NOT NULL,
    rank INTEGER NOT NULL,
    narrative_role TEXT NOT NULL,
    narrative_title TEXT NOT NULL,
    rationale TEXT,
    output_filename TEXT,
    output_path TEXT,
    FOREIGN KEY (video_task_id) REFERENCES video_tasks(id)
);

CREATE TABLE IF NOT EXISTS app_config (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS license_store (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    machine_id TEXT NOT NULL,
    activation_code TEXT NOT NULL,
    token TEXT NOT NULL,
    activated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dramas (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    name TEXT NOT NULL,
    folder_path TEXT NOT NULL,
    cover_image_path TEXT,
    synopsis TEXT DEFAULT '',
    episode_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(id)
);

CREATE TABLE IF NOT EXISTS clip_assets (
    id TEXT PRIMARY KEY,
    video_task_id TEXT NOT NULL,
    clip_type TEXT NOT NULL,
    hook_type TEXT DEFAULT '',
    has_subtitle INTEGER NOT NULL DEFAULT 0,
    dedup_variant INTEGER NOT NULL DEFAULT 0,
    title_text TEXT DEFAULT '',
    desc_text TEXT DEFAULT '',
    hook_phrase TEXT DEFAULT '',
    cover_path TEXT DEFAULT '',
    output_path TEXT NOT NULL,
    score REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL,
    FOREIGN KEY (video_task_id) REFERENCES video_tasks(id)
);
"""


async def init_db() -> None:
    """创建数据库文件及所有表（如果不存在），并执行版本迁移。"""
    db_path = settings.database_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(SCHEMA)
        await _migrate_v2(db)
        await _migrate_v3(db)
        await _migrate_v4(db)
        await _migrate_v5(db)
        async with db.execute("PRAGMA table_info(jobs)") as cursor:
            job_columns = {row[1] for row in await cursor.fetchall()}
        if "asr_language" not in job_columns:
            await db.execute("ALTER TABLE jobs ADD COLUMN asr_language TEXT NOT NULL DEFAULT 'auto'")
        await db.commit()


async def _migrate_v2(db: aiosqlite.Connection) -> None:
    """v2.0 迁移：为 video_tasks 添加剧关联字段。"""
    v2_columns = [
        ("drama_id", "TEXT"),
        ("drama_name", "TEXT DEFAULT ''"),
        ("drama_synopsis", "TEXT DEFAULT ''"),
        ("drama_cover", "TEXT DEFAULT ''"),
        ("episode_number", "INTEGER DEFAULT 0"),
    ]
    for col, ddl in v2_columns:
        try:
            await db.execute(f"ALTER TABLE video_tasks ADD COLUMN {col} {ddl}")
        except Exception:
            pass  # 列已存在，忽略


async def _migrate_v3(db: aiosqlite.Connection) -> None:
    """v3.0 迁移：为 video_tasks 添加 episode_time_map 字段。"""
    try:
        await db.execute("ALTER TABLE video_tasks ADD COLUMN episode_time_map TEXT DEFAULT '[]'")
    except Exception:
        pass  # 列已存在，忽略


async def _migrate_v4(db: aiosqlite.Connection) -> None:
    """v4 迁移：jobs 增加 user_name 列，作为输出文件名的 {name} 占位。"""
    try:
        await db.execute("ALTER TABLE jobs ADD COLUMN user_name TEXT NOT NULL DEFAULT 'name'")
    except Exception:
        pass  # 列已存在，忽略


async def _migrate_v5(db: aiosqlite.Connection) -> None:
    """v5 迁移：jobs 增加最终水印编码码率任务快照。"""
    try:
        await db.execute(
            "ALTER TABLE jobs ADD COLUMN "
            "final_video_bitrate_kbps INTEGER NOT NULL DEFAULT 4000"
        )
    except Exception:
        pass  # 列已存在，忽略


def get_db_path() -> Path:
    """返回数据库文件路径。"""
    return settings.database_path


async def fetch_one(query: str, params: tuple[Any, ...] = ()) -> Optional[aiosqlite.Row]:
    """执行查询并返回单行结果。"""
    async with aiosqlite.connect(get_db_path()) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(query, params)
        row = await cursor.fetchone()
        await cursor.close()
        return row


async def fetch_all(query: str, params: tuple[Any, ...] = ()) -> list[aiosqlite.Row]:
    """执行查询并返回所有行。"""
    async with aiosqlite.connect(get_db_path()) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()
        await cursor.close()
        return rows


async def execute(query: str, params: tuple[Any, ...] = ()) -> None:
    """执行写操作（INSERT/UPDATE/DELETE）。"""
    async with aiosqlite.connect(get_db_path()) as db:
        await db.execute(query, params)
        await db.commit()


async def executemany(query: str, params_seq: list[tuple[Any, ...]]) -> None:
    """批量执行写操作。"""
    async with aiosqlite.connect(get_db_path()) as db:
        await db.executemany(query, params_seq)
        await db.commit()


async def get_config_value(key: str, default: Any = None) -> Any:
    """从 app_config 表读取 JSON 配置值。"""
    row = await fetch_one("SELECT value FROM app_config WHERE key = ?", (key,))
    if not row:
        return default
    return json.loads(row["value"])


async def set_config_value(key: str, value: Any) -> None:
    """写入 JSON 配置值（若存在则更新）。"""
    await execute(
        """
        INSERT INTO app_config (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, json.dumps(value)),
    )
