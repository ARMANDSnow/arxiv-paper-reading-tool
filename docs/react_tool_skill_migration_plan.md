# 通用 Agent Loop + 最小 Tool / Skill 重构方案

## 结论

本次重构不应实现一个“论文研究专用 Agent Loop”，而应实现一个不包含业务语义的通用 Agent Runtime。

Runtime 只负责维护模型上下文、调用模型、执行模型选择的工具，以及把结果追加回上下文。论文检索、阅读策略、Workspace 范围等差异，统一由 system prompt、skill 和 tool 提供。

固定 17 步以及替代它的 7 个高层阶段都不再作为执行模型，也不继续作为前端兼容设计。前端先回到类似 Chatbox 的展示方式，以后若需要阶段、进度或其他摘要，由前端基于真实消息和工具调用自行派生，不反向约束 Agent 执行。


## 一、通用 Agent Loop

### Runtime 的职责

每一轮循环只做以下事情：

1. 组装当前 `system prompt + 历史消息 + 可用工具定义`。
2. 调用 LLM，让模型根据上下文判断当前缺什么并选择下一步 action。
3. 如果模型返回 tool call，则执行对应工具。
4. 将工具结果作为新消息追加到上下文。
5. 进入下一轮，直到满足通用停止条件。

“当前缺什么”是模型基于 prompt 和消息完成的推理，不是 Runtime 对 Workspace、论文、artifact 或 evidence 等业务状态进行硬编码判断。

伪代码：

```python
while True:
    model_input = build_context(
        system_prompt=session.system_prompt,
        messages=session.messages,
        tools=tool_registry.schemas(),
    )
    assistant_message = llm.generate(model_input)
    session.append(assistant_message)

    if assistant_message.is_final_answer:
        stop("completed")

    for tool_call in assistant_message.tool_calls:
        tool_result = tool_registry.execute(tool_call)
        session.append(tool_result)

    if runtime_guard_reached():
        stop(runtime_stop_reason())
```

第一版可以串行执行 tool call；是否支持一轮多个并行 tool call 是 Runtime 的通用能力，与论文业务无关。

### Runtime 不应知道的内容

通用循环中不应出现以下判断：

- Workspace 中有多少论文
- 是否已有全文、摘要或 `paper_brief`
- 是否已有 comparison matrix、citation registry 或 report
- 下一步是 planning、screening、reading 还是 synthesis
- 本地检索失败后是否自动转 arXiv

这些都是业务策略，应写在 system prompt 或按需加载的 skill 中；涉及权限、数据一致性和安全的强约束，则必须由 tool 后端校验，不能只依赖 prompt。

### 通用停止条件

Runtime 只识别与业务无关的停止条件：

- 模型返回最终回答，不再请求工具
- 模型明确需要用户补充信息
- 用户取消 session
- 达到最大轮数、token、时间或费用限制
- 模型服务或 Runtime 出现不可恢复错误
- 连续重复无进展的工具调用触发通用保护

工具返回“没有结果”、单篇论文读取失败等情况，默认只是新的 observation，由模型决定下一步，不应自动终止整个 session。


## 二、上下文才是执行真相

系统需要保留的是每次实际提供给 LLM 的上下文，而不是另一套 workflow 状态机。

最小上下文由以下内容组成：

- 当前 session 使用的 system prompt 及其版本或快照
- 当前对话分支的 user / assistant 消息
- assistant 发出的 tool call
- tool 返回的 result 或 error
- 已加载 skill 的内容、名称和版本
- 当轮可用工具的 schema 版本
- session 的运行状态和停止原因

消息应按顺序追加，tool call 和 tool result 也作为消息内容的一部分保存。下一轮直接从这条消息序列构造模型输入。

如果以后需要做上下文压缩，应保留原始消息，同时将摘要作为新的、可追溯来源的上下文消息；不能用摘要覆盖原始记录。第一版暂不需要引入复杂的 artifact、evidence snapshot 或 workflow projection。


## 三、“可审计”的具体含义

