# Task 3 方案设计：可追溯的论文 Context Engineering

## 1. 文档状态

- 工作分支：`codex/task3-context-engineering`
- 实现基线：`3be2944`（`codex/task2-deliverable`）
- 设计日期：2026-07-28
- 当前状态：实施中；L3、Workspace Spec、L2 准入、L1 渲染、分层工具和持久化构建任务已有部分实现，但尚未达到可对用户宣称“完成”的状态

> 2026-07-30 更新：本文关于 Workspace L1/L2/L3 的设计仍适用于 Workspace Chat；其中“Paper Chat 必须绑定 Workspace”的旧方案已由 Iter25 取代。现在单篇 Paper Chat 固定 thread 的当前论文，直接按需读取概况和原文章节，不使用 Workspace 或 L1/L2。
- 设计对象：Workspace 论文索引、按需上下文加载、原文回溯与事实核验
- 实现交接：[`iteration_iter21_task3-implementation-handoff.md`](../iterations/iteration_iter21_task3-implementation-handoff.md)

### 1.1 文档使用规则

本文档继续作为 Task 3 的设计权威；上述交接记录是 2026-07-28 的实现状态、阻塞项和验证要求的权威。若设计中的“建议”与已确认的实施约束不一致，以本节和交接记录中的约束为准，并在后续实现完成时同步更新本文档。

当前数据库目标版本为 schema v15。v12--v14 建立了章节、上下文索引、快照和构建任务基础；v15 将研究项目收敛为论文集合，并删除已退休的 Run/Step/Report/Citation 工作流表。

## 2. 核心结论

新的 Context Engineering 主链路独立建立在以下数据之上：

```text
PDF Asset
  -> PaperDocument(content_markdown + structure_json + source_hash)
  -> PaperSection（按章节保存的原文）
  -> Paper Index Entry（*.index.md + Section Evidence sidecar）
  -> Workspace Context Index（L1 Markdown）
  -> Agent 按 L1/L2/L3 逐级加载
```

三级上下文定义如下：

1. **L1 简短概览**：用于在 Workspace 全量论文中快速判断相关性。
2. **L2 论文索引条目**：以 `SoarAlto.index.md` 这类 Markdown 作为人和模型都能直接阅读的结构化摘要，包含 Header 元数据和 Content 证据条目。
3. **L3 原始证据**：通过 `(paper_id, section_id)` 读取当前论文原文章节。`paper_sections` 只保存该 KV；`source_hash`、Quote 和相对章节字符区间属于 Evidence sidecar，而不是 Section 表或内部章节树。

目标模型上下文只放研究目标、最新有效且可追溯的会话压缩结果、L1 索引的受控部分和最近原始消息尾部。L2、L3 必须通过工具按需加载，禁止默认向模型发送全文。

## 3. 当前基线与主要差距

### 3.1 可直接复用的能力

当前工作树已实现或部分实现：

- [`agent_runtime.py`](../../backend/app/services/agent_runtime.py)：通用模型/工具循环、轮数与工具预算。
- [`paper_sections.py`](../../backend/app/services/paper_sections.py) 与 [`paper_sections.py`](../../backend/app/repositories/paper_sections.py)：极简 `(paper_id, section_id) -> content` Section KV、Markdown Heading 切分、引用规范化和 Quote 精确/唯一空白归一化校验。
- [`documents.py`](../../backend/app/services/documents.py)：Docling 解析结果、`content_markdown`、`structure_json`、`source_hash`，并在成功解析后整体替换当前 Section KV、标记依赖 L1/L2 stale。
- [`context_specs.py`](../../backend/app/services/context_specs.py)、[`context_indexes.py`](../../backend/app/services/context_indexes.py) 与 [`context_indexes.py`](../../backend/app/repositories/context_indexes.py)：严格 Workspace Spec、受限 hint、L2 Markdown/sidecar 准入、Evidence 校验、Workspace 范围内 L2 存储和确定性 L1 渲染。
- [`workspaces.py`](../../backend/app/repositories/workspaces.py)：owner-scoped Workspace 与论文范围解析。
- [`context_builder.py`](../../backend/app/services/context_builder.py)：只暴露 `list_paper_sections`、`read_paper_section`、`submit_paper_index` 的 L2 Builder，并复用通用 Runtime。
- [`agent_tools.py`](../../backend/app/services/agent_tools.py)：L1 `read_workspace_index`、L2 `read_paper_index`、L3 `list_paper_sections` / `read_paper_section`，并已有 L1 -> L2 -> L3 工具门禁。
- [`workspace_builds.py`](../../backend/app/repositories/workspace_builds.py) 与 [`workspace_builds.py`](../../backend/app/services/workspace_builds.py)：持久化 build job、去重、租约、恢复、心跳、逐论文任务和构建状态 API。
- [`conversations.py`](../../backend/app/services/conversations.py) 与 Chat trace UI：消息树、工具调用持久化、Workspace 上下文组装和实际工具调用展示。

### 3.2 当前能力不能直接满足 Task 3 的原因

