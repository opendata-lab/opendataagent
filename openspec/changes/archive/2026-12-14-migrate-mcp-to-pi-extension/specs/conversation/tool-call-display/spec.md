# Spec Delta

## MODIFIED Requirements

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