这里的“可审计”不是展示模型思维链，也不是要求前端实现审计面板。更准确的说法是：系统出现问题时，可以还原一次实际调用并定位问题发生在哪一层。

最低限度应能回答：

- 当轮使用了哪个模型、system prompt 和 skill 版本
- 发给模型的消息上下文是什么
- 模型发起了哪个 tool call，参数是什么
- 工具返回成功、空结果还是错误
- 每次调用的时间、耗时和错误码是什么
- session 最终为什么停止

不保存、不展示模型隐藏的 chain-of-thought。需要说明选择原因时，只使用模型主动输出的简短说明或从 tool call 事实中生成摘要。

第一版可直接将持久化消息记录作为主要调用日志，不需要额外设计 `agent_decisions`、`evidence_state_snapshots` 或前端 workflow 审计视图。


## 四、第一版最小工具集

第一版只提供以下论文工具：

| Tool | 职责 |
| --- | --- |
| `search_paper_from_workspace` | 只在当前绑定 Workspace 的可访问论文中检索 |
| `search_paper_from_arxiv` | 在 arXiv 检索论文 |
| `read_abstract` | 根据统一的论文引用读取摘要 |
| `read_complete_paper` | 根据统一的论文引用读取完整论文，必要时分页或分块返回 |
| `load_skill` | 按名称加载 skill 内容，并作为 tool result 加入当前上下文 |

### 工具边界

- 两个搜索工具保持独立，不在 Runtime 中写“先 Workspace、再 arXiv”的路由。
- `search_paper_from_workspace` 必须严格使用当前 Workspace scope，不允许在无结果时偷偷查询全库。
- `search_paper_from_arxiv` 只负责外部搜索，不隐式改变 Workspace 归属。
- `read_abstract` 和 `read_complete_paper` 使用统一 `paper_ref`，使 Workspace 与 arXiv 结果都能被后续读取。
- `read_complete_paper` 内部可以复用现有下载、解析和缓存服务，但这些实现细节不需要继续暴露成 Agent 工具。
- 工具层负责参数校验、ACL、超时、大小限制、幂等性和安全边界。

第一版不提供以下 Agent 工具：

- import / deduplicate
- parse / read_chunks
- extract paper brief
- build comparison matrix
- register / verify citations
- generate report

这些能力如果只是模型阅读和整理，可以直接由模型在上下文中完成；如果以后确有性能、确定性或安全需求，再以独立 tool 增加，不能预先把旧 17 步逐一翻译成新工具。


## 五、最小 Skill 机制

Skill 第一版只是一份可按需加载的指令和参考内容，不是独立执行引擎，也不拥有另一套循环或状态机。

建议机制：

1. system prompt 只提供可用 skill 的 `name + description + version`。
2. 模型判断需要某项专门策略时调用 `load_skill(name)`。
3. `load_skill` 返回 skill 的完整指令内容。
4. 返回内容追加到当前上下文，模型继续使用同一个 Agent Loop 和同一组 tools。

第一阶段只需要验证 `load_skill` 机制，并至多提供一个论文研究 skill。不要先拆出 planning、discovery、screening、reading、synthesis、citation validation 等一组业务 skill。

Skill 可以描述例如“优先查 Workspace，资料不足时再决定是否查 arXiv”的策略，但该策略只能影响模型选择工具，不能被硬编码回 Runtime。


## 六、前端处理

删除并停止维护为固定 17 步设计的前端 workflow，也不再用 7 个高层阶段替代它。

第一版前端只需要围绕真实上下文做类似 Chatbox 的展示：

- user 消息
- assistant 消息
- tool call 名称和执行状态
- tool result 的可读摘要或错误
- skill load 记录
- session 的 running / waiting / completed / failed / cancelled 状态

后端不再生成 `workflow projection`，也不向前端承诺 planning、screening、reading 等固定阶段。以后若产品需要折叠工具调用、生成进度摘要或其他视图，由前端基于消息记录实现；这些展示不是 Runtime 输入，也不参与下一步调度。


## 七、现有仓库的复用基线

