# Spec Delta

## MODIFIED Requirements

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

## ADDED Requirements

### Requirement: 远程委派沿用无需人工交互的执行方式

远程 MCP 的默认助手及其子任务 MUST 沿用远程入口的确认规则。需要用户确认的操作不得执行或产生待办。父答案 MUST 说明跳过的操作，可返回同一轮取得的只读结果。

#### Scenario: P1 远程子任务跳过需确认的写入
- **WHEN** 默认助手的 `ask` 委派专家查询工作流并调用一个需要确认的创建操作
- **THEN** 查询结果正常返回，创建操作未发给下游。父子都没有审批待办，父答案说明创建未执行
