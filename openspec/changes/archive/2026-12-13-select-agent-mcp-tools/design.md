# 按智能体选择 MCP 工具

## Context

见[提案](proposal.md)和[用例](specs/conversation/agent-mcp-tools/spec.md)。

- `AgentDetailView.vue` 只能绑定整个服务。`GET /api/v1/dataagent/agents/capabilities` 从注册表列出服务，`available_mcp_servers()` 固定返回 `tool_names: []`。页面显示的「0 个工具」没有经过探测。
- `dataagent-runtime-pi/src/mcp/mcp-client.ts` 的 `connectMcpServers` 对每个绑定且启用的服务执行 `listTools()`，逐个命名、构造工具并注册。Grafana 和自建服务合计几十个工具，每次模型请求都带上全部定义。
- 沙箱工具配置（见 `docs/design/2026-12-03-runtime-allowed-tools-design.md`） 已有草稿、发布、快照和 Pi 初始化链路。沙箱工具集合固定，MCP 工具由各服务动态提供，所以需要区分「始终全部」和「选中当前全部」。

## Goals / Non-Goals

在现有草稿和快照链路上传递选择，注册前过滤，保持服务身份、审批和已有话题不变。外部 MCP 访问开关和用户权限独立于此配置。

## Decisions

### 数据约定

保留 `mcp_server_ids` 表示绑定关系。新增 `mcp_tool_selection: Record<string, string[]>`，键是注册表的 `server_id`，值是该服务返回的原始 `tool.name`。服务改显示名、工具改标题或 Pi 名字被截断时，选择仍然有效。

```json
{
  "mcp_server_ids": ["srv_grafana", "srv_ops"],
  "mcp_tool_selection": {"srv_grafana": ["get.dashboard", "search"]}
}
```

| 某个已绑定且启用的服务 | 注册范围 | 将来新增工具 |
| --- | --- | --- |
| 无该键，例如上面的 `srv_ops` | 当前发现的全部工具 | 自动包含 |
| 有该键，值为名称数组 | 实际发现与数组的交集，即使当时全部勾选也保留数组 | 默认不包含 |
| 有该键，值为 `[]` | 零个 | 不包含 |

服务未绑定或已停用仍由 `resolve_runtime_mcp_servers` 排除。名称逐字匹配，区分大小写，保留标点。已消失的名字不产生工具，交集为空也保持零个。若服务再次提供同一原名，原选择仍有效。

### 草稿、发布与快照

- 管理接口以下均以 `/api/v1/dataagent` 为前缀。`AgentProfileBase` 为 `POST /agents`、`PUT /agents/{agent_id}` 接受可选映射。创建省略为 `{}`，更新省略保留原值，沿用路由的 `exclude_none`。显式传入时整体替换，`{}` 恢复所有绑定服务的默认值。更新仍需 `expected_revision`。
- `normalize_agent_profile_payload` 先校验绑定。显式提交未绑定的服务键或空白工具名返回 400，类型错误沿用请求模型校验。名称去重、排序，保留原文。仅修改绑定而省略映射时，删掉已解绑的键。保存和发布都不联网校验名称，服务短暂不可用也可保存其他修改。
- `AgentDraftStore` 通过 `configuration` 保存选择。`draft_json` 和 `published_json` 以字符串比较，空映射在草稿存储中省略，避免旧草稿无修改保存也增加版本。含 `{"srv_grafana":[]}` 的映射必须保留。`_result` 对 `GET /agents/{agent_id}/draft` 及保存、发布响应补齐默认 `{}`。列表和非管理员只读模型不扩展。
- 参照迁移 `20261203_000049`，在 `20261210_000051` 后为 `da_agent_profile` 增加可空 TEXT 列 `mcp_tool_selection_json`，原行 NULL 按 `{}` 读取。无需回填。调试话题从草稿生成快照。`POST /agents/{agent_id}/publish` 沿用当前事务，由 `write_profile` 写入正式配置，并更新 `published_json`。
- `build_agent_snapshot` 携带映射，`normalize_agent_snapshot` 读取旧快照时补 `{}`。正式新话题取发布值，`topic_task_store.py` 让任务继承话题快照。已有话题和停在审批卡上的任务不重读最新选择。快照冻结选择，服务连接参数和实际可用工具仍按执行时发现的情况处理。

