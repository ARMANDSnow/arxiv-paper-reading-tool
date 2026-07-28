# Iteration iter19 - 通用 Agent Runtime 与统一 Chat

## Context

现有 Deep Research 仍由固定 17 步 `research_steps` 驱动，而单篇论文 Chat、通用 Chat、Workspace Chat 和跨论文 QA 分别维护不同执行路径。`docs/react_tool_skill_migration_plan.md` 已确认目标：保留现有 assistant-ui Chatbox 和论文基础设施，执行层统一为不含论文业务语义的 Agent Loop，业务差异仅通过 system prompt、tools 和按需加载的 skills 提供。

工作树已有用户对 `backend/app/db/migrations/runner.py`、`backend/app/db/schema.py` 的修改以及若干本地诊断文件。本轮不覆盖或纳入这些改动，并尽量复用现有 Chat 表，避免修改脏的 schema 文件。

## Goals

- 从现有 `qa_agent.py` 提取通用、无业务语义的 tool-calling loop。
- 只向新 Agent 提供 Workspace/arXiv 搜索、摘要/全文读取和 skill load。
- 让现有 Chat 消息持久化和 assistant-ui 原生展示 tool-call。
- 让 Deep Research 走统一 Chat/Agent 路径，不再创建新的固定 17 步 topic Run。
- 保持单篇论文 Chat、普通 Chat、Workspace 绑定、消息分支和旧历史 Research Run 的读取兼容。

## Scope

- 通用 Agent Runtime、Tool Registry、Skill Registry。
- Chat API、消息 parts、SSE 和上下文重建。
- assistant-ui ChatThread 的原生 tool-call 展示。
- Chat route 从旧 `research_run` 创建切换为 Agent profile 选择。
- 后端单元/API 测试、strict mypy、前端 build 和文档 closeout。

## Acceptance Criteria

- Agent Loop 不包含 Workspace、论文、Citation、artifact 或 report 分支。
- 新 Agent 只暴露 `search_paper_from_workspace`、`search_paper_from_arxiv`、`read_abstract`、`read_complete_paper` 和 `load_skill`。
- tool call、参数、结果、错误和最终回答按顺序持久化并可恢复到 assistant-ui。
- Deep Research 不再创建 `research_runs/research_steps`，仍在现有 Chatbox 中执行。
- Workspace 搜索严格限定当前 Workspace；arXiv 读取不自动加入 Workspace。
- 单篇论文 Chat 和普通 Chat 继续工作。

## Plan

1. 建立通用 Runtime、工具/Skill Registry 和单元测试。
2. 扩展 Chat 消息 parts、上下文重建与 Agent SSE。
3. 改造 Chat route 和 assistant-ui tool-call UI。
4. 更新受影响测试并运行完整验证。
5. 更新迁移方案和 handoff，记录遗留风险。

## Risks And Questions

- assistant-ui 已支持 tool-call，但当前自定义 history/SSE adapter 仅传递文本和旧 Research Run data part。
- arXiv 全文首次读取可能触发 PDF 下载和 Docling，耗时仍受现有同步解析路径影响；工具接口保持单一，后续可在内部切换到持久化论文加工队列。
- 旧 Research Run/API 暂时保留供历史数据和项目功能读取，但不再由新 Deep Research 入口创建。
- 本轮不修改已有用户脏文件 `backend/app/db/migrations/runner.py` 和 `backend/app/db/schema.py`。

## Progress Notes

- 2026-07-28：完成现有代码 grounding，确认 `LLMClient.chat()`、`qa_agent.py` 循环骨架、typed Tool Registry、Workspace/论文 ACL、arXiv/PDF/Docling 服务和 assistant-ui 0.14.26 tool-call parts 可复用。
- 2026-07-28：新增不含业务分支的 `agent_runtime.py`，实现模型选择 action、工具调用、observation 回填和通用 turn/tool/deadline/repeated-call guard。
- 2026-07-28：新增五工具 Registry 和单一 `paper_research` Skill；Workspace 范围由 owner ACL 与允许论文 ID 双重约束，arXiv 候选保持会话级且不写入 Workspace。
- 2026-07-28：Chat route 改为无副作用 profile 选择，`/api/chat/runs` 统一执行 Agent；tool call/result 通过既有消息表持久化、恢复并经 SSE 发送。
- 2026-07-28：主页收敛为单一 assistant-ui Chatbox，移除活动 Workflow/Run bar/Task Center/Research Run renderer，保留旧 Run/API 仅供历史数据与项目功能读取。

## Closeout

Iter19 已完成目标范围。新 Agent Runtime 的循环层只依赖 LLM client、消息序列、通用 Tool Registry 和运行限制；论文、Workspace 与 Skill 语义均在适配器或 prompt 中。Deep Research 已从“创建固定 17 步 Run”变为同一 Chat Thread 上的 `deep_research` profile，普通 Chat、论文 Chat、Workspace Chat 和 Deep Research 不再维护不同执行循环或前端页面。

主要交付：

- `backend/app/services/agent_runtime.py`：唯一通用循环与停止原因。
- `backend/app/services/agent_tools.py`：五工具 schema、参数校验、ACL 和现有检索/PDF/Docling 适配。
- `backend/app/services/agent_skills/paper_research.md`：第一版唯一 Skill。
- `backend/app/services/conversations.py`、`chat_parts.py` 与 Chat API：Agent profile、tool part 持久化、provider history 重建和 SSE。
- `src/components/chat/chat-thread.tsx`、`src/features/chat/page.tsx` 与 App shell：assistant-ui 原生工具卡和单 Chatbox 活动路径。

验证结果：

- Agent/Chat/API 定向测试：`98 passed`。
- strict mypy：`Success: no issues found in 64 source files`。
- 前端生产构建：TypeScript 与 Vite build 通过。
- 全量后端：`168 passed, 1 failed`。唯一失败为旧 `test_topic_pipeline_completes_and_reuses_paper_document_with_injected_dependencies`：旧 Pipeline 在第 8 次领取后按既有 agent planner 短路、把后续步骤标成 skipped，而测试仍硬编码领取 17 次。相同失败已在当前提交的干净 clone 中复现，因此不是 Iter19 回归；本轮没有为了绿灯改写历史 Pipeline 行为。

遗留风险：

- 首次 `read_complete_paper` 仍可能同步等待 PDF 下载与 Docling；后续应在不改变工具 schema 的前提下接入 v10 持久化加工任务。
- 第一版复用 `chat_messages.content_parts_json`，没有新增独立 tool-schema snapshot 表；历史 tool call/result 可重建，但长期兼容还需要不可变工具/Skill 版本引用。
- 旧 Research Run/Workflow 代码和表仍服务历史项目与报告。物理删除属于 Phase 6，必须先明确历史数据迁移与回滚方案。
- 本轮未覆盖用户已有的 `backend/app/db/migrations/runner.py`、`backend/app/db/schema.py` 与本地诊断文件修改。