1. 旧 Chunk/RAG、全文游标读取和 Research Run/Report 路径仍有生产模块、API、前端入口、测试和文案残留；它们必须删除或完全断开，不能为旧测试保留兼容路径。
2. Paper Chat 的服务层已要求绑定包含该论文的 Workspace，但 `POST /api/papers/{paper_id}/chat/threads` 仍拒绝传入 `workspace_id`；它必须改为透传 Workspace，并将论文不存在映射为 404、Workspace 缺失或越界映射为 422。
3. 当前 `paper_sections`、L2 准入、L1 渲染和持久化 build job 已存在，但 `workspace_builds` 的导入不一致会阻止应用启动；构建执行器仍是顺序处理，可能在任务重入队后过早渲染或完成。
4. Builder 目前只用提示词要求先读目录；`BuilderContext` 尚未持久记录 `listed_sections`，因此未强制 `list_paper_sections` 在前，亦未在提交前确保至少读过一个相关 Section。
5. 快照和 Claim 核验表已存在，但 `context_compaction`、`verify_evidence`、`verify_research_claims`、快照注入和 UI 状态展示尚未实现；当前 `_select_history` 仍只保留最近消息。
6. 前端仍保留 paper-global L2 调用和独立“构建 L2”入口；Paper Detail 还不能发现可包含本论文的 Workspace 并强制用户选择其一。
7. 当前 Paper Chat 使用独立的 L2 -> L3 提示词；它必须采用与 Workspace Chat 相同的强制 L1 -> L2 -> L3 路径。`get_thread()` 和 `list_threads()` 还需拒绝或隐藏论文已不再属于其 Workspace 的会话。

## 4. 明确的非目标

本轮设计不做以下事情：

- 不保留现有 `paper_chunks`、FTS、向量检索或 RAG 功能。
- 不把 `paper_chunks` 改名后继续使用；迁移完成后删除相关表、索引、接口、工具和前端入口。
- 不提供任何向量相似度搜索替代实现；Workspace 只使用 L1/L2 的结构化文本字段和确定性定位。
- 不恢复固定 17 步 Research Workflow。
- 不把论文研究业务状态写进通用 `agent_runtime.py`。
- 不保存或展示模型隐藏的 chain-of-thought。
- 不在第一版引入通用 SubAgent 平台、跨机器调度或复杂 DAG 引擎。
- L2 不得存在全局 endpoint、全局存储或全局缓存替代品；同一论文在不同 Workspace Spec 下可以且应当有不同 L2。
- `paper_sections` 不得增加章节树、父子关系、别名、页码映射、字符范围、section hash 或版本列。
- 研究项目只是一组论文集合；Run、Step、Report、Citation DAG 不是产品路径。

### 4.1 实施红线

- 不得为修复旧测试、旧 UI 或临时演示重新引入 Chunk、FTS、embedding、vector、全文游标读取或 RAG 兼容路径。
- 不得用全局 `paper_context_indexes` 或等价结构替代 Workspace-scoped L2。
- 不得在任一 Paper Index Task 仍处于 `queued`、`running` 或重试等待时渲染 L1 或完成 Build Job。
- 不得静默读取 source hash、Spec、Workspace scope 或 ACL 已失效的 L2。
- 不得在不包含该论文的 Workspace 外创建或读取 Paper Chat。
- 不得接收未经 Markdown 解析、source hash 校验和逐条 Section Evidence 精确校验的模型 L2 输出。
- 不得以模糊 Quote 匹配、跨章节拼接或“看起来相近”的文本作为 Evidence。
- 不得在生成 Snapshot 后删除、覆盖或重写原始 `chat_messages`。
- 不得把 enqueue 的 HTTP 成功响应当作已完成构建；必须检查持久化 job、task、L2 和 L1 记录。

## 5. 设计原则

### 5.1 原文是唯一事实源

章节和证据必须从当前持久化的 `paper_documents.content_markdown` 派生。`structure_json` 仅用于辅助识别层级、标题和页码，不作为独立事实文本。

### 5.2 摘要可以压缩，证据不能丢失

L1/L2 可以由模型概括，但所有论文事实都必须绑定 `SectionEvidenceRef`。L2 的 Markdown 是可读的索引产物，不是原文数据库；`[原文]` 后面的句子必须经过服务器验证。索引不能覆盖或替换原始 PaperDocument、PaperSection 或 Chat Message。

### 5.3 Section 存储保持简单

`paper_sections` 只承担“按章节读取当前正文”的职责，不承担章节树、页码映射、别名目录或历史版本管理。其逻辑模型就是：

```text
key   = paper_id + section_id
value = content
```

`section_id` 优先使用论文中已有的章节编号并做轻量规范化，例如 `6-7` 规范化为 `6.7`。无编号章节按文档顺序使用确定性的 `u1`、`u2`。标题直接保留在 `content` 首行，不再额外维护内部 `sec_0001`、父子关系或别名表。

### 5.4 模糊匹配只能帮助定位，不能帮助“证明”

- 章节引用只允许包装符清理、编号规范化和唯一候选提示，不持久化别名，也不自动采用模糊匹配结果。
- Evidence Quote 不允许 Levenshtein 模糊通过。
- 原文引用只接受精确匹配，或唯一的空白归一化匹配。

### 5.5 Runtime 保持通用

L1/L2/L3 策略放在 Tool、Skill 和 System Prompt 中。`agent_runtime.py` 仍只负责模型调用、工具执行、消息追加和通用预算。

## 6. 总体架构

```text
论文加工
  PDF/Source
    -> Docling
    -> PaperDocument
    -> Section Extractor
    -> Current PaperSection KV

Workspace 索引构建
  Workspace Scope
    -> Spec Hint Collector
    -> Workspace Spec Generator
    -> Spec Validator
    -> Per-paper Index Builder
    -> Evidence Validator
    -> Paper Index Markdown Validator
    -> L1 Workspace Index Renderer

在线研究
  User Question
    -> Agent Runtime
    -> L1: read_workspace_index
    -> L2: read_paper_index
    -> L3: read_paper_section
    -> Final Claim Verification
    -> Answer with traceable locators

会话压缩
  Original Chat Messages
    -> Context Snapshot
    -> source_message_ids + evidence_refs
    -> Snapshot + recent raw tail
```

