"""全局配置：从项目根目录的 .env 读取，统一大小写不敏感映射。

数据库账号密码只在 .env 填一次（MYSQL_* 变量），连接串自动拼接；
显式设置 DATABASE_URL 时优先使用整串。
"""
from functools import lru_cache
from urllib.parse import quote_plus

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # 对话 LLM
    dashscope_api_key: str = ""
    dashscope_base_url: str = "https://api-inference.modelscope.cn/v1/"
    llm_model: str = "Qwen/Qwen3.5-27B"
    llm_enable_thinking: bool = False

    # RAG 向量化
    embedding_api_key: str = ""
    embedding_base_url: str = "https://api.siliconflow.cn/v1"
    embedding_model: str = "BAAI/bge-large-zh-v1.5"
    embedding_dim: int = 1024

    # 数据库（MYSQL_* 为唯一填写处；DATABASE_URL 是可选的整串覆盖）
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "root"
    mysql_password: str = "CHANGE_ME"
    mysql_db: str = "hana_customer_service"
    # 可选整串连接串：env 叫 DATABASE_URL（.env 注释里的文档名）；DATABASE_URL_OVERRIDE 也兼容
    database_url_override: str = Field(
        default="", validation_alias=AliasChoices("DATABASE_URL", "DATABASE_URL_OVERRIDE")
    )

    # 应用
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    tokens_per_yuan: int = 1000

    # RAG 参数
    rag_top_k: int = 4
    rag_score_threshold: float = 0.55
    rag_chunk_size: int = 500
    rag_chunk_overlap: int = 80

    # 多轮上下文参数
    history_window: int = 10
    max_tool_rounds: int = 3
    embedding_batch_size: int = 16

    @property
    def database_url(self) -> str:
        """SQLAlchemy 连接串：优先 DATABASE_URL 整串，否则由 MYSQL_* 拼接（自动转义特殊字符）。"""
        if self.database_url_override and self._override_is_real(self.database_url_override):
            return self.database_url_override
        return (
            f"mysql+aiomysql://{quote_plus(self.mysql_user)}:{quote_plus(self.mysql_password)}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_db}?charset=utf8mb4"
        )

    @property
    def database_is_placeholder(self) -> bool:
        """账号密码是否仍是占位符（init_db / health 检查用）。"""
        if self.database_url_override:
            return not self._override_is_real(self.database_url_override)
        return self.mysql_password in ("", "CHANGE_ME") or self.mysql_user in ("", "<你的数据库用户名>")

    @staticmethod
    def _override_is_real(url: str) -> bool:
        return "CHANGE_ME" not in url and "<" not in url and "你的" not in url


@lru_cache
def get_settings() -> Settings:
    return Settings()
