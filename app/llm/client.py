"""OpenAI 兼容模型客户端，并返回真实 Token 用量。"""
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx

from app.config import get_settings


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult:
    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    tool_calls: list[dict] = field(default_factory=list)


@dataclass
class StreamEvent:
    delta: str = ""
    result: LLMResult | None = None


def _estimate_usage(messages: list[dict], content: str) -> tuple[int, int, int]:
    total = max(1, (sum(len(str(m.get("content", ""))) for m in messages) + len(content)) // 2)
    completion = min(total, len(content) // 2)
    return total - completion, completion, total


async def llm_chat_stream(
    messages: list[dict],
    *,
    temperature: float = 0.4,
    max_tokens: int = 800,
    timeout: float = 60.0,
    tools: list[dict] | None = None,
    tool_choice: str = "auto",
) -> AsyncIterator[StreamEvent]:
    settings = get_settings()
    if not settings.dashscope_api_key:
        raise LLMError("DASHSCOPE_API_KEY 未配置，请检查 .env")

    url = settings.dashscope_base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.llm_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools is not None:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice
    headers = {"Authorization": f"Bearer {settings.dashscope_api_key}"}

    parts: list[str] = []
    calls: dict[int, dict] = {}
    prompt_tokens = completion_tokens = total_tokens = 0
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            async with client.stream("POST", url, json=payload, headers=headers) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode(errors="replace")
                    raise LLMError(f"对话模型返回 {resp.status_code}: {body[:300]}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue

                    usage = chunk.get("usage") or {}
                    if usage:
                        prompt_tokens = int(usage.get("prompt_tokens") or 0)
                        completion_tokens = int(usage.get("completion_tokens") or 0)
                        total_tokens = int(
                            usage.get("total_tokens") or (prompt_tokens + completion_tokens)
                        )

                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    text = delta.get("content") or ""
                    if text:
                        parts.append(text)
                        yield StreamEvent(delta=text)

                    for call in delta.get("tool_calls") or []:
                        index = call.get("index", 0)
                        slot = calls.setdefault(
                            index,
                            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                        )
                        if call.get("id"):
                            slot["id"] = call["id"]
                        function = call.get("function") or {}
                        if function.get("name"):
                            slot["function"]["name"] += function["name"]
                        if function.get("arguments"):
                            slot["function"]["arguments"] += function["arguments"]
    except httpx.HTTPError as e:
        raise LLMError(f"对话模型请求失败: {e}") from e

    content = "".join(parts)
    if total_tokens <= 0:
        prompt_tokens, completion_tokens, total_tokens = _estimate_usage(messages, content)
    yield StreamEvent(
        result=LLMResult(
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            tool_calls=[calls[i] for i in sorted(calls)],
        )
    )


async def llm_chat(
    messages: list[dict],
    *,
    temperature: float = 0.4,
    max_tokens: int = 800,
    timeout: float = 60.0,
    tools: list[dict] | None = None,
    tool_choice: str = "auto",
) -> LLMResult:
    settings = get_settings()
    if not settings.dashscope_api_key:
        raise LLMError("DASHSCOPE_API_KEY 未配置，请检查 .env")

    url = settings.dashscope_base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.llm_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if tools is not None:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice
    headers = {"Authorization": f"Bearer {settings.dashscope_api_key}"}
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise LLMError(f"对话模型返回 {e.response.status_code}: {e.response.text[:300]}") from e
    except httpx.HTTPError as e:
        raise LLMError(f"对话模型请求失败: {e}") from e

    data = resp.json()
    try:
        message = data["choices"][0]["message"]
        content = message.get("content") or ""
        tool_calls = message.get("tool_calls") or []
    except (KeyError, IndexError, AttributeError) as e:
        raise LLMError(f"对话模型响应结构异常: {str(data)[:300]}") from e

    usage = data.get("usage") or {}
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    completion_tokens = int(usage.get("completion_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
    if total_tokens <= 0:
        total_tokens = max(1, (sum(len(str(m.get("content", ""))) for m in messages) + len(content)) // 2)
        prompt_tokens = max(0, total_tokens - len(content) // 2)
        completion_tokens = total_tokens - prompt_tokens
    return LLMResult(content, prompt_tokens, completion_tokens, total_tokens, tool_calls)