## 7. PaperSection：独立章节存储

### 7.1 推荐数据结构

schema v12 已新增极简 `paper_sections`。旧 RAG 专用的 `paper_chunks`、FTS 表、向量字段、检索接口和相关索引仍须随 Phase 0 收尾彻底删除，不得留下兼容路径：

```sql
CREATE TABLE paper_sections (
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    section_id TEXT NOT NULL,
    content TEXT NOT NULL,
    PRIMARY KEY (paper_id, section_id)
);
```

关键约束：

- `content` 保存标题和该章节完整正文，是唯一的章节级读取值。
- `paper_sections` 始终表示 `paper_documents` 的当前版本；正文更新时，在同一事务中整体替换该论文的 Section KV。
- 正文版本只由 `paper_documents.source_hash` 管理，不在每个 Section 行重复保存。
- 历史 Evidence 仍保留自己的 `source_hash`；它与当前 `paper_documents.source_hash` 不一致时直接标记为 `stale`，不尝试绑定到新章节。
- 不在此表保存父子层级、标题、别名、页码、全文字符区间、内容哈希或创建时间。这些字段不属于按章节读取的必要状态。

### 7.2 章节抽取规则

按以下规则生成 KV：

1. 从 `content_markdown` 的 Markdown Heading 切分章节，不能按固定长度切分。
2. 有明确编号时，将编号规范化为 `section_id`，例如 `6-7`、`§6.7`、`Section 6.7` 都得到 `6.7`。
3. 常见无数字章节使用稳定名称，如 `abstract`、`references`；其他无编号章节按顺序使用 `u1`、`u2`。
4. `content` 从当前 Heading 开始保存，到下一个 Heading 之前结束；不构造父子章节树。
5. 如果解析结果产生重复 `section_id`，构建失败并进入人工或规则修正，不静默覆盖。
6. 对没有可靠 Heading 的文档使用保守 fallback：`abstract`、`body`、`references`。

以下形式只在读取请求进入时做轻量规范化，不生成或持久化别名记录：

```text
6.7
6-7
§6.7
$6.7
Section 6.7
VI.G
Introduction
```

### 7.3 章节定位策略

`read_paper_section` 对输入先去除 `Section`、`Sec.`、`§`、`$` 等包装，并将 `6-7` 规范化为 `6.7`，然后精确查询 `(paper_id, section_id)`。

标题搜索不是 `paper_sections` 的持久化索引能力。确有需要时，可以临时扫描各 Section `content` 首行并返回候选；无唯一结果时必须让调用方重试，不能自动猜测。Evidence 创建和校验只接受明确的 `section_id`。

## 8. Section Evidence 模型

新的 Evidence 使用独立的 `section_evidence` 表。schema v14 已建立该表；schema v15 已删除与已退休 Run/Step/Report 工作流绑定的 `research_evidence` / `research_citations`。统一引用结构为：

```json
{
  "evidence_id": "sev_...",
  "paper_id": 42,
  "source_hash": "64-hex",
  "section_id": "6.7",
  "quote": "The evaluated workloads include Redis, GAPBS and SPEC CPU2017.",
  "quote_start": 412,
  "quote_end": 481,
  "quote_hash": "64-hex"
}
```

`quote_start/quote_end` 都是相对于当前 Section `content` 的字符区间，不维护相对于整篇 `content_markdown` 的重复坐标。

`evidence_id` 可由以下内容确定性生成：

```text
paper_id + source_hash + section_id
+ quote_start + quote_end + quote_hash
```

### 8.1 Evidence 校验

确定性校验流程：

1. 校验当前用户仍可访问论文。
2. 将 Evidence 的 `source_hash` 与当前 `paper_documents.source_hash` 比较；不一致则返回 `stale`。
3. 按 `(paper_id, section_id)` 读取当前 Section。
4. 在 Section 原文中精确查找 Quote。
5. 精确失败时，仅允许“空白归一化后唯一匹配”，并映射回原文字符区间。
6. 多处匹配、模糊匹配或跨章节拼接全部拒绝。
7. 重新计算 `quote_hash` 和 Section 内字符区间。

校验状态：

- `valid`：原文、位置、版本和权限均有效。
- `stale`：论文当前 `source_hash` 已变化；保留 Evidence 记录用于追踪，但不自动映射到新正文，也不再视为当前有效证据。
- `inaccessible`：用户已失去论文访问权。
- `invalid`：原文、区间或哈希不匹配。

## 9. Workspace Index Spec

### 9.1 Spec 的职责

不同 Workspace 关注点不同，例如系统论文关注 `Space/Layer/Mechanism/Benchmark`，模型论文可能关注 `Task/Architecture/Dataset/Metric`。因此允许模型提出 Workspace 级 Header 字段，但必须服从固定外壳。

推荐结构：

```json
{
  "schema_version": 1,
  "title": "Memory Tiering Papers",
  "description": "用于比较内存分层论文的实现位置、机制与实验负载。",
  "header_fields": [
    {
      "key": "layer",
      "label": "Layer",
      "value_kind": "short_text",
      "description": "系统主要运行在哪一层。",
      "evidence_required": false
    }
  ],
  "fields": [
    {
      "key": "space",
      "label": "Space",
      "value_kind": "tags",
      "description": "机制主要位于 kernel、user space 或 hardware。",
      "evidence_required": true
    },
    {
      "key": "method",
      "label": "Method",
      "value_kind": "short_text",
      "description": "论文提出的核心机制。",
      "evidence_required": true
    },
    {
      "key": "benchmark",
      "label": "Benchmark",
      "value_kind": "tags",
      "description": "实验使用的数据集、工作负载或 benchmark。",
      "evidence_required": true
    }
  ]
}
```

