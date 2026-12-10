# Design

## Context

见 proposal.md「Why」。相关现状：
- `mcp-client.ts` 注册时 `name: toolName`（原始名），调用时 `client.callTool({ name: toolName })`。
- `cell.ts` 用工具名做键：同名冲突检查（`reservedNames`，约 193 行）、标题表 `toolTitles`、`mcpAnnotations`、`mcpToolsByName`、会话内批准键 `${serverIdentity}:${toolName}`（约 368 行），以及审批续执行时按 `tool_name` + `server_name` + `server_identity` 查找（约 496 行）。
- 前端 `toolPresentation.js`（约 201 行）和 `PermissionCard.vue`（约 74 行）已有 `mcp__` 前缀的解析。

## Decisions

### 1. 在自建桥接里按 Pi 规则命名，而不是在事件里加服务字段
Pi、Claude Code、Codex 都用工具名本身标明 MCP 及其服务，前端和审批卡片也已按此格式编写。另加 `mcp_server` 事件字段要改事件契约，模型侧仍是不规范的名字，同名冲突也还在。
- 命名函数放在 `mcp-client.ts`：`mcp__${sanitize(server)}__${sanitize(tool)}`，`sanitize` 把 `[^A-Za-z0-9_]` 换成 `_`。同一服务内替换后重名的，全部加 `_` + 原始名的 sha256 前 8 位，保证稳定。
- 工具对象保留 `mcpToolName`（原始名），`execute` 和审批续执行时的 `callTool` 都用它。

### 2. 冲突检查
加前缀后 MCP 工具不会与内置工具或其他服务重名；`reservedNames` 检查保留，作为最后一道防线（理论上只会在两个服务名替换后相同时触发，例如 `a-b` 与 `a_b`，此时仍报 `MCP_TOOL_NAME_COLLISION`）。

### 3. 前端显示
- 解析 `mcp__<server>__<tool>`：`server` 取第一段，`tool` 取其余部分（保留其中可能出现的 `__`）。标题为「MCP · server / (tool_title 或 tool)」。
- 参数块放在 `ToolOutput.vue` 的通用工具展开面板（`traceKind === 'tool'`），输出之前，复用 `LimitedText` 和现有复制按钮样式；`input` 为空对象或空值时不渲染。

## Risks / Trade-offs

- 升级时的一次性影响见 proposal「BREAKING」。内网少量管理员与分析师，可接受；CHANGELOG 写明。
- 服务名在标题里显示的是替换后的名字（`odw_portal`），不是管理台里的原名（`odw-portal`）。只影响显示，不另加字段。
