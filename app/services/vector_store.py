"""LangChain Document 向量检索：向量存入 MySQL，内存缓存 + 余弦相似度。"""
import math
from dataclasses import dataclass

from langchain_core.documents import Document
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import KBChunk, KBDocument


@dataclass
class IndexedChunk:
    content: str
    doc_title: str
    embedding: list[float]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a)
    nb = sum(y * y for y in b)
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / math.sqrt(na * nb)


class VectorStore:
    def __init__(self):
        self._cache: list[IndexedChunk] | None = None

    def invalidate(self) -> None:
        self._cache = None

    async def _load(self, db: AsyncSession) -> list[IndexedChunk]:
        if self._cache is not None:
            return self._cache
        settings = get_settings()
        q = (
            select(KBChunk.content, KBDocument.title, KBChunk.embedding)
            .join(KBDocument, KBChunk.document_id == KBDocument.id)
            .where(KBDocument.enabled.is_(True))
            .where(KBChunk.embedding_model == settings.embedding_model)
        )
        rows = (await db.execute(q)).all()
        self._cache = [IndexedChunk(content=r[0], doc_title=r[1], embedding=r[2]) for r in rows]
        return self._cache

    async def search(
        self, db: AsyncSession, query_embedding: list[float], top_k: int = 4
    ) -> list[tuple[Document, float]]:
        scored = [
            (
                Document(page_content=item.content, metadata={"title": item.doc_title}),
                _cosine(query_embedding, item.embedding),
            )
            for item in await self._load(db)
            if item.embedding
        ]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:top_k]


vector_store = VectorStore()