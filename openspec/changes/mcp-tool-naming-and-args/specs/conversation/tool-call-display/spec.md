# Spec Delta

## Purpose

规定对话中工具调用的标题和展开详情，使用户能识别 MCP 调用及其所属服务，并能查看任何工具调用的完整参数。

## ADDED Requirements

### Requirement: MCP 工具按 Pi 标准命名
运行时 MUST 把每个 MCP 服务的工具以 `mcp__<server>__<tool>` 的名字提供给模型，其中字母、数字和 `_` 以外的字符替换为 `_`；同一服务内替换后重名的工具 MUST 各加一个稳定的哈希后缀。调用 MCP 服务时 MUST 使用服务提供的原始工具名。

#### Scenario: 服务名含连字符
- **WHEN** 运行时连接名为 `odw-portal` 的 MCP 服务，它提供工具 `query_table`
- **THEN** 模型看到的工具名为 `mcp__odw_portal__query_table`；模型调用它时，发给该服务的 `tools/call` 请求中 `name` 为 `query_table`

#### Scenario: 两个服务提供同名工具
- **WHEN** 服务 `a` 和服务 `b` 都提供工具 `search`
- **THEN** 两个工具分别以 `mcp__a__search` 和 `mcp__b__search` 注册，运行不因名字冲突而失败

#### Scenario: 工具名与内置工具相同
- **WHEN** 某 MCP 服务提供名为 `read` 的工具
- **THEN** 它以 `mcp__<server>__read` 注册，内置的 `read` 工具不受影响，运行不报 `MCP_TOOL_NAME_COLLISION`

#### Scenario: 替换字符后同一服务内重名
- **WHEN** 服务 `s` 同时提供 `get.item` 和 `get_item`
- **THEN** 两者都以 `mcp__s__get_item` 加不同哈希后缀注册，并能分别调用到各自的原始工具

### Requirement: 审批后续执行找到改名后的工具
写操作被批准后，下一段执行 MUST 能按停下时记录的工具名、服务名和服务标识找到同一个 MCP 工具并执行。

#### Scenario: 批准一个 MCP 写操作
- **WHEN** 模型调用 `mcp__odw_portal__create_task` 触发审批，用户批准
- **THEN** 下一段执行调用该服务的 `create_task`，工具结果写回会话

### Requirement: MCP 调用的标题显示服务
对话中 MCP 工具调用的标题 MUST 显示为「MCP · <服务> / <工具>」，服务为该工具提供了标题时 MUST 用标题代替工具名。审批卡片 MUST 同时显示服务名和工具（或其标题）。非 MCP 工具的标题保持不变。

#### Scenario: 有标题的 MCP 工具
- **WHEN** 对话收到 `tool.started`，`tool_name` 为 `mcp__odw_portal__query_table`，`tool_title` 为「查询表数据」
- **THEN** 工具行标题为「MCP · odw_portal / 查询表数据」

#### Scenario: 无标题的 MCP 工具
- **WHEN** `tool_name` 为 `mcp__odw_portal__query_table` 且没有 `tool_title`
- **THEN** 工具行标题为「MCP · odw_portal / query_table」

#### Scenario: 审批卡片
- **WHEN** 对一个 `tool_name` 为 `mcp__odw_portal__create_task` 的调用显示审批卡片
- **THEN** 卡片显示服务 `odw_portal` 和工具 `create_task`（有标题时显示标题）

#### Scenario: 内置工具不受影响
- **WHEN** 对话收到 `tool_name` 为 `bash`、`read` 的调用
- **THEN** 标题仍为「执行命令」「读取文件」及原有详情

### Requirement: 通用工具展开后显示完整参数
通用工具（含 MCP 工具）的调用展开后 MUST 在输出之前显示完整参数，格式化为 JSON，提供复制；超过一定长度时 MUST 先显示前几行并可展开全部。参数为空对象时不显示该块。已有专门展示的工具（执行命令、读写文件、目录、搜索、技能、知识、SQL 执行与导出、图表、Python）MUST 保持原样。

#### Scenario: 展开一次 MCP 调用
- **WHEN** 用户展开一次输入为 `{"sql": "select 1", "database": "dw"}` 的 MCP 调用
- **THEN** 展开面板先显示包含 `sql` 和 `database` 两个字段的格式化 JSON 参数块，再显示输出

#### Scenario: 无参数的调用
- **WHEN** 用户展开一次输入为 `{}` 的通用工具调用
- **THEN** 不显示参数块

#### Scenario: 执行命令不变
- **WHEN** 用户展开一次 `bash` 调用
- **THEN** 面板仍只显示 `$ <命令>` 与输出，没有额外的参数块
