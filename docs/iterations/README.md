# Iterations

Agent 续写入口：

- [Agent Handoff](../AGENT_HANDOFF.md)：当前状态、验证命令、风险和下一轮候选。
- [AGENTS.md](../../AGENTS.md)：agent 进入仓库后的工作流规则。

| Iteration | Title | Status | Notes |
| --- | --- | --- | --- |
| [iter26](iteration_iter26_paper_detail_split_scroll.md) | 论文详情并排区域独立滚动 | Complete | 桌面并排模式为阅读区和 Paper Chat 提供独立滚动，保持 Chat 输入框可见。 |
| [iter25](iteration_iter25_simple-paper-chat.md) | 简化单篇论文 Paper Chat | Complete | Paper Chat 固定当前论文，直接按需读取概况与原文章节，不再依赖 Workspace 或 L1/L2 索引。 |
| [iter24](iteration_iter24_project-paper-bulk-add.md) | 研究项目论文选择与批量添加 | Complete | 项目入口保留目标项目，论文列表支持勾选/全选/批量添加，详情页支持单篇添加与所属项目状态。 |
| [iter23](iteration_iter23_pdf-fast-parser-benchmark.md) | PDF 快速解析与可复现测速 | Complete | 同组 4 篇实测总耗时从 93.071 秒降至 4.002 秒，减少 95.7%；质量不合格自动回退 Docling。 |
| [iter22](iteration_iter22_remove-legacy-pipeline-tests.md) | 删除旧流水线测试 | Complete | 删除固定 Topic Pipeline、Project Analysis 与 deterministic Harness 测试；保留当前功能测试，139 项可正常收集。 |
| [iter21](iteration_iter21_unified-chat-entry.md) | 统一 Chat 入口 | Complete | 删除前端普通/深入/自动三档选择与自动路由请求；通用 Chat 统一按需使用 Agent 工具，Paper Chat profile 由后端按 thread 类型决定。 |
| [iter20](iteration_iter20_chat-history-budget.md) | Chat 历史预算后端统一配置 | Complete | `CHAT_HISTORY_TOKEN_BUDGET` 成为唯一运行时入口；前端与 Chat 请求契约不再发送预算，数据库列只保留服务端快照语义。 |
| [iter20](iteration_iter20_context-engineering-design.md) | Task 3 Context Engineering 方案设计 | Design Complete | 彻底废止 RAG/Chunk，基于 PaperSection 设计 L1/L2/L3 Workspace 上下文、Section Evidence、可追溯会话压缩、事实核验与分阶段实施方案；尚未进入代码实现。 |
| [iter19](iteration_iter19_generic_agent_runtime.md) | 通用 Agent Runtime 与统一 Chat | Complete | 复用 assistant-ui Chatbox，建立无业务语义 Loop、五个最小工具与 Skill Loader，Deep Research 不再创建固定 17 步 topic Run；98 项定向测试、strict mypy 与 build 通过。 |
| [iter18](iteration_iter18_workspace-chat-context.md) | Workspace Chat Context | Complete | Owner-only Workspace context, composer-level pre-message binding, and persisted Chat context. |
| [iter17](iteration_iter17_async-paper-processing.md) | 去 Agent 化与异步论文加工基建 | Complete | schema v10 持久化加工任务；手动导入/上传后自动异步下载、子进程 Docling、分块索引，含总超时、租约栅栏、有界重试和失败隔离；158 tests、mypy、build 通过。 |
| [iter16](iteration_iter16_research-quality-evaluation.md) | 可复现研究质量评测与验收证据 | Complete | 5 篇公开论文/60 案例 gold set、离线 strict judge/scorer、认证 120 论文/100 并发 smoke、重启恢复与连续三视口演示；真实 judge 未授权，质量阈值明确未验证。 |
| [iter15](iteration_iter15_research-landscape-projects.md) | 可追溯研究脉络、主题簇与项目化资料库 | Complete | schema v9、owner-only 研究项目、项目级版本 Artifact/DAG、七步 Project workflow、主题簇/时间线/图谱、资料库 UI 与 Workflow 降噪；120 tests、mypy、build、9 项 Playwright 通过。 |
| [iter15 前端审计](iteration_frontend-audit-2026-07-17.md) | 真实网页走查与 Bug 修复 | Complete | fresh v9 与 iter15 真实数据副本三视口走查、普通 Chat/全文 Paper Chat 真模型验证；修复时间、状态、触点、时间线、内部 ID 和长列表体验；122 tests、mypy、build、9 项 Playwright 通过。 |
| [iter14](iteration_iter14_cited-research-synthesis.md) | 可追溯调研综合与研究报告 | Complete | schema v8、durable Evidence/Citation/model ledger、17 步综合、严格引用验证、版本化报告与响应式引用交互；112 tests、mypy、build、6 项 Playwright 和真实 arXiv/PDF/Docling/模型 smoke 通过。 |
| [iter13](iteration_iter13_topic-research-pipeline.md) | 主题调研数据链路 | Complete | schema v7、版本化 Artifact/Run Paper、Tool Registry、五 Agent、十步 topic workflow、预算 Decision 与真实数据 UI；102 tests、mypy、build、6 项 Playwright 和真实 arXiv smoke 通过。 |
| [iter12](iteration_iter12_chat-run-workflow.md) | Chat 接入 Research Run 与 Workflow UI | Complete | schema v6、原子 Chat 路由、assistant-ui Run data part、实时 Workflow；92 tests、strict mypy、build 和三视口 Playwright 通过。 |
| [iter11](iteration_iter11_research-run-harness.md) | Research Run 与可恢复 Harness | Complete | schema v5、fenced lease 单 worker、SSE 续传、Decision、任务中心与 Run 页；80 tests、strict mypy、build 和 2 Playwright 通过。 |
| [iter10](iteration_iter10_upload-visibility.md) | 用户上传归属与可见性 | Complete | schema v4、默认私有/显式公开上传、全读取链路访问控制；70 tests、strict mypy 和前端 build 通过。 |
| [iter09](iteration_iter09_session-user-isolation.md) | Session 登录与跨用户数据隔离 | Complete | 内存 SessionStore、Argon2 登录、CurrentUser、schema v3 migration 与跨用户隔离；67 tests、strict mypy 和前端 build 通过。 |
| [iter08](iteration_iter08_backend-layer-refactor.md) | 后端分层与迁移基础重构 | Complete | Router/Service/Repository/db 分层、兼容 facade 与 migration runner；61 tests、strict mypy 和前端 build 通过。 |
| [iter07](iteration_iter07_general-chat-foundation.md) | 通用持久化 Chat 基础 | Complete | 通用线程、真实模型多轮对话、assistant-ui 首页与显式 Fork；59 tests 与真实 DeepSeek smoke 通过。 |
| [iter06](iteration_iter06_pr-review-hardening.md) | PR 评审阻断问题修复 | Complete | 修复 SSRF、schema 重建门禁、严格来源身份、状态一致性和消息 ID 冲突；56 tests 与 100 并发 smoke 通过。 |
| [iter05](iteration_iter05_agent-storage-integration.md) | Agent 与新存储架构合并 | Complete | 以内容寻址 PDF/Docling 文档为唯一正文源，适配 Chunk、FTS5 与真实 Agent；47 tests 与 100 并发 smoke 通过。 |
| [iter04](iteration_iter04_agentic-cross-paper-qa.md) | Agent 驱动的跨论文知识库探索 | Complete | 只读论文库工具、多轮 tool calling、引用白名单、真实模型可观测性、可靠性修复与 gpt-5.5-medium 真实 smoke 已完成。 |
| [iter03](iteration_iter03_fts5-chunk-retrieval.md) | FTS5 Chunk 检索性能优化 | Complete | FTS5 trigram chunk prefilter、旧库 backfill、同步写入/fallback、scoped QA/search 和测试覆盖已完成。 |
| [iter02](iteration_iter02_traceable-fulltext-chunks.md) | 正文解析与可追溯 Chunk 知识链路 | Complete | 正文/metadata chunks、chunk-first 检索问答、chunks API、详情页片段展示和安全限制已完成。 |
| [iter01](iteration_iter01_core-reliability.md) | 可信知识链路与稳定性修复 | Complete | 核心契约、mock 策略、SQLite 并发可靠性、订阅入口与测试基线已完成。 |
