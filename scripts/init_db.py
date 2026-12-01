"""初始化 MySQL 和初始用户，并从 knowledge 目录的 Word 文档构建 RAG 索引。"""
import asyncio
import sys
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote_plus

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.config import get_settings
from app.database import Base
from app.models import KBChunk, KBDocument, Recharge, User
from app.services import rag
from app.services.embeddings import EmbeddingError
import app.models  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE_DIR = ROOT / "knowledge"


def load_word_documents(folder: Path) -> list[tuple[str, str]]:
    documents: list[tuple[str, str]] = []
    for path in sorted(folder.glob("*.docx")):
        word = Document(path)
        paragraphs = [p.text.strip() for p in word.paragraphs if p.text.strip()]
        if not paragraphs:
            continue
        title = next(
            (
                p.text.strip()
                for p in word.paragraphs
                if p.text.strip() and p.style.name.lower().startswith(("heading", "标题"))
            ),
            path.stem,
        )
        lines = list(paragraphs)
        for table in word.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    lines.append(" | ".join(cells))
        documents.append((title, "\n".join(lines)))
    return documents


async def ensure_user(db: AsyncSession, name: str) -> None:
    user = (await db.execute(select(User).where(User.name == name))).scalar_one_or_none()
    if user is None:
        user = User(name=name, token_balance=99000, total_recharged=Decimal("99.00"))
        db.add(user)
        await db.flush()
        db.add(Recharge(user_id=user.id, amount=Decimal("99.00"), tokens=99000))
        print(f"已创建用户：{name} / UUID {user.id}")


async def main() -> None:
    settings = get_settings()
    if settings.database_is_placeholder:
        print("请先在 .env 填写 MYSQL_USER / MYSQL_PASSWORD")
        return

    documents = load_word_documents(KNOWLEDGE_DIR)
    if not documents:
        print(f"未找到 Word 知识文档，请把 .docx 文件放入：{KNOWLEDGE_DIR}")

    admin_url = (
        f"mysql+aiomysql://{quote_plus(settings.mysql_user)}:{quote_plus(settings.mysql_password)}"
        f"@{settings.mysql_host}:{settings.mysql_port}/?charset=utf8mb4"
    )
    admin = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin.begin() as conn:
        await conn.execute(
            text(f"CREATE DATABASE IF NOT EXISTS `{settings.mysql_db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        )
    await admin.dispose()

    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            has_legacy_content = (
                await conn.execute(
                    text(
                        "SELECT COUNT(*) FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'kb_documents' "
                        "AND COLUMN_NAME = 'content'"
                    )
                )
            ).scalar_one()
            if has_legacy_content:
                await conn.execute(text("ALTER TABLE kb_documents MODIFY content TEXT NULL"))
                await conn.execute(text("UPDATE kb_documents SET content = NULL"))

        async with AsyncSession(engine, expire_on_commit=False) as db:
            await ensure_user(db, "张三")
            await ensure_user(db, "李四")

            if documents:
                await db.execute(delete(KBChunk))
                await db.execute(delete(KBDocument))
                for title, content in documents:
                    await rag.ingest_text(db, title, content)
            await db.commit()

        for title, _ in documents:
            print(f"已从 Word 建立索引：{title}")
    except EmbeddingError as exc:
        print(f"Word 知识入库失败，数据库未提交修改：{exc}")
        raise
    finally:
        await engine.dispose()

    print("初始化完成：users / recharges / usage_records / relay_sessions / relay_messages / kb_documents / kb_chunks")


if __name__ == "__main__":
    asyncio.run(main())
