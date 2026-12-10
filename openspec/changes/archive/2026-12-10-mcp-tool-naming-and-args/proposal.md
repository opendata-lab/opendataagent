# Proposal

## Why

对话里看不出哪一步调用了 MCP，也看不到工具调用的参数。原因有两处：

- 运行时自建的 MCP 桥接（`dataagent-runtime-pi/src/mcp/mcp-client.ts`）用服务给的原始工具名注册（如 `query_table`），而 Pi 的标准命名是 `mcp__<server>__<tool>`（Pi 1.4.0 `docs/mcp.md`），Claude Code、Codex 也这样命名。前端 `toolPresentation.js` 和审批卡片按 `mcp__` 前缀识别 MCP，自 Claude Agent SDK 运行时移除后再也匹配不上，MCP 调用显示成「执行工具：query_table」，与其他工具无法区分。
- 通用工具（含 MCP）的标题只取 `description`、`command`、`path`、`directory`、`pattern` 这几个参数，展开面板也只显示这一项加输出；MCP 工具的参数名各不相同（如 `sql`、`database`），完整参数从未显示，只有审批卡片里能看到。

## What Changes

- 运行时按 Pi 1.4.0 的规则（`createMcpToolName`）把 MCP 工具注册为 `mcp__<server>__<tool>`：字母、数字、`_` 以外的字符替换为 `_`；超过 64 字符或与已注册的名字冲突时截断并加哈希后缀。`<server>` 用管理台里的服务名称（唯一），不用内部 ID。调用 MCP 服务时仍用原始工具名；审批记录和续执行按“服务标识 + 原始工具名”匹配。
- 审批后续执行时发出的工具参数与正常调用一样先脱敏再显示。
- 前端把 MCP 工具调用的标题显示为「MCP · 服务 / 工具」，服务给了标题时用标题代替工具名；审批卡片同样显示服务名。
- 前端在通用工具（含 MCP）的展开面板里，在输出之前显示完整参数（已脱敏的格式化 JSON，可复制，超过 12 行时先显示前几行、可展开）。执行命令、读文件、SQL 等已有专门展示的工具不变。
- 前端只对完整名为 `AskUserQuestion`、`ExitPlanMode` 的内置工具隐藏工具行，不再按名字末段判断。
- **BREAKING（运行时内部）**：MCP 工具对模型的名字改变。升级前会话里“本会话内不再询问”的 MCP 批准记录失效一次；升级时正在等待批准的 MCP 调用，批准后无法续执行，需要重新发送。

## 使用场景

1. **识别 MCP 调用**：内网部署中接入 OpenDataWorks 等 1–5 个 MCP 服务，10–30 名分析师每天在主对话或 Widget 中提问，一次回答里常有 1–10 次工具调用。分析师和管理员需要一眼看出哪些步骤调用了 MCP、是哪个服务。
2. **查看调用参数**：管理员在调试助手或排查一次错误回答时，展开某次 MCP 调用，查看模型传了什么参数（例如 SQL、表名、时间范围）。每周数次。目前除内置工具外的通用工具只有 MCP 工具，所以参数块对所有通用工具生效即可覆盖这一场景。
3. **审批写操作时认出服务**：分析师在审批一个 MCP 写操作时，卡片显示服务名和工具名，能判断写到哪个系统。
4. **同名工具不冲突**：两个 MCP 服务都提供名为 `search` 的工具，或某个服务的工具与内置工具同名（如 `read`），助手仍能正常加载并分别调用。

## 非目标

- 不改用 Pi 自带的 MCP 扩展（评估见 #185）。
- 不改写历史会话里的旧工具名；升级前的记录按原样显示。
- 不按读取/搜索类型折叠多次 MCP 调用（已完成的回答本来就整体折叠过程）。
- 不改变 MCP 审批、超时、结果落盘的逻辑。

## 规模估算

- 运行时：约 +35 / −5 行（照 Pi 的命名函数、注册时改名、按原始名匹配审批、续执行参数脱敏）。
- 后端：约 +3 行（把服务名称随配置传给运行时）。
- 前端：约 +35 / −10 行（标题、审批卡片、参数块）。
- 测试：约 +120 行。

## Capabilities

### New Capabilities

- `conversation/tool-call-display`: 对话中工具调用的标题与展开详情如何呈现，包括 MCP 调用的识别和参数显示。

### Modified Capabilities

（无。）

## Impact

- 运行时：`dataagent-runtime-pi/src/mcp/mcp-client.ts`、`dataagent-runtime-pi/src/kernel/cell.ts`（同名冲突、审批键与续执行、续执行参数脱敏）、`src/protocol/frames.ts`（`McpServerConfig.label`）。
- 后端：`dataagent-backend/core/mcp_admin_service.py`（`resolve_runtime_mcp_servers` 带上服务名称）。
- 前端组件包：`dataagent-frontend/packages/agent-conversation/src/core/toolPresentation.js`、`src/ui/ToolOutput.vue`、`src/ui/PermissionCard.vue`、`src/ui/MessageItem.vue`。
- 事件契约不变（工具名仍在 `tool_name` 中，任意非空字符串）。
