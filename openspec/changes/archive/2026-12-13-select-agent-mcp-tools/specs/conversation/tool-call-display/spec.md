## MODIFIED Requirements

### Requirement: MCP 工具按 Pi 标准命名
运行时 MUST 按 Pi 1.4.0 的规则把每个 MCP 服务实际注册的工具以 `mcp__<server>__<tool>` 的名字提供给模型：`<server>` 为管理台中该服务的名称，整个名字中字母、数字和 `_` 以外的字符替换为 `_`；名字超过 64 字符，或与已注册的另一个 MCP 工具同名时，MUST 截断并加上 `<server>\0<tool>` 的 SHA-256 前 8 位作为后缀。调用 MCP 服务时 MUST 使用服务提供的原始工具名。

#### Scenario: 服务名含连字符
- **WHEN** 管理台中名称为 `odw-portal` 的 MCP 服务（内部 ID 为 `srv_odw-portal`）被助手启用，它提供工具 `query_table`
- **THEN** 模型看到的工具名为 `mcp__odw_portal__query_table`；模型调用它时，发给该服务的 `tools/call` 请求中 `name` 为 `query_table`

#### Scenario: 两个服务提供同名工具
- **WHEN** 服务 `a` 和服务 `b` 都提供工具 `search`
- **THEN** 两个工具分别以 `mcp__a__search` 和 `mcp__b__search` 注册，运行不因名字冲突而失败

#### Scenario: 工具名与内置工具相同
- **WHEN** 某 MCP 服务提供名为 `read` 的工具
- **THEN** 它以 `mcp__<server>__read` 注册，内置的 `read` 工具不受影响，运行不报 `MCP_TOOL_NAME_COLLISION`

#### Scenario: 替换字符后重名
- **WHEN** 服务 `s` 同时提供 `get.item` 和 `get_item`
- **THEN** 先注册的一个为 `mcp__s__get_item`，另一个为截断后加哈希后缀的名字，二者能分别调用到各自的原始工具

#### Scenario: 名字超过 64 字符
- **WHEN** 服务名与工具名拼接后超过 64 字符
- **THEN** 注册的名字不超过 64 字符，以 `_` 加 8 位十六进制哈希结尾

#### Scenario: 未选择的工具不占名
- **WHEN** 服务 `s` 依次提供 `get.item` 和 `get_item`，仅选中后者
- **THEN** 模型获得 `mcp__s__get_item`，调用发送原名 `get_item`
