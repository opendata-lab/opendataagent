# conversation/topic-share Specification

## Purpose

规定会话只读快照的生成、不可变性与撤销、展示块脱敏、工作区文件快照与安全下载、跨账号已登录同事只读查看、无智能体权限或原智能体下线时的降级边界，以及基于快照一键 Fork 创建独立会话继续提问的可观察行为。

## ADDED Requirements

### Requirement: 生成不可变会话快照
主对话页顶栏 `···` 菜单 MUST 以「分享会话」直接替换原「复制链接」（仅本人非只读且已建立会话时展示），通过弹窗生成或复制基于路由解析并兼容非根 `BASE_URL` 的 `/share/{share_id}` 链接。`POST /api/v1/nl2sql/topics/{topic_id}/share` MUST 仅允许所有者对非调试预览会话调用：已有生效分享时幂等返回；否则要求无活跃任务且至少有 1 条已完成消息，并快照工作区全部非隐藏普通文件（总大小 ≤ `100 MB`、文件数 ≤ `200`，超限返回 `400`）。快照创建后 MUST 不可变。`GET /api/v1/nl2sql/topics/{topic_id}/share` 仅允许所有者查询当前分享，无则返回 `{"share": null}`。

#### Scenario: 幂等创建不可变快照并隔离原会话后续变更（锚点 U1）
- **WHEN** 已登录用户 A 对已完成对话且包含工作区文件的本人会话连续两次调用 `POST /api/v1/nl2sql/topics/{topic_id}/share`，随后 A 在原会话追加新消息，或删除原会话
- **THEN** 两次调用均返回 `200` 且返回相同的 `share_id`；A 续聊或删除原会话后，调用 `GET /api/v1/nl2sql/shares/{share_id}` 返回的消息数组与文件清单与创建快照时刻完全一致，不包含后续新增消息，且快照文件仍可正常读取

#### Scenario: 超限、活跃任务、空会话或预览会话创建分享被拒绝
- **WHEN** 用户 A 对工作区总大小超过 `100 MB` 或文件数超过 `200` 的会话、存在活跃任务的会话、尚无已完成消息的会话或智能体调试预览会话调用 `POST /api/v1/nl2sql/topics/{topic_id}/share`
- **THEN** 接口返回 `400` 并拒绝创建快照，不残留快照目录与数据库记录

#### Scenario: 主对话页「分享会话」入口替换原「复制链接」并兼容非根路径
- **WHEN** 用户 A 在非根路径（如 `/dataagent/`）部署的主对话页打开本人非只读会话的 `···` 菜单，点击「分享会话」并在弹窗中点击「生成并复制链接」
- **THEN** 菜单中不再存在原「复制链接」项而显示「分享会话」；弹窗调用创建接口并复制包含当前 `origin` 与完整部署前缀的 `/share/{share_id}` 链接；已有生效分享时弹窗直接展示链接、创建时间、「复制链接」与「取消分享」按钮

### Requirement: 撤销会话快照
`DELETE /api/v1/nl2sql/shares/{share_id}` MUST 仅允许分享所有者或管理员调用，硬删快照记录并清理快照文件目录，返回 `{"status": "ok"}`。即使原会话正在运行或已被删除，系统也 MUST 允许撤销，且分享页对 `can_revoke=true` 的用户提供「取消分享」入口。非所有者普通用户调用 MUST 返回 `403`，快照不存在 MUST 返回 `404`；撤销后再次访问快照详情或文件 MUST 返回 `404`。

#### Scenario: 撤销分享使链接失效且支持运行中或原会话删除后撤销（锚点 U1）
- **WHEN** 用户 A（或管理员）在原会话有活跃任务运行中或原会话已被删除后，调用 `DELETE /api/v1/nl2sql/shares/{share_id}`；随后任意用户访问 `GET /api/v1/nl2sql/shares/{share_id}` 或下载其快照文件
- **THEN** 删除请求返回 `200`（`{"status": "ok"}`）并清理快照文件目录；后续访问快照详情与文件接口均返回 `404`；非所有者普通用户尝试撤销返回 `403`，撤销不存在的 `share_id` 返回 `404`

### Requirement: 快照内容脱敏
创建快照时，系统 MUST 基于已投影的展示块执行正白名单脱敏后保存，不得暴露原始执行记录或敏感内部元数据。脱敏后的消息 MUST 清空 `feedback`，剥离原 `topic_id`、`task_id`、`message_id`、权限请求内部元数据（`payload_preview`、`request_id`、`tool_call_id`、`source`）、审批或高危工具块的输入参数、提问卡 `request_id` 及底层 provider 诊断堆栈；同时保留文本、思考、只读查询（SQL/图表/表格/文件）输出、权限动作标题与最终决策及已答澄清卡内容。

