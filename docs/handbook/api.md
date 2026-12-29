# 会话 API

Base URL：`http://<DataAgent 主机>:8900/api/v1/nl2sql`。DataAgent 始终启用统一账号认证：平台业务接口需先调用 `POST /auth/login` 获取 `da_session` Cookie（或携带 `Authorization: Bearer <session_jwt>`）；仅 `/health`、`/auth/config`、`/auth/login`、`/auth/logout` 与 OAuth 入口可未登录访问。

Widget 接入（仅限可信内网，不设访问密钥）通过请求头 `X-DataAgent-Client: widget`、`X-DataAgent-Website-Id: <website-id>` 与 `X-DataAgent-User-Id: <纯用户名>` 访问会话运行和助手目录接口：站点须已在管理后台「Widget 接入白名单」登记，且请求不带 `Origin` 头（服务端 BFF 调用）或 `Origin` 位于该站点的 `allowed_origins` 中。未登记站点或未放行 `Origin` 返回 `403`，缺少用户名返回 `401 WIDGET_LOGIN_REQUIRED`。Widget 凭据不能访问 `/api/v1/dataagent/*` 账号/角色/授权/令牌或管理与评测路由（返回 `403`）。

## 账号、角色、资料与助手授权（`/api/v1/dataagent`）

| 方法 | 路径 | 登录要求 | 说明 |
| --- | --- | --- | --- |
| `GET` / `PUT` | `/profile` | 平台登录 | 查看用户名、显示名、登录方式（`password` / `oauth`）与角色，或修改显示名 |
| `PUT` | `/profile/password` | 平台登录 | 修改本人密码 |
| `GET` / `POST` | `/users` | 管理员 | 列出 / 新建用户（使用系统默认初始密码） |
| `PUT` | `/users/{user_id}` | 管理员 | 编辑用户、角色或启用停用（不提供物理删除） |
| `POST` | `/users/{user_id}/reset-password` | 管理员 | 将普通用户密码恢复为系统默认初始密码 |
| `GET` / `POST` / `PUT` / `DELETE` | `/roles[/{role_id}]` | 管理员 | 列出 / 管理自定义角色（内置 `admin` / `user` 不可删） |
| `GET` / `PUT` | `/roles/{role_id}/users` | 管理员 | 查看 / 批量设置角色成员 |
| `PUT` | `/roles/{role_id}/agents` | 管理员 | 批量设置该角色可访问的助手列表 |
| `GET` / `PUT` | `/agents/{agent_id}/grants` | 管理员 | 读取 / 覆盖指定助手的授权用户与角色（独立于草稿保存与发布） |

管理员会话审计使用 `GET /api/v1/nl2sql-admin/topics`。可按 `user_id` 和 `source` 筛选，用户下拉框使用 `GET /api/v1/dataagent/users?keyword=…&page=1&page_size=100`。

## 健康检查

```
GET /health
```

只说明进程存活；会话存储是否可用，以 `POST /topics` 能否成功为准。