本次迁移不是从零实现 Agent。仓库里已经有单篇论文 Chat、通用 Chatbox、assistant-ui、LLM tool-calling、论文访问控制、arXiv 检索和全文加工等基础设施。正确路线是复用这些底层能力并替换调度层，而不是另建一套 Agent 前后端。

### 1. 单篇论文 Chat 是统一交互外壳

当前单篇论文 Chat 的前端链路是：

```text
src/features/paper-detail/paper-chat.tsx
    -> src/components/chat/chat-thread.tsx
    -> assistant-ui useLocalRuntime
    -> POST /api/chat/runs
```

`PaperChat` 只负责加载、创建和切换当前论文的 Chat thread，真正的对话界面复用通用 `ChatThread`。现有 `ChatThread` 已提供：

- assistant-ui runtime
- 历史消息恢复
- 消息树和分支切换
- 编辑、重新生成和取消
- Markdown 渲染
- SSE 流式响应
- running / error 状态
- Workspace 选择

因此，新 Agent 不建设独立 Workflow 页面或第二套对话组件，而是直接升级现有 `ChatThread`，让普通 Chat、单篇论文 Chat、Workspace Chat 和 Deep Research 共用同一个 Chatbox。

### 2. assistant-ui 已原生支持 Tool Call

当前仓库使用 `@assistant-ui/react 0.14.26`。该版本已经提供：

- `ToolCallMessagePart`
- `makeAssistantToolUI`
- tool call 的 running / complete / error 状态
- tool fallback renderer
- `addToolResult` 和 tool-call continuation

所以前端不需要自研 agent trace 或工具执行状态协议，应优先采用 assistant-ui 的原生 `tool-call` message part。

当前项目尚未接通这项能力：

- `src/types.ts` 中的 `ChatContentPart` 只有 `text` 和旧的 `research-run` data part
- `backend/app/services/chat_parts.py` 只解码文本和 `research-run`
- `streamNormalChat` 只处理文本 delta
- `MessagePrimitive.Parts` 尚未注册 Tool fallback renderer

迁移时应扩展这几处，而不是新增 Workflow Projection。

### 3. 当前单篇论文 Chat 还不是 Agent

当前 `backend/app/services/conversations.py` 会根据 `thread.paper_id` 读取完整的 `paper_documents.content_markdown`，把全文与历史消息拼入 prompt，再通过 `stream_run()` 单次调用 LLM。它是“具有论文全文上下文的多轮 Chat”，尚不存在 tool-calling 循环。

这套前端、thread、消息树和 SSE 外壳可以保留；后端单次生成入口需要改为调用通用 Agent Runtime。

单篇论文场景可以分两步迁移：

1. 第一阶段继续把全文作为 prompt 上下文注入，保持现有行为不回归。
2. 第二阶段只在 system prompt 中提供当前 `paper_ref`，由模型按需调用 `read_abstract` 或分页的 `read_complete_paper`，避免每轮重复发送全文。

这两种方式都只是 prompt/context 构造差异，不改变通用 Agent Loop。

### 4. 后端可以复用的代码

| 现有能力 | 位置 | 复用方式 |
| --- | --- | --- |
| LLM tool calling | `backend/app/services/llm.py` | `LLMClient.chat(messages, tools, tool_choice)` 直接复用 |
| 多轮工具调用原型 | `backend/app/services/qa_agent.py` | 抽取“LLM -> tool call -> tool result -> 下一轮”的纯循环 |
| Typed Tool Registry | `backend/app/services/research_tools.py` | 保留定义、Pydantic 校验、timeout、retry、安全摘要；去掉 research step 耦合 |
| 本地论文检索 | `backend/app/services/paper_tools.py` | 复用 ACL、检索和 `allowed_paper_ids` scope |
| Workspace 内容 | `backend/app/repositories/workspaces.py` | 复用 owner 校验和 Workspace 论文集合解析 |
| arXiv 来源 | `backend/app/services/sources/arxiv.py` | 复用真实检索、规范化和去重逻辑 |
| PDF 获取 | `backend/app/services/remote_pdf.py` | 作为 `read_complete_paper` 内部实现复用 |
| Docling 与正文 | `backend/app/services/documents.py` | 复用解析、缓存和正文读取 |
| Chat 持久化 | `chat_threads` / `chat_messages` / `chat_runs` | 保留 thread、分支、状态和模型记录，扩展完整 tool messages |