### 配置页如何取得工具

沿用管理员专用的 `dataagentApi.detectMcpServer(id)`，即 `POST /mcp/servers/{server_id}/detections`。管理页加载或新绑定时对每个已绑定服务各发一次请求，分别展示加载结果，不阻塞主表单。只做初始化和工具发现，不调用业务工具。小规模、低频配置可以接受这几次连接；注册表没有保存完整目录，实时探测也省去存储和刷新策略。

1. `probeMcpServer` 已采集名称、标题和 annotations，`probe-cli.ts` 已输出 `tool_names`、`tool_titles`、`tool_annotations`，补上按原名索引的 `tool_descriptions`。保留现有标题优先级（`title`、`annotations.title`、原名）。
2. 目前 `detect_mcp_server` 和 `McpServerDetectionResponse` 只保留名称和检测摘要。保留原响应字段，新增 `tools` 数组，每项为 `{name, title, description, annotations: {readOnlyHint?, destructiveHint?}}`。只投影这两个提示，描述缺失用空串，不传 schema、连接配置或凭据。沿用现有探测范围和名称上限 100，足够覆盖约定规模。
3. `AgentDetailView.vue` 在每行服务下挂管理员可见的选择组件。按服务独立展示结果，去掉从 capabilities 空列表推算的数量。破坏性提示为真时标「破坏性」，否则只读提示为真标「只读」，其余标「写入」，与 `cell.ts` 一致。提示仅供展示。
4. 默认「全部（含未来新增）」勾选当前所有项。切到「仅选中」时复制当前名称，或首次取消某项时复制其余名称。手动全选仍固定当前名单，只有明确切回「全部（含未来新增）」才删键。解绑删除该服务的选择。
5. 探测结果与表单分开，加载、重试不改草稿。失败（含 HTTP 200 且 `status=failed`）显示重试，成功但为空显示「未发现工具」。已选却未发现的名称保留并标明，可手动移除。组件按智能体和服务 ID 定位，迟到的响应不覆盖新表单。

### Pi 注册边界

`core/task_executor.py` 从任务快照给 `PiRunContext` 传映射，`core/pi_runtime.py` 在 `cell.init` 顶层序列化同名字段，`CellInitPayload` 增加 `mcp_tool_selection?: Record<string, string[]>`。`cell.ts` 通过现有 options 传给 `connectMcpServers`。

独立传递可保持 `mcp_servers` 原样。当前服务身份是 `sha256(JSON.stringify(server))`，把选择放进连接对象会改变审批匹配使用的哈希。

对每个服务用 `server.name`（内部 ID，显示名为 `label`）查映射自己的键。有键才构造 Set，包括空集合。在 `listTools()` 返回后、调用 `createMcpToolName` 前，跳过集合外的原名。未选工具不占用规范名，不生成 schema 包装、审批索引或拒绝处理。保留工具沿用 [现有命名和审批约定](specs/conversation/tool-call-display/spec.md)，调用仍用原名。

## Risks / Trade-offs

- 实时探测可能失败 → 保留选择并提供重试，不把失败当作空名单。
- 检测沿用前 100 项上限 → 适用于当前每个服务几十个工具的规模，运行时仍以实际发现的工具为准。
- 旧应用忽略选择 → 整版回退前确认放宽工具范围的影响。

## Migration Plan

用 `scripts/backup-db.sh` 备份，执行迁移，配套部署后端、Pi 和前端。旧配置无需操作。管理员保存、发布后用新话题验证。单个服务恢复「全部（含未来新增）」后重新发布并新建话题即可。整版回退会让旧运行时重新暴露全部绑定工具，需先确认影响。按现有迁移惯例，用 `scripts/restore-db.sh` 恢复升级前备份并配套回退应用，不执行降级迁移。
