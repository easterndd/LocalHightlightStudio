"""
ChromaDB 向量存储，用于帧、字幕和高光候选的嵌入。
包含损坏索引的自动修复逻辑。
"""
from __future__ import annotations

import hashlib
import shutil
from typing import Any

try:
    import chromadb
except ImportError:
    chromadb = None

from app.core.logging import get_logger
from app.core.settings import settings

logger = get_logger(__name__)

_chroma_store = None


class ChromaStore:
    """封装 ChromaDB 的集合操作。"""

    def __init__(self) -> None:
        if chromadb is None:
            raise RuntimeError("chromadb is not installed")
        settings.chroma_path.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(settings.chroma_path))
        try:
            self._frames = self._client.get_or_create_collection("frame_embeddings")
            self._subtitles = self._client.get_or_create_collection("subtitle_embeddings")
            self._highlights = self._client.get_or_create_collection("highlight_candidates")
        except Exception as exc:
            logger.warning("chromadb_init_failed_resetting", error=str(exc))
            # 索引损坏时，重置 ChromaDB 数据
            self._reset_and_retry()

    def _reset_and_retry(self) -> None:
        """重置损坏的 ChromaDB 数据并重新初始化。"""
        try:
            # 删除损坏的数据
            if settings.chroma_path.exists():
                shutil.rmtree(settings.chroma_path, ignore_errors=True)
            settings.chroma_path.mkdir(parents=True, exist_ok=True)

            self._client = chromadb.PersistentClient(path=str(settings.chroma_path))
            self._frames = self._client.get_or_create_collection("frame_embeddings")
            self._subtitles = self._client.get_or_create_collection("subtitle_embeddings")
            self._highlights = self._client.get_or_create_collection("highlight_candidates")
            logger.info("chromadb_reset_success")
        except Exception as exc2:
            logger.error("chromadb_reset_failed", error=str(exc2))
            raise

    @staticmethod
    def _hash_embedding(values: list[float]) -> list[float]:
        """为缺少嵌入向量的数据生成模拟嵌入。"""
        digest = hashlib.sha256(
            ",".join(f"{v:.4f}" for v in values[:8]).encode()
        ).digest()
        return [digest[i % len(digest)] / 255.0 * 2 - 1 for i in range(32)]

    def upsert_frame(self, video_id: str, timestamp: float, scene_id: int, embedding: list[float]) -> None:
        """插入或更新帧嵌入。"""
        vector = embedding if len(embedding) >= 8 else self._hash_embedding([timestamp, float(scene_id)])
        doc_id = f"{video_id}:frame:{timestamp:.2f}"
        try:
            self._frames.upsert(
                ids=[doc_id],
                embeddings=[vector[:64]],
                metadatas=[{"video_id": video_id, "timestamp": timestamp, "scene_id": scene_id}],
            )
        except Exception as exc:
            logger.warning("chromadb_upsert_frame_failed", error=str(exc))

    def upsert_subtitle(self, video_id: str, start: float, end: float, text: str, embedding: list[float]) -> None:
        """插入或更新字幕嵌入。"""
        vector = embedding if len(embedding) >= 8 else self._hash_embedding([start, end, len(text)])
        doc_id = f"{video_id}:sub:{start:.2f}:{end:.2f}"
        try:
            self._subtitles.upsert(
                ids=[doc_id],
                embeddings=[vector[:64]],
                metadatas=[{"video_id": video_id, "start": start, "end": end, "text": text[:500]}],
            )
        except Exception as exc:
            logger.warning("chromadb_upsert_subtitle_failed", error=str(exc))

    def upsert_highlight_candidate(self, video_id: str, candidate_id: str, metadata: dict[str, Any], embedding: list[float]) -> None:
        """插入或更新高光候选嵌入。"""
        vector = embedding if len(embedding) >= 8 else self._hash_embedding([metadata.get("score", 0.0)])
        try:
            self._highlights.upsert(
                ids=[f"{video_id}:{candidate_id}"],
                embeddings=[vector[:64]],
                metadatas=metadata,
            )
        except Exception as exc:
            logger.warning("chromadb_upsert_highlight_failed", error=str(exc))


class NullChromaStore:
    """No-op vector store used when ChromaDB is not installed."""

    def upsert_frame(self, *_args, **_kwargs) -> None:
        logger.warning("chromadb_not_installed_skip_frame")

    def upsert_subtitle(self, *_args, **_kwargs) -> None:
        logger.warning("chromadb_not_installed_skip_subtitle")

    def upsert_highlight_candidate(self, *_args, **_kwargs) -> None:
        logger.warning("chromadb_not_installed_skip_highlight")


def get_chroma_store() -> ChromaStore:
    """获取全局 ChromaStore 单例。"""
    global _chroma_store
    if _chroma_store is None:
        if chromadb is None:
            logger.warning("chromadb_not_installed_using_noop_store")
            _chroma_store = NullChromaStore()
        else:
            try:
                _chroma_store = ChromaStore()
            except Exception as exc:
                # Vector persistence is optional. A missing dynamically
                # imported ChromaDB module in a frozen build, or a damaged
                # local index, must not abort highlight rendering.
                logger.warning("chromadb_init_failed_using_noop_store", error=str(exc))
                _chroma_store = NullChromaStore()
    return _chroma_store


def reset_chroma_store() -> None:
    """重置全局单例（用于错误恢复后重建）。"""
    global _chroma_store
    _chroma_store = None