`LLMClient.stream()` 当前只处理文本 delta，不处理流式 tool call。第一版 Agent 每轮可使用非流式 `LLMClient.chat()`，由应用层通过 SSE 向前端发送工具状态和最终文本。后续确有需求时再扩展 provider 的流式 tool-call 解析。

### 5. QA Agent 只复用循环骨架

`backend/app/services/qa_agent.py` 已经实现最接近目标的循环，但还包含大量跨论文问答专用语义。抽取时应删除：

- `PaperToolbox` 硬绑定
- 必须先 `open_evidence` 的规则
- Citation 白名单和最终 JSON 校验
- metadata recovery
- 固定 `agent_trace` 和 `steps`
- 论文专用 fallback 文案

最终留下的只是通用消息循环、工具参数解析、预算保护、重复调用保护和停止条件。

### 6. Tool Registry 需要去 Step 化

现有 `ToolDefinition` 的输入输出模型、超时、重试、幂等性、安全摘要和错误码值得保留，但当前 `ToolContext` 强制依赖：

- `run_id`
- `step_id`
- `worker_id`
- `lease_generation`

新 Registry 应改为通用上下文，例如：

```python
@dataclass
class AgentToolContext:
    session_id: str
    user_id: int
    workspace_id: str | None
```

`research_steps` lease、固定步骤预算和 `ResearchStepError` 继续留在旧兼容路径，不进入新 Agent Runtime。

### 7. 四个论文工具的具体复用方式

#### `search_paper_from_workspace`

复用 `PaperToolbox`，但必须先解析当前 Workspace 的合法 `paper_ids`，再作为 `allowed_paper_ids` 执行检索。不能继续使用“先查询全库前若干条、再过滤 Workspace”的方式，否则可能漏掉 Workspace 内的正确结果。

#### `search_paper_from_arxiv`

复用 `fetch_arxiv_papers`、arXiv ID canonicalization、结果去重和安全网络错误处理，外层只重新定义简洁的通用 Tool schema。

#### `read_abstract`

新增一个很薄的适配器，复用现有论文 repository、`paper_is_accessible` 和 arXiv 搜索结果。输入统一使用 `paper_ref`，输出标题、作者、摘要和来源信息。

#### `read_complete_paper`

复用现有 PDF 获取、持久化论文加工、Docling、`paper_documents` 和 `paper_chunks`。新适配器负责：

```text
paper_ref
    -> 解析本地论文或 arXiv 论文
    -> 校验 ACL
    -> 确保正文已获取和解析
    -> 按 cursor / offset 分页返回正文
```

arXiv 论文为读取而进入全局论文缓存，不代表自动加入当前 Workspace。完整论文必须分页或分块返回，不能无上限塞入上下文。

### 8. Chat 持久化可以继续使用，但要补齐消息类型

现有数据库的 `chat_messages.role` 已允许：

```text
user | assistant | system | tool
```

因此第一版不一定需要另建 `agent_messages`。但必须修改当前消息服务：

- `_lineage()` 和模型上下文构造要保留 assistant tool call 与 tool result
- `content_parts_json` 要支持 assistant-ui 原生 `tool-call`
- 每轮 assistant message 和 tool result 必须及时落库，不能只存在内存
- system prompt、skill 和 tool schema 要保存版本或不可变快照引用
- 历史恢复必须能重建 tool call 的 running / complete / error 状态

如果现有分支模型无法自然表达 `assistant(tool_call) -> tool -> assistant` 链路，再新增通用 agent message 表；不要为了沿用旧表而丢失真实模型上下文。

### 9. 不应复用的旧代码

以下内容不进入新执行路径：

