# Design

## Context

`dataagent-backend/api/remote_mcp.py` 将已发布助手暴露为 Streamable HTTP MCP 服务：
- `ask` 通过 `core.task_submission_service.submit_message_task` 创建普通非交互任务（`interactive=False`），此前默认调用 `_wait_for_run` 最长阻塞 `WAIT_SECONDS = 900.0` 秒，每 `WAIT_POLL_SECONDS = 5.0` 秒上报一次 progress 通知。
- `get_run` 此前仅立即读取一次 `_run(run_id)`，不做等待。
- Web 端取消路由 `POST /api/v1/nl2sql/tasks/{task_id}/cancel`（`api/routes.py:525-540`）依次执行 `store.request_task_cancel(task_id, context=store_ctx)`、`await coordinator.request_cancel(task_id)` 并回读 `store.get_task(task_id, context=store_ctx)`。
- Pi 运行时（`core/pi_runtime.py`）每 `CANCEL_POLL_INTERVAL_SECONDS = 1.0` 秒检查一次取消标志，收到取消后给予 `CANCEL_GRACE_SECONDS = 2.0` 秒收敛并写回 `task_status = "suspended"`；而 `waiting` 状态任务在 `store.request_task_cancel` 内即刻原子转为 `suspended`。

## Goals / Non-Goals

**Goals:**
- 让默认 30 秒单次工具调用超时的 MCP 客户端（如 ZCode）能够稳定完成 1–3 分钟查询，且不破坏 25 秒内完成的单次 `ask` 体验。
- 为 MCP 客户端提供 `cancel_run(run_id)`，复用 Web 端取消逻辑并保持与 `get_run` 一致的隔离与结构化响应。
- 改动小、自包含、零数据库迁移、零前端/Web 流程改动。

**Non-Goals:**
- 不实现 MCP Tasks 扩展或 `_meta.timeoutMs`。
- 不改变 Web 端 `/api/v1/nl2sql/tasks/{task_id}/cancel` 的外部行为，不调整 Nginx/代理或后台任务超时。

## Decisions

### 1. 为什么选择 25 秒作为 `ask` 与 `get_run` 的长轮询窗口
- **决策**：将 `WAIT_SECONDS` 从 `900.0` 调整为 `25.0`，`ask`（`background=False`）与 `get_run` 共用 `_wait_for_run(run_id, ctx)`，继续保留 `WAIT_POLL_SECONDS = 5.0` 的 progress 通知与返回前 `_authenticate` 复查。
- **原因**：主流客户端（如 ZCode）默认单次工具调用总超时为 30 秒，且 progress 通知只重置传输层空闲超时而不延长总超时。取 25 秒在 30 秒上限内留出约 5 秒余量，足以覆盖首尾鉴权、DB 查询、任务提交及网络往返；同时对绝大多数短查询（< 25 秒）仍一次 `ask` 返回终态，对 1–3 分钟查询仅需 3–7 次 `get_run` 即可平滑接力，无需高频短轮询。
- **兼容性**：`ask` 的 `background=True` 仍保持立即返回句柄；`get_run` 对已终态任务不进入等待循环、直接返回，对 `failed`/`cancelled` 终态仍以 `isError=False` 返回状态载荷（保持既有契约）。

### 2. 抽取共享取消逻辑 `cancel_task`，避免与 Web 取消路由重复
- **决策**：在 `core/task_submission_service.py`（与 `submit_message_task` 同处）新增 `async def cancel_task(task_id, *, context=None, store=None, coordinator=None)`，封装 `store.request_task_cancel` → `coordinator.request_cancel` → `store.get_task` 三步（store 调用经 `asyncio.to_thread` 执行，不阻塞事件循环）。
- **Web 路由复用**：`api/routes.py` 的 `api_cancel_task` 保留原有的用户/话题可写校验和 `404` 语义，传入注入的 `store` 与 `get_task_coordinator()`（确保既有 `test_routes_contract.py` monkeypatch 与 `test_widget_topic_isolation.py` / `test_handler_concurrency_contract.py` 契约完全兼容）。
- **MCP 复用**：`remote_mcp.cancel_run(run_id, *, ctx)` 先经 `_run_task(run_id)` 复用与 `get_run` 完全相同的用户归属和 `agent_id` 校验；若任务已不在 `ACTIVE_TASK_STATUSES`，直接返回 `_run_result(task)`（`isError=False`）而不写入取消标记；否则调用 `cancel_task`。

### 3. 运行中任务在 `cancel_run` 中短暂等待收敛
- **决策**：调用 `cancel_task` 后，若任务为 `waiting` 则已立即变为 `suspended` 直接返回；若任务仍处于活跃状态（典型为 `running`，Pi 运行时需要 1–3 秒检测并落盘 `suspended`），`cancel_run` 在短暂窗口（`CANCEL_WAIT_SECONDS = 5.0`，间隔 `CANCEL_POLL_SECONDS = 0.25`）内轮询至任务离开 `ACTIVE_TASK_STATUSES`，并在返回前复查鉴权，然后返回 `_run_result(task)`。
- **取舍**：相比立刻返回伪造的 `"cancelled"`，短暂等待收敛既能让常见运行中任务在单次 `cancel_run` 内真实拿到 `status: "cancelled"` 并释放会话占用，又能避免任务尚未真正停止时误报已取消导致紧接着 `ask` 触发 `thread_busy`；若 5 秒内确实未收敛（如极端慢退出），则诚实返回 `status: "in_progress"`，调用方仍可幂等再次调用 `cancel_run` 或 `get_run`。

### 4. 工具描述与注解
- `ask` 与 `get_run` 的 docstring 明确写出："If `status` is `in_progress`, call `get_run` with `run_id` to keep waiting"（并提及 `cancel_run`），引导模型/客户端自动续等而非把 `in_progress` 误判为失败。
- `cancel_run` 在 `create_server()` 中以 `ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True)` 注册，`ctx: Context` 仅作为 keyword-only 参数注入，不暴露在工具输入 schema 中。

## Risks / Trade-offs

- **[25 秒窗口下较慢客户端仍需多次工具回合]** → 属于客户端 30 秒总超时约束下的必然折中，通过工具描述明确指导客户端按 `run_id` 调用 `get_run` 续等。
- **[`get_run` 改为长轮询后调用方阻塞至多 25 秒]** → 已终态任务立即返回，只有运行中任务才等待；`WAIT_SECONDS` 仍远低于 30 秒，且每 5 秒发送 progress 保持连接活跃。
- **[运行中任务取消 5 秒内未收敛]** → `cancel_run` 诚实返回当前 `in_progress` 状态，取消信号已在 DB 与 Redis 生效，后续 `get_run` 或重试 `cancel_run` 均可拿到最终 `cancelled` 状态。
