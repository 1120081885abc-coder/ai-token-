"""大模型工具调用编排：模型决定调用 MCP，宿主执行并把结果交回模型。"""
import json
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.llm.client import llm_chat_stream
from app.models import Message, RelaySession, User
from app.services import rag

ROOT = Path(__file__).resolve().parents[2]
TOOL_NAMES = {"get_user_account", "get_token_usage"}
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_user_account",
            "description": "通过 MCP 查询当前用户的实时 Token 余额和累计充值。涉及余额、充值金额时必须调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "user_id": {"type": "string", "description": "系统提供的当前用户 UUID"}
                },
                "required": ["user_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_token_usage",
            "description": "通过 MCP 查询当前用户的累计 Token 消耗、用量记录次数和最近明细。",
            "parameters": {
                "type": "object",
                "properties": {
                    "user_id": {"type": "string", "description": "系统提供的当前用户 UUID"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
                },
                "required": ["user_id"],
                "additionalProperties": False,
            },
        },
    },
]


@dataclass
class AgentResult:
    answer: str
    sources: list[dict] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    tokens_used: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


def _tool_data(result) -> dict:
    if getattr(result, "isError", False):
        texts = [getattr(item, "text", "") for item in result.content]
        raise RuntimeError("；".join(texts) or "MCP 工具执行失败")
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        return structured
    texts = [getattr(item, "text", "") for item in result.content if getattr(item, "text", "")]
    if len(texts) == 1:
        try:
            return json.loads(texts[0])
        except json.JSONDecodeError:
            return {"content": texts[0]}
    return {"content": texts}


async def _call_mcp(tool_calls: list[dict], user_id: str) -> list[dict]:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp_server"],
        cwd=str(ROOT),
    )
    results: list[dict] = []
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(
            read_stream, write_stream, read_timeout_seconds=timedelta(seconds=30)
        ) as session:
            await session.initialize()
            for call in tool_calls:
                function = call.get("function") or {}
                name = function.get("name", "")
                try:
                    arguments = function.get("arguments") or "{}"
                    if isinstance(arguments, str):
                        arguments = json.loads(arguments)
                    if name not in TOOL_NAMES:
                        raise ValueError(f"未知工具：{name}")
                    arguments["user_id"] = user_id
                    result = await session.call_tool(name, arguments)
                    results.append({"call_id": call.get("id"), "data": _tool_data(result)})
                except Exception as exc:
                    results.append({"call_id": call.get("id"), "data": {"error": str(exc)}})
    return results


def _history_messages(history: list[Message]) -> list[dict]:
    return [
        {"role": "user" if item.role == "user" else "assistant", "content": item.content}
        for item in history[-get_settings().history_window :]
    ]


@dataclass
class AgentEvent:
    delta: str = ""
    result: AgentResult | None = None


async def answer_with_tools_stream(
    db: AsyncSession, session: RelaySession, user: User, query: str, history: list[Message]
) -> AsyncIterator[AgentEvent]:
    hits = await rag.retrieve(db, query)
    blocks = "\n\n".join(f"[{i + 1}] 《{hit.doc_title}》\n{hit.content}" for i, hit in enumerate(hits))
    system = f"""你是「hana AI 智能客服中转站」的客服助手，礼貌、简洁、专业。
当前用户：{user.name}
当前用户 UUID：{user.id}

工具使用规则：
1. 用户询问当前用户的 Token 余额或累计充值时，必须调用 get_user_account。
2. 用户询问当前用户的 Token 用量、消耗或明细时，必须调用 get_token_usage。
3. 工具参数 user_id 必须使用上面的当前用户 UUID，不要要求用户再提供 UUID。
4. 收到工具结果后再回答，严禁根据知识库猜测实时账务数字。
5. 一般平台问题依据【检索资料】回答，并在对应句子末尾标注 [编号]；资料不足时明确说明。账务工具结果不要标注知识库引用。
6. 不要暴露用户 UUID，除非用户主动询问。
7. 使用纯文本中文回答，不要使用 Markdown 符号。

【检索资料】：
{blocks or "（无相关知识库资料）"}"""
    messages = [
        {"role": "system", "content": system},
        *_history_messages(history),
        {"role": "user", "content": query},
    ]
    prompt_tokens = completion_tokens = 0
    tools_used: list[str] = []

    for _ in range(get_settings().max_tool_rounds):
        result = None
        async for event in llm_chat_stream(messages, tools=TOOLS, temperature=0.2, max_tokens=600):
            if event.delta:
                yield AgentEvent(delta=event.delta)
            if event.result:
                result = event.result
        if result is None:
            raise RuntimeError("对话模型未返回结果")
        prompt_tokens += result.prompt_tokens
        completion_tokens += result.completion_tokens

        if not result.tool_calls:
            yield AgentEvent(
                result=AgentResult(
                    answer=result.content.strip() or "抱歉，暂时没有生成回答。",
                    sources=[] if tools_used else [
                        {"title": hit.doc_title, "score": round(hit.score, 4)} for hit in hits
                    ],
                    tools_used=tools_used,
                    tokens_used=prompt_tokens + completion_tokens,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                )
            )
            return

        messages.append(
            {
                "role": "assistant",
                "content": result.content or "",
                "tool_calls": result.tool_calls,
            }
        )
        mcp_results = await _call_mcp(result.tool_calls, user.id)
        for call, tool_result in zip(result.tool_calls, mcp_results):
            name = (call.get("function") or {}).get("name", "")
            if name in TOOL_NAMES and "error" not in tool_result["data"] and name not in tools_used:
                tools_used.append(name)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_result["call_id"],
                    "content": json.dumps(tool_result["data"], ensure_ascii=False),
                }
            )

    final = None
    async for event in llm_chat_stream(messages, temperature=0.2, max_tokens=700):
        if event.delta:
            yield AgentEvent(delta=event.delta)
        if event.result:
            final = event.result
    if final is None:
        raise RuntimeError("对话模型未返回结果")
    yield AgentEvent(
        result=AgentResult(
            answer=final.content.strip() or "抱歉，暂时没有生成回答。",
            sources=[],
            tools_used=tools_used,
            tokens_used=prompt_tokens + completion_tokens + final.total_tokens,
            prompt_tokens=prompt_tokens + final.prompt_tokens,
            completion_tokens=completion_tokens + final.completion_tokens,
        )
    )
