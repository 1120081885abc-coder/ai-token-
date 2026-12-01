"""AI 对话接口：SSE 流式输出、MCP 工具调用、Token 扣费和会话持久化。"""
import asyncio
import json
import logging
import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import SessionLocal, get_db
from app.models import Message, RelaySession, UsageRecord, User
from app.schemas import ChatRequest, MessageOut, SessionOut
from app.services import tool_agent

logger = logging.getLogger("hana.chat")
router = APIRouter()
_GREETING = re.compile(r"^(你好|您好|hi|hello|嗨|哈喽|在吗)[!！。~～?？\s]*$", re.I)


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def _session(db: AsyncSession, session_id: str | None, user_id: str) -> RelaySession:
    if session_id:
        row = (
            await db.execute(
                select(RelaySession).where(RelaySession.id == session_id, RelaySession.user_id == user_id)
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        return row
    row = RelaySession(user_id=user_id)
    db.add(row)
    await db.flush()
    return row


async def _stream_answer(user_id: str, session_id: str | None, message: str):
    async with SessionLocal() as db:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if user is None:
            yield _sse({"type": "error", "message": "用户不存在"})
            return

        session = await _session(db, session_id, user.id)
        recent = (
            await db.execute(
                select(Message)
                .where(Message.session_id == session.id)
                .order_by(Message.id.desc())
                .limit(10)
            )
        ).scalars().all()
        history = list(reversed(recent))
        user_message = Message(session_id=session.id, role="user", content=message)
        db.add(user_message)
        await db.commit()
        yield _sse(
            {
                "type": "meta",
                "session_id": session.id,
                "user_message_id": user_message.id,
            }
        )

        result = None
        greeting_reply = ""
        try:
            if _GREETING.match(message):
                greeting_reply = "您好，我是 hana AI 智能客服，可以查询平台、Token 和充值相关问题。"
                yield _sse({"type": "delta", "content": greeting_reply})
            else:
                async for event in tool_agent.answer_with_tools_stream(
                    db, session, user, message, history
                ):
                    if event.delta:
                        yield _sse({"type": "delta", "content": event.delta})
                    if event.result:
                        result = event.result

            if greeting_reply:
                reply = greeting_reply
                sources: list[dict] = []
                tools_used: list[str] = []
                tokens = prompt_tokens = completion_tokens = 0
            elif result is None:
                reply = "抱歉，暂时没有生成回答。"
                sources = []
                tools_used = []
                tokens = prompt_tokens = completion_tokens = 0
            else:
                reply = result.answer
                sources = result.sources
                tools_used = result.tools_used
                tokens = result.tokens_used
                prompt_tokens = result.prompt_tokens
                completion_tokens = result.completion_tokens

            if tokens > 0:
                user.token_balance = max(0, user.token_balance - tokens)
                db.add(
                    UsageRecord(
                        user_id=user.id,
                        session_id=session.id,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=tokens,
                    )
                )
            bot_message = Message(
                session_id=session.id,
                role="bot",
                content=reply,
                sources=sources or None,
            )
            db.add(bot_message)
            await db.commit()
            yield _sse(
                {
                    "type": "done",
                    "session_id": session.id,
                    "message_id": bot_message.id,
                    "sources": sources,
                    "tools_used": tools_used,
                    "tokens_used": tokens,
                    "token_balance": user.token_balance,
                }
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("AI 流式工具调用失败")
            reply = "抱歉，AI 服务暂时不可用，请稍后再试。"
            db.add(Message(session_id=session.id, role="bot", content=reply))
            await db.commit()
            yield _sse({"type": "error", "message": reply})


@router.post("/chat")
async def chat(req: ChatRequest, db: AsyncSession = Depends(get_db)):
    user = (await db.execute(select(User).where(User.id == req.user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")

    message = req.message.strip()
    if user.token_balance <= 0 and not _GREETING.match(message):
        raise HTTPException(status_code=402, detail="Token 余额不足，请先充值")
    if req.session_id:
        await _session(db, req.session_id, user.id)

    return StreamingResponse(
        _stream_answer(user.id, req.session_id, message),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/chat/{session_id}/messages", response_model=list[MessageOut])
async def list_messages(
    session_id: str, after_id: int = 0, limit: int = 200, db: AsyncSession = Depends(get_db)
):
    rows = (
        await db.execute(
            select(Message)
            .where(Message.session_id == session_id, Message.id > after_id)
            .order_by(Message.id)
            .limit(min(limit, 500))
        )
    ).scalars().all()
    return [MessageOut.model_validate(m) for m in rows]


@router.get("/chat/{session_id}", response_model=SessionOut)
async def get_session(session_id: str, db: AsyncSession = Depends(get_db)):
    session = (await db.execute(select(RelaySession).where(RelaySession.id == session_id))).scalar_one_or_none()
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return SessionOut.model_validate(session)
