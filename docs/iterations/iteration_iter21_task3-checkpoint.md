# Task 3 Checkpoint 封存说明

**日期：** 2026-07-28  
**分支：** `codex/task3-context-engineering`  
**状态：** Checkpoint，未宣称 Task 3 完成  
**推送状态：** 等待用户确认后再 commit/push

## 1. 本次封存目的

本文件用于封存当前工作区中已经形成的 Task 3 Context Engineering 基础实现，便于后续人员继续工作。

本次不继续实现以下未完成内容：

- Context Snapshot；
- Evidence/Claim 最终事实核验；
- 完整 Context Console 前端；
- 旧 Research Run/Step/Report/Citation-DAG 路径的彻底删除；
- Chunk/RAG/FTS 遗留生产路径与旧测试的全面清理。

当前提交应被理解为**实现中间状态的工程 checkpoint**，不能理解为 `task3_design.md` 的最终验收版本。

## 2. 当前已经形成的基础能力

### 2.1 L3 Section 存储

当前已经加入或接通：

- `paper_sections(paper_id, section_id, content)` 极简 KV 存储；
- 章节切分、章节 ID 规范化和按 `(paper_id, section_id)` 读取；
- Paper 文档解析后生成 Section KV；
- Section Evidence 使用精确 quote、位置和 hash；
- Paper Section API：
  - `GET /api/papers/{paper_id}/sections`
  - `GET /api/papers/{paper_id}/sections/{section_id}`

### 2.2 Workspace-scoped L2

当前已经形成：

- `workspace_paper_indexes(workspace_id, paper_id, ...)`；
- 不再以 paper-global L2 作为新的存储目标；
- Workspace Context Spec、Spec version/hash；
- L2 Markdown 解析；
- Header/Content 字段校验；
- `(n.m) [原文]` 条目顺序和唯一性校验；
- Section Evidence 精确定位校验；
- source hash 和 Spec hash 变化后的 stale 判断。

### 2.3 Workspace L1

当前已经形成：

- `workspace_context_indexes`；
- 从当前 Workspace 范围内、当前 source hash、当前 Spec 下的已完成 L2 确定性渲染 L1；
- Workspace fingerprint；
- Workspace 论文范围、L2 状态和 L1 状态的后端读取接口；
- Workspace Context Index 工具读取入口。

### 2.4 Builder 顺序门禁

当前 Builder 已经具有明确的工具顺序状态：

```text
list_paper_sections
    -> read_paper_section
    -> submit_paper_index
```

未列出 Section Catalog 时读取 Section 会返回：

```text
list_paper_sections_first
```

未读取任何 Section 时提交会返回：

```text
read_paper_section_first
```

服务器端 L2 Markdown/Evidence admission 仍然是最终权威，不能因为模型提交了 Markdown 就直接视为有效。

### 2.5 Durable Workspace Build 基础

当前已经加入：

- `workspace_build_jobs`；
- `workspace_paper_index_tasks`；
- Job 去重；
- lease、heartbeat 和过期恢复基础；
- 每篇论文独立任务状态；
- 有限重试字段；
- 单篇失败记录；
- L1 render 前检查任务是否仍为 `queued/running`；
- `ThreadPoolExecutor` bounded worker 基础；
- 每个 Paper worker 使用独立 SQLite connection；
- 构建前后重新检查 Workspace scope、ACL、文档 ready 状态和 source hash。

该状态机仍需要后续专门测试和稳定性修复，当前不能宣称已经完成全部构建验收。

### 2.6 Workspace Chat 工具基础

当前已经注册或接通：

- `read_workspace_index`；
- `read_paper_index`；
- `list_paper_sections`；
- `read_paper_section`；
- Workspace scope 检查；
- L1/L2/L3 的部分顺序门禁；
- `agent_runtime.py` 仍保持通用，没有加入 Workspace/Paper/Section 业务分支。

## 3. 尚未完成的核心内容

### 3.1 Context Snapshot：未完成

虽然 schema 中已经存在 `chat_context_snapshots`，但目前没有完整业务实现：

- 没有 Snapshot 构建服务；
- 没有校验 source message 是否属于当前 thread；
- 没有校验 Snapshot 中的 Paper Fact 是否绑定有效 Section Evidence；
- 没有读取 latest valid Snapshot；
- 没有将 Snapshot 注入模型上下文；
- 没有 Snapshot 的 stale/inaccessible/invalid 解析流程。

### 3.2 最终事实核验：未完成

虽然 schema 中已经存在 `chat_claim_verifications`，但目前没有完整业务实现：

- `verify_evidence` 尚未作为正式 Agent Tool 接入；
- `verify_research_claims` 尚未作为正式 Agent Tool 接入；
- locator 状态尚未完整持久化；
- semantic judge 状态尚未完整持久化；
- `supported/partially_supported/unsupported` 尚未接入最终回答流程；
- UI/API 尚未展示完整 Claim Verification 结果。

