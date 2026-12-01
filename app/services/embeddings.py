"""SiliconFlow 向量化客户端（OpenAI 兼容 /embeddings 接口）。"""
import httpx

from app.config import get_settings


class EmbeddingError(RuntimeError):
    pass


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """批量向量化，自动分批（每批 16 条），返回与输入顺序一致的向量列表。"""
    settings = get_settings()
    if not settings.embedding_api_key:
        raise EmbeddingError("EMBEDDING_API_KEY 未配置，请检查 .env")
    if not texts:
        return []

    url = settings.embedding_base_url.rstrip("/") + "/embeddings"
    headers = {"Authorization": f"Bearer {settings.embedding_api_key}"}
    out: list[list[float]] = []
    try:
        async with httpx.AsyncClient(timeout=60.0, trust_env=False) as client:
            batch_size = settings.embedding_batch_size
            for i in range(0, len(texts), batch_size):
                batch = [t[:2000] for t in texts[i : i + batch_size]]
                resp = await client.post(
                    url,
                    json={
                        "model": settings.embedding_model,
                        "input": batch,
                        "encoding_format": "float",
                    },
                    headers=headers,
                )
                resp.raise_for_status()
                data = resp.json()["data"]
                data.sort(key=lambda d: d["index"])
                out.extend(d["embedding"] for d in data)
    except httpx.HTTPStatusError as e:
        raise EmbeddingError(
            f"向量化接口返回 {e.response.status_code}: {e.response.text[:300]}"
        ) from e
    except httpx.HTTPError as e:
        raise EmbeddingError(f"向量化请求失败: {e}") from e

    if len(out) != len(texts):
        raise EmbeddingError(f"向量化返回数量不符: 期望 {len(texts)}, 实际 {len(out)}")
    return out
