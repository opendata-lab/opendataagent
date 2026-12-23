# Tasks

## 1. 共享任务取消逻辑与远程 MCP 25 秒长轮询 / `cancel_run` 实现

- [x] 1.1 在 `dataagent-backend/core/task_submission_service.py` 新增共享 `cancel_task` 函数，并让 `dataagent-backend/api/routes.py` 的 `api_cancel_task` 复用该函数（保持现有 Web 权限校验、路由响应与测试桩兼容）。验证：在 `dataagent-backend` 目录运行 `.venv-py313/bin/python -m pytest -q tests/test_routes_contract.py tests/test_widget_topic_isolation.py tests/test_handler_concurrency_contract.py`。
- [x] 1.2 更新 `dataagent-backend/api/remote_mcp.py`：将 `WAIT_SECONDS` 改为 `25.0`（保留 `WAIT_POLL_SECONDS = 5.0` 与返回前鉴权复查），让 `get_run` 共用 `_wait_for_run`，更新 `ask` 和 `get_run` 描述写明 `status` 为 `in_progress` 时用 `run_id` 调用 `get_run` 继续等待；新增 `cancel_run` 工具（复用 `cancel_task`、`_run_task` 与模块既有错误/结果序列化，活跃任务短暂等待收敛，已终态直接无错返回），并在 `create_server` 注册（`readOnlyHint=False, destructiveHint=False, idempotentHint=True`）。验证：在 `dataagent-backend` 目录运行 `.venv-py313/bin/python -m py_compile api/remote_mcp.py api/routes.py core/task_submission_service.py`。

## 2. 定向单测与文档更新

- [x] 2.1 在 `dataagent-backend/tests/test_remote_mcp.py` 新增并更新测试，覆盖全部锚点（U1：`ask` 到期返回 `in_progress` 后多次 `get_run` 续等并拿到完整终态答案、进度通知与返回前鉴权复查；U2：25 秒内完成由单次 `ask` 直接返回；U3：`cancel_run` 取消排队/运行中任务并反映到任务存储、他人/不存在 `run_id` 返回与 `get_run` 一致的访问错误、已终态任务幂等无错返回，以及工具注册/注解/描述检查）。验证：在 `dataagent-backend` 目录运行 `.venv-py313/bin/python -m pytest -q tests/test_remote_mcp.py`。
- [x] 2.2 更新 `docs/handbook/api.md` 与 `deploy/README.md` 中的单助手 MCP 工具清单、25 秒长轮询等待行为与 `cancel_run` 说明。验证：检查文档中无过时的 15 分钟 `ask` 等待描述且包含 `cancel_run` 与 `get_run` 续等说明。

## 3. 全量后端回归验证

- [x] 3.1 在 `dataagent-backend` 目录运行一次完整后端测试套件：`SKILLS_ROOT_DIR=$PWD/../.claude/skills .venv-py313/bin/python -m pytest -q`，记录结果及任何既有失败。

## Workflow follow-up

- 校验并归档 OpenSpec 变更：
  1. `openspec validate remote-mcp-long-poll --strict`
  2. `openspec archive remote-mcp-long-poll --yes`
  3. `openspec validate --all --strict`
- 在 PR 描述中以文字表格汇报全部场景（U1–U3）的验证结论与对应测试。
