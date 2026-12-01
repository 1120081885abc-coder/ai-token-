"""内置知识库：切块、向量化、检索和带引用生成。"""
import logging
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.llm.client import llm_chat
from app.models import KBChunk, KBDocument, Message, RelaySession
from app.prompts import RAG_SYSTEM
from app.services.embeddings import embed_texts
from app.services.vector_store import vector_store

logger = logging.getLogger("hana.rag")


@dataclass
class RagResult:
    answer: str
    sources: list[dict] = field(default_factory=list)
    tokens_used: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


def chunk_text(text: str) -> list[str]:
    settings = get_settings()
    size, overlap = settings.rag_chunk_size, max(settings.rag_chunk_overlap, 0)
    if size <= overlap:
        size, overlap = 500, 80
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=#+ )", text) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if len(p) > size:
            if buf:
                chunks.append(buf)
                buf = ""
            step = size - overlap
            for i in range(0, len(p), step):
                piece = p[i : i + size]
                if piece.strip():
                    chunks.append(piece)
            continue
        if buf and len(buf) + len(p) + 1 <= size:
            buf = f"{buf}\n{p}"
        else:
            if buf:
                chunks.append(buf)
            buf = p
    if buf:
        chunks.append(buf)
    return chunks


async def ingest_text(db: AsyncSession, title: str, content: str) -> KBDocument:
    settings = get_settings()
    chunks = chunk_text(content) or [content.strip()]
    vectors = await embed_texts(chunks)
    doc = KBDocument(title=title, chunk_count=len(chunks))
    db.add(doc)
    await db.flush()
    for idx, (chunk, vector) in enumerate(zip(chunks, vectors)):
        db.add(
            KBChunk(
                document_id=doc.id,
                chunk_index=idx,
                content=chunk,
                embedding=vector,
                embedding_model=settings.embedding_model,
            )
        )
    vector_store.invalidate()
    return doc


async def retrieve(db: AsyncSession, query: str, top_k: int | None = None):
    settings = get_settings()
    qvec = (await embed_texts([query]))[0]
    return await vector_store.search(db, qvec, top_k or settings.rag_top_k)


def _history_text(history: list[Message]) -> str:
    lines = [f"{'用户' if m.role == 'user' else '客服'}: {m.content[:200]}" for m in history[-6:]]
    return "\n".join(lines) or "（无）"


async def rag_answer(
    db: AsyncSession, session: RelaySession, query: str, history: list[Message]
) -> RagResult:
    hits = await retrieve(db, query)
    best_score = hits[0].score if hits else 0.0
    if not hits or best_score < get_settings().rag_score_threshold:
        return RagResult(answer="暂时没有查到相关信息，请换个问法再试试。")

    blocks = "\n\n".join(f"[{i + 1}] 《{h.doc_title}》\n{h.content}" for i, h in enumerate(hits))
    system = (
        f"{RAG_SYSTEM}\n\n【检索资料】：\n{blocks}\n\n"
        f"【对话历史】：\n{_history_text(history)}"
    )
    result = await llm_chat(
        [
            {"role": "system", "content": system},
            *[
                {"role": "user" if m.role == "user" else "assistant", "content": m.content}
                for m in history[-get_settings().history_window :]
            ],
            {"role": "user", "content": query},
        ]
    )
    return RagResult(
        answer=result.content.strip(),
        sources=[{"title": h.doc_title, "score": round(h.score, 4)} for h in hits],
        tokens_used=result.total_tokens,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
    )