### 3.3 Paper Chat Workspace 契约：部分完成

已经要求新建 Paper Chat 传入 `workspace_id`，但仍需后续完成：

- Paper Chat 使用完整的 L1 -> L2 -> L3 system prompt；
- 已有 Paper Chat 在论文移出 Workspace 后隐藏或拒绝；
- Paper Chat 前端创建前选择包含该论文的 Workspace；
- `AgentToolContext` 增加并传递 `thread_id`；
- Paper -> Workspace discovery API 的完整前后端接入。

### 3.4 前端 Context Console：未完成

当前 Workspace 页面仍主要是 Workspace 创建、L1 状态和构建按钮的基础页面，尚不是 `task3_design.md` 要求的完整 Context Console。

尚缺：

- Spec JSON 编辑；
- Spec version/hash/hints 展示；
- Durable Build Job phase；
- 每篇 Paper Task 的 retry/error 状态；
- 每篇 L2 Markdown、source hash、Evidence locator；
- L3 Section 导航；
- Snapshot 和 Claim Verification 摘要。

Paper Detail 仍有待清理的 paper-global L2 UI/API/hook 依赖，后续必须改为 Workspace-scoped L2。

### 3.5 旧路径退休：未完成

当前仓库仍包含旧路径的代码、前端入口或测试，包括但不限于：

- Research Run/Step/Report/Citation-DAG 相关服务、仓库和测试；
- 旧研究前端路由；
- `/runs/*` 和报告/项目分析页面；
- “新建研究”入口；
- `qa_agent.py` 和旧 QA 测试；
- 旧的 global L2 API/hook/UI；
- 部分旧 FTS/RAG/embedding/vector 相关历史实现或测试命名。

schema v15 已经开始退休旧研究表，但代码层和前端层尚未全部清理。

## 4. 工作区混合改动说明

当前工作区不是一个只包含“已完成 Task 3 基础”的干净 diff，而是多个阶段改动混合在一起，包含：

1. Task 3 L3/L2/L1 基础实现；
2. Workspace Build Job 和 executor 改动；
3. Paper Chat Workspace 绑定改动；
4. 旧 Research/QA/RAG 路径的部分迁移或修改；
5. 前端 Paper Detail、Workspace、Chat、Research 页面和 hooks 的混合改动；
6. schema/migration 变更；
7. 测试文件的同步修改；
8. 文档和本地验证产物。

由于这些改动之间存在 import、schema、API 和测试依赖关系，本次不进行大范围 reset、checkout、clean，也不尝试凭文件名粗暴拆分。后续人员必须先阅读：

- `docs/product/task3_design.md`
- `docs/iterations/iteration_iter21_task3-implementation-handoff.md`
- 本文件

再决定是基于当前 checkpoint 继续，还是另建分支进行细粒度拆分。

## 5. 本次 smoke 验证结论

本次曾尝试构造一个最小用户场景：

```text
创建用户
-> 创建论文集合
-> 加入论文
-> 创建 Workspace
-> 准备 Section KV
-> 提交 Workspace-scoped L2
-> 渲染 L1
-> read_workspace_index
-> read_paper_index
-> list_paper_sections
-> read_paper_section
-> 组织一次回答
```

由于用户要求停止检查，本次不再继续定位模拟输入与当前 L2 parser/admission 约束之间的差异，也不把该次尝试标记为通过。

因此，当前文档对 smoke 验证的准确结论是：

> **已有三级工具链和 Workspace-scoped 数据结构已经接通，但本次独立用户模拟尚未形成可签字的通过结果。**

后续继续工作时，第一步应重新编写一个严格符合当前 L2 parser 和 Evidence admission 约束的 fixture，并单独验证：

```text
L1 completed
L2 completed
L3 section readable
read_paper_index before L1 -> read_workspace_index_first
```

## 6. 当前可接受的封存结论

本 checkpoint 可以封存为：

> Task 3 的 L3 Section、Workspace-scoped L2、Workspace L1、Builder 工具顺序门禁、Workspace Build Job 基础和部分三级 Chat 工具已经形成；Phase 4 Snapshot/Claim Verification、完整前端 Context Console、Paper Chat 完整 Workspace 契约和旧产品路径退休仍未完成。

不得在后续文档、演示或提交说明中写成：

- “Task 3 已完成”；
- “所有验收测试已通过”；
- “Workspace Chat 端到端 smoke 已通过”；
- “Chunk/RAG/旧 Research 路径已经完全删除”。

## 7. 用户确认后的封存动作

收到用户确认后，只执行以下动作：

1. 检查本文件已写入；
2. 将当前工作区整体作为 checkpoint commit；
3. commit message 使用明确的中间状态标识，例如：

   ```text
   chore: checkpoint task3 context engineering foundation
   ```

4. 推送当前分支：

   ```text
   codex/task3-context-engineering
   ```

5. 不在该动作中继续实现新功能，不恢复旧架构，不宣称最终完成。

