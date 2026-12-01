"""轻量向量检索层：向量以 JSON 存 MySQL，内存缓存 + 纯 Python 余弦相似度。

演示规模（几百个 chunk）下性能足够；接口保持简单，后续可整体替换为
pgvector / Milvus / FAISS，上层 rag.py 无需改动。
"""
import math
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import KBChunk, KBDocument


@dataclass
class RetrievedChunk:
    chunk_id: int
    doc_title: str
    content: str
    score: float


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a)
    nb = sum(y * y for y in b)
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / math.sqrt(na * nb)


class VectorStore:
    def __init__(self):
        # 缓存 (chunk_id, content, doc_title, embedding)，入库/删除时失效
        self._cache: list[tuple[int, str, str, list[float]]] | None = None

    def invalidate(self) -> None:
        self._cache = None

    async def _load(self, db: AsyncSession) -> list[tuple[int, str, str, list[float]]]:
        if self._cache is not None:
            return self._cache
        settings = get_settings()
        q = (
            select(KBChunk.id, KBChunk.content, KBDocument.title, KBChunk.embedding)
            .join(KBDocument, KBChunk.document_id == KBDocument.id)
            .where(KBDocument.enabled.is_(True))
            .where(KBChunk.embedding_model == settings.embedding_model)
        )
        rows = (await db.execute(q)).all()
        self._cache = [(r[0], r[1], r[2], r[3]) for r in rows]
        return self._cache

    async def search(
        self, db: AsyncSession, query_embedding: list[float], top_k: int = 4
    ) -> list[RetrievedChunk]:
        rows = await self._load(db)
        scored = [
            RetrievedChunk(cid, title, content, _cosine(query_embedding, emb))
            for cid, content, title, emb in rows
            if emb
        ]
        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[:top_k]


# 全局单例
vector_store = VectorStore()
