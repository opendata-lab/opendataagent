# Design

## Context

参见 `proposal.md` 的背景与用例。后端已有 `da_agent_message_schedule`、`da_agent_message_schedule_log`、`da_agent_message_queue` 三张表，以及 `/api/v1/nl2sql/message-schedule` 路由与 `TaskCoordinator._schedule_loop`。本次复用现有数据表和路由体系，不做重写，仅补齐用例所需的字段、接口、执行模式、状态同步与前端 UI，并修复旧实现中已核实的缺陷。

## Goals / Non-Goals

**Goals:**
- 用最小增量打通 U1（对话页创建）、U2（个人定时任务页与收件箱）、U3（到点执行与状态沉淀）。
- 修复旧后端已发现的 4 处缺陷：
  1. `api_query_message_schedules` / `api_list_message_schedule_logs` 读取 `page.get("items")` 而 store 返回 `"list"`，导致列表恒为空。
  2. 任务挂起在提问卡/审批卡时 `da_agent_message_schedule_log.status` 未同步更新。
  3. `api_update_message_schedule` 校验顺序错误（未先校验原 schedule 归属与可写性）。
  4. 创建/更新缺少对空名称、空消息内容与非法 `run_mode` 的校验。

**Non-Goals:**
- 不改造 `da_agent_message_queue` 既有记录写入链路（保持兼容，避免牵连历史队列测试与字段）。
- 不新增独立后台进程，继续复用 `TaskCoordinator._schedule_loop` 与 Redis 调度锁。
- 不修改 `dataagent-runtime-pi`。

## Decisions

### 1. 数据模型增量（单一 Alembic 迁移 `20261213_000053`）
- `da_agent_message_schedule` 新增 `run_mode VARCHAR(32) NOT NULL DEFAULT 'current_topic'`。可选值：`current_topic`（回到当前会话）与 `new_topic`（每次新开会话）。
  - 备选方案：新建关联表记录运行目标配置。因仅有一个二元枚举字段，直接加列最简单且向后兼容。
- `da_agent_message_schedule_log` 新增：
  - `topic_id VARCHAR(64) NULL`：记录本次执行实际落地的会话 ID（`current_topic` 为原会话 ID，`new_topic` 为新建会话 ID），并在迁移时为历史行回填 `s.topic_id`。
  - `read_at DATETIME NULL`：UTC 时间，`NULL` 表示未读，非空表示已读。新执行创建时默认 `NULL`，用户打开时写入 `CURRENT_TIMESTAMP`。
  - 备选方案：布尔列 `is_read`。使用 `read_at` 同时保留已读时间且与项目统一 UTC 时间戳规范一致，接口响应派生返回 `is_read: bool` 和 `read_at: str | None`。

### 2. `new_topic` 模式的新会话构建
- 定时计划仍绑定创建时的源 `topic_id`（继承其 `user_id`、`source`、`website_id`、`agent_id`、`permission_mode`）。
- 触发时在 `_fire_schedule` 中：
  1. 先计算 `next_run_at`、创建 `schedule_log`（初始 `topic_id=source_topic_id`）并推进 `da_agent_message_schedule.next_run_at`，确保即使后续失败也不会在下次扫描（10s 后）死循环重试。
  2. 读取源会话并校验所有者账号与智能体权限。
  3. 若 `run_mode == "new_topic"`，复用普通新建会话（`POST /api/v1/nl2sql/topics`）的同一路径调用 `require_agent_access` + `build_agent_snapshot`，加载该 `agent_id` 的最新已发布配置（若已删除、未发布或无访问权限则直接记录失败且不创建新会话），用相同 `user_id`、`source`、`website_id`、`permission_mode` 创建新会话（标题为 `<计划名> · <MM-DD HH:mm>`，按计划时区格式化），并更新 `schedule_log.topic_id` 为新会话 ID。`current_topic` 模式保持源会话既有快照不变。
  4. 写入 `message_queue` 并调用 `submit_message_task`，与手动发消息共享完全一致的投递、权限、沙箱与消息持久化链路。

