"""LangChain ChatOpenAI 模型工厂。"""
from langchain_openai import ChatOpenAI

from app.config import get_settings


class LLMError(RuntimeError):
    pass


def create_chat_model(*, temperature: float = 0.2, max_tokens: int = 800) -> ChatOpenAI:
    settings = get_settings()
    if not settings.dashscope_api_key:
        raise LLMError("DASHSCOPE_API_KEY 未配置，请检查 .env")
    return ChatOpenAI(
        model=settings.llm_model,
        api_key=settings.dashscope_api_key,
        base_url=settings.dashscope_base_url,
        temperature=temperature,
        max_completion_tokens=max_tokens,
        streaming=True,
        stream_usage=True,
        extra_body={"enable_thinking": settings.llm_enable_thinking},
        timeout=60,
        max_retries=1,
    )