固定限制：

- `key` 只能为小写 snake_case。
- 字段数量建议为 3 到 8 个。
- `value_kind` 第一版只支持 `short_text`、`long_text`、`tags`。
- `Title`、`Year`、`Venue`、`Abstract` 和 `Content` 是索引外壳中的固定语义；Workspace 可以增加 Header 字段，但不能删除固定语义。
- `overview` 是 L1 的固定投影字段，不由 Spec 删除。
- 所有论文事实字段默认 `evidence_required=true`。
- 不允许 Spec 定义可执行表达式、SQL、Prompt 或任意脚本。

### 9.2 Spec Hint Collector

程序先为模型准备受控输入，避免让模型自己遍历数据库或全文：

- Workspace 标题和描述。
- 每篇论文标题、摘要和 Section Catalog。
- `Abstract`、`Introduction` 的有界预览。
- 对 `benchmark|workload|dataset|evaluation|experiment|metric` 等关键词进行 Section 原文扫描后得到的有界命中行。

关键词扫描直接针对 `paper_sections.content`，不再经过 Chunk、FTS 或向量搜索。

模型提交 Spec 后，服务器用 Pydantic/JSON Schema 做严格校验。非法 Spec 不写入数据库。

## 10. L2：论文索引条目（`*.index.md`）

### 10.1 目标格式

`task3/SoarAlto.index.md` 是 L2 的目标形态，而不是普通摘要 JSON。它有两个层次：

- `Header`：用于机器解析和 L1 投影的论文元数据、问题、方法、指标、Benchmark、Abstract 等短字段。
- `Content`：按论文主题或章节组织的关键事实；每条事实使用 `(n.m) [原文]` 标记可回溯证据。

推荐的最小语法如下：

```markdown
---
# {Paper Title}
# {Venue}
# 索引条目
---

## Header

Title: {title}
Year: {year}
Venue: {venue}
Layer: {workspace-defined value}
Problem: {one-line problem}
Method: {short method description}
Metric: {metrics}
Benchmark: {benchmarks}
Abstract: {one-paragraph overview}

## Content

### 1. {Topic}

(1.1) [原文] {exact quote from the source}
(1.2) [原文] {exact quote from the source}

### 2. {Topic}

(2.1) [原文] {exact quote from the source}
```

`SoarAlto.index.md` 中的 `(1.1)`、`(2.1)` 是**索引条目 ID**，不是论文原始章节号。每个条目在持久化的 sidecar 中保存：

```json
{
  "entry_id": "1.1",
  "paper_id": 42,
  "source_hash": "64-hex",
  "section_id": "1",
  "quote": "We argue that hot data is not always performance-critical...",
  "quote_start": 120,
  "quote_end": 186,
  "quote_hash": "64-hex"
}
```

因此，L2 Markdown 可以保持简洁、可读和接近人工整理习惯；真正的章节定位、版本和哈希放在结构化 sidecar 中，不污染用户阅读格式。

### 10.2 L2 字段约束

- `Title`、`Year`、`Venue`、`Abstract` 等固定 Header 字段必须可解析。
- Workspace Spec 定义的字段可以出现在 Header；未知字段必须明确标记或拒绝。
- Header 的值应短而稳定，适合 L1 读取，不放长段落原文。
- `Content` 使用层级标题组织主题；主题不要求与论文原始章节一一对应。
- `(n.m)` 必须在同一份索引中唯一，且只允许递增的局部编号。
- `[原文]` 后的文本必须是来源中的精确 Quote；模型的归纳解释应放在条目外，或由 Header/Topic 标题表达。
- 如果需要表达“该条目是模型归纳而非原文”，必须使用显式的 `[总结]` 标记，不能伪装成 `[原文]`。
- Footer、说明性注释和示例标记不进入事实条目。

### 10.3 生成与提交

单篇摘要构建使用同一个通用 Agent Runtime，但提供专用工具和输出契约：

```text
list_paper_sections
read_paper_section
submit_paper_index
```

模型先读取目录，再按 Spec 选择相关章节，最后提交 `*.index.md`。`submit_paper_index` 不直接把 Markdown 当作可信事实，而是先解析成 `PaperIndexDocument` 和 `SectionEvidenceSidecar`。提交工具执行：

1. Spec 格式校验。
2. paper/source_hash 身份校验。
3. Header/Content 语法校验。
4. 固定字段和 Workspace Spec 字段完整性校验。
5. `(n.m)` 唯一性、顺序和 `[原文]` 标记校验。
6. 每条 `[原文]` Quote 与章节原文校验。
7. Evidence 覆盖率和 source_hash 校验。
8. Markdown 与 sidecar 一致性校验后安全落库。

这里允许模型直接生成 Markdown，因为 Markdown 本身就是 L2 的产品形态；但未经解析和 Evidence 校验的 Markdown 不能进入 Workspace Index，也不能作为已确认事实提供给后续 Agent。服务器保存原始生成稿、解析后的结构化投影和验证状态。

### 10.4 SoarAlto 样例的具体映射

以 `SoarAlto.index.md` 为例：