## 会话

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/topics` | 创建会话，请求体 `{"title"?, "agent_id"?, "permission_mode"?}` |
| `GET` | `/topics` | 当前用户的会话列表（返回 `parent_topic_id`）。主站传 `include_children=true` 返回本人全部非预览 Web 主会话、子会话与旧直聊；默认助手 Widget 传 `agent_id=agent_default&include_children=true` 返回当前站点可见的默认助手主项及其直接子项，不返回其他专家直聊 |
| `GET` | `/topics/search` | 会话搜索（参数 `q`、`cursor`、`limit`、Widget 必填 `agent_id`）。主站跨助手检索本人全部非预览会话（涵盖 Web、Widget、远程，忽略旧链接传入的 `agent_id`）；Widget 校验 `agent_id` 授权与当前站点范围。标题命中优先于正文命中，正文返回 `message_id`、`sender_type` 与高亮 `snippet` |
| `GET` | `/topics/{topic_id}` | 会话详情（含 `parent_topic_id`） |
| `PUT` | `/topics/{topic_id}` | 修改标题或权限模式 |
| `DELETE` | `/topics/{topic_id}` | 删除会话 |
| `GET` | `/topics/{topic_id}/messages` | 会话消息分页（父用户引用消息返回 `quoted_topic_id`） |
| `POST` / `GET` | `/topics/{topic_id}/files` | 上传 / 列出会话附件 |
| `PUT` | `/topics/{topic_id}/messages/{message_id}/feedback` | 消息反馈 |

消息的 `created_at` 表示消息行创建时间。助手消息的 `finished_at` 来自对应任务的完成时间。用户消息或暂未记录完成时间的助手消息返回 `null`。

## 发送消息

```
POST /tasks/deliver-message
```

```json
{
  "topic_id": "<topic_id>",
  "content": "最近 30 天工作流发布次数趋势",
  "agent_id": "<可选，默认用会话绑定的智能体>",
  "target_agent_id": "<可选，仅默认助手主会话在 Web/Widget 中指定本轮专家>",
  "quoted_topic_id": "<可选，仅默认助手主会话在 Web/Widget 中引用直接子会话续聊>"
}
```

默认助手（`agent_default`）的正式主会话在 Web、Widget、远程 MCP 和定时任务中均可按会话所有者权限委派专家。Web 与 Widget 主会话支持通过 `target_agent_id` 或前导 `@专家名称` 指定本轮唯一专家，或通过 `quoted_topic_id` 引用该主会话下的直接子会话继续追问（两者互斥）：引用续聊复用原子会话的专家快照、工作区和会话检查点并新增一轮子任务，父用户消息持久化 `quoted_topic_id`；跨父、跨用户、跨站点或与指定冲突返回 `400`，父或子会话忙碌返回 `409`，专家撤权或无权目标返回 `400` 与「没有可用的助手」。专家子会话不能直接投递新消息或创建队列/定时任务。

所有任务使用同一档预算（总超时默认 1800 秒）。旧字段 `execution_mode`、`debug` 已删除，旧客户端继续发送会被忽略；旧入口 `POST /tasks` 已移除。

响应：

```json
{
  "accepted": true,
  "topic_id": "<topic_id>",
  "task_id": "<task_id>",
  "task_status": "waiting",
  "user_message_id": "<id>",
  "assistant_message_id": "<id>"
}
```

## 任务

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/tasks/{task_id}` | 任务状态：`waiting` → `running` → `waiting_input` / `waiting_permission` / `waiting_child` → `finished` / `error` / `suspended` |
| `GET` | `/tasks/{task_id}/message` | 任务对应的助手消息 |
| `GET` | `/tasks/{task_id}/sdk-events` | 已持久化的运行时事件（主助手委派包含 `delegation` 记录及附带 `child_task_id`/`child_topic_id` 的投影卡片） |
| `GET` | `/tasks/{task_id}/sdk-events/stream` | SSE 实时事件流（`/events/stream` 不存在）；`waiting_child` 期间保持连接并在子任务完成后继续推送，支持 `after_id` 断线续传 |
| `POST` | `/tasks/{task_id}/cancel` | 取消任务（父或当前活跃子任务取消时联动停止另一端，不影响已完成兄弟子任务） |
| `POST` | `/tasks/{task_id}/permission-decision` | 审批工具调用：`{"request_id", "decision": "allow"\|"deny", "note"?}`（委派卡片发往 `child_task_id` 并复核专家权限） |
| `POST` | `/tasks/{task_id}/question-answer` | 回答运行时向用户提出的问题（委派提问卡发往 `child_task_id` 并复核专家权限） |

`waiting_input` / `waiting_permission` 表示任务在等待用户回答或审批；`waiting_child` 表示默认助手主任务已释放执行槽，正在等待专家子任务完成；`suspended` 表示任务已取消或因外部操作结果未知中止。

任务状态和取消响应的 `finished_at` 为已记录的任务完成时间。`/tasks/{task_id}/message` 返回的助手消息使用同一时间。

## 单助手 MCP

登录 DataAgent 后，从用户菜单「访问令牌」新建令牌并复制。进入已开启「MCP 访问」的助手详情页「复制配置」，将令牌填入客户端配置的 `headers.Authorization`，值为 `Bearer dak_…`。客户端通过 Streamable HTTP 连接 `<scheme>://<host>/api/v1/remote-agents/<agent_id>/mcp`，协议和域名与打开详情页时一致。

每次请求都会检查令牌状态和助手可见性。令牌缺失、无效或已撤销时，返回 `401` 和 `WWW-Authenticate: Bearer realm="DataAgent MCP"`。个人令牌无有效期和数量上限。

### 管理 MCP 访问令牌

以下接口需要网页登录会话。创建和撤销还需要与页面一致的 `Origin`（协议、主机和端口）。列表和撤销只作用于当前账号的令牌。

