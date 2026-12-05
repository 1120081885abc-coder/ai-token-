# hana AI 智能客服中转站

极简单页版，只保留 **AI 对话**：

- 内置知识库 + RAG，按模型真实 Token 用量扣费。
- 直接在对话中查询用户 Token 余额、累计充值和 Token 用量。
- 全链路基于 LangChain：`ChatOpenAI.astream` 流式生成、LangChain MCP Adapter 调用工具、`OpenAIEmbeddings` + `RecursiveCharacterTextSplitter` 构建 RAG。
- 数据实时读取 MySQL，不依赖单独的用户账务页面。

## 启动

```bash
python scripts/init_db.py   # 首次运行：建表、创建初始用户、从 Word 建立 RAG 索引
python run.py               # 启动后打开 http://localhost:8000
```

`.env` 只需配置模型 Key 和 MySQL 账号密码。初始化脚本会为张三和李四生成 UUID，并分别预置 99 元充值记录、99,000 Token。

## 目录

```text
app/
  main.py                FastAPI 入口，启动时校验并挂载 MCP
  api/routes_chat.py     对话、SSE 流式输出与 Token 扣费
  mcp_server.py          账务 MCP 服务（stdio）
  services/mcp_client.py stdio MCP 客户端配置（Agent 按请求拉起）
  services/tool_agent.py LangChain 工具调用循环（astream + MCP）
  api/routes_users.py     用户、充值与用量接口
  llm/client.py           ChatOpenAI 模型工厂
  services/rag.py         文本切分、索引与检索
  services/embeddings.py  LangChain OpenAIEmbeddings 封装
  services/vector_store.py 向量检索
  models.py               MySQL 数据表
frontend/
  src/views/ChatView.vue  对话页
knowledge/
  *.docx                 RAG 知识原文（直接编辑 Word）
scripts/init_db.py        建库、建表、从 Word 同步索引
```

## 数据与计费

- 用户、充值、会话、消息和 Token 用量写入 MySQL。
- Word 文档保存在 `knowledge/`，是知识原文；MySQL 只保存标题、切块和向量索引。
- 汇率：**1 元 = 1,000 Token**。
- AI 回复按模型返回的 `usage.total_tokens` 扣除；简单问候可能不扣 Token。
- 账务问题由大模型发起 MCP 工具调用，实时查询数据库，例如“张三有多少 Token？”“我充了多少钱？”“我用了多少 Token？”。
- `app.mcp_server` 通过 stdio 子进程运行，不使用 HTTP 挂载；`main.py` 启动时校验工具列表，`tool_agent.py` 在每次对话中动态拉起一个 MCP 会话并复用，结束后自动关闭。
- 修改 Word 后重新运行 `python scripts/init_db.py`，脚本会清空并重建 RAG 索引。

## 主要接口

| 接口 | 作用 |
|---|---|
| `POST /api/chat` | AI 对话，SSE 流式返回并扣 Token |
| `GET /api/users` | 用户列表 |
| `GET /api/users/{id}` | 单个用户账务 |
| `POST /api/users/{id}/recharge` | 充值 |
| `GET /api/users/{id}/usage` | Token 用量明细 |
| `GET /api/health` | 健康检查 |