| 样例内容 | L2 语义 | L1 是否保留 | L3 回溯 |
| --- | --- | --- | --- |
| `Title/Year/Venue` | 论文身份 | 是 | 否 |
| `Layer/Problem/Method/Metric/Benchmark/Memory` | Workspace Spec Header 字段 | 是，做短字段投影 | 必须有对应 Evidence 才能标 verified |
| `Abstract` | 论文级概览 | 是，截断或压缩 | 可选 |
| `### 1. Problem` | L2 主题分组 | 否，仅保留主题名 | 通过条目 Evidence |
| `(1.1) [原文] ...` | 可核验事实条目 | 可保留条目摘要/计数 | 是，定位到 Section |
| `Footer` | 文档元信息 | 否 | 否 |

其中 `Content` 的主题可以是 `Problem`、`Motivation`、`Key Metric`、`Results`、`Limitations` 等由论文内容和 Workspace Spec 共同决定的栏目，不要求机械复制原始 PDF 章节。

## 11. Workspace Context Index

### 11.1 存储建议

schema v13 已建立以下索引存储：

```text
workspace_context_specs
workspace_paper_indexes
workspace_context_indexes
```

核心字段：

- Workspace、Paper、Spec version。
- L2 原始 `index.md`、解析后的 Header JSON 和 Evidence sidecar 由 `workspace_paper_indexes` 关联的 Workspace 范围记录承载；不得回退为 paper-global `paper_context_indexes`。
- Paper `source_hash`。
- 严格 JSON 内容与内容哈希。
- `completed/stale/failed` 状态。
- Workspace 内容指纹。
- 确定性渲染的 Markdown。

Workspace 指纹至少包含：

```text
workspace_id
+ sorted(paper_id, source_hash)
+ spec_version
+ renderer_version
```

任一论文加入、移除、权限变化或 `source_hash` 变化，当前 Index 都应变为 `stale`，不能静默复用。

### 11.2 L1 Markdown 投影

L1 是从每篇已验证 L2 Header 确定性提取的 Workspace 级索引；不重复 L2 的完整 Content：

```markdown
# Workspace Context Index

Spec-Version: 3
Workspace-Fingerprint: ...

## TPP

Paper-Ref: paper:42
Source-Hash: ...
Overview: 提出一种位于内核态的内存分层机制。

Space: Kernel
Method: LRU, Access bit
Benchmark: Redis, GAPBS, SPEC CPU2017
Limitations: 未覆盖多租户隔离。

L2: paper:42.index.md
Verified-Entries: 8
```

L1 中不放完整章节原文，只保留经过验证的 Header/Abstract 短字段以及 L2 文件定位。L2 中的 Evidence Locator 再指向 Section，L3 工具据此读取原文。

## 12. Agent 的三级按需加载

### 12.1 Tool 设计

当前的 Deep Research/Workspace Profile 已注册前三层工具；核验工具仍是待实现项：

| Tool | 层级 | 作用 |
| --- | --- | --- |
| `read_workspace_index` | L1 | 读取 Workspace 论文概览；支持分页和可选的词法过滤 |
| `read_paper_index` | L2 | 读取一篇论文的 `*.index.md` 和已验证条目元数据 |
| `read_paper_section` | L3 | 按 Section ID/编号/标题读取原文章节 |
| `verify_evidence` | 核验（待实现） | 确定性检查 Quote、区间、版本和权限 |
| `verify_research_claims` | 核验（待实现） | 对最终事实主张执行定位校验和语义支持判断 |

现有 `search_paper_from_arxiv`、`read_abstract`、`load_skill` 可以继续使用。`read_complete_paper`、Chunk/FTS/embedding/vector 路径不得保留为产品兼容入口；残留实现、路由、测试和前端调用必须移除。

`read_workspace_index(query=...)` 只允许对 L1 Header/Abstract 和已验证的 L2 条目文本执行确定性的词法匹配。系统不提供向量数据库或 RAG Chunk 搜索。

### 12.2 Prompt 组装

目标每轮模型输入为：

```text
System Prompt
+ Workspace identity
+ Research goal
+ latest valid Context Snapshot（如果有）
+ L1 Workspace Index 的受控部分
+ recent raw message tail
+ tool schemas
+ loaded skills
```

不直接加入：

- 完整 PDF。
- 完整 PaperDocument。
- 全部 Section 原文。
- 任何 Chunk、FTS 或向量检索结果。
- 历史失效摘要。

## 13. 可追溯的会话压缩

仅裁掉旧消息不能满足 Task 3。schema v14 已新增 `chat_context_snapshots`，但保存、验证、读取和注入仍待由 `context_compaction` 实现：

```json
{
  "schema_version": 1,
  "research_goal": "...",
  "confirmed_findings": [
    {
      "text": "...",
      "evidence_refs": ["sev_a2", "sev_b7"],
      "source_message_ids": ["msg_12", "msg_18"]
    }
  ],
  "user_constraints": [
    {
      "text": "只比较 Workspace 内论文",
      "source_message_ids": ["msg_03"]
    }
  ],
  "open_questions": ["..."],
  "paper_refs": ["paper:42", "paper:57"],
  "covered_through_message_id": "msg_25"
}
```

规则：

- 原始 `chat_messages` 永不被摘要覆盖或删除。
- Paper Fact 必须绑定有效 Section Evidence。
- 用户偏好、范围和决策必须绑定原始 Message ID。
- Snapshot 只覆盖一个明确消息区间。
- 模型上下文使用“最新有效 Snapshot + Snapshot 之后的原始消息”。
- Evidence 或 Message 不可访问时，Snapshot 变为 stale 并重新生成。

触发条件可使用 token 水位，而不是固定消息数，例如在可用历史预算达到 70% 时异步生成。

## 14. 最终事实核验

事实核验分成两层，不能只检查字符串存在：

