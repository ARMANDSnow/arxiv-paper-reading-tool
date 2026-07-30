# arXiv 智能论文阅读工具

面向科研论文学习场景的课程演示版 MVP。当前前端保持 Chat、论文库、我的资料库三个主入口；资料库可建立 owner-only 研究项目，把 Run、论文和固定报告版本组织为可追溯主题簇、时间线与研究关系图。

## 技术栈

- 前端：Vite + React + TypeScript
- 后端：FastAPI + SQLite
- 阅读工作台：assistant-ui + Docling
- 智能能力：兼容 OpenAI Chat Completions；默认使用 DeepSeek V4 Flash。未配置密钥时，结构化解析与问答会明确返回“LLM 未配置”。

## 快速启动

安装依赖：

```powershell
npm ci
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

启动后端：

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload --port 8000
```

启动前端：

```bash
npm run dev
```

访问：

- 前端：http://127.0.0.1:5173
- 后端文档：http://127.0.0.1:8000/docs

## 环境变量

```dotenv
LLM_BASE_URL=https://api.deepseek.com
LLM_CHAT_MODEL=deepseek-v4-flash
LLM_API_KEY=your_api_key
LLM_JSON_RESPONSE_FORMAT=true
LLM_STREAMING=true
LLM_CONTEXT_WINDOW=131072
LLM_MAX_OUTPUT_TOKENS=4096
CHAT_HISTORY_TOKEN_BUDGET=12000
ARXIV_DEFAULT_CATEGORIES=cs.AI,cs.CL,cs.LG
SESSION_COOKIE_NAME=paperwiki_session
SESSION_TTL_SECONDS=604800
SESSION_COOKIE_SECURE=false
PAPER_PROCESSING_ENABLED=true
PAPER_PROCESSING_TIMEOUT_SECONDS=600
```

API Key 只从 `LLM_API_KEY` 环境变量读取。`CHAT_HISTORY_TOKEN_BUDGET` 是服务端统一的 Chat 历史 token 预算，默认 `12000`；客户端不能覆盖，实际纳入模型的历史仍会按当前 system prompt、用户消息、论文正文和输出预留后的剩余 context 自动缩小。登录 Session 默认保存在当前后端进程内存中，有效期为 7 天；进程重启会要求重新登录，多 worker/多实例部署前应将 `SessionStore` 替换为 Redis。生产 HTTPS 环境应设置 `SESSION_COOKIE_SECURE=true`。

论文来源抓取仍由用户在论文库手动触发；元数据入库或 PDF 上传成功后，系统会自动在后台完成 PDF 下载、Docling 解析、分块与索引。任务持久化在 SQLite 中，支持租约接管、有界重试和单篇失败隔离。`PAPER_PROCESSING_TIMEOUT_SECONDS` 是单篇 Docling 子进程的硬超时；测试或只读维护时可设 `PAPER_PROCESSING_ENABLED=false` 停用内嵌执行器，已排队任务不会丢失。

Chat 统一通过应用 SSE 返回消息与工具状态。通用 Agent Runtime 第一版使用非流式 OpenAI-compatible Chat Completions 完成每一轮 action 选择，再把 `tool.started`、`tool.completed` 和最终消息发给前端；它不依赖 provider 的流式 tool-call 支持。

普通 Chat、单篇论文 Chat、Workspace Chat 和 Deep Research 共用同一个 assistant-ui Chatbox 与同一个无业务语义 Agent Loop，差异只来自 system prompt、会话绑定、可用工具和按需加载的 Skill。单篇论文 Paper Chat 由服务端 thread 固定当前 `paper_id`，只开放当前论文概况和章节读取，不绑定 Workspace，也不经过 L1/L2 索引。Workspace Chat 继续使用原有 L1→L2→L3 路径。Deep Research 不再创建新的固定 17 步 `topic` Run，也不展示 7 阶段 Workflow；模型可按需调用 Workspace/arXiv 搜索、摘要/全文读取和 `load_skill`。旧 Research Run、项目 Artifact 和报告路由暂留用于历史数据读取，不进入新 Agent 的执行路径。缺少真实模型配置时会明确失败，不会生成伪调研数据。

## 数据库 schema

当前 schema version 11 支持 v2→v3→v4→v5→v6→v7→v8→v9→v10→v11 连续迁移。v10 新增持久化论文加工任务，v11 新增 owner-only Workspace 与 Chat 绑定；新 Agent 复用现有 Chat 表，没有增加重复的 workflow/step 表。更早的 `arxiv_id/file_path` v0 schema 不提供自动迁移；不得在未备份或未确认归属时重建这类用户数据库。开发新功能可显式设置独立 `DATABASE_PATH`。只有确认没有需要保留的数据后，才执行破坏性重建：

```powershell
.\.venv\Scripts\python.exe scripts\reset_database.py --database backend\data\arxiv_wiki.sqlite3 --apply
```

