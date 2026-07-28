# Iteration iter20 - Task 3 Context Engineering 方案设计

## Context

Task 3 要求为论文研究提供可压缩但可回溯的上下文，包含 Workspace 级论文索引、结构化摘要、原始证据按需加载和最终事实核验。用户进一步明确：Chunk/RAG 链路整体废止，不存在继续保留或兼容的 Chunk 方案。随后新增的 `task3/SoarAlto.index.md` 明确了 L2 的目标产物形态。

## Goals

- 基于当前 Task 2 通用 Agent Runtime 设计 Task 3。
- 明确要求彻底废止 `paper_chunks`、FTS、向量检索和 chunk-bound Evidence，不保留兼容路径。
- 设计 PaperDocument -> PaperSection -> `*.index.md` + Evidence sidecar -> Workspace L1 Index 的独立链路。
- 给出可追溯会话压缩、事实核验、任务调度和验收方案。

## Scope

- 只生成方案设计文档。
- 不修改数据库 schema、后端、前端或现有 Agent Tool。
- 不运行付费模型、PDF 解析或完整工程测试。

## Acceptance Criteria

- 方案明确描述 L1/L2/L3 上下文，并以 `SoarAlto.index.md` 为 L2 样例。
- Evidence 基于 `(paper_id, section_id)`、source_hash 和 Section 内字符区间，不包含 chunk_id。
- 说明当前 Runtime 没有 SubAgent/并行工具执行，并给出迁移后可落地的任务策略。
- 包含数据模型、工具、上下文组装、staleness、实施阶段和测试计划。

## Closeout

方案已写入 [`docs/product/task3_context_engineering_design.md`](../product/task3_context_engineering_design.md)。

核心决策：

- Chunk/RAG 链路彻底下线：停止写入，删除依赖它的服务、工具、API、前端入口、测试夹具、表和索引。
- `paper_sections` 收敛为极简 KV：主键 `(paper_id, section_id)`，值为完整章节 `content`。
- `source_hash` 只由 `paper_documents` 和 Evidence/Index sidecar 保存；正文更新时整体替换当前论文的 Section KV，旧 Evidence 自动 stale。
- 不持久化章节树、parent/level、标题、别名、页码或全文字符区间；章节引用只在读取时做轻量规范化。
- Workspace Spec 使用严格 JSON；L2 允许模型直接产出 `*.index.md`，服务器解析并生成结构化 sidecar 后才能生效。
- Agent 使用 L1 Index、L2 `*.index.md`、L3 Section 原文逐级加载。
- L2 Content 的 `(n.m)` 是索引条目 ID，不是论文原始章节号；原始章节定位由 sidecar 保存。
- Chat 压缩结果必须引用原始 Message ID 或 Section Evidence，不能覆盖原消息。
- 不建设通用 SubAgent 平台，使用独立的 Workspace/Paper 构建任务实现失败隔离；完成 Chunk/RAG 下线和正确性验证后再增加有限并发。

Validation：

- 仅文档变更。
- 已检查 `paper_sections` 仅保留 `(paper_id, section_id) -> content`，Evidence 使用 Section 内区间且不包含 `chunk_id`；迁移阶段删除旧 Chunk/RAG 结构，不维护兼容路径。
