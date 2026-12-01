"""hana 账务 MCP 服务：向大模型提供只读的实时账户工具。"""
from contextlib import asynccontextmanager

from sqlalchemy import func, select

from app.database import SessionLocal, engine
from app.models import UsageRecord, User
from mcp.server.fastmcp import FastMCP


@asynccontextmanager
async def lifespan(_: FastMCP):
    yield
    await engine.dispose()


mcp = FastMCP(
    "hana-account-mcp",
    instructions="查询 hana 用户的实时 Token 余额、累计充值和 Token 用量。",
    lifespan=lifespan,
    log_level="ERROR",
)


@mcp.tool()
async def get_user_account(user_id: str) -> dict:
    """查询指定用户的 UUID、姓名、Token 余额和累计充值金额。"""
    async with SessionLocal() as db:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if user is None:
            return {"error": "用户不存在"}
        return {
            "user_id": user.id,
            "name": user.name,
            "token_balance": user.token_balance,
            "total_recharged": str(user.total_recharged),
            "currency": "CNY",
        }


@mcp.tool()
async def get_token_usage(user_id: str, limit: int = 5) -> dict:
    """查询指定用户的累计 Token 用量、调用次数和最近用量记录。"""
    async with SessionLocal() as db:
        summary = (
            await db.execute(
                select(
                    func.coalesce(func.sum(UsageRecord.total_tokens), 0),
                    func.count(UsageRecord.id),
                ).where(UsageRecord.user_id == user_id)
            )
        ).one()
        rows = (
            await db.execute(
                select(UsageRecord)
                .where(UsageRecord.user_id == user_id)
                .order_by(UsageRecord.id.desc())
                .limit(min(max(limit, 1), 20))
            )
        ).scalars().all()
        return {
            "user_id": user_id,
            "total_tokens": int(summary[0]),
            "record_count": int(summary[1]),
            "recent": [
                {
                    "session_id": row.session_id,
                    "prompt_tokens": row.prompt_tokens,
                    "completion_tokens": row.completion_tokens,
                    "total_tokens": row.total_tokens,
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ],
        }


if __name__ == "__main__":
    mcp.run(transport="stdio")