| 接口 | 请求与响应 |
| --- | --- |
| `GET /api/v1/dataagent/mcp-tokens` | 返回 `{items: [...]}`，按创建时间倒序列出本人的有效令牌及最近 30 天内撤销的令牌。 |
| `POST /api/v1/dataagent/mcp-tokens` | 提交 `{name}`。名称必填，最长 64 字。成功返回 `201` 和 `{item, token}`，完整令牌仅在此时显示。名称无效返回 `422`。 |
| `DELETE /api/v1/dataagent/mcp-tokens/{token_id}` | 撤销本人的令牌，返回 `200` 和 `{item}`。再次撤销返回同一记录。令牌不属于当前账号时返回 `404`。 |

令牌记录字段为 `id`、`name`、`token_prefix`、`user_id`、`created_at`、`last_used_at`、`revoked_at`、`status`。时间为 ISO 8601 UTC，状态为 `active` 或 `revoked`。

### 助手工具

Streamable HTTP 请求的 `Accept` 同时包含 `application/json` 和 `text/event-stream`。默认 `ask` 与 `get_run` 均使用服务端长轮询，单次最多等待约 25 秒；客户端提供 `_meta.progressToken` 时每 5 秒接收一次进度通知。默认助手在 `waiting_child` 等待专家期间仍视为活跃任务，继续返回同一个父 `run_id` 与 `in_progress`；子任务沿用非交互规则，跳过需要用户确认的操作并在父汇总中说明。任务在等待窗口内完成时直接返回终态结果；仍未完成则返回 `in_progress`、`run_id` 和 `retry_after_ms`，由调用方继续调用 `get_run(run_id)` 续等，或调用 `cancel_run(run_id)` 中止任务。断线后用 `get_run` 取结果；若还未收到句柄，用原问题、原会话参数和同一个 `request_key` 重试。

工具调用失败时返回 `isError: true`。`structuredContent.error` 包含 `code`（供客户端判断）、`message`（发生了什么）和 `next_step`（如何继续），同一结果也以 JSON 放在 `content[0].text` 中。收到 `thread_busy` 时，用返回的 `run_id` 查询当前任务。收到 `request_conflict` 时，提交新问题要使用新的请求键。查询已终止时，如用户决定重试，也用新的请求键提交；连接丢失或暂时未收到结果时，仍用原请求键恢复。`get_run` 与 `cancel_run` 查到已失败或已取消的任务时，正常返回任务状态以及相应的 `error` 和后续建议。外层 HTTP `401` 表示客户端需要检查访问令牌。参见 [MCP 工具错误规范](https://modelcontextprotocol.io/specification/2025-11-25/server/tools#error-handling)。

| 工具 | 用法 |
| --- | --- |
| `ask` | 传 `question`、`request_key`，续聊时带已有 `thread_id`。首问自动建会话。原请求重试用相同键和相同参数。会话已有在途任务时返回 `thread_busy` 和该任务的 `run_id`。默认长轮询等待最多约 25 秒，未完成时返回 `in_progress`、`run_id` 和 `retry_after_ms`，随后调用 `get_run` 续等；显式传 `background: true` 时立即返回当前状态和 `run_id`。 |
| `list_threads` | 按 `query` 搜索标题，传可选的 `page`、`page_size`。只返回登录用户在这个助手下的会话（网页、Widget 和 MCP）。 |
| `get_thread` | 传 `thread_id` 和可选分页参数，读取最新在前的消息。 |
| `get_run` | 传 `run_id` 长轮询等待最多约 25 秒并取结果。状态仍为 `in_progress` 时，继续以 `run_id` 调用 `get_run` 续等（或调用 `cancel_run` 取消）。完成后返回 `answered`（含 `answer`、`message_id` 和本轮生成文件的 `files`）、`failed` 或 `cancelled`。 |
| `cancel_run` | 传 `run_id` 取消运行中的任务（复用网页端取消逻辑），返回取消后的状态（通常为 `cancelled`）。任务已结束时直接返回其终态且不报错。 |
| `feedback` | 传 `thread_id`、`message_id` 和 `rating`（`like` 或 `dislike`），与网页点赞点踩相同。 |

`files` 是网页会话文件面板里的同一批文件，客户端可用同一 MCP 令牌下载。在浏览器打开链接前，先登录同一地址的 DataAgent。下载时仍校验助手可见性、会话归属和文件路径。若请求携带 Authorization，则使用该凭据。参见 [部署文档](../../deploy/README.md#单助手-mcp-发布)。
