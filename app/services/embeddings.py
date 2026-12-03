"""LangChain Embeddings：调用 SiliconFlow 的 OpenAI 兼容向量接口。"""
from langchain_openai import OpenAIEmbeddings

from app.config import get_settings


class EmbeddingError(RuntimeError):
    pass


def get_embeddings() -> OpenAIEmbeddings:
    settings = get_settings()
    if not settings.embedding_api_key:
        raise EmbeddingError("EMBEDDING_API_KEY 未配置，请检查 .env")
    return OpenAIEmbeddings(
        model=settings.embedding_model,
        api_key=settings.embedding_api_key,
        base_url=settings.embedding_base_url,
        check_embedding_ctx_length=False,
        chunk_size=settings.embedding_batch_size,
        timeout=60,
        max_retries=1,
    )


async def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    try:
        return await get_embeddings().aembed_documents([text[:2000] for text in texts])
    except Exception as exc:
        raise EmbeddingError(f"向量化请求失败: {exc}") from exc


async def embed_query(text: str) -> list[float]:
    try:
        return await get_embeddings().aembed_query(text[:2000])
    except Exception as exc:
        raise EmbeddingError(f"向量化请求失败: {exc}") from exc