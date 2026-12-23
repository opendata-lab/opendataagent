# Proposal

Closes #221

## Why

远程 MCP（`dataagent-backend/api/remote_mcp.py`）当前在 `ask` 中最多同步等待 `WAIT_SECONDS = 900` 秒，而主流 MCP 客户端（如 ZCode）对单次工具调用默认设置 30 秒总超时，且 progress 通知仅重置传输层空闲超时、不会延长总超时；超过 30 秒的查询会被客户端直接切断并报失败，而服务端任务仍在后台运行。同时 MCP 侧缺少取消运行的能力，用户无法从客户端中止耗时查询。本次将 `ask` 与 `get_run` 改为约 25 秒的服务端长轮询，并新增复用现有任务取消逻辑的 `cancel_run` 工具。

## Use Cases

适用部署：内网/团队部署，少量分析人员通过个人 MCP 客户端（如 ZCode、Claude Desktop 等，单次工具调用常见 30 秒默认总超时）使用个人访问令牌调用已发布的 DataAgent 助手，单次分析查询耗时通常在 5 秒至 3 分钟。

- **U1 耗时 1–3 分钟的查询跨多次长轮询完成**：分析人员在默认 30 秒单次调用超时的个人客户端中调用 `ask` 提出耗时 1–3 分钟的问题（每天数次）。`ask` 在约 25 秒内返回 `status: "in_progress"`、`run_id` 和 `retry_after_ms`；客户端据此重复调用 `get_run(run_id)`（每次 ≤ 约 25 秒），任务完成后拿到与今天完成态结构一致的最终答案与文件链接。
- **U2 25 秒内完成的常规查询一次返回**：分析人员提出可在 25 秒内完成的常规问数问题（日常高频）。单次 `ask` 调用直接返回终态结果（`status: "answered"`、答案及附件），行为与现状一致。
- **U3 用户主动取消运行中的查询**：分析人员发现问题问错或耗时过长时（偶发），通过客户端调用 `cancel_run(run_id)` 中止查询。调用复用既有任务取消逻辑，返回取消后的状态（`cancelled`），网页端对应任务同步显示为已取消；传入他人或无权访问的 `run_id` 返回与 `get_run` 一致的访问错误；传入已结束的 `run_id` 直接返回其终态结果且不报错。

## Non-Goals

- 不引入 MCP Tasks 异步扩展协议（主流客户端尚未支持）。
- 不为工具声明 `_meta.timeoutMs` 作为依赖路径。
- 不做部分答案流式返回。
- 不改动 Web 端对话流程、任务协调超时预算或 Nginx/反向代理超时配置。

## Size Estimate

- 后端约 **+150–250 行**（核心实现 + 共享取消辅助 + 文档更新）+ 定向单测（代码与测试合计不超过 ~600 行），零数据库迁移、零前端改动、零新增依赖。

## What Changes

- **25 秒长轮询（`ask` 与 `get_run`）**：
  - 将 `WAIT_SECONDS` 从 `900.0` 调整为 `25.0`，保留每 5 秒（`WAIT_POLL_SECONDS = 5.0`）的 progress 通知和返回前令牌/助手权限复查。
  - `get_run` 复用同一 `_wait_for_run` 25 秒长轮询逻辑（已终态的任务直接返回，运行中任务等待至多 25 秒后返回终态或 `in_progress`）。
  - 更新 `ask` 与 `get_run` 的工具描述，明确说明当 `status` 为 `in_progress` 时用 `run_id` 继续调用 `get_run` 等待（或用 `cancel_run` 取消）。
- **新增 `cancel_run(run_id)` 工具与共享取消逻辑**：
  - 从 Web 取消路由 `POST /api/v1/nl2sql/tasks/{task_id}/cancel` 抽出共享任务取消逻辑（`core/task_submission_service.py` 中的 `cancel_task`），由 Web 路由与远程 MCP `cancel_run` 共用，避免重复实现。
  - 在 `create_server()` 中注册 `cancel_run`（注解：`readOnlyHint=False`、`destructiveHint=False`、`idempotentHint=True`）；沿用 `_run_task` 归属与助手校验以及模块既有错误格式。
  - 对已处于终态的 `run_id`，不触发取消写入，直接以非错误形式返回其终态结果；对运行中任务请求取消后短暂等待收敛，返回真实状态。
- **文档更新**：
  - 更新 `docs/handbook/api.md` 与 `deploy/README.md` 中的单助手 MCP 工具清单、25 秒长轮询等待行为与 `cancel_run` 说明。

## Capabilities

### New Capabilities
- `integration/remote-mcp`: 远程 MCP 助手工具的长轮询等待（`ask`/`get_run` 25 秒上限与进度通知）及运行取消（`cancel_run` 复用取消逻辑、访问隔离与终态幂等返回）。

### Modified Capabilities
- （无现有 spec 需求变更）

## Impact

- 后端：`dataagent-backend/core/task_submission_service.py`、`dataagent-backend/api/routes.py`、`dataagent-backend/api/remote_mcp.py`、`dataagent-backend/tests/test_remote_mcp.py`。
- 文档：`docs/handbook/api.md`、`deploy/README.md`。
- 数据库、前端与 Pi 运行时：无改动。
