# 按智能体选择 MCP 工具

见[设计](design.md)。

估计新增约 **500 行**，不含测试、文档。若实施超过约 1,000 行，暂停并报告原因。

| 模块 | 相对模块根目录的文件及新增行数 | 小计 |
| --- | --- | ---: |
| dataagent-backend | `alembic/versions/20261213_000052_agent_mcp_tool_selection.py` 30，`models/schemas.py` 20，`core/mcp_admin_service.py` 35，`core/agent_profile_service.py` 75，`core/agent_draft_service.py` 20，`core/task_executor.py` 5，`core/pi_runtime.py` 5 | 190 |
| dataagent-runtime-pi | `src/protocol/frames.ts` 5，`src/kernel/cell.ts` 5，`src/mcp/mcp-client.ts` 40，`src/mcp/probe-cli.ts` 5 | 55 |
| dataagent-frontend | `src/views/intelligence/AgentDetailView.vue` 55，同目录新增 `McpToolSelection.vue` 200（含样式） | 255 |

复用 `api/admin_routes.py` 的管理员检测、草稿和发布路由，以及 `src/api/dataagent.js` 的现有方法。话题、任务存储与审批代码无需新增分支。

以下命令从仓库根目录执行。先用 `. "$HOME/.nvm/nvm.sh" && nvm use`，激活后端 Python 3.13 环境 `dataagent-backend/.venv-py313`，设置 `export SKILLS_ROOT_DIR="$PWD/.claude/skills"`。

## 1. U1 服务工具列表

- [x] 1.1 探测结果补描述。后端将原名、标题、描述和两个注解提示组装为 `tools`，保留检测摘要和 `tool_names`。失败时返回空列表及原失败状态。
- [x] 1.2 在 `test/mcp_tools.test.ts` 验证 stdio 探测的标题优先级和描述。在后端 `tests/test_mcp_admin_service.py` 和 `tests/test_admin_routes.py` 模拟探测输出，断言检测响应保留所需字段、排除 schema，失败不会伪装成成功。
- 验证用 `python -m pytest -q dataagent-backend/tests/{test_mcp_admin_service,test_admin_routes}.py -k mcp` 和下方 Pi 定向命令。

## 2. U1、U3 草稿与发布

- [x] 2.1 在 `20261210_000051` 后按列存在性添加可空 TEXT 列，更新查询、行解码、写入占位符及 upsert。接通请求校验、草稿序列化、草稿详情、发布和快照。
- [ ] 2.2 在独立测试库执行 `(cd dataagent-backend && alembic upgrade head)`，确认旧行仍取全部。
- [x] 2.3 `tests/test_agent_drafts.py` 用两个绑定服务保存一份只限制其一的草稿。断言预览采用新值、发布前正式配置不变。经 `publish`、读回正式记录、`build_agent_snapshot` 后，映射与保存值一致。
- [x] 2.4 `tests/test_agent_profile_service.py` 覆盖旧行、旧快照、显式全选和空数组。更新省略保留、传 `{}` 重置、解绑清理，外部服务键与空白名被拒绝。旧草稿无修改保存不升版本。
- 验证用 `python -m pytest -q dataagent-backend/tests/{test_agent_drafts,test_agent_profile_service}.py`。

## 3. U2、U3 模型可见工具

- [x] 3.1 从任务快照传至 `PiRunContext` 和 `cell.init.mcp_tool_selection`，经 Cell 的连接选项传给 MCP 客户端。按服务 ID 和原名在命名前过滤。用 `tests/test_task_executor.py` 捕获初始化帧，核对映射且服务连接对象不变。
- [x] 3.2 扩展 `test/mcp_tools.test.ts` 的 `stdioToolServer`。列出 `get.item`、`get_item`、`search`，仅选后两项，断言恰好两个注册名，首个未选工具不占名，调用返回原名。同名工具在另一个服务独立选择。
- [x] 3.3 同一假服务新增第四项后，无键注册四个、原三项全选注册三个、空数组或全部失效注册零个。相同连接配置下保留工具的 `mcpServerIdentity` 不变。
- 验证用 `python -m pytest -q dataagent-backend/tests/test_task_executor.py` 和 `(cd dataagent-runtime-pi && npm run build && node --test dist/test/mcp_tools.test.js)`。

## 4. U1、U3 管理员配置

- [x] 4.1 在 MCP 绑定行接入独立选择组件。探测状态放在组件内，表单只保存映射。接通 `applyAgent`、`buildPayload`、解绑和发布时禁用编辑。
- [x] 4.2 在 `src/views/intelligence/__tests__/AgentDetailView.spec.js` 挂载两个服务，模拟检测，核对名称、标题、描述、三种标签。只改一个服务，核对保存请求和发布版本。全选当前工具仍保留键，恢复默认才删键。失败重试不清空原选择，非管理员不探测。
- 验证用 `npm --prefix dataagent-frontend test -- --cache=false AgentDetailView.spec.js`。

## 5. 联调与最终检查

- [x] 5.1 扩展后端 `tests/runtime_http_smoke.py` 和 `tests/fixtures/runtime_smoke_provider.py`。使用现有本地 MCP 的三个工具，发布只含 `smoke_read_large` 和 `smoke_write_record` 的选择。新建话题，通过 `POST /api/v1/nl2sql/tasks/deliver-message` 提交，模拟提供方断言请求中恰有这两个 MCP 定义。
- [x] 5.2 扩展冒烟脚本覆盖以下场景。写工具停在 `waiting_permission` 时改为只读并发布。批准原卡，断言原任务写入一次并完成，新话题只收到读工具。复用 `assert_finished` 核对终态、SSE 和消息持久化。将此场景放在依赖全部工具的原场景之后。
- [ ] 5.3 运行上述冒烟场景与完整验证。按 `.github/workflows/ci.yml` 准备本地 MySQL、Redis 和 `oda-sandbox:test`，使用本地模拟提供方。最后各跑一次 `DATAAGENT_SANDBOX_TEST_IMAGE=oda-sandbox:test npm --prefix dataagent-runtime-pi test`（含构建）、`python -m pytest -q`、`npm --prefix dataagent-frontend test -- --cache=false`、`npm --prefix dataagent-frontend run build`、`python dataagent-backend/tests/runtime_http_smoke.py`。记录环境、各场景通过或未运行及失败原因。

## Workflow follow-up

- 归档前运行 `openspec validate select-agent-mcp-tools --strict`，同一 PR 内执行 `openspec archive select-agent-mcp-tools --yes` 和 `openspec validate --all --strict`，逐项报告验收结果。
