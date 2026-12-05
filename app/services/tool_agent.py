"""LangChain 工具调用编排：ChatOpenAI.astream + LangChain MCP 工具。"""
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_mcp_adapters.tools import load_mcp_tools
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.llm.client import create_chat_model
from app.models import Message, RelaySession, User
from app.services import rag
from app.services.mcp_client import MCP_SERVER_NAME, get_mcp_client

logger = logging.getLogger("hana.mcp")
TOOL_NAMES = {"get_user_account", "get_token_usage"}
PROMPT = ChatPromptTemplate.from_messages(
    [
        ("system", "{system}"),
        MessagesPlaceholder("history"),
        ("human", "{query}"),
    ]
)


@dataclass
class AgentResult:
    answer: str
    sources: list[dict] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    tokens_used: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class AgentEvent:
    delta: str = ""
    result: AgentResult | None = None


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("text"):
                parts.append(str(block["text"]))
        return "".join(parts)
    return str(content or "")


def _tool_output(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, list):
        texts = [
            str(item["text"])
            for item in result
            if isinstance(item, dict) and item.get("text")
        ]
        if texts:
            return "\n".join(texts)
    return json.dumps(result, ensure_ascii=False, default=str)


def _usage(metadata: dict | None) -> tuple[int, int, int]:
    if not metadata:
        return 0, 0, 0
    prompt_tokens = int(metadata.get("input_tokens") or 0)
    completion_tokens = int(metadata.get("output_tokens") or 0)
    total_tokens = int(metadata.get("total_tokens") or (prompt_tokens + completion_tokens))
    return prompt_tokens, completion_tokens, total_tokens


def _history_messages(history: list[Message]) -> list:
    return [
        HumanMessage(content=item.content)
        if item.role == "user"
        else AIMessage(content=item.content)
        for item in history[-get_settings().history_window :]
    ]


def _sources(hits: list[tuple]) -> list[dict]:
    return [
        {"title": doc.metadata.get("title", ""), "score": round(score, 4)}
        for doc, score in hits
    ]


async def answer_with_tools_stream(
    db: AsyncSession, session: RelaySession, user: User, query: str, history: list[Message]
) -> AsyncIterator[AgentEvent]:
    hits = await rag.retrieve(db, query)
    blocks = "\n\n".join(
        f"[{i + 1}] 《{doc.metadata.get('title', '')}》\n{doc.page_content}"
        for i, (doc, _) in enumerate(hits)
    )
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
    messages = PROMPT.format_messages(
        system=system, history=_history_messages(history), query=query
    )

    client = get_mcp_client()
    async with client.session(MCP_SERVER_NAME) as mcp_session:
        tools = await load_mcp_tools(mcp_session)
        tool_map = {tool.name: tool for tool in tools}
        logger.info("MCP 账务工具已就绪：%s", ", ".join(tool_map))
        async for event in _answer_with_mcp(messages, tool_map, user, hits):
            yield event


async def _answer_with_mcp(
    messages: list,
    tool_map: dict[str, Any],
    user: User,
    hits: list[tuple],
) -> AsyncIterator[AgentEvent]:
    model = create_chat_model(max_tokens=600)
    bound = model.bind_tools(list(tool_map.values())) if tool_map else model

    prompt_tokens = completion_tokens = total_tokens = 0
    tools_used: list[str] = []
    answer = ""

    for _ in range(get_settings().max_tool_rounds):
        full = None
        async for chunk in bound.astream(messages):
            full = chunk if full is None else full + chunk
            p, c, t = _usage(chunk.usage_metadata)
            prompt_tokens += p
            completion_tokens += c
            total_tokens += t
            text = _content_text(chunk.content)
            if text:
                yield AgentEvent(delta=text)

        if full is None:
            raise RuntimeError("对话模型未返回结果")
        answer = _content_text(full.content).strip()
        tool_calls = full.tool_calls or []
        if not tool_calls:
            yield AgentEvent(
                result=AgentResult(
                    answer=answer or "抱歉，暂时没有生成回答。",
                    sources=[] if tools_used else _sources(hits),
                    tools_used=tools_used,
                    tokens_used=total_tokens,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                )
            )
            return

        messages.append(AIMessage(content=full.content, tool_calls=tool_calls))
        for call in tool_calls:
            name = call.get("name", "")
            arguments = dict(call.get("args") or {})
            arguments["user_id"] = user.id
            tool = tool_map.get(name)
            if tool is None:
                output = json.dumps({"error": f"未知工具：{name}"}, ensure_ascii=False)
            else:
                try:
                    output = _tool_output(await tool.ainvoke(arguments))
                    if name in TOOL_NAMES and name not in tools_used:
                        tools_used.append(name)
                except Exception as exc:
                    output = json.dumps({"error": str(exc)}, ensure_ascii=False)
            messages.append(ToolMessage(content=output, tool_call_id=call.get("id") or name))

    final = None
    async for chunk in model.astream(messages):
        final = chunk if final is None else final + chunk
        p, c, t = _usage(chunk.usage_metadata)
        prompt_tokens += p
        completion_tokens += c
        total_tokens += t
        text = _content_text(chunk.content)
        if text:
            yield AgentEvent(delta=text)
    answer = _content_text(final.content).strip() if final else ""

    yield AgentEvent(
        result=AgentResult(
            answer=answer or "抱歉，暂时没有生成回答。",
            sources=[],
            tools_used=tools_used,
            tokens_used=total_tokens,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
    )
