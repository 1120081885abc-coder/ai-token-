"""用户账务接口：Token 余额、累计充值和用量明细。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models import Recharge, UsageRecord, User
from app.schemas import RechargeIn, RechargeOut, UsageOut, UserOut

router = APIRouter()


@router.get("/users", response_model=list[UserOut])
async def list_users(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(User).order_by(User.created_at))).scalars().all()
    return [UserOut.model_validate(row) for row in rows]


@router.get("/users/{user_id}", response_model=UserOut)
async def get_user(user_id: str, db: AsyncSession = Depends(get_db)):
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    return UserOut.model_validate(user)


@router.post("/users/{user_id}/recharge", response_model=RechargeOut)
async def recharge(user_id: str, req: RechargeIn, db: AsyncSession = Depends(get_db)):
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    tokens = int(req.amount * get_settings().tokens_per_yuan)
    record = Recharge(user_id=user.id, amount=req.amount, tokens=tokens)
    user.token_balance += tokens
    user.total_recharged += req.amount
    db.add(record)
    await db.commit()
    return RechargeOut.model_validate(record)


@router.get("/users/{user_id}/usage", response_model=list[UsageOut])
async def usage(user_id: str, limit: int = 20, db: AsyncSession = Depends(get_db)):
    rows = (
        await db.execute(
            select(UsageRecord)
            .where(UsageRecord.user_id == user_id)
            .order_by(UsageRecord.id.desc())
            .limit(min(max(limit, 1), 100))
        )
    ).scalars().all()
    return [UsageOut.model_validate(row) for row in rows]