### 3. 等待处理状态的同步
- 在 `SessionCheckpointStore.commit_session_segment`（持久化 `question_request` / `permission_request` 卡片并将任务置为 `waiting_input` / `waiting_permission` 时），同事务更新该任务关联的 `da_agent_message_schedule_log.status`（仅当 `finished_at IS NULL`）。
- 在 `_append_interaction_if_waiting` 和 `mark_task_running` 恢复执行时，同事务将未结束的 `da_agent_message_schedule_log.status` 置回 `running`。
- 任务终态（`finish_task` / `request_task_cancel`）已有同步逻辑，继续复用。
- 前端将 `waiting_input` 和 `waiting_permission` 统一映射为「等待处理」标签。

### 4. API 与权限边界
- 复用 `/api/v1/nl2sql/message-schedule` 路由：
  - `POST /queries`：继续通过 `_topic_context_predicate` 严格按当前 `user_id` 过滤（即便是管理员也仅看自己的定时任务），每条记录附带 `run_mode`、`topic_title`、`last_run_status`、`last_run_topic_id`。
  - `POST /logs/recent`：新增当前用户近期执行收件箱接口（支持可选 `schedule_id`、`page`、`page_size`），联查 `da_agent_message_schedule_log` + `da_agent_message_schedule` + `da_agent_topic`，返回 `unread_count` 和执行记录列表（含 `schedule_name`、`run_mode`、`topic_id`、`topic_title`、`agent`、`task_id`、`status`、`is_read`、`read_at`、`error_message`、`started_at`、`finished_at`）。
  - `POST /logs/{schedule_log_id}/read`：将当前用户有权访问的执行记录标为已读（幂等，重复调用保持原 `read_at`），无权或不存在返回 `404`。
- `GET /api/v1/nl2sql/runtime-config` 新增 `timezone` 字段（取自 `get_settings().dataagent_timezone`），供前端新建定时表单默认填充系统时区。

### 5. 前端信息架构
- `utils/scheduleCron.js`：纯函数封装预设（每天 / 每周 / 每月）与 5 段 cron 表达式双向转换、可读摘要生成和基础校验，便于单元测试。
- `ScheduleFormDialog.vue`：新建/编辑共用弹窗，支持会话页新建（预填当前会话且展示所属会话/助手）以及定时任务页编辑。
- `NL2SqlChatV2.vue`：在顶部操作栏（当前会话存在且非只读时）增加「定时」按钮，点击打开 `ScheduleFormDialog`。
- `ScheduledTasksView.vue`：`/schedules` 页面，左右/上下分栏呈现「我的定时任务」与「最近执行（收件箱）」，包含启停、编辑、删除、未读点与点击打开会话并标已读。
- `IntelligentQueryView.vue` + `composables/scheduleCounts.js`：侧边栏增加「定时任务」入口（面向所有登录用户），展示未读执行数量并在标为已读后即时刷新。

## Risks / Trade-offs

- [删除源会话级联删除定时任务] → `da_agent_message_schedule.topic_id` 已有 `ON DELETE CASCADE` 外键；这是既有表约束，删除源会话会同时删除依附其上的定时任务。对 `new_topic` 模式，各次历史新开的会话独立存在，不受源会话删除影响；若删掉某次新开会话，对应 `schedule_log.topic_id` 无外键约束，点击时聊天页按常规不存在会话处理。
- [定时任务触发使用默认模型配置] → `submit_message_task` 在未指定 `provider_id`/`model` 时使用系统默认模型配置。HTTP 冒烟测试中通过临时切换并恢复默认供应商，避免命中外部真实模型账号。
- [高并发下定时循环扫描间隔] → 默认每 10 秒扫描（最小 5 秒），足够覆盖分钟级 cron 调度；内网数十人规模无需引入额外调度中间件。

## Migration Plan

1. 执行 `alembic upgrade head` 应用 `20261213_000053_schedule_run_mode_and_log_read.py`（纯增量加列与历史 `topic_id` 回填，兼容旧版本运行）。
2. 部署后端与前端构建产物。
3. 回滚：按仓库既有迁移规范，通过升级前备份配合旧版应用恢复。
