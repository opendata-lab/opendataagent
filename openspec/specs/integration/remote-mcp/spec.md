# integration/remote-mcp Specification

## Purpose

规定远程 MCP 助手工具的 25 秒服务端长轮询等待行为（`ask` 与 `get_run`）以及 `cancel_run` 工具的取消、权限校验与终态幂等返回行为。

## Requirements

### Requirement: 远程 MCP 长轮询等待与续接
`ask`（默认 `background=false`）与 `get_run` MUST 共用约 25 秒（`WAIT_SECONDS = 25.0`）的服务端长轮询上限，并在任务活跃期间保留每 5 秒（`WAIT_POLL_SECONDS = 5.0`）一次的进度通知及返回前鉴权复查。默认助手的 `waiting_child` MUST 视为父任务仍活跃。超过等待窗口仍未完成时 MUST 返回 `status: "in_progress"`、`run_id`、`thread_id` 与 `retry_after_ms`（`isError: false`）。`ask` 与 `get_run` 的工具描述 MUST 明确说明当 `status` 为 `in_progress` 时使用 `run_id` 再次调用 `get_run` 继续等待。

#### Scenario: 耗时超过 25 秒的查询通过 ask 与多次 get_run 完成（锚点 U1）
- **WHEN** 客户端在 `WAIT_SECONDS` 窗口内持续运行中的任务上调用 `ask(question, request_key)`，在返回 `in_progress` 后使用返回的 `run_id` 连续调用 `get_run(run_id)`，第一次 `get_run` 到期时任务仍运行中、第二次 `get_run` 期间任务完成
- **THEN** `ask` 在达到等待上限后返回 `status: "in_progress"`、该 `run_id`、`thread_id` 与 `retry_after_ms` 且不重复创建任务；首次 `get_run` 同样在等待上限内返回进度通知并给出 `status: "in_progress"`；第二次 `get_run` 在任务完成后返回终态结果（`status: "answered"`、`answer`、`message_id`、`files`），与同次完成的响应结构一致

#### Scenario: 25 秒内完成的查询通过单次 ask 直接返回（锚点 U2）
- **WHEN** 客户端调用 `ask(question, request_key)`（默认 `background=false`），对应任务在等待上限内完成
- **THEN** 单次 `ask` 直接返回终态结果（`status: "answered"`、`run_id`、`thread_id`、`message_id`、`answer`、`files`），`isError` 为 `false`，与原有同步完成行为一致

#### Scenario: 长轮询返回前令牌失效时拒绝释放结果
- **WHEN** 客户端调用 `ask` 或 `get_run` 并在等待期间其访问令牌被撤销或失去助手访问权限
- **THEN** 工具在释放结果前鉴权复查失败，返回 `isError: true` 与结构化错误（`unauthorized` 或 `not_found`），不泄露任务结果

#### Scenario: P1 远程委派长轮询保留父任务 ID
- **WHEN** 客户端调用默认助手的 `ask`，等待窗口届满时父任务为 `waiting_child`，随后使用返回的 `run_id` 调用 `get_run`
- **THEN** 等待中的调用返回 `in_progress`、原父 `run_id`、`thread_id` 和重试间隔。子任务完成后同一父 `run_id` 返回最终汇总。沿用父任务所有者及助手权限检查

### Requirement: 通过 cancel_run 取消远程 MCP 运行
远程 MCP 服务 MUST 在工具列表中注册 `cancel_run(run_id)`（工具注解为非只读且幂等：`readOnlyHint=false`、`idempotentHint=true`），复用既有任务取消逻辑（与 `POST /api/v1/nl2sql/tasks/{task_id}/cancel` 一致）。取消活跃任务后 MUST 返回取消后的结果状态并使 Web 端可见该任务已取消；访问他人、不存在或其他助手的 `run_id` MUST 返回与 `get_run` 相同的访问错误；对已结束任务调用 MUST 不报错且直接返回其终态状态，不得篡改其终态。

#### Scenario: 取消活跃运行并同步反映到任务存储（锚点 U3）
- **WHEN** 调用方对本人当前助手下处于排队或运行中的 `run_id` 调用 `cancel_run(run_id)`
- **THEN** 调用经过共享任务取消逻辑（写库取消请求并通知协调器取消），返回 `isError: false`、`status: "cancelled"` 及标准 `error.code == "task_cancelled"` 载荷；通过 Web 端/任务存储查询该任务时其状态为已取消（`suspended`）

#### Scenario: 取消他人或无权访问的 run_id 返回与 get_run 相同的访问错误（锚点 U3）
- **WHEN** 调用方以他人、其他助手或不存在的 `run_id` 调用 `cancel_run(run_id)`
- **THEN** 工具返回 `isError: true` 且 `structuredContent.error` 与 `get_run(run_id)` 的错误完全一致（`code: "not_found"` 及相同 `next_step`），不触发任何取消写入

#### Scenario: 取消已结束的运行幂等返回其终态且不报错（锚点 U3）
- **WHEN** 调用方对已经处于终态（`finished`、`error` 或 `suspended`）的 `run_id` 调用 `cancel_run(run_id)`
- **THEN** 工具返回 `isError: false` 及该运行原本的终态结果（`status` 分别为 `answered`、`failed` 或 `cancelled`，保留原答案或错误信息），不触发重复取消写入

### Requirement: 远程委派沿用无需人工交互的执行方式

远程 MCP 的默认助手及其子任务 MUST 沿用远程入口的确认规则。需要用户确认的操作不得执行或产生待办。父答案 MUST 说明跳过的操作，可返回同一轮取得的只读结果。

#### Scenario: P1 远程子任务跳过需确认的写入
- **WHEN** 默认助手的 `ask` 委派专家查询工作流并调用一个需要确认的创建操作
- **THEN** 查询结果正常返回，创建操作未发给下游。父子都没有审批待办，父答案说明创建未执行