### 14.1 确定性定位校验

检查：

- ACL。
- `(paper_id, section_id)` 当前 KV 与 Evidence `source_hash` 的版本关系。
- Quote 和区间。
- Quote Hash。
- 当前或历史版本状态。

### 14.2 语义支持校验

对每条最终事实主张，向严格结构化模型提供：

```text
claim
+ exact quote
+ section title
+ bounded surrounding text
```

输出：

```text
supported | partially_supported | unsupported
```

只有“定位有效 + 语义 supported”的事实可以标记为已核验。`partially_supported` 必须降级措辞或拆分主张，`unsupported` 必须删除或改为待确认。

该语义 Judge 可以复用现有质量评测中的严格输出思想，但不能复用旧的 RAG/Chunk-bound Citation 存储；旧存储随迁移下线。

## 15. 构建任务与并发策略

### 15.1 已落地的持久化基础与仍然成立的边界

`agent_runtime.py` 仍没有 `spawn_subagent` 或并行 Tool Executor；同一轮多个 tool call 仍顺序执行。因此不能把大量论文的 L2 构建塞进某一条 Chat Run。

schema v14 已新增 `workspace_build_jobs` 和 `workspace_paper_index_tasks`。当前 `WorkspaceBuildExecutor` 已具备任务去重、租约、恢复、心跳和单篇任务持久化，且通过独立 Builder Agent 调用通用 Runtime；这些都属于应用层编排，不能反向把 Workspace/Paper/Section 分支写入 `agent_runtime.py`。

### 15.2 完成态任务策略

```text
1 个 Workspace Build Job
  -> 1 个 Spec Task
  -> N 个独立 Paper Index Task
  -> 1 个 Index Render Task
```

每个 Paper Index Task 可以调用同一个通用 Agent Runtime，但拥有独立上下文、工具范围和失败状态。同步通过数据库中的任务状态和最终 Index 记录完成，不通过共享模型上下文完成。

实现完成后的状态机必须满足：

1. 使用 `ThreadPoolExecutor(max_workers=2)` 起步，并为每个 worker 打开独立 SQLite connection；稳定后才允许将上限调至 4。
2. 每个任务启动时重新检查 Workspace scope、ACL、文档完成状态和 `source_hash`，不信任入队时快照。
3. 每篇论文最多重试至 `max_attempts`；任务为 `queued`、`running` 或重试等待时，禁止进入 L1 render。
4. 单篇终态失败要写入失败 L2 状态和错误并继续其他论文；它不应使整个 Build Job 失败。
5. L1 只从 `completed`、当前 source hash、当前 Spec 的 L2 渲染；所有论文任务终态后才允许完成 Job。
6. 长时间 Builder 运行期间要周期性续租，不可只在每篇论文结束后心跳。
7. 删除未调用的确定性 L2 伪造 fallback：`_deterministic_paper_index`、`_best_field_candidate`、`_topic_for_keys`，以及无调用方时的 `_quote_from_section`。不存在“构建失败就伪造 Evidence”的降级路径。

### 15.3 构建可观测性与用户语义

`POST /api/workspaces/{workspace_id}/context-index/build` 只表示任务已接受（`202 Accepted`），并不证明 L1 或 L2 已构建完成。前端和验收必须读取持久化 Build Job、逐论文 task、L2 记录、L1 Markdown、source hash、Workspace fingerprint 和失败摘要。

Workspace 页面最终是 Context Console，而非只有一个构建按钮。它必须可查看并编辑当前 Spec JSON、Spec version/hash 与 hints，查看 build phase/retry/逐论文状态，查看 L1 Markdown/fingerprint，查看每篇 L2 Markdown、source hash、Evidence locator 和 L3 section 链接；Phase 4 完成后还需展示 Snapshot 与核验摘要。

## 16. 推荐模块边界

```text
backend/app/services/paper_sections.py
  章节切分、section_id 规范化和读取请求解析

backend/app/repositories/paper_sections.py
  (paper_id, section_id) -> content 的替换与读取

backend/app/services/context_specs.py
  Workspace Spec hint、生成契约和验证

backend/app/services/context_indexes.py
  单篇 *.index.md 构建、解析、Evidence 验证和 L1 投影

backend/app/repositories/context_indexes.py
  Spec、Paper Index、L1 Index 和 staleness；不保存或查询 RAG/Chunk 产物

backend/app/services/context_builder.py
  单篇 L2 Builder Agent；仅暴露 catalog、单 Section 读取和受控提交

backend/app/services/workspace_builds.py
backend/app/repositories/workspace_builds.py
  Build Job/逐论文任务、租约、恢复、重试、隔离失败和 L1 render 编排

backend/app/services/context_compaction.py
  Chat Context Snapshot 构建和验证
```

`agent_tools.py` 只负责注册 L1/L2/L3 与未来核验适配器，不承载章节解析、索引构建或验证细节。`AgentToolContext` 需增加 `thread_id`，由 `stream_run()` 填充，供 Snapshot/Claim 持久化使用。

## 17. 实施状态、剩余顺序与完成定义

### Phase 0：退休旧产品路径（部分完成，必须收尾）

schema v15 已把研究项目收敛为论文集合，并删除旧 Run/Step/Report/Citation 工作流表；`main.py` 也不再注册旧 research/knowledge router 或启动 `ResearchExecutor`。剩余工作：