#### Scenario: 脱敏快照剥离内部标识与敏感载荷并保留可见展示内容
- **WHEN** 原会话包含带原 `topic_id` 的执行记录、带 `input` 的审批工具调用、含 `payload_preview` 与 `request_id` 的权限卡、含诊断堆栈的报错信息，以及已答澄清卡与 SQL/图表输出，用户 A 创建该会话快照并读取 `GET /api/v1/nl2sql/shares/{share_id}`
- **THEN** 返回的消息与展示块中不包含原 `topic_id`、`task_id`、`message_id`、`feedback`、`payload_preview`、`request_id`、审批工具 `input` 与底层诊断堆栈；同时完整保留正文、思考、SQL/图表输出、权限卡动作标题与最终决策，以及已答澄清卡的问题与答案

### Requirement: 分享接口与页面的平台认证边界
全部 6 个分享相关接口（`POST/GET /api/v1/nl2sql/topics/{topic_id}/share`、`DELETE/GET /api/v1/nl2sql/shares/{share_id}`、`GET /api/v1/nl2sql/shares/{share_id}/files/{rel_path}`、`POST /api/v1/nl2sql/shares/{share_id}/fork`）MUST 仅接受平台登录会话：未登录请求返回 `401`，Widget 凭证请求返回 `403`。前端路由 `/share/:shareId` MUST 要求平台登录，未登录访问自动跳转 `/login?redirect=...` 并在登录后回跳。

#### Scenario: 未登录跳转回跳与认证凭证边界校验
- **WHEN** 未登录浏览器打开 `/share/{share_id}`，或客户端分别以未登录请求与 Widget 凭证调用 `GET /api/v1/nl2sql/shares/{share_id}` 及 `GET /api/v1/nl2sql/shares/{share_id}/files/{rel_path}`
- **THEN** 未登录浏览器重定向至 `/login?redirect=/share/{share_id}` 并在登录成功后跳回 `/share/{share_id}`；未登录 API 请求返回 `401`；Widget 凭证 API 请求返回 `403`

### Requirement: 已登录同事只读查看快照
`GET /api/v1/nl2sql/shares/{share_id}` MUST 对任意已登录平台用户开放（不因无权访问原智能体拒绝），返回脱敏消息、文件清单、`can_fork`、`cannot_fork_reason` 与 `can_revoke`；快照不存在或已撤销时返回 `404`，前端展示失效空态页。分享页 MUST 以只读模式渲染对话（无消息评分、无重试、无输入框），顶栏展示返回入口、标题、分享元信息与「文件」开关，仅在 `can_revoke` 为真时展示「取消分享」按钮。

#### Scenario: 同事跨账号只读查看快照（锚点 U2）
- **WHEN** 已登录普通同事 B 打开 `/share/{share_id}` 并调用 `GET /api/v1/nl2sql/shares/{share_id}`
- **THEN** 接口返回 `200`，页面以只读方式渲染问答、SQL/图表与工具输出，不渲染评分按钮、重试按钮与输入框；因 B 既非所有者亦非管理员，`can_revoke` 为 `false` 且顶栏不展示「取消分享」；访问已撤销或不存在的 `share_id` 返回 `404` 并展示失效空态页

### Requirement: 快照文件侧栏展示与安全下载
分享页右侧「文件」面板 MUST 仅展示快照中的交付物文件（`uploads/`、`output/` 及助手正文相对 Markdown 链接引用的文件），支持现有可预览类型（image/html/markdown/csv/xlsx/text）预览与下载，PDF 仅下载。`GET /api/v1/nl2sql/shares/{share_id}/files/{rel_path}` MUST 校验快照存在、路径位于快照清单内且无隐藏路径段、目录穿越或软链后返回文件内容，携带 `X-Content-Type-Options: nosniff` 与 `Cache-Control: private, no-store` 响应头，并支持 `?download=1`；非法或未命中清单路径 MUST 返回 `404`。

#### Scenario: 交付物侧栏过滤与快照文件安全下载（锚点 U2）
- **WHEN** 已登录同事 B 在 `/share/{share_id}` 打开右侧「文件」面板，并调用 `GET /api/v1/nl2sql/shares/{share_id}/files/{rel_path}`（分别不带与带 `?download=1`）下载交付物文件
- **THEN** 侧栏展示 `uploads/`、`output/` 与助手正文引用的文件并隐藏未引用临时脚本，支持预览支持类型及下载文件；文件接口返回 `200` 且携带 `X-Content-Type-Options: nosniff` 与 `Cache-Control: private, no-store`

