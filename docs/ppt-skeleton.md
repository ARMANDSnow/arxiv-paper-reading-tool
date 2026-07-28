# 答辩 PPT 骨架 — 技术选型段

> 文案来源：`docs/纯文案.md`

---

## Slide 1：开场（~30s）

- PaperWiki — 技术选型
- 两个决策：
  1. 单一 Agent + ReAct 架构
  2. 分层索引与 Context 系统

---

## Slide 2：从固定管线到 ReAct 循环（~90s）

- 旧方案：17 步固定管线（`topic_research.py`），handler 注册表顺序调度
- 问题：`local_search` 与 `arxiv_search` 任一失败 → 整条管线中断
- 新方案：ReAct 循环（`qa_agent.py`）
  - LLM 每步自主决定调用工具
  - 结果追回消息，模型根据结果决定下一步
- Harness 保护：最大重试次数、timeout、拼错 tool_call 自动纠正
- 下一步：大量测试收集失败轨迹，针对性补强

---

## Slide 3：分层索引与 Context 系统（~90s）

- 核心问题：原文太长 → 撑爆 context window / 稀释注意力；压缩后必须能追溯
- 设计参考：Agent 中 Skill/VM 的按需加载

三级信息（按密度递进）：

| L1 简短概览 | 一句/一段话 | 快速判断相关性 |
|---|---|---|
| L2 结构化摘要 | 方法、数据集、实验、结论、局限 + 绑定 Evidence | 二八定律 |
| L3 原始证据 | 正文片段、章节、位置、PDF | 可追溯的引用 |

- 加载逻辑：不直接发原文，只发 L1/L2 摘要；L3 按需 tool call 调用

---

## Slide 4：为什么不是向量数据库 RAG（~60s）

- 各工作区 .md 文档由 LLM 按需设计字段，无统一 schema
  - 内存系统：Space, Method, Benchmark
  - RAG 工作区：Retrieval Method, Generator, Dataset

向量 RAG 两个问题：

1. **精确匹配困难**：搜"所有在 SPEC2017 上测试过的系统"需要精准 benchmark 匹配，向量检索做不到
2. **语义相似 ≠ 方法适用**：同为分层内存管理，内核 LRU vs 用户态 pebs，参考价值有限，向量距离无法区分

- 结论：LLM 对结构化文本的理解 > 向量空间距离。Claude Code / Codex 同为此选择

---

## Slide 5：总结（~30s）

- 决策一：ReAct 架构 — 模型自主决策，替代固定管线，Harness 容错
- 决策二：三层纯文本索引 — 按需加载 + 可追溯 + LLM 理解文本替代向量距离
