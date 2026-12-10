# Tasks

## 1. 运行时命名

- [ ] 1.1 `dataagent-runtime-pi/src/mcp/mcp-client.ts`：新增并导出 `mcpToolName(server, tool)` 与同服务重名加哈希后缀的处理；注册的工具 `name` 改为规范名，新增 `mcpToolName` 保存原始名，`execute` 中 `callTool` 用原始名。
- [ ] 1.2 `dataagent-runtime-pi/src/kernel/cell.ts`：审批续执行的 `callTool`/查找与新名字一致（停下时记录的 `tool_name` 即规范名）；其余按名字建立的表无需改键。
- [ ] 1.3 测试（`dataagent-runtime-pi/test/mcp_tools.test.ts`、`cell_run.test.ts`）：`odw-portal`/`query_table` → `mcp__odw_portal__query_table` 且 `tools/call` 用 `query_table`；两个服务同名 `search`；工具名 `read` 不冲突；`get.item` 与 `get_item` 加后缀并分别调用；批准后续执行调用原始名。验证：`cd dataagent-runtime-pi && . "$HOME/.nvm/nvm.sh" && nvm use && npm test`。

## 2. 前端显示

- [ ] 2.1 `packages/agent-conversation/src/core/toolPresentation.js`：MCP 标题「MCP · server / (title 或 tool)」；`src/ui/PermissionCard.vue` 显示服务名与工具。
- [ ] 2.2 `packages/agent-conversation/src/ui/ToolOutput.vue`：通用工具展开面板在输出前显示参数块（格式化 JSON、复制、`LimitedText` 截断），空对象不显示。
- [ ] 2.3 测试（`packages/agent-conversation/src/__tests__/toolPresentation.spec.js` 及 ToolOutput/PermissionCard 相关 spec）：有/无标题的 MCP 标题；审批卡片服务名；`bash`、`read` 不变；MCP 调用展开显示参数且在输出之前；`{}` 不显示；`bash` 展开无参数块。验证：`cd dataagent-frontend && npx vitest run packages/agent-conversation`。

## 3. 文档与全量验证

- [ ] 3.1 `CHANGELOG.md` Unreleased：MCP 工具命名改为 `mcp__<server>__<tool>`（含一次性影响说明）、MCP 调用标题与参数显示。
- [ ] 3.2 全量：`dataagent-runtime-pi` 的 `npm test`；前端 `npm test`、`npm run build`、`npm run build:widget`、`npm run build:sdk`；后端 `pytest`（确认事件契约与经验总结解析不受影响）。`openspec validate mcp-tool-naming-and-args --strict`，`openspec archive mcp-tool-naming-and-args --yes`，`openspec validate --all --strict`。