#### Scenario: 隐藏路径、目录穿越与已撤销快照文件访问返回 404
- **WHEN** 已登录用户 B 请求 `GET /api/v1/nl2sql/shares/{share_id}/files/.claude/state.json`、`../secret.txt`、不在清单内的路径，或请求已撤销快照的文件
- **THEN** 上述请求均返回 `404`

### Requirement: 基于快照一键 Fork 续聊
当已登录用户 B 有权访问快照所属智能体时，`POST /api/v1/nl2sql/shares/{share_id}/fork` MUST 在 B 名下创建独立新会话并返回会话详情：标题以 `来自分享 · ` 为前缀（超长截断），克隆脱敏展示块（清空 `feedback`，不写入假任务行），拷贝快照工作区文件至新会话工作区，且不复制原用户 checkpoint 或工具批准白名单。若快照包含已答澄清卡，新会话首次追问 MUST 延续该澄清口径。分享页在 `can_fork` 为真时展示「接着问」，点击成功后携带 `agent_id` 与新 `topic_id` 跳转主对话页续聊；写入失败 MUST 回滚并清理新工作区。

#### Scenario: 点击「接着问」创建独立新会话并延续澄清口径续聊（锚点 U3）
- **WHEN** 有智能体权限的已登录同事 B 在 `/share/{share_id}` 点击「接着问」触发 `POST /api/v1/nl2sql/shares/{share_id}/fork`，跳转到 `/chat?agent_id={agent_id}&topic_id={new_topic_id}` 后发送依赖快照中已答澄清口径的追问，并刷新页面
- **THEN** Fork 接口返回 `200` 与 B 名下的新 `topic_id`（标题带 `来自分享 ·` 前缀、包含快照工作区文件、历史消息 `feedback` 为空且克隆展示块完整还原）；追问任务按 `waiting → running → finished` 完成并延续澄清口径；刷新后克隆展示块与新回复均完整保留；A 的原会话与原快照无任何变化，且撤销原分享不影响 B 已 Fork 会话

#### Scenario: Fork 写入失败时回滚不残留脏会话或工作区目录
- **WHEN** `POST /api/v1/nl2sql/shares/{share_id}/fork` 在拷贝工作区文件后数据库事务写入失败
- **THEN** 请求返回错误并回滚事务，数据库中不残留半成品会话或消息，且新建的工作区目录被清理

### Requirement: 无智能体权限与原智能体下线时的降级边界
快照只读查看与 Fork 续聊的权限边界 MUST 分离。当查看者 B 无权访问 `share.agent_id` 或原智能体已被删除时，`GET /api/v1/nl2sql/shares/{share_id}` 与文件下载接口 MUST 仍返回 `200` 允许查看脱敏快照与下载文件，但详情响应返回 `can_fork=false` 及对应原因；前端 MUST 隐藏「接着问」并提示仅支持只读查看。直接调用 `POST /api/v1/nl2sql/shares/{share_id}/fork` 时，无访问权限 MUST 返回 `403`，原智能体已删除 MUST 返回 `409`。

#### Scenario: 无智能体权限时可只读查看但禁止 Fork（锚点 U4）
- **WHEN** 用户 A 分享一个受限智能体的会话，无该智能体权限的已登录同事 B 访问 `GET /api/v1/nl2sql/shares/{share_id}`、打开 `/share/{share_id}`，并直接调用 `POST /api/v1/nl2sql/shares/{share_id}/fork`
- **THEN** 详情接口返回 `200` 且 `can_fork=false`（含无权限原因），B 可正常查看消息并下载文件，前端隐藏「接着问」按钮并展示无权限只读提示；直接调用 `/fork` 返回 `403`

#### Scenario: 原智能体已删除时可只读查看且 Fork 返回 409（锚点 U4）
- **WHEN** 快照所属的原智能体被删除后，已登录同事 B 访问 `GET /api/v1/nl2sql/shares/{share_id}`、打开 `/share/{share_id}`，并直接调用 `POST /api/v1/nl2sql/shares/{share_id}/fork`
- **THEN** 详情接口返回 `200` 且 `can_fork=false`（含智能体已下线原因），前端隐藏「接着问」按钮并展示原智能体已下线只读提示；直接调用 `/fork` 返回 `409`
