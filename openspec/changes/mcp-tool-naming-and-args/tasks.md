# Tasks

## 1. 运行时命名

- [ ] 1.1 `dataagent-backend/core/mcp_admin_service.py` 的 `resolve_runtime_mcp_servers` 为每个服务加 `label`（服务名称）；`dataagent-runtime-pi/src/protocol/frames.ts` 的 `McpServerConfig` 加可选 `label`。后端测试：返回的配置含 `label`。验证：`pytest tests/test_mcp_admin_service.py`。
- [ ] 1.2 `dataagent-runtime-pi/src/mcp/mcp-client.ts`：照 Pi `createMcpToolName` 实现命名（注明出处），用 `label ?? name` 作为 `<server>`，`isTaken` 查本次已注册名；注册名为规范名，`mcpToolName` 保存原始名，`execute` 用原始名调用。
- [ ] 1.3 `dataagent-runtime-pi/src/kernel/cell.ts`：`reservedNames` 只防内置名；停下载荷加 `mcp_tool_name`；会话内批准键与续执行查找改用服务标识 + 原始名，找不到时报错；续执行的 `toolStarted` 参数先 `redact`。
- [ ] 1.4 运行时测试（`test/mcp_tools.test.ts`、`test/interaction.test.ts`、`test/cell_run.test.ts`）：`odw-portal`/`query_table` → `mcp__odw_portal__query_table` 且 `tools/call` 用 `query_table`；两服务同名 `search`；工具名 `read` 不冲突；`get.item` 与 `get_item`；超长名字 ≤64 且以 8 位哈希结尾；批准后续执行调用原始名；续执行前工具列表变为只有 `create_item` 时报错且 `create_item` 零调用；续执行事件中 `password` 已脱敏而发给服务的参数未变。验证：`cd dataagent-runtime-pi && . "$HOME/.nvm/nvm.sh" && nvm use && npm test`。

## 2. 前端显示

- [ ] 2.1 `toolPresentation.js` 与 `ToolOutput.vue` 的 trace 摘要：MCP 工具标题始终为「MCP · server / (title 或 tool)」；`PermissionCard.vue` 显示服务名与工具；`MessageItem.vue` 只按完整名隐藏 `AskUserQuestion` / `ExitPlanMode`。
- [ ] 2.2 `ToolOutput.vue`：通用工具展开面板在输出前显示参数块（格式化 JSON、复制完整 JSON、`LimitedText` 12 行预览），空对象不显示。
- [ ] 2.3 测试（挂载 `ToolOutput`、`PermissionCard`、`MessageItem`）：有/无标题的 MCP 标题；带 `description` 参数和带结构化结果时标题仍以「MCP · server /」开头；审批卡片服务名；`mcp__s__AskUserQuestion` 正常显示；`bash`、`read` 不变；MCP 调用展开先显示参数后显示输出；40 行参数先显示 12 行、复制得到全部；`{}` 不显示；`bash` 展开无参数块。验证：`cd dataagent-frontend && npx vitest run packages/agent-conversation`。

## 3. 文档与全量验证

- [ ] 3.1 `CHANGELOG.md` Unreleased：MCP 工具命名改为 `mcp__<server>__<tool>`（含一次性影响说明）、MCP 调用标题与参数显示。
- [ ] 3.2 全量：`dataagent-runtime-pi` 的 `npm test`；前端 `npm test`、`npm run build`、`npm run build:widget`、`npm run build:sdk`；后端 `pytest`（确认事件契约与经验总结解析不受影响）。`openspec validate mcp-tool-naming-and-args --strict`，`openspec archive mcp-tool-naming-and-args --yes`，`openspec validate --all --strict`。