- `backend/app/research_workflow.py` 中的固定 17 步定义
- `backend/app/services/topic_research.py` 中的 step reroute 和论文状态机
- `ResearchExecutor` 以 `claim_next_step()` 为中心的调度方式
- 旧 planning / screening / synthesis 等职责组件编排
- `research-run-message.tsx`
- `workflow-panel.tsx`
- 7 阶段投影和 Task Center 中针对旧 Research Run 的步骤展示

旧 lease、heartbeat 和 generation fencing 的并发思想可以参考，但新实现应以 agent session / turn 为单位，不能继续依赖固定 `research_steps`。

### 10. 统一后的调用关系

```text
assistant-ui ChatThread
    -> Agent API
    -> 通用 Agent Runtime
        -> LLMClient
        -> Tool Registry
            -> Workspace / arXiv / Paper / Skill adapters
    -> 持久化 assistant/tool messages
    -> SSE 推送 Chat content parts
```

普通 Chat、单篇论文 Chat、Workspace Chat 和 Deep Research 的差别仅来自 session 绑定、system prompt、可用 tools 和已加载 skills，不来自不同的循环或前端页面。


## 八、最小持久化模型

第一版可收敛为以下通用结构：

### `agent_sessions`

- session id / owner id
- system prompt snapshot 或不可变版本引用
- model 配置
- status
- 通用运行限制
- stop reason
- created / updated time

### `agent_messages`

- session id
- sequence number
- role：`user | assistant | tool`
- 结构化 content parts
- tool call id / tool name（如适用）
- created time

### `skill_definitions`

- name
- description
- version
- content
- enabled

工具 schema 也需要版本或快照，确保以后工具定义变化时仍能解释历史调用。若消息表已完整保存 tool call 和 tool result，第一版不必再建一组与其重复的 workflow / step / decision 表。

现有 `research_runs`、`research_steps` 和旧 artifact 表可以为历史数据迁移暂时保留，但不再进入新 Agent 的执行路径，也不为它们继续建设新的前端兼容投影。


## 九、落地顺序

### Phase 1：建立通用 Runtime

- 以 `qa_agent.py` 的循环为原型，但删除论文问答和 Citation 语义
- 实现基于消息序列的 session 级 Agent Loop
- 实现通用 tool registry 和参数校验
- 实现统一的停止条件与运行限制
- 不在 Loop 中读取论文业务状态
- 复用 `LLMClient.chat()`，第一版不要求 provider 流式 tool call

### Phase 2：接入最小工具和 Skill Loader

- 接入两个论文搜索工具
- 接入摘要和全文读取工具
- 接入 `load_skill`
- 只保留极少量 skill 验证加载机制
- 通过适配器复用现有 Workspace、arXiv、PDF、Docling 和正文存储服务

### Phase 3：把现有 Chat 升级为 Agent Chat

- `/api/chat/runs` 从单次文本生成改为调用通用 Agent Runtime
- 普通 Chat、单篇论文 Chat 和 Workspace Chat 继续共用现有 thread 和消息分支
- 持久化每轮 assistant tool call 与 tool result
- 通过 SSE 发送 assistant-ui 原生 tool-call content parts

### Phase 4：替换旧 Deep Research 路径

- Deep Research 继续使用现有 `ChatThread`，不再创建固定 17 步 Run
- 论文研究差异通过 system prompt、skill 和四个论文工具提供
- 单个工具失败作为 observation 返回 Agent，不再由固定 step 决定整条流程

### Phase 5：简化前端

- 删除 17 步及 7 阶段 workflow 展示的活动代码路径
- 保留现有 assistant-ui Chatbox、分支、编辑、重新生成和 Workspace 选择
- 注册通用 Tool fallback renderer，展示工具名称、参数摘要、状态和结果摘要
- 暂不建设新的 workflow、阶段或审计面板

### Phase 6：清理兼容代码

- 在历史数据迁移和回滚方案明确后，删除旧 step handler、固定 dependency 和 workflow API
- 仅因数据库迁移需要而保留的旧表，不得继续影响新 Runtime


