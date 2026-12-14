# Design

## Context

[提案](proposal.md)的 U1–U5 共用一个约束。每个执行段创建新的 Pi 进程，等审批时进程已退出。下一段可能在第一次模型请求前就要调用一个还没搜索过的工具。管理台检测则完全没有模型会话。

以下行号核对自 1.10.0 发布包。以 `pi-coding-agent/dist` 为根，`C` 表示其 `core`，`E` 表示其 `extensions/mcp`，`M` 表示 `pi-mcp/dist`，`A` 表示 `pi-agent-core/dist`。源码位置用于解释选择，运行时只从包根导入。

## Goals / Non-Goals

Pi 拥有服务连接、发现、分页、命名、注册、列表变更、进度、搜索和协议重试。DataAgent 拥有身份、审批、执行预算和沙箱结果。只在这两者交接时适配，不依赖上游改动，不复刻 Pi 的连接状态机或持久化工具目录。

## Decisions

### 一个随执行段创建的组合扩展

| 方案 | 取舍 |
| --- | --- |
| 只监听标准事件 | 代码最少，但 `tool_call` 在参数校验之后，循环外恢复也不经过 `tool_result`，无法共用参数纠正和结果处理 |
| 直接用 `McpClient` 注册自定义工具 | 易取得原名和标题，但要继续维护发现、刷新、重连和加载逻辑。只适合独立检测 |
| **组合 Pi 的两个工厂，在注册定义时做有限适配** | 一条调用路径同时服务正常执行与批准恢复。无需提前连接、模拟事件、改名或复制检索器，采用此方案 |

`src/mcp/` 导出一个按段创建的 `ExtensionFactory`，同时给 Cell 提供当段身份查询和已批准调用入口。将扩展 API 的局部副本交给 `createMcpExtension`，仅适配 `registerTool` 并略过交互式 `registerCommand`。立即把定义交还 Pi，保留命名空间、名称、参数、注解和曝光方式。存在按需服务时才另在原 API 上调用 `createToolSearchExtension()`。通用审批和折叠仍由 Cell 实施。

### 升级时复核的公开接口

| 包 | 本次依赖面 |
| --- | --- |
| `@earendil-works/pi-coding-agent` | `DefaultResourceLoader` 的内联工厂、禁用发现选项、`reload/getExtensions`，`createAgentSession` 的 `tools`，`bindExtensions`、`getToolDefinition`、`extensionRunner.emit/createToolContext`、`dispose` |
| 同上 | `createMcpExtension({loadConfig, createTransport, logPath})`、`LoadedMcpConfig`、`createToolSearchExtension`、`ExtensionFactory`、`ExtensionAPI.registerTool/registerCommand`、`ToolDefinition` 的元数据、`prepareArguments/execute` |
| `@earendil-works/pi-agent-core` | `Agent.beforeToolCall/afterToolCall`、工具更新回调、取消信号和 `AgentToolResult` 的 `content/structuredContent/details/isError` |
| `@earendil-works/pi-mcp` | `StdioTransport`、`StreamableHttpTransport`、`McpTransport.onMessage`、`mcpNamespace/createMcpToolName`、`toLlmContent`、检测用 `McpClient.connect/listTools/close` |

对应导出和类型见 `index.d.ts:19,32–34`、`C/resource-loader.d.ts:75–94`、`C/extensions/types.d.ts:489–554`、`C/extensions/runner.d.ts:178`、`M/index.d.ts:2–15`。升级时用 U1–U5 验证注册时序、原名关联和完整结果这三处行为，不能只看类型检查。

### 装载、可见性和关闭

