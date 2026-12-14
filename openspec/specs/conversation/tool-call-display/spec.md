# conversation/tool-call-display Specification

## Purpose

规定对话中工具调用的标题和展开详情，使用户能识别 MCP 调用及其所属服务，并能查看任何工具调用的完整参数。

## Requirements

### Requirement: MCP 工具按 Pi 标准命名
直接声明或按需加载的 MCP 工具 MUST 采用 `mcp__<server>__<tool>`，服务部分取管理台服务名称，非英文字母、数字或 `_` 的字符替换为 `_`。名称超过 64 字符或同一服务内多个原名规范化后相同时，MUST 对超长项或冲突组的每一项按长度上限截短并加 `_` 及 `<server>\0<tool>` 的 SHA-256 前 8 位。隐藏项参与消歧。调用服务 MUST 使用工具原名。

#### Scenario: 服务名含连字符
- **WHEN** 管理台中名称为 `odw-portal` 的 MCP 服务（内部 ID 为 `srv_odw-portal`）被助手启用，它提供工具 `query_table`
- **THEN** 模型看到的工具名为 `mcp__odw_portal__query_table`。模型调用它时，发给该服务的 `tools/call` 请求中 `name` 为 `query_table`

#### Scenario: 两个服务提供同名工具
- **WHEN** 服务 `a` 和服务 `b` 都提供工具 `search`
- **THEN** 两个工具分别以 `mcp__a__search` 和 `mcp__b__search` 注册，运行不因名字冲突而失败

#### Scenario: 工具名与内置工具相同
- **WHEN** 某 MCP 服务提供名为 `read` 的工具
- **THEN** 它以 `mcp__<server>__read` 注册，内置的 `read` 工具不受影响，运行不报 `MCP_TOOL_NAME_COLLISION`

#### Scenario: 替换字符后重名
- **WHEN** 服务 `s` 同时提供 `get.item` 和 `get_item`
- **THEN** 两个工具均以 `mcp__s__get_item_` 加各自的 8 位哈希后缀声明，二者分别调用各自的原始工具

#### Scenario: 名字超过 64 字符
- **WHEN** 服务名与工具名拼接后超过 64 字符
- **THEN** 注册的名字不超过 64 字符，以 `_` 加 8 位十六进制哈希结尾

#### Scenario: 未选择的工具不占名
- **WHEN** 服务 `s` 提供 `get.item` 和 `get_item`，仅选中后者，模型尝试调用未加后缀的 `mcp__s__get_item`
- **THEN** 未选择的工具没有占用这个可调用名，模型请求中没有该无后缀定义，服务未收到调用

#### Scenario: 隐藏工具仍参与命名消歧
- **WHEN** 服务 `s` 依次提供 `get.item` 和 `get_item`，仅选中后者
- **THEN** 模型仅获得 `mcp__s__get_item_` 加 `get_item` 对应哈希的工具，调用发送原名 `get_item`，无法搜索或调用 `get.item`

### Requirement: 审批后续执行找到改名后的工具
写操作被批准后，即使工具尚未向模型声明，下一段执行也 MUST 按停下时记录的服务标识和原始工具名找到同一个 MCP 工具并执行。“本会话内不再询问”的记录也 MUST 按服务标识和原始工具名匹配。找不到原始工具时 MUST 报错，不得执行另一个工具。续执行时显示的参数 MUST 与正常调用一样经过脱敏。

#### Scenario: 批准一个 MCP 写操作
- **WHEN** 模型调用 `mcp__odw_portal__create_task` 触发审批，用户批准
- **THEN** 下一段执行调用该服务的 `create_task`，工具结果写回会话

#### Scenario: 续执行前服务的工具列表变了
- **WHEN** 调用 `create.item` 时停下等待审批，批准前该服务改为只提供 `create_item`（规范名相同）
- **THEN** 续执行报“已批准的 MCP 工具不可用”，`create_item` 没有被调用

#### Scenario: 续执行时参数脱敏
- **WHEN** 一个需要审批的 MCP 调用参数中含 `password` 字段，用户批准后续执行
- **THEN** 对话中该调用显示和复制的参数里 `password` 已被脱敏，实际发给服务的参数不变