## 十、验收标准

### 通用性

- Agent Loop 代码中不存在 Workspace、论文、摘要、全文、artifact、citation 或 report 等业务分支
- 更换 system prompt、skills 和 tools 后，同一个 Loop 可以承载非论文任务
- 下一步 action 始终由 LLM 基于当前上下文选择

### 最小能力

- Agent 只能调用两个搜索工具、两个读取工具和 `load_skill`
- Workspace 搜索严格限定当前 Workspace
- arXiv 搜索不会被 Runtime 自动触发，也不会隐式污染 Workspace
- Skill 加载后仍回到同一个 Agent Loop

### 上下文

- 每个 user / assistant / tool 消息按真实顺序持久化
- 任意一轮均可根据已保存的 prompt、消息、工具 schema 和 skill 版本重建模型输入
- 工具错误和停止原因不会丢失
- 不持久化或展示隐藏思维链

### 前端

- 新 Deep Research 不依赖 17 步或 7 阶段 UI
- 普通 Chat、单篇论文 Chat、Workspace Chat 和 Deep Research 共用现有 `ChatThread`
- Tool 调用使用 assistant-ui 原生 `tool-call` message part
- 用户能以 Chatbox 形式看到对话、工具调用状态和最终回答
- 删除 workflow 展示后不会影响 Agent 的执行和恢复


## 一句话总结

**执行真相就是提供给 LLM 的上下文及其追加产生的消息；Agent Runtime 只做通用的“模型选择 action → 执行 tool / 加载 skill → 追加 observation → 继续循环”，所有论文业务差异都留在 prompt、skill 和 tool 中。**


## 十一、实施状态（Iter19，2026-07-28）

Phase 1–5 已按本方案落地：

- `backend/app/services/agent_runtime.py` 提供唯一的通用循环，只理解 messages、tool schema、tool result 和通用停止条件，不包含论文、Workspace、Citation、Artifact 或 Report 分支。
- `backend/app/services/agent_tools.py` 提供严格类型化 Registry；Deep Research 恰好暴露两个搜索、两个读取和 `load_skill` 五个工具。Workspace ACL 在适配器内执行，arXiv 候选只进入当前会话缓存，不会隐式加入 Workspace。
- Skill 第一版只保留 `paper_research`，由 `load_skill` 按需加载；加载结果作为 tool observation 回到同一循环。
- `/api/chat/route` 现在只做 `normal` / `deep_research` profile 选择，不再写入 `research_runs`、`research_steps` 或 Research Run 卡片。`/api/chat/runs` 统一调用 Agent Runtime。
- 现有 `chat_threads`、`chat_messages` 和 `chat_runs` 被直接复用；assistant tool call/result 作为结构化 `content_parts` 按顺序持久化，历史恢复会重建 provider 所需的 assistant `tool_calls` 与 `role=tool` 消息。
- SSE 发送 `tool.started`、`tool.completed` 和最终 message；前端以 assistant-ui 原生 `tool-call` part 展示通用工具卡。
- 主页已移除活动的 Workflow 侧栏、Run 状态条、全局 Task Center 和旧 Research Run data renderer。普通 Chat、单篇论文 Chat、Workspace Chat 与 Deep Research 共用同一 `ChatThread`。

Phase 6 尚未执行：旧 `research_runs/research_steps`、固定 step handler、Workflow 页面与 API 暂留给历史数据、研究项目和固定报告读取，但新 Deep Research 不再引用它们。待历史数据迁移和回滚方案明确后再物理删除，避免本次迁移同时破坏已有数据。

验证覆盖通用循环、五工具边界、Skill 加载、Workspace 权限、tool part 持久化/历史重建、Deep Research 路由零 Research 副作用、strict mypy 和前端生产构建。全量后端测试在当前提交的干净基线上已有一个旧 17 步测试失败：旧 Pipeline 第 8 次执行后会短路并将剩余步骤标记 skipped，但测试仍固定领取 17 次；该失败可在不含 Iter19 改动的干净副本中复现，不属于新 Agent 路径回归。