1. `kernel/sdk-session.ts` 沿用内存模型、设置、检查点、系统提示和显式技能。将加载器和 SDK 的 `agentDir` 明确设为现有的逻辑工作目录 `/mnt/workspace`，避免使用宿主配置目录。用同一内存设置创建 `DefaultResourceLoader`，指定 `extensionFactories`、`noExtensions/noSkills/noThemes/noContextFiles/noPromptTemplates`、空 `systemPrompt` 与空 `appendSystemPrompt` 数组。调用 `reload()`，仅将 `getExtensions()` 结果交给现有加载器，装载错误中止初始化（`C/resource-loader.js:432,594,898–912`）。
2. 保留原有沙箱和交互工具白名单，加 `mcp__*`，存在按需服务时加 `tool_search`。Pi 匹配后只自动激活可直接声明的工具。配置 `autoEnableCodemode: false`，不加载 codemode，不放行资源工具（`C/agent-session.js:3033–3046,3087–3119`）。一次 `session.bindExtensions({})` 启动后台发现。正常首轮由 Pi 等直接服务，默认最多 10 秒，搜索由 Pi 等待各服务。保留原生检查点中的加载记录，不伪造首轮或预热请求（`C/agent-session.js:2816–2839`、`E/index.js:1035–1062,1103–1149`）。
3. 当前 Cell 直接覆盖 SDK 回调。改成先保留原回调，调用前先执行 Pi 就绪钩子并尊重阻断，再执行一次 Cell 权限与计数检查。新卡片用校验后的 `context.args` 保存实际执行参数，避免恢复时丢失 Pi 的类型纠正。调用后把 SDK 的结果修改合入后再做现有 UI 副本和折叠（`C/agent-session.js:393–445`）。保持串行执行。取消同时中止 Agent 和段信号。成功、停卡、失败和取消均在清理时先等待 `extensionRunner.emit({type:"session_shutdown", reason:"quit"})`，再在 `finally` 中 `dispose()`。后者单独调用会使上下文失效，不能替代扩展关闭（`E/index.js:1193–1200`、`C/agent-session.js:1087–1098`）。

### 一个服务开关，保留智能体选择

在 `da_mcp_server` 增加非空布尔列 `deferred`，数据库默认假。贯通 `runtime_registry_store.py` 的读写、`models/schemas.py`、`mcp_admin_service.py`、`McpConfig.vue` 和协议 v2 的 `McpServerConfig`。新增默认关闭，补丁和同名导入区分未提供与显式假。两个传输表单均可编辑。每段解析服务时附加开关和已有的服务描述，任务的 `mcp_tool_selection` 仍来自发布快照（`core/task_executor.py:167–181`）。

`loadConfig` 仅返回帧内服务，来源标为 `scope: "extension"`。Pi 服务名取 `label?.trim() || name`，内部 `name` 保持注册表 ID。服务描述用于 Pi 的首轮摘要，缺省采用 Pi 的名称和可用的服务说明（`E/index.js:113–136`）。目标曝光为勾选时 `deferred`，否则 `direct`。选择无键时设服务级目标曝光，空数组略过服务，显式名单用 `exposure: "hidden"` 加按原名指定目标曝光的 `toolExposure`。Pi 支持星号模式，名单只生成字面原名项，含 `*` 的条目不生成授权模式。隐藏工具照常参与 Pi 消歧和刷新（`C/mcp-servers.js:77–87`、`E/index.js:309–366`）。不拦截或删改列表，不按数量、语言或描述切换模式。1.5.0 已支持中文分词（`pi-coding-agent/CHANGELOG.md:474,540`）。

### 传输隔离与检测

- 删除旧式 SSE 分支。新建、编辑和两种导入路径只接受 `http/stdio`，合并旧配置前校验传入的 `type` 和 `transport`，避免旧值遮盖 `sse`。遗留 SSE 配置禁止执行，不猜测新地址。对话 SSE 与 Streamable HTTP 的响应流保持原状。
- 对话与检测共用 `createTransport`。stdio 显式传 `inheritEnv: false`、必要的 PATH、HOME 和管理员配置的环境，禁止继承模型凭据（`M/transports/stdio.js:95`）。HTTP 仅使用原帧中的 URL 和字面请求头，包括后端覆盖的三个身份头，不展开命令或环境变量，不传 OAuth 提供者。没有授权头时仅在 Pi 内存配置中放空 `Authorization` 键以关闭自动 OAuth，构造实际传输始终使用原帧，线上不加空头。该隔离也覆盖 401（`E/runtime.js:48–53,127–160,253–256`）。用 `logPath: os.devNull` 丢弃服务日志（`E/log.js:30–60`），无文件配置、登录命令或令牌存储。
- 检测沿用 `probe-cli.ts` 和后端响应。独立 `McpClient` 只连接、列举、最终关闭，沿用整体 10 秒限制及后端 13 秒进程保护。统计全部，返回前 100 项，标题依次取工具标题、注解标题和原名，保留描述与布尔风险注解。检测不走模型会话或选择过滤（`M/client.d.ts:92–131`）。