- 删除或完全断开 `backend/app/api/routers/research.py`、`backend/app/api/routers/knowledge.py`、遗留 research repository/service、`qa_agent.py`、自由 QA 路由和全文读取适配器。
- 删除 `/runs/*`、研究报告、项目分析页、“新建研究”等前端路由、入口、文案和测试。
- 将“research project”逐步改称“论文集合”；集合仅组织论文，不承载报告、Citation DAG 或运行状态。
- 删除旧测试，而不是恢复旧架构来换取测试通过。

### Phase 1：章节基础设施（已实现，待回归验证）

- schema v12 已建立极简 `paper_sections(paper_id, section_id, content)`，并完成从 `content_markdown` 的 Section KV 派生、替换和 stale 标记接线。
- Section ref 规范化、歧义拒绝、精确 Quote 和唯一空白归一化 Quote 校验已在服务层实现。
- 仍须通过 fresh schema、v14 -> v15 迁移和替换测试证明没有旧 Chunk/RAG 依赖或错误兼容路径。

### Phase 2：Workspace Spec、L2 准入、L1 和构建任务（部分完成，优先修复）

- 已有 Spec hint、严格 `WorkspaceIndexSpec` 契约、单篇 Builder、L2 Markdown parser、Evidence 准入、Workspace-scoped L2、确定性 L1 renderer，以及 Build Job/逐论文 task 持久化。
- 先修复 [`workspace_builds.py`](../../backend/app/repositories/workspace_builds.py) 的错误导入：`ensure_workspace_context_spec`、`workspace_fingerprint`、`workspace_scope_snapshot` 来自 `context_indexes`，`content_hash` 来自 `context_specs`。
- 修复 `workspace_builds.py`、`services/workspace_builds.py`、`api/routers/chat.py`、`main.py` 的 mojibake 或 malformed literal；服务边界优先使用 ASCII error code。
- 为 `BuilderContext` 增加 `listed_sections: bool`：目录工具置位；未读目录读取章节返回 `list_paper_sections_first`；未读任何相关章节提交返回明确错误；服务端 Evidence 准入仍是最终权威。
- 按第 15.2 节重写 Build Executor 的并发、重试、心跳、终态和渲染顺序；之后删除确定性 L2 fallback。

### Phase 3：Workspace 作用域下的 Chat 与前端契约（部分完成，优先修复）

- L1/L2/L3 工具与门禁已存在；Workspace Chat 已使用 L1 -> L2 -> L3 策略。
- 修复 Paper Chat 创建路由，允许并要求传入包含该论文的 `workspace_id`；Paper Chat 也必须使用同一 L1 -> L2 -> L3 系统提示与工具序列。
- 新增 `GET /api/papers/{paper_id}/workspaces`，仅返回当前用户可访问且包含该论文的 Workspace。
- `get_thread()` / `list_threads()` 同时检查 Workspace 可访问性和“paper 仍在 Workspace scope”条件。
- 删除 `fetchPaperContextIndex`、`buildPaperContextIndex`、对应 hooks 和 Paper Detail 的 paper-global L2 按钮；Paper Detail 改为 L3 section 浏览和 Workspace 选择器。
- Workspace 页面按第 15.3 节升级为 Context Console。

### Phase 4：Snapshot 与事实核验（未实现）

- 实现 `context_compaction` 和 repository：校验 snapshot source message、校验每条论文事实的 `section_evidence`、保存有效 Snapshot、解析 `valid` / `stale` / `inaccessible` / `invalid`，并读取最新有效 Snapshot。
- 将 `_build_tiered_model_messages()` 改为：系统提示 + 最新有效 Snapshot + Snapshot 之后的原始消息尾部 + 当前用户消息；不得删除或覆盖 `chat_messages`。
- 在 `AgentToolContext` 中传入 `thread_id`，实现确定性 `verify_evidence`，再实现输出严格为 `supported` / `partially_supported` / `unsupported` 的 `verify_research_claims`。
- 将结果持久化到 `chat_claim_verifications`，并在 UI 中显示 locator 状态、语义状态、Snapshot 覆盖范围和 Snapshot 状态。

### Phase 5：验收、收尾与交接

- 用 Task 3 覆盖替换已退休 Workflow/RAG 测试：章节、Evidence、Spec、双 Workspace 差异 L2、Builder 工具顺序、Build Job 去重/恢复/重试/两 worker/失败隔离、L1 渲染、Paper Chat 分层顺序、Snapshot、核验持久化和无旧工具注册。
- 运行 schema、迁移、类型、后端、前端和静态架构门禁；不以 HTTP enqueue 成功代替持久化状态验证。
- 完成后更新 iteration closeout 和 `docs/AGENT_HANDOFF.md`；在所有验收通过之前，状态必须保持“实施中”。

## 18. 验收标准

### 18.1 架构验收

- 全仓库生产代码不再查询 `paper_chunks`，不再使用 Chunk FTS、embedding 或向量索引。
- 不存在 paper-global L2 表、API、tool 或前端调用；L2 只通过 `(workspace_id, paper_id)` 存取。
- 旧 Run/Step/Report/Citation-DAG、自由 QA 和全文游标读取不再是产品路径。
- `agent_runtime.py` 不增加论文、Workspace、Section 或 Index 业务分支。
- 原文读取以 `(paper_id, section_id)` 为唯一 Section KV 定位；`source_hash` 只用于判断该引用是否仍对应当前正文。
- L1 Workspace Index 由验证后的 L2 Header 确定性生成；L2 `*.index.md` 保留原始可读格式及其结构化 sidecar。

### 18.2 章节验收

- `paper_sections` 只有 `paper_id`、`section_id`、`content` 三列和复合主键。
- 覆盖数字编号、罗马数字、字母附录、无编号标题和异常包装字符。
- `6-7`、`6.7`、`§6.7`、`$6.7` 在读取时规范化为同一 `section_id`。
- 歧义引用返回候选，不自动猜测。
- source_hash 变化后旧 Evidence 正确标记 stale。

