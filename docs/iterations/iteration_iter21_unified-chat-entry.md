# Iteration iter21 - 统一 Chat 入口

## Context

通用 Chat 前端仍暴露“自动判断 / 普通对话 / 深度研究”三档选择，但 Iter19 后它们已经共享同一消息树和 Agent Runtime。继续保留选择器会让用户误以为存在三套独立能力，并让 `auto` 每次多一次 `/api/chat/route` 请求。

## Goals

- 前端只保留一个 Chat 入口，不再暴露模式选择。
- 通用 Chat 默认具备按需研究工具能力。
- Paper Chat 保持论文上下文与论文工具边界。
- 模式/profile 由后端根据 thread 类型决定，客户端不能覆盖。

## Scope

- Chat composer、Chat 页面、前端 API 与类型。
- `ChatRunRequest` 和 `prepare_run` 的 profile 决策。
- 定向 Chat 回归、mypy 与前端构建。

## Closeout

### Summary

- 删除前端三档模式下拉框、`mode` URL 参数、`ChatRouteMode`/`ChatRouteResponse` 和 `routeChatMessage`。
- 前端发送消息时直接调用 `/api/chat/runs`，不再先调用 `/api/chat/route`。
- `ChatRunRequest` 不再接受 `agent_mode`；后端对通用 thread 使用 `deep_research` profile，对 Paper Chat 使用 `normal` paper profile。
- 旧 `/api/chat/route` 暂时保留为兼容入口，本轮不扩大为后端路由模块删除。

### Validation

- 定向 Chat 回归：`4 passed`。
- strict mypy：64 个 source file 无错误。
- `npm run build`：通过。
- `git diff --check`：通过，仅有工作区 CRLF 提示。
- 按用户要求未运行全量后端测试。

### Review

- `src` 中已无 `ChatRouteMode`、`routeChatMessage`、`routingEnabled`、`initialMode` 或三档模式文案。
- 通用 Chat 与 Paper Chat 的 profile 选择均有定向断言。

### Follow-ups

- 确认没有旧客户端依赖后，可在独立清理中删除 `/api/chat/route`、classifier 和相应测试。
