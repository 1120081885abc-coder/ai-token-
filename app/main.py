"""hana AI 智能客服中转站：FastAPI 后端 + 前端静态页面。"""
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import text
from starlette.staticfiles import StaticFiles

from app.api import routes_chat, routes_users
from app.config import get_settings
from app.database import get_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    if not settings.dashscope_api_key:
        logging.warning("DASHSCOPE_API_KEY 未配置，AI 对话不可用")
    if not settings.embedding_api_key:
        logging.warning("EMBEDDING_API_KEY 未配置，知识库检索不可用")
    yield


app = FastAPI(
    title="hana AI 智能客服中转站",
    description="AI 对话 / 内置知识库 / 用户 Token 与充值账务",
    version="2.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(routes_chat.router, prefix="/api", tags=["chat"])
app.include_router(routes_users.router, prefix="/api", tags=["users"])


@app.get("/api/health")
async def health(db=Depends(get_db)):
    settings = get_settings()
    db_ok = False
    db_error = ""
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception as e:
        db_error = str(e)[:200]
    return {
        "status": "ok" if db_ok else "degraded",
        "database": {"ok": db_ok, "error": db_error},
        "llm_configured": bool(settings.dashscope_api_key),
        "embedding_configured": bool(settings.embedding_api_key),
    }


app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="frontend-assets")


@app.get("/", include_in_schema=False)
async def frontend_page():
    return FileResponse(FRONTEND_DIST / "index.html")


if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    uvicorn.run("app.main:app", host=settings.app_host, port=settings.app_port, reload=True)