### 18.3 L2 Index 与 Evidence 验收

- `Header` 固定字段和 Workspace Spec 字段符合当前约束。
- 每个 `(n.m) [原文]` 条目至少包含一个有效 Evidence。
- `[原文]` Quote 必须来自指定 Section 原文。
- 多处匹配、跨章节拼接和模糊 Quote 必须拒绝。
- 一篇论文失败不影响其他论文形成可用 Index。

### 18.4 上下文验收

- 初始模型输入不包含完整论文原文。
- Workspace 和 Paper Chat 都先通过 L1 选择论文、再通过 L2 读取 `*.index.md`、最后才可通过 L3 打开章节。
- Paper Chat 必须绑定一个当前包含论文的 Workspace；Paper 移出 Workspace 或 Workspace 不可访问时，既有会话不可读取。
- Context Snapshot 中的论文事实都能回到 Section Evidence。
- 原始 Chat Message 始终可查，不被压缩结果覆盖。

### 18.5 事实核验验收

- 每条最终事实主张都有 Evidence Locator。
- Locator 校验失败的主张不能标记为 verified。
- 语义 Judge 返回 unsupported 的主张不能进入最终事实结论。
- UI 或 API 可以展示论文、版本、章节、Quote 和状态。

## 19. 测试计划

### 19.1 单元测试

- Section Heading 切分和 `(paper_id, section_id)` KV 生成。
- 编号规范化、无编号章节确定性编号和重复 ID 拒绝。
- Section Ref 包装符清理与歧义拒绝。
- Quote 精确匹配、空白归一化唯一匹配、多匹配拒绝。
- Spec Pydantic 校验。
- `*.index.md` 语法解析和条目编号校验。
- Index 条目的 Evidence 覆盖。
- L1 投影确定性渲染。
- source_hash staleness。

### 19.2 集成测试

- 3 篇论文 Workspace：两篇成功、一篇正文不可用。
- Spec 生成、L2 Index 构建、Evidence 校验和 L1 渲染的完整链路。
- 同一论文在两个不同 Workspace Spec 下生成不同 L2，且不存在可读取的全局 L2。
- Workspace ACL 和私有上传权限变化。
- Builder 必须先读 catalog、至少读一个 Section 再提交；Workspace-bound Paper Chat 必须遵循 L1 -> L2 -> L3。
- Build Job 去重、过期恢复、每篇有限重试、两 worker 并发、source hash 重查和单篇失败隔离。
- Context Snapshot + recent message tail 的模型上下文重建。
- Evidence locator 的 `valid` / `stale` / `inaccessible` / `invalid` 与 Claim 的 `supported` / `partially_supported` / `unsupported` 持久化。

### 19.3 RAG/Chunk 下线门禁

```powershell
rg -n -i --glob '!backend/app/db/migrations/**' --glob '!docs/**' `
  "paper_chunks|paper_chunks_fts|chunk_id|read_complete_paper|CompletePaperReadInput|embedding|vector|fts5|\brag\b" `
  backend/app src backend/tests
```

上述生产代码、前端代码和 Task 3 测试中不应有匹配；历史迁移和设计文档可记录退休原因，但不得成为活动依赖。通用项目验证仍运行后端测试、strict mypy、前端 build 和 `git diff --check`。

### 19.4 必跑验证序列

先在全新数据库执行 schema v15 校验：

```powershell
@'
from pathlib import Path
from backend.app.db.connection import connect
from backend.app.db.schema import init_schema

path = Path(".tmp-task3-verify/schema15.sqlite3")
path.parent.mkdir(exist_ok=True)
path.unlink(missing_ok=True)
with connect(path) as conn:
    init_schema(conn)
    print(conn.execute("PRAGMA user_version").fetchone()[0])
    print([r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'research_%'"
    )])
'@ | .\.venv\Scripts\python.exe -
```

另建 v14 fixture/database，验证 v14 -> v15 只保留论文集合成员且删除退休表。修复导入或文本编码后，运行：

```powershell
.\.venv\Scripts\python.exe -m py_compile backend\app\main.py `
  backend\app\repositories\workspace_builds.py `
  backend\app\services\workspace_builds.py `
  backend\app\api\routers\chat.py

.\.venv\Scripts\python.exe -m pytest backend\tests -q --basetemp=D:\tmp\paperwiki-task3
.\.venv\Scripts\python.exe -m mypy
npm run build
git diff --check
```

旧 Workflow/RAG 测试必须替换为本节定义的 Task 3 测试；不得通过恢复被退休架构来得到绿色结果。

## 20. 待确认问题

1. 当前采用显式 `POST /api/workspaces/{workspace_id}/context-index/build` 入队；在首次 Deep Research 自动触发前，必须先定义费用预算、去重和用户可见状态。
2. 当前已提供 Workspace Spec 更新 API；Context Console 是否开放完整 JSON 编辑，仍需以 UI 校验、版本策略和审计需求为准。
3. 历史 source_hash 的 Section 原文和 PDF Asset 保留周期如何定义？
4. 最终语义核验使用当前主模型，还是独立配置更便宜的 Judge 模型？
5. Workspace Index 的默认论文上限、单次重建费用预算和并发上限是否按用户或 Workspace 配额化？

这些问题不会改变“彻底废止 Chunk/RAG、L2 Workspace-scoped、三级加载、Section Evidence、原始消息不覆盖”的核心架构。
