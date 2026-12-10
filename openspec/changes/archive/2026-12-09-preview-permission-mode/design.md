# Design

## Context

见 proposal.md「Why」。对话组件的输入框（`packages/agent-conversation/src/ui/Composer.vue:88`）只在 `composerConfig.permissionModes` 非空时显示选择器；切换模式时调用传输层的 `setPermissionMode`，`createNl2SqlTransport` 用 `updateTopic` 实现（`nl2sqlTransport.js` 约 253 行），调试预览复用该传输层，因此中途切换已经可用，缺的只是选择器和首条消息的模式。首条消息在主对话里随 `deliver-message` 的 `permission_mode` 带给后端；调试预览把 `deliverMessage` 改写为调用 `preview-tasks`，并丢掉了这个字段。

## Goals / Non-Goals

- 目标：调试预览与主对话在权限模式上行为一致；三处界面的选项只有一份定义。
- 非目标：见 proposal.md；不引入共享的完整输入框配置。

## Decisions

### 1. 选项列表放在应用内共享
新建 `dataagent-frontend/src/views/intelligence/permissionModes.js` 导出 `PERMISSION_MODE_OPTIONS`（内容与现在 `NL2SqlChatV2.vue:426`、`WidgetChat.vue:198` 中的相同），三个页面引用它。
- 备选：从对话组件包 `@opendataagent/agent-conversation` 导出。三处界面都在本应用内，应用内共享已够用；放进组件包会成为公开 API，还要补 `types/index.d.ts` 并验证类型导入（Codex 评审第 5 条），本次不做。

### 2. 首条消息的模式随 `preview-tasks` 带上，而不是改 `preview-topics`
预览会话在第一次发送时由 `resolvePreviewEndpoint` 创建，此时组件已有用户选择的模式；`deliverMessage` 的参数里本来就有 `permission_mode`，只需在调试预览的改写里传下去。后端照 `deliver-message` 的做法：在确认预览会话属于该智能体之后、提交任务之前，用 `update_topic` 写入模式（`update_topic` 内部已经做 `normalize_permission_mode`）。
- 备选：给 `preview-topics` 加 `permission_mode`。只覆盖创建时刻，中途切换后的首条消息仍要另行处理，不如统一在提交时写入。

### 3. 写入模式的时机
顺序为：会话归属检查 → `reserve_preview` → 写入模式 → `submit_message_task`。调度器在任务开始执行时才读取会话的权限模式（`task_coordinator.py` 约 252 行，latest-mode-wins），而 `reserve_preview` 会在上一个调试任务未结束时返回 409（`agent_draft_service.py` 约 161 行）。如果先写模式再预留，一个被拒绝的请求就会把已排队任务的模式改掉，例如把排队中的 Plan 任务改成 Bypass。

### 4. 重新打开时恢复已保存的模式
配置页恢复调试会话时只拿到 `preview_topic_id`（`AgentDetailView.vue` 约 1013 行），共享传输层加载会话也只返回消息和运行状态。恢复时再读一次会话详情（现有的会话 GET 接口），用其中的 `permission_mode` 初始化选择器；新建的调试会话默认 `default`。否则重新打开一个 Bypass 的调试会话会显示 Default，下一次发送又把会话改回 Default。

## Risks / Trade-offs

- 组件包新增导出属于公开 API 的扩展，随应用同版本发布，不破坏现有宿主。
- 调试预览选 Bypass 时，写操作会真的执行到草稿配置连接的系统；这与正式会话相同，由管理员自行选择，本次不加额外提示。