### 审批身份与恢复

Pi 定义有展示标签和风险注解，原名要到执行后才在结果中单列，标题也可能只存在于列表中（`E/tools.js:42–99`）。审批必须在执行前拿到两者。通过传输公开的 `onMessage` 只旁读各页工具的原名和标题（`M/transports/transport.d.ts:16–24`）。不改消息、不接管请求、游标或列表刷新。按服务使用 Pi 的 `mcpNamespace` 和 `createMcpToolName` 生成原名对应的普通与冲突两种候选键（第三参传 `() => true` 可取后者，见 `M/naming.d.ts:12–17`）。注册时按实际命名空间和工具名唯一关联，不解析界面标签，不自行分配名称。

只有 Pi 当前注册的 `direct/deferred` 定义和注解决定可执行性，旁读数据只补身份和标题。每次执行前核对包装定义仍为当前版本，防止就绪等待期间同名工具被替换。注册变更同步更新 Cell 的查询及 `toolTitles`，隐藏即撤销。无法唯一匹配或定义已撤换时拒绝执行。缺只读注解仍按写处理。服务指纹沿用 `sha256(JSON.stringify(server))`，从原帧排除新增的 `deferred` 和 `description`，保留旧字段顺序和身份头。会话批准键仍为指纹加原名，破坏性操作不复用。沿用 `kernel/cell.ts:349–412` 的模式、审批卡和计数。

- 已完成操作直接用已存结果。其余在绑定前按待批服务 ID、指纹和原名准备一次性等待，只在目标工具注册完成后唤醒。服务变更或不在选择内立即失败，缺失工具最多等 10 秒，并受段取消和剩余预算限制。不轮询、不要求激活工具。
- 首次模型请求前再核对当前身份，用 `session.getToolDefinition(name)` 取定义，带原调用 ID、实参、段信号和 `extensionRunner.createToolContext(id, signal)` 执行同一 `execute`。无需搜索、二次审批或再次计数。找不到则报 `Approved MCP tool is no longer available`。事件参数脱敏，标题与正常路径一致（`C/agent-session.js:1204–1206`、`C/extensions/types.d.ts:554`）。
- 沿用 `kernel/cell.ts:502–544`。确认成功或服务返回 `isError` 时先将脱敏结果经 `operation.result` 持久化并等 `operation.saved`，再完成和继续。Pi 对抛出的异常把失败标在回调的 `context.isError`（`A/agent-loop.js:598–645`），循环内写失败据此停止。传输异常、超时或取消无确认结果，保留未知状态和重启挂起语义，不自动补发。

### 只包装参数、期限与结果

