"""LangChain RAG：文本切块、向量化和检索。"""
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import KBChunk, KBDocument
from app.services.embeddings import embed_query, embed_texts
from app.services.vector_store import vector_store

SEPARATORS = ["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""]


def chunk_text(text: str) -> list[str]:
    settings = get_settings()
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=settings.rag_chunk_size,
        chunk_overlap=settings.rag_chunk_overlap,
        separators=SEPARATORS,
    )
    return [
        doc.page_content.strip()
        for doc in splitter.create_documents([text])
        if doc.page_content.strip()
    ]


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


async def retrieve(
    db: AsyncSession, query: str, top_k: int | None = None
) -> list[tuple[Document, float]]:
    settings = get_settings()
    query_vector = await embed_query(query)
    return await vector_store.search(db, query_vector, top_k or settings.rag_top_k)