# Design

## Context

见 proposal.md「Why」。相关现状：
- `mcp-client.ts` 注册时 `name: toolName`（原始名），调用时 `client.callTool({ name: toolName })`。
- `cell.ts` 用工具名做键：同名冲突检查（`reservedNames`，约 193 行）、标题表 `toolTitles`、`mcpAnnotations`、`mcpToolsByName`、会话内批准键 `${serverIdentity}:${toolName}`（约 368 行），以及审批续执行时按 `tool_name` + `server_name` + `server_identity` 查找（约 496 行）。
- 前端 `toolPresentation.js`（约 201 行）和 `PermissionCard.vue`（约 74 行）已有 `mcp__` 前缀的解析。

## Decisions

### 1. 在自建桥接里按 Pi 规则命名，而不是在事件里加服务字段
Pi、Claude Code、Codex 都用工具名本身标明 MCP 及其服务，前端和审批卡片也已按此格式编写。另加 `mcp_server` 事件字段要改事件契约，模型侧仍是不规范的名字，同名冲突也还在。
- 命名函数照抄 Pi 1.4.0 `dist/extensions/mcp/tools.js` 的 `createMcpToolName(server, tool, isTaken)`（该函数未从包入口导出）：拼接后把 `[^A-Za-z0-9_]` 换成 `_`；不超过 64 字符且未被占用时直接使用，否则截断到 `64 − 9` 字符并加 `_` + SHA-256(`server\0tool`) 前 8 位。`isTaken` 查询本次运行已注册的 MCP 工具名，因此跨服务、同服务的替换后重名都由后缀区分，不再触发 `MCP_TOOL_NAME_COLLISION`。在代码注释中注明出处。
- 工具对象保留 `mcpToolName`（原始名），`execute` 和审批续执行时的 `callTool` 都用它。

### 2a. `<server>` 用服务名称
后端传给运行时的 `name` 是内部 ID（`srv_<slug>`，`mcp_admin_service.py` `_new_server_id`），直接用会显示成 `srv_odw_portal`。服务名称在管理台中唯一（同文件约 165、181 行），因此 `resolve_runtime_mcp_servers` 额外传 `label`（服务名称），运行时用 `label ?? name` 生成规范名；`name` 仍作为内部标识。改服务名称会改变工具名，属于管理员的主动操作，可接受。

### 2b. 审批键与续执行用原始名
停下时的载荷增加 `mcp_tool_name`（原始名）；会话内批准键改为 `${serverIdentity}:${mcpToolName}`；续执行按 `server_identity` + `mcp_tool_name` 查找。这样服务的工具列表变化导致两个原始工具映射到同一规范名时，不会执行错的工具。续执行时 `toolStarted` 的参数先经过 `redact`，与 `tool_execution_start` 一致（`event-normalizer.ts` 约 188 行），执行仍用未脱敏的参数。

### 2. 冲突检查
加前缀后 MCP 工具不会与内置工具重名；MCP 工具之间的重名由命名函数的哈希后缀处理。`reservedNames` 检查保留，只防内置工具名。

### 3. 前端显示
- 解析 `mcp__<server>__<tool>`：`server` 取 `mcp__` 后到下一个 `__` 之前，`tool` 取其余部分。服务名称替换后含 `__` 时会解析偏差，只影响显示，可接受。标题为「MCP · server / (tool_title 或 tool)」。
- 可见标题在 `ToolOutput.vue` 的 trace 摘要里生成，会优先用 `tool_title`、参数里的 `description` 或结构化结果的 `tool_label`；MCP 工具改为始终以「MCP · server / …」开头，测试挂载 `ToolOutput` 检查实际显示的文字，而不只测 `toolPresentation.js`。
- 参数块放在通用工具展开面板（`traceKind === 'tool'`），输出之前；用 `LimitedText` 并显式设置 12 行预览，复制按钮复制完整 JSON；`input` 为空对象或空值时不渲染。专用展示的工具不经过这个分支，不受影响。
- `MessageItem.vue` 隐藏交互工具行时改为比较完整名字 `AskUserQuestion` / `ExitPlanMode`。

## Risks / Trade-offs

- 升级时的一次性影响见 proposal「BREAKING」。内网少量管理员与分析师，可接受；CHANGELOG 写明。
- 服务名在标题里显示的是替换后的名字（`odw_portal`），不是管理台里的原名（`odw-portal`）。只影响显示，不另加字段。
