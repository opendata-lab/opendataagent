# Proposal

## Why

后端自 2026-03 起已具备定时消息接口（`/message-schedule`）、数据表与协调器定时循环，但一直缺少前端入口与执行模式/收件箱闭环，也存在列表返回字段错位、等待态未同步等缺陷（见 GitHub Issue #141）。为让内网分析师与运营人员能够将常用分析问题配置为周期性自动执行并集中查看结果，本次正式上线「定时任务」能力。

## Use Cases

适用部署：内网部署，数十名用户，每人配置数条定时任务。

- **U1 从会话创建定时任务**：分析师在主对话页（`NL2SqlChatV2.vue`）完成一次问答后，点击顶部「定时」按钮打开表单，表单自动预填当前会话，填写任务名称、要发送的消息、执行周期（预设：每天 / 每周某天 / 每月某日 + 时间，以及高级 cron 表达式）、时区（默认系统时区）和执行模式（「回到当前会话」续接上下文，或「每次新开会话」为同一智能体与所有者新建独立会话）。
- **U2 「定时任务」菜单页作为收件箱**：用户每天或每周打开侧边栏「定时任务」页面，查看**自己的**定时任务列表（名称、模式、所属会话/智能体、下次执行时间、上次执行状态）并执行启停、编辑、删除；在同页查看最近执行记录及未读标记，点击某条执行记录即标为已读并跳转到对应会话（「每次新开会话」模式跳到该次运行新建的会话）。
- **U3 到点执行与状态沉淀**：协调器到点后以会话所有者身份走常规发送路径执行任务；执行记录持久化本次状态（成功 / 失败 / 等待处理——命中审批卡或提问卡时）以及关联的 `task_id` 与 `topic_id`。

## Non-Goals

- 不支持在对话中通过自然语言调用 Agent 工具创建或管理定时任务
- 不提供邮件、IM 等外部通知推送
- 不提供管理员查看所有用户定时任务的全局视图
- 不提供失败自动重试机制
- 不提供基于外部事件触发的调度

## Size Estimate

- 后端：约 +150 行（不含测试与迁移/文档），新增 `run_mode` 列、执行日志 `topic_id`/`read_at` 列、新开会话执行路径、已读状态与近期执行记录接口，并修复旧后端已发现缺陷。
- 前端：约 +450 行（不含测试），新增定时任务表单弹窗、主对话页「定时」按钮、侧边栏「定时任务」菜单与收件箱页面。

## What Changes

- 后端数据模型与迁移（`20261213_000053_schedule_run_mode_and_log_read.py`）：
  - `da_agent_message_schedule` 新增 `run_mode` 列（`current_topic` / `new_topic`，默认 `current_topic`）。
  - `da_agent_message_schedule_log` 新增 `topic_id` 与 `read_at` 列，并回填历史记录的 `topic_id`。
- 后端定时任务执行与 API：
  - 修复 `/message-schedule/queries` 与 `/message-schedule/{schedule_id}/logs` 读取 `items` 而非 `list` 导致始终返回空列表的缺陷。
  - 协调器 `_fire_schedule` 支持 `new_topic` 模式（按原会话智能体、所有者与权限模式创建新会话并投递消息），并记录 `schedule_log.topic_id`。
  - 任务挂起在提问卡（`waiting_input`）或审批卡（`waiting_permission`）时同步更新关联 `da_agent_message_schedule_log.status`，恢复运行或终态时同步更新。
  - 新增当前用户近期执行记录查询接口 `POST /api/v1/nl2sql/message-schedule/logs/recent`（含未读数）与标为已读接口 `POST /api/v1/nl2sql/message-schedule/logs/{schedule_log_id}/read`。
  - `RuntimeConfigResponse` 增加系统默认时区 `timezone`，供前端表单预填默认时区。
- 前端界面：
  - 主对话页顶部操作栏新增「定时」按钮，打开预填当前会话的定时任务弹窗。
  - 侧边栏新增「定时任务」菜单与 `/schedules` 路由（全员可见，带未读徽标），提供我的定时任务管理与最近执行收件箱。

## Capabilities

### New Capabilities
- `conversation/scheduled-tasks`: 对话定时任务的创建、编辑、启停、删除、两种执行模式（续接原会话/每次新开会话）、到点执行与状态记录，以及个人定时任务收件箱与未读已读流转。

### Modified Capabilities
- （无现有 spec 需求变更）

## Impact

- 后端：`dataagent-backend/alembic/versions/20261213_000053_schedule_run_mode_and_log_read.py`、`dataagent-backend/models/schemas.py`、`dataagent-backend/core/topic_task_store.py`、`dataagent-backend/core/session_checkpoint.py`、`dataagent-backend/core/task_coordinator.py`、`dataagent-backend/api/routes.py`、`dataagent-backend/tests/`。
- 前端：`dataagent-frontend/src/api/nl2sql.js`、`dataagent-frontend/src/router/index.js`、`dataagent-frontend/src/views/intelligence/IntelligentQueryView.vue`、`dataagent-frontend/src/views/intelligence/NL2SqlChatV2.vue`、`dataagent-frontend/src/views/intelligence/ScheduleFormDialog.vue`、`dataagent-frontend/src/views/intelligence/ScheduledTasksView.vue`、`dataagent-frontend/src/utils/scheduleCron.js`、`dataagent-frontend/src/composables/scheduleCounts.js`。
- Runtime（`dataagent-runtime-pi`）：无改动。
