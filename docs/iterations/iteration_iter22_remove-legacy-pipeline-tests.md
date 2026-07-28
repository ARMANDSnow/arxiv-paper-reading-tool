# Iteration iter22 - 删除旧流水线测试

## Context

固定 Topic Research Pipeline 和 Project Analysis Pipeline 已退出当前 Chat 活动路径，其中 Project Analysis 生产代码已经删除，但测试仍导入 `_dependency_status` 等不存在的私有函数，导致 pytest 在 collection 阶段反复失败。旧 deterministic Research Harness 测试也继续占用测试时间。

## Goals

- 删除只覆盖旧固定流水线的测试。
- 清理混合 Project repository 测试中的旧分析断言。
- 保留当前 Agent Runtime、Chat、论文加工、Project CRUD、schema migration、ACL 和质量评估测试。
- 消除 `_dependency_status` collection error。

## Closeout

### Summary

- 删除 `backend/tests/test_research_pipeline.py`，移除 18 个旧 Topic Pipeline/旧 migration-contract 用例。
- 从 `test_core.py` 删除 8 个 deterministic Research Harness 的 step、lease、retry、decision、executor 和 SSE 用例。
- 从 `test_project_schema_repository.py` 删除旧 Project Analysis dependency 用例，并移除七步分析 Run、coverage、dependency ledger 与 fencing 断言。
- 保留 Project v9 migration、CRUD、归档、排序、backlink、动态 stale/inaccessible tombstone 测试。
- 测试收集从原本潜在的 166 项收敛为 139 项。

### Validation

- `pytest backend/tests --collect-only -q`：139 项收集成功，无 import/collection error。
- `pytest backend/tests/test_project_schema_repository.py -q`：4 passed。
- `git diff --check`：通过，仅有工作区 CRLF 提示。
- 按用户要求未执行全量测试。

### Review

- `backend/tests` 中已无 `TopicResearchPipeline`、`ProjectResearchPipeline`、`create_harness_run`、`_dependency_status`、`create_project_analysis_run`、`get_project_analysis_inputs` 或 `validate_project_inputs` 引用。
- 当前 Chat“不再创建旧 topic Run”的边界测试仍保留；它保护当前架构，不执行旧流水线。

### Follow-ups

- 后续确认历史 Research API 无客户端依赖后，可连同生产 compatibility endpoint 和 repository 一起删除；本轮只处理测试。
