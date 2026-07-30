# Iteration iter25 - 简化单篇论文 Paper Chat

## Context

当前 Paper Chat thread 已正确绑定 `paper_id`，但模型消息没有提供当前论文的可信身份，论文读取工具又依赖 Workspace L1/L2 索引。结果是用户在论文详情页询问“这篇论文讲什么”时，模型仍要求用户补充论文标题、arXiv ID 或 DOI。

产品决定将 Paper Chat 收敛为只围绕当前论文的简单问答：不绑定 Workspace，不经过 L1/L2 索引，直接按需读取已解析的当前论文章节。

## Goals

- 后端根据 Paper Chat thread 自动向模型提供当前论文身份。
- Paper Chat 只开放当前论文概况和当前论文章节读取能力。
- Paper Chat 不依赖 Workspace 或 L1/L2 索引。
- Paper Chat 不能读取 thread 绑定论文之外的内容。
- Main Chat 与 Workspace Chat 的现有行为保持不变。

## Scope

- Paper Chat system prompt 与可信论文身份注入。
- 当前论文专用 Agent tools 与 registry 分流。
- Paper Chat、Main Chat、Workspace Chat 的定向回归测试。
- 相关 README、iteration 和 handoff 文档更新。

## Acceptance Criteria

- 已解析论文中的 Paper Chat 能直接回答“这篇论文讲什么”，无需用户再次给出论文标识。
- Paper Chat 工具不接收 `paper_id`，只能通过服务端 thread 上下文读取当前论文。
- Paper Chat 可获取当前论文元数据、摘要、章节目录和指定完整章节。
- Paper Chat 不暴露 Workspace、arXiv、Skill 或跨论文工具。
- 未解析、无权限或 section 不存在时 fail closed。
- Main Chat 与 Workspace Chat registry、prompt 和 thread 行为无回归。

## Plan

1. 新增当前论文概况与章节读取工具。
2. 按 `thread.paper_id` 为 Paper Chat 使用独立最小工具集。
3. 在 Paper Chat prompt 中注入服务端可信论文身份并移除三级索引语义。
4. 更新定向测试，覆盖范围隔离与 Main/Workspace 回归。
5. 运行后端测试、mypy、前端构建和差异检查。

## Risks And Questions

- 不再使用 L2 后，复杂问题可能需要多次读取章节；通过先返回摘要和章节目录控制上下文规模。
- 不将整篇长论文默认注入模型，避免上下文溢出和额外成本。
- 现有 Workspace 索引继续服务 Workspace Chat，本轮不得扩大或改变其语义。

## Progress Notes

- 2026-07-30：完成现状诊断，确认真实 Paper Chat thread 已绑定正确 `paper_id`，但没有工具调用；当前工具链与无 Workspace thread 契约不一致。
- 2026-07-30：用户确认采用简单单论文问答方案，不新增全局 L2。
- 2026-07-30：新增 `get_current_paper_overview` 与 `read_current_paper_section`，参数中不接受 `paper_id`，论文范围完全来自服务端 thread。
- 2026-07-30：Paper Chat 使用独立最小工具集并注入可信论文身份；Main Chat 与 Workspace Chat 的 registry 分支保持原样。
- 2026-07-30：补充论文范围、无需索引、prompt 身份、未解析与无权限 fail-closed 回归测试；同步 README、Skill 和旧设计文档的适用边界。

## Closeout

### Latest Main Integration (2026-07-30)

- 已将最新 `origin/main`（`ebd3bd6`）合入 `codex/simple-paper-chat`。
- Paper Chat 仍优先使用绑定的 `paper_id`，只暴露当前论文概况和章节读取工具；Workspace Chat 保留最新 main 的全局 L1、注入 L2 和 Workspace L3 工具。
- 当前论文目录优先使用 main 新增的持久化 section title，旧数据仍保留从正文标题回退的兼容路径。
- 验证：Paper Chat 定向回归 `3 passed`；Workspace/section title 回归 `7 passed`；Python 编译检查通过；前端生产构建通过。
- 仓库既有 `test_core.py` 对已删除 `research_tools` 的导入仍阻塞完整 pytest 收集；定向 mypy 在本机异常卡住后终止，未宣称通过。

完成。Paper Chat 不再依赖 Workspace 或 L1/L2：模型先读取当前论文的元数据、摘要和章节目录，再按需读取相关完整章节；工具无法指定或切换到其他论文。前端继续复用现有 Paper Chat，无需接口或数据库迁移。

验证结果：

- Paper/Main/Workspace 定向回归：`6 passed`。
- 本轮 3 个后端模块定向 strict mypy：通过。
- 前端 `npm run build`：通过。
- `git diff --check`：通过。
- 仓库级 pytest 未宣称通过：`backend/tests/test_core.py` 仍引用已删除的 `backend.app.services.research_tools`，属于本轮前已存在的收集阻断。
- 仓库级 mypy 未宣称通过：配置仍包含已删除的 `backend/app/services/research.py`；本轮修改文件的定向检查已通过。