#### Scenario: 批准按需加载的写工具
- **WHEN** 对话搜索加载带标题的 `create_annotation` 并请求写入，用户批准后在新执行段恢复，此时该工具仍需按需加载
- **THEN** 批准前无写入，恢复后在首次模型请求前按原服务和原名执行一次，无需再次搜索。调用保留原调用 ID 和标题，结果写回会话，已确认的结果再次恢复时不重放

#### Scenario: 等待审批时改变加载方式
- **WHEN** 管理员只切换服务的「按需加载」，用户批准切换前的写操作
- **THEN** 下一段执行仍能找到原工具并仅写入一次，开关不改变本会话内已批准的工具身份

### Requirement: MCP 调用的标题显示服务
对话中 MCP 工具调用的标题 MUST 显示为「MCP · <服务> / <工具>」，服务为该工具提供了标题时 MUST 用标题代替工具名。审批卡片 MUST 同时显示服务名和工具（或其标题）。非 MCP 工具的标题保持不变。

#### Scenario: 标题以服务名称显示
- **WHEN** 管理台中名称为 `odw-portal` 的服务的工具 `query_table` 被调用，且模型调用时带有 `description` 参数
- **THEN** 对话中的工具行和审批卡片显示的服务均为 `odw_portal`，不是 `srv_odw_portal`；工具行仍以「MCP · odw_portal / …」开头

#### Scenario: 有标题的 MCP 工具
- **WHEN** 对话收到 `tool.started`，`tool_name` 为 `mcp__odw_portal__query_table`，`tool_title` 为「查询表数据」
- **THEN** 工具行标题为「MCP · odw_portal / 查询表数据」

#### Scenario: 无标题的 MCP 工具
- **WHEN** `tool_name` 为 `mcp__odw_portal__query_table` 且没有 `tool_title`
- **THEN** 工具行标题为「MCP · odw_portal / query_table」

#### Scenario: 审批卡片
- **WHEN** 对一个 `tool_name` 为 `mcp__odw_portal__create_task` 的调用显示审批卡片
- **THEN** 卡片显示服务 `odw_portal` 和工具 `create_task`（有标题时显示标题）

#### Scenario: MCP 工具与交互工具同名
- **WHEN** 对话收到 `tool_name` 为 `mcp__s__AskUserQuestion` 的调用
- **THEN** 该调用作为普通 MCP 工具行显示，不被当作内置的提问卡片隐藏

#### Scenario: 内置工具不受影响
- **WHEN** 对话收到 `tool_name` 为 `bash`、`read` 的调用
- **THEN** 标题仍为「执行命令」「读取文件」及原有详情

### Requirement: 通用工具展开后显示完整参数
通用工具（含 MCP 工具）的调用展开后 MUST 在输出之前显示完整参数（即事件中已脱敏的参数），格式化为 JSON，提供复制完整 JSON；超过 12 行时 MUST 先显示前 12 行并可展开全部。参数为空对象时不显示该块。已有专门展示的工具（执行命令、读写文件、目录、搜索、技能、知识、SQL 执行与导出、图表、Python）MUST 保持原样。

#### Scenario: 展开一次 MCP 调用
- **WHEN** 用户展开一次输入为 `{"sql": "select 1", "database": "dw"}` 的 MCP 调用
- **THEN** 展开面板先显示包含 `sql` 和 `database` 两个字段的格式化 JSON 参数块，再显示输出

#### Scenario: 长参数可展开、复制完整内容
- **WHEN** 用户展开一次参数格式化后为 40 行的 MCP 调用并点击复制
- **THEN** 参数块先显示前 12 行并提供展开；复制得到完整的 40 行 JSON

#### Scenario: 无参数的调用
- **WHEN** 用户展开一次输入为 `{}` 的通用工具调用
- **THEN** 不显示参数块

#### Scenario: 执行命令不变
- **WHEN** 用户展开一次 `bash` 调用
- **THEN** 面板仍只显示 `$ <命令>` 与输出，没有额外的参数块
