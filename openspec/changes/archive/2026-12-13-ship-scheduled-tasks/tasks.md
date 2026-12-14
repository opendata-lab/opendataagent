# Tasks

## 1. 后端数据模型与迁移

- [x] 1.1 新增 Alembic 迁移 `dataagent-backend/alembic/versions/20261213_000053_schedule_run_mode_and_log_read.py`，为 `da_agent_message_schedule` 增加 `run_mode` 列、为 `da_agent_message_schedule_log` 增加 `topic_id` 与 `read_at` 列并回填历史 `topic_id`，并用 `python -m py_compile` 校验语法与 revision 链接（接 `20261213_000052`）。

## 2. 后端定时任务逻辑、接口与测试

- [x] 2.1 更新 `dataagent-backend/models/schemas.py`、`core/topic_task_store.py`、`core/session_checkpoint.py`、`core/task_coordinator.py` 与 `api/routes.py`：修复列表查询 `items`→`list` 键错位与更新权限校验顺序；补齐 `run_mode`、输入校验、`new_topic` 新建会话执行、卡片挂起/恢复时日志状态同步、近期执行记录查询（`/logs/recent`）与标为已读（`/logs/{id}/read`）、`runtime-config` 返回系统时区 `timezone`。运行 `SKILLS_ROOT_DIR=$PWD/../.claude/skills /Users/miliguo/project/opendataagent/dataagent-backend/.venv-py313/bin/python -m pytest -q tests/test_scheduled_tasks.py tests/test_routes_contract.py tests/test_time_utils.py` 全部通过（覆盖 U1 两种模式创建、U2 已读状态与隔离、U3 挂起/失败/新会话逻辑）。

## 3. 前端定时任务创建与收件箱页面

- [x] 3.1 扩展 `dataagent-frontend/src/api/nl2sql.js`（`scheduleApi.recentLogs` / `scheduleApi.markLogRead`），新增 `src/utils/scheduleCron.js`（预设与 cron 双向转换、可读摘要、基础校验）与 `src/views/intelligence/ScheduleFormDialog.vue`，并在 `NL2SqlChatV2.vue` 顶部操作栏增加「定时」按钮。运行 `npx vitest run --cache=false src/views/intelligence/__tests__/ScheduleFormDialog.spec.js src/views/intelligence/__tests__/NL2SqlChatV2.spec.js` 通过（覆盖 U1 锚点）。
- [x] 3.2 新增路由 `/schedules`、侧边栏「定时任务」菜单（含未读数 `src/composables/scheduleCounts.js`）与 `src/views/intelligence/ScheduledTasksView.vue` 收件箱页面（列表、启停、编辑、删除、未读标记与点击跳转标已读）。运行 `npx vitest run --cache=false src/views/intelligence/__tests__/ScheduledTasksView.spec.js src/views/intelligence/__tests__/IntelligentQueryView.spec.js src/router/__tests__/index.spec.js` 通过（覆盖 U2 锚点）。

## 4. 端到端冒烟场景

- [x] 4.1 在 `dataagent-backend/tests/runtime_http_smoke.py` 新增定时任务冒烟场景（`current_topic` 与 `new_topic` 两种模式各创建约 1 分钟内到期的任务 → 协调器自动触发 → 验证执行日志状态与 `topic_id` → 验证目标会话持久化助手回复，并在 `finally` 中清理任务、会话与恢复默认模型配置），用 `python -m py_compile tests/runtime_http_smoke.py` 校验语法（由 Claude 负责实跑 U3 锚点）。

## 5. 全量验证与构建

- [x] 5.1 运行后端全量 pytest（`SKILLS_ROOT_DIR=$PWD/../.claude/skills /Users/miliguo/project/opendataagent/dataagent-backend/.venv-py313/bin/python -m pytest -q`）、前端全量 `npx vitest run --cache=false` 连续两次（无 Errors）、`npm run build` 与 `npm run build:widget` 全部通过。

## Workflow follow-up

- Archive the change (`openspec archive ship-scheduled-tasks --yes`) and run `openspec validate --all --strict`.
- Commit on `feat/141-scheduled-tasks` without pushing or opening a PR.