| 接口 | 决策和依据 |
| --- | --- |
| `prepareArguments` | 只保留顶层对象参数的 JSON 字符串纠正，包括现有本地引用。非法 JSON 或非对象留给 Pi 报路径。旧卡片恢复也用同一纠正函数。数值、数组、可选空值和校验提示交给 Pi，删除自制 schema 帮助（`A/agent-loop.js:466–503`、`pi-ai/dist/utils/validation.js:49–65`、`pi-schema/dist/coerce.js:5–18`）。 |
| `execute` 的信号 | 只读且非破坏性默认 300 秒，其他默认 60 秒。Pi 服务级 `timeout` 取二者较大值，进度会重置它。保留一个固定截止，用 `AbortSignal.any` 合并 Pi、段取消和 `AbortSignal.timeout(min(读或写上限, 当前剩余时间))`，预算用尽直接拒绝。原样传递进度。后端已扣除用时并下发上限，但取消靠轮询，发出前也可能经历搜索和重连。只依赖父进程或只限制写入都会留出超期请求窗口（`kernel/cell.ts:170–175`、`core/task_executor.py:113–131`、`core/pi_runtime.py:417–434,549–552`、`M/client.js:519–555,656,675–682`）。不另设任务时限。 |
| `execute` 的结果 | Pi 对超过 20 KiB 的内容可能写宿主文件，原结果仍在 `structuredContent`（`E/tools.js:42–59`、`M/output-limit.js:6–33`）。对完整结果用 `toLlmContent`，丢弃重复原包和宿主路径，明确错误按已有规则脱敏。正常路径沿用 Cell 的 UI 原文、`saveResult` 和模型摘要，批准路径沿用结果 JSON 存储，均只公开 `/mnt/results/` 路径。后端用每段私有的 `TemporaryDirectory` 作为 Pi 子进程的 `TMPDIR`，等子进程退出或强制终止后清理全部临时输出（含二进制，见 `utils/output-files.js:12–25`）。不读取或删除工具文本中的路径。 |

**重试** 保留 Pi 原生行为。`tools/call` 不开启瞬时故障重试。带会话 ID 的 HTTP 404 表示会话失效，Pi 重新连接并重试一次（`M/transports/streamable-http.js:396–397`、`E/runtime.js:189–190,207–229`）。无状态协议明确报告参数头不匹配时，客户端也会重新列举并重发一次（`M/client.js:392–412`）。二者依赖服务在拒绝请求时尚未执行业务操作。移除自制重试拦截，不在应用层重试。

### 删除范围与规模

移除 `@modelcontextprotocol/sdk` 直接依赖和测试引用，直接依赖同版 `@earendil-works/pi-mcp@1.10.0`。拆除 `mcp-client.ts` 中的旧传输、`connectMcpServers`、手写工具注册和命名、连接与关闭集合、参数示例生成和调用计时器，以及 Cell 静态工具副本。保留检测协议、对象纠正和错误脱敏。原桥接函数的白盒测试改从 Cell 或检测入口验证，不留测试专用兼容层。

| 范围 | 增加 | 删除 |
| --- | ---: | ---: |
| 运行时生产代码，含 Cell、SDK 会话和协议 | 245 | 410 |
| 后端、迁移和进程清理 | 65 | 10 |
| 前端管理页 | 25 | 20 |
| 测试 | 180 | 215 |
| 合计 | 515 | 655 |

运行时净减约 165 行。总改动约 1,170 行，含删除旧桥和替换白盒测试，不含生成的锁文件、文档和升级 PR。实施超过约 1,300 行暂停报告。

## Risks / Trade-offs

- [隐藏工具影响哈希，旧名称可能失效] → 接受 Pi 命名，恢复只认原始身份。服务命名空间冲突或关联歧义时报错，绝不按近似名执行。
- [不符合提供方约束的参数名可能被 Pi 降级或排除] → 保持 codemode 关闭，沿用 Pi 可声明性检查（`E/index.js:73–74`、`extensions/tool-search/tool.js:19–33`），检测仍报告原始目录。
- [服务在产生副作用后错误返回会话失效] → 非合规服务可能重复写入，不能承诺端到端恰好一次。用过期、断流与已确认结果三种假服务分别检查协议重试和应用恢复。
- [宿主进程本身遭强杀] → 正常退出和 Pi 被杀由父进程清理，父进程也被强杀可能遗留系统临时目录。结果目录与临时目录分离。

## Migration Plan

1. 独立升级 PR #203 先落地。当前设计工作树仍为 1.4.0，实施前确认基线已包含 1.10.0 的升级提交。升级和迁移分别验证。
2. 在同一迁移 PR 内先加默认关闭的列，核对无旧式 SSE 记录，构建并一起部署后端、Pi 和前端。原配置保持直接声明，无双桥或过渡开关。
3. 回退时一起恢复到升级后、迁移前的应用和运行时，保留旧版忽略的新列。已确认操作使用已存结果，结果未知的写入仍挂起，不因回退重放。
