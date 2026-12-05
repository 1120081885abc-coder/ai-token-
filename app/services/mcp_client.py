"""MCP stdio 客户端配置：由 Agent 代码按请求动态拉起账务 MCP 服务。"""
import os
import sys
from pathlib import Path

from langchain_mcp_adapters.client import MultiServerMCPClient

ROOT = Path(__file__).resolve().parents[2]
MCP_SERVER_NAME = "hana"

_client: MultiServerMCPClient | None = None


def get_mcp_client() -> MultiServerMCPClient:
    """返回全局 MCP 客户端；工具调用时再建立 stdio 会话并拉起子进程。"""
    global _client
    if _client is None:
        _client = MultiServerMCPClient(
            {
                MCP_SERVER_NAME: {
                    "command": sys.executable,
                    "args": ["-m", "app.mcp_server"],
                    "cwd": str(ROOT),
                    "env": {**os.environ, "PYTHONUTF8": "1"},
                    "transport": "stdio",
                }
            }
        )
    return _client