该命令会删除指定数据库及其 WAL/SHM 文件，并创建空的当前版本 schema。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests
.\.venv\Scripts\python.exe -m mypy
.\.venv\Scripts\python.exe scripts\performance_smoke.py
npm run build
npm run test:e2e
```

Iter16 增加离线研究质量评测。固定数据集、指标定义和付费边界见 [`evaluation/README.md`](evaluation/README.md)。仅校验数据并生成明确“未验证”的报告：

```bash
.venv/bin/python scripts/evaluate_research_quality.py \
  --dataset evaluation/gold/rag_citation_entailment_v1.jsonl \
  --output-json evaluation/reports/rag_citation_entailment_v1_validation.json \
  --output-markdown evaluation/reports/rag_citation_entailment_v1_validation.md \
  --threshold 0.90
```

认证性能 smoke 必须使用隔离数据库，先建立 120 篇测试 fixture，再启动指向该库的后端；`performance_smoke.py` 会自行注册临时用户并携带 Session Cookie，验证 100/100 并发与 Run 创建延迟。fixture 脚本拒绝写入 `/tmp` 之外的路径，不提供生产 seed API。

已配置真实 DeepSeek Key 时，可显式运行一次最小付费 Chat smoke：

```powershell
$env:RUN_REAL_LLM_TESTS="true"
.\.venv\Scripts\python.exe scripts\real_chat_smoke.py
```

真实 Deep Research smoke 需在启动后端前配置 `LLM_API_KEY`；使用非默认兼容服务时同时设置 `LLM_BASE_URL` 和 `LLM_CHAT_MODEL`，重启后端后在主页显式选择“深度研究”。`LLM_BASE_URL` 应指向 API 前缀（常见为以 `/v1` 结尾），客户端会追加 `/chat/completions`。该流程可能执行多轮模型调用、arXiv 请求以及 PDF/Docling 处理，运行前应确认费用与耗时。

## 后端结构

FastAPI 后端按 `api -> services -> repositories -> db` 分层；认证依赖从内存 Session 解析当前用户，业务层不信任客户端用户 ID。`main.py` 仅负责应用装配。详细职责、事务边界和兼容策略见 [`backend/app/ARCHITECTURE.md`](backend/app/ARCHITECTURE.md)。

## MVP 覆盖

- 论文手动导入与管理：用户触发 arXiv、USENIX、SIGOPS 抓取或本地上传，按 `source + source_id` 去重
- 后台全文加工：入库后自动下载 PDF、调用独立 Docling 子进程、分块并更新 FTS；任务可恢复、可超时终止且单篇失败不阻塞队列
- 内容寻址存储：PDF 按 SHA-256 去重缓存，Docling 解析结果与源文件 hash 绑定
- 论文结构化解析：从已解析正文生成 summary、concepts、methods、experiments Wiki 内容
- 论文 Wiki 与检索：标题、作者、关键词、类别、概念标签和 Wiki 检索
- 统一 Agent Chat：普通 Chat、单篇论文 Chat、Workspace Chat 和 Deep Research 共用消息树、SSE 与 assistant-ui Chatbox；`/api/chat/route` 只选择 Agent profile，不创建业务 Run
- 最小 Agent 工具：Paper Chat 只暴露当前论文概况与当前论文章节；Workspace/Deep Research 按各自范围暴露 Workspace/arXiv、索引、章节和 `load_skill`；ACL 在工具边界强制执行
- 上下文与工具记录：assistant tool call、参数、结果、错误和最终回答按真实顺序持久化为原生 `tool-call` content parts，可从历史消息重建下一轮模型输入
- 研究项目：在“我的资料库”管理 Run/论文/固定报告版本，查看 Coverage、主题簇、时间线、可键盘操作关系图、Artifact 版本和 Citation→Evidence，并支持 stale/inaccessible 投影与重新分析
- 单篇阅读工作台：PDF/解析文本/概要/笔记与 Chat 并排；桌面并排模式下阅读区和 Chat 各自滚动，Chat 输入框保持可见；Chat 自动识别当前论文，无需 Workspace 或用户重复输入论文编号，并支持消息编辑、重新生成、分支和服务端历史
- 后端跨论文问答：Agent 通过 FTS5 与语义重排搜索当前正文 Chunk，只允许引用已打开证据；当前无独立前端入口
- 学习管理：收藏、笔记、评论、阅读历史、关注主题和对比阅读
- 组件边界：Agent Runtime 只负责“模型选择 action → 调用工具 → 追加 observation → 继续/停止”；论文业务语义仅存在于 prompt、Skill 和工具适配器
- 离线质量验收：版本化 RAG Citation entailment/coverage gold set、strict prediction scorer、可选单请求 LLM judge、规范化 JSON/Markdown 报告；真实 judge 未授权运行时明确显示“未验证”
- 进阶预留：研究脉络、订阅推荐、概念知识图谱

## 产品规划

- Agentic Research 产品文档、Workflow UX/UI 规格与重构路线图：[docs/product/README.md](docs/product/README.md)

## 开发者包括：
柴英伦
王徽音
刘小菲
戴颀恩
丁宇轩
