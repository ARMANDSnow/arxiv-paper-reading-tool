# Iteration iter20 - Chat 历史预算后端统一配置

## Context

Chat 历史预算当前由前端在 `/api/chat/route` 和 `/api/chat/runs` 请求中硬编码为 `12000`，后端请求模型和数据库又各自保留默认值。客户端因此可以覆盖服务端上下文策略，且修改 `LLM_CONTEXT_WINDOW` 不会同步改变 Chat 历史预算。

## Goals

- 由后端环境配置统一决定 Chat 历史 token 预算。
- 前端不再发送或校验历史预算。
- Chat route、普通 Chat、Paper Chat、Workspace Chat 和 Deep Research 使用同一服务端配置。
- 保留现有数据库列作为已解析预算快照，不引入 schema migration。

## Scope

- 后端 Settings、Chat 请求契约、thread/run 创建路径。
- 前端 Chat 请求体和 API 类型。
- `.env.example`、README、后端测试。

## Acceptance Criteria

- 新增 `CHAT_HISTORY_TOKEN_BUDGET`，默认 `12000`，由后端校验。
- Chat 请求模型不再声明 `message_token_limit`。
- 客户端即使发送旧字段也不能覆盖服务端配置。
- 新建 thread 和每次 run 都显式记录服务端预算。
- 现有 context-window 剩余空间裁剪逻辑保持不变。
- 后端测试、strict mypy、前端 build 与 `git diff --check` 通过。

## Plan

1. 增加后端配置和边界校验。
2. 收口 thread/run 服务调用并移除客户端参数。
3. 删除前端硬编码，更新文档。
4. 增加服务端权威配置与旧字段不可覆盖的测试。
5. 完成验证和 closeout。

## Risks And Questions

- `chat_threads.message_token_limit` 暂时保留旧命名；本轮只改变权威来源和语义，不做数据库迁移。
- Pydantic 默认忽略请求中的未知字段，因此旧客户端可平滑过渡，但其旧值不会生效。

## Progress Notes

- 2026-07-28：完成调用链核对，确认活动 `/api/chat/route` 已是只读 profile 选择，实际预算只需在 thread 创建和 `/api/chat/runs` 的 `prepare_run` 路径统一解析。
- 2026-07-28：新增服务端 `CHAT_HISTORY_TOKEN_BUDGET`，删除 Chat 请求模型、前端请求和 smoke 脚本中的客户端预算参数。
- 2026-07-28：保留 `chat_threads.message_token_limit` 作为服务端配置快照；创建 thread 和准备 run 时都显式写入当前配置。
- 2026-07-28：数据库 DDL 的兼容默认值也改为引用同一个后端默认常量，仓库内不再散落第二个 Chat `12000` 字面量。
- 2026-07-28：增加配置边界与客户端旧字段不可覆盖服务端预算的回归测试。

## Closeout

### Summary

- Chat 历史预算现在只有一个运行时权威入口：后端环境变量 `CHAT_HISTORY_TOKEN_BUDGET`，默认 `12000`。
- 前端不再检查或发送 `message_token_limit`；`ChatRunRequest` 和 `ChatRouteRequest` 也不再声明该字段。
- 旧客户端即使继续发送 `message_token_limit`，该值也会被忽略，thread/run 使用服务端配置。
- 数据库列与响应字段暂时保留，语义改为“本次服务端已解析预算快照”，没有 schema migration。
- 实际模型历史仍受 context window 剩余空间约束；论文正文、system prompt、当前用户消息和输出预留优先级保持不变。

### Validation

- 最终定向 Chat/config/schema 回归：`7 passed`。
- 除 `test_project_schema_repository.py` 外的后端测试：`160 passed, 1 failed`；失败为已有 research pipeline 测试固定期待 17 个 step，与本轮无关。
- 完整后端测试在收集时还会被已有的 `_dependency_status` 私有符号导入错误阻断，与本轮无关。
- `python -m mypy`：通过，64 个 source file 无错误。
- `npm run build`：通过。
- `git diff --check`：通过，仅有工作区 CRLF 提示。

### Review

- 搜索确认活动前端与 Chat API 请求契约中已无 `message_token_limit`。
- 搜索确认所有生产 thread 创建都通过 `create_thread`，由后端显式写入统一配置；run 开始时再次刷新快照。
- 未改动用户已有的 `package-lock.json`、`src/lib/query-hooks.ts` 和本地演示/文档文件。

### Follow-ups

- 如果后续要统一全部 LLM token/context 限制，可在独立迭代中建立命名清晰的 Budget Settings 分组；本轮只收口 Chat 历史。
- 数据库列可在未来 schema 清理时改名为 `history_token_budget`，但不是本轮功能所需。
