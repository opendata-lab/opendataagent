# 会话只读快照分享与分叉续聊设计

日期：2026-12-20。状态：二轮评审精简定稿（经 Codex Astra 两轮评审核验，零 SDK 改动、零运行态改造）。配套计划：[2026-12-20-topic-share-plan.md](../plans/2026-12-20-topic-share-plan.md)。

## 现状

- **会话归属与外键约束**：用户会话存在 `da_agent_topic`、`da_agent_message` 与 `da_agent_sdk_record`（`dataagent-backend/core/topic_task_store.py:583-640`、`978-1060`、`3062-3089`）。`da_agent_message.task_id` 允许为 `NULL`，且存在外键 `fk_da_agent_message_task REFERENCES da_agent_task(task_id) ON DELETE CASCADE`（`20260323_000004_magic_task_model.py:111-113`）。
- **认证边界**：`core/accounts/service.py:242-254` 的 `current_user` 仅接受平台登录会话并拒绝 Widget 凭证（`403`）；`api/routes.py:906-910` 的 `_require_agent_profile` 将 `AgentAccessDeniedError` 统一转为 `400`。
- **现有「复制链接」不可分享给他人**：`NL2SqlChatV2.vue:196`、`658-669` 复制带私有 `topic_id` 的 `/chat` 地址，发给其他普通用户 B 无法打开（原设计 `docs/design/2026-11-19-remote-assistant-design.md:121`）。
- **只读展示与历史块水合已就绪**：
  - SDK `packages/agent-conversation/src/core/message.js:154-158,189-277` 的 `buildV2StateFromStoredBlocks` 已支持在 `records` 为空时直接从 `blocks` 还原文本、思考、工具、SQL、图表、已答澄清卡与审批摘要。
  - `<dataagent-conversation>` 的只读模式见 `createNl2SqlAuditTransport`（`nl2sqlTransport.js:301-324`）与 `NL2SqlChatV2.vue:226-253,2264-2267`：不定义 `submitFeedback` 即不展示评分按钮，配合 `disabled` 与 `::part(composer)` / `::part(suggestions)` 隐藏输入区。
- **文件与预览边界**：后端 `core/topic_files.py:161-178` 的 `list_files(topic_id)` 列出工作区全部非隐藏普通文件（已排除 `.claude/` 与软链）；主站前端通过 `deliverableFiles.js`（见 `openspec/specs/conversation/file-deliverables/spec.md:9-18`）在右侧「文件」面板只展示 `uploads/`、`output/` 及助手正文 Markdown 相对链接引用的交付物。SDK `previewKind.js:1-31` 支持 image/html/markdown/csv/xlsx/text 预览，PDF 为下载。
- **Pi 历史续接**：当 topic 无 `da_agent_session_checkpoint` 时，`TaskCoordinator._build_history`（`core/task_coordinator.py:411-428`）直接从 `da_agent_message.content` 构造 `history` 传给 Pi；任务成功终态为 `finished`（`core/task_status.py:16-31`）。

## 使用场景、测试锚点、非目标与规模预估（2026-12-20 确认）

| # | 使用场景（谁 / 频率 / 规模 / 部署） | 测试锚点（入口 → 输入 → 预期结果） |
|---|---|---|
| 1 | **生成与撤销只读快照**：内网/团队普通用户 A（偶发 1–3 次/天，2–30 轮会话），点击 `···` →「分享会话」生成不可变只读快照链接；后续续聊不改动快照；可随时撤销（即使原会话正在运行或已被删除） | `POST /api/v1/nl2sql/topics/{topic_id}/share` → 返回 `share_id`（重复调用幂等返回现存链接）；A 继续聊新消息后 `GET /shares/{share_id}` 内容不变；A 调用 `DELETE /shares/{share_id}` 后再次访问返回 `404` |
| 2 | **任意已登录同事查看快照与下载文件**：同事 B 打开 `/share/{share_id}`（未登录自动跳 `/login?redirect=...` 并回跳），完整查看问答/图表/SQL/工具输出，预览（支持类型）或下载快照工作区文件（A 删原会话后仍可看可下） | 账号 B 访问 `GET /shares/{share_id}` 返回 `200`（Widget 凭证返回 `403`），页面只读无评分/重试/输入框，右侧文件栏复用 `deliverableFiles.js` 展示交付物；`GET /shares/{share_id}/files/{rel_path}` 返回快照文件内容，隐藏路径/目录穿越返回 `404` |
| 3 | **基于快照「接着问」（一键 Fork）**：B 在只读页点击「接着问」，在 B 名下创建独立新会话（标题前缀 `来自分享 ·`，复制脱敏块与快照工作区文件，无 A 的 checkpoint），跳转后在原聊天输入框继续提问，不影响 A 原会话与快照 | B 调用 `POST /shares/{share_id}/fork` → 创建新 `topic_id`（`task_id=NULL` + `fork_blocks_json` + 复制快照文件 + 清空 `feedback` + 已答澄清摘要并入 `content`）→ 经 `conversationLocation({ agent_id, topic_id })` 跳转后发送追问，状态流转 `waiting → running → finished` 且延续澄清口径 |
| 4 | **无智能体权限时的降级边界**：A 分享受限智能体会话给无该智能体权限的 B；B 仍可查看脱敏快照与下载文件，但不能 Fork 续聊 | 无权账号 B 访问 `GET /shares/{share_id}` 返回 `can_fork=false`，前端隐藏「接着问」并提示仅可只读查看；直接调用 `POST /shares/{share_id}/fork` 返回 `403`（原智能体已删返回 `409`） |

- **非目标（Non-goals）**：
  - 不做多人实时共聊、部分消息勾选、免登录公开访问、Widget 凭证访问
  - 不做原链接刷新/多版本世代（如需更新，取消分享后重新分享即可）
  - 不做独立追问输入框与跨 SDK 的来源分割线（点击「接着问」直接进入主站聊天页提问，标题带 `来自分享 ·` 标识来源）
  - 不做服务端 Markdown 链接解析或单独的文件交付物过滤（与现有聊天页一致：后端按 `list_files` 快照可见工作区，前端复用 `deliverableFiles.js` 过滤侧栏展示）
  - 不做过期时间、密码、访问统计、审计日志、管理后台汇总、PDF 内联预览
  - 不保留单独「复制助手入口」（直接替换原「复制链接」）
- **规模预估**：总计约 **`+500–600` 行**（含定向单测；1 张新表 + 1 个可空列；**零新增依赖、零 SDK 改动、零 Pi 运行时/Coordinator 改动**）。

## 方案

### 1. 交互设计（极简闭环）

1. **分享入口（替换原「复制链接」）**：
   - 顶栏保持 `[ ··· ]  [ 文件 ]` 不变，将 `···` 菜单中原来的「复制链接」直接替换为 **「分享会话」**（仅非只读且已有 `activeTopicId` 的本人会话展示；已有生效分享时即使任务运行中也允许打开弹窗查看链接或撤销，新建分享时若无已完成消息或任务活跃则提示先等待完成）。
   - 弹窗（`TopicShareDialog.vue`）：
     - 未分享：说明「将生成当前时刻的只读快照（含当前对话与工作区文件），系统内已登录同事均可查看与下载；此后继续聊天不会同步」，按钮 **「生成并复制链接」**。
     - 已分享：直接展示链接与创建时间，提供 **「复制链接」** 与 **「取消分享」**（提示「撤销后链接失效，已被他人复制到自己会话中的副本不受影响」）。
   - 链接统一经 `router.resolve({ name: 'SharedTopic', params: { shareId } })` 拼接 `window.location.origin`，兼容非根 `BASE_URL`（如 `/dataagent/`）。
2. **只读查看页 `/share/:shareId`（`SharedTopicView.vue`，需登录）**：
   - 路由不标 `meta.public`，自动复用 `/login?redirect=...` 跳回。
   - **顶栏**：返回「智能问数」按钮 + 标题 + 元信息（`由 {owner_display_name} 分享于 {created_at} · {agent_name} · 只读快照`）+ 右侧操作区：
     - **「接着问」**主按钮（仅 `can_fork === true` 时显示）：点击调用 `POST /shares/{share_id}/fork`，成功后经 `router.push(conversationLocation({ agent_id, topic_id }))` 进入主站聊天页，直接使用原生输入框追问。
     - **「文件」**按钮：展开快照文件侧栏，支持现有 SDK 预览类型（image/html/markdown/csv/xlsx/text）与下载（PDF 仅下载）。
     - **「取消分享」**次按钮（仅 `can_revoke === true` 时显示）：保证 A 即使已删除原会话，仍可在分享页撤销该链接。
   - **正文**：复用 `<dataagent-conversation>`，传非空 `:endpoint="`share:${shareId}`"`、`:transportFactory.prop`、`disabled` 与 `.is-readonly`（CSS parts 隐藏 `composer` 与 `suggestions`）。`createNl2SqlShareTransport` 严格对齐 `createNl2SqlAuditTransport` 形态，**不定义 `submitFeedback` 等可选写方法**。
   - 无权续聊时在顶栏/底部轻提示「你暂无该智能体的使用权限，当前仅支持查看与下载快照」（智能体已删则提示「原智能体已下线，仅支持查看与下载」）；`404` 展示失效空态页。

### 2. 数据模型（1 张新表 + 1 个可空列）

迁移 `20261220_000056_topic_share.py`（`down_revision = "20261215_000055"`）：

1. **新建 `da_agent_topic_share` 表**（不可变快照，单 topic 最多一条生效分享）：
   - `share_id` `VARCHAR(64) PRIMARY KEY`（`shr_` + `secrets.token_urlsafe(16)`）
   - `source_topic_id` `VARCHAR(64) NOT NULL` + **`UNIQUE KEY uq_share_source_topic (source_topic_id)`**（天然防并发重复创建，无需 `revoked_at` / `snapshot_gen`）
   - `owner_user_id` `BIGINT NOT NULL`
   - `owner_display_name` `VARCHAR(128) NOT NULL DEFAULT ''`
   - `agent_id` `VARCHAR(64) NOT NULL`
   - `agent_name` `VARCHAR(128) NOT NULL DEFAULT ''`
   - `title` `VARCHAR(255) NOT NULL DEFAULT ''`
   - `messages_json` `LONGTEXT NOT NULL`（经正白名单脱敏的展示消息数组，存 `blocks` 不存原始 `records`）
   - `files_json` `MEDIUMTEXT NOT NULL`（分享时刻 `list_files(source_topic_id)` 拍下的可见文件元信息清单 JSON）
   - `created_at` `DATETIME NOT NULL`（UTC）
2. **扩展 `da_agent_message` 表**：
   - 新增可空列 `fork_blocks_json` `LONGTEXT NULL`（仅 Fork 克隆的 assistant 消息填写脱敏后的 `blocks` JSON；`task_id = NULL` 满足外键约束且不写假 `da_agent_task` 行）。
3. **不改动 `da_agent_topic`、`da_agent_task`、`da_agent_sdk_record` 与 `da_agent_session_checkpoint`**。

### 3. 脱敏展示块（先投影，再正白名单脱敏）

由于现有 `list_topic_messages` 已经基于匹配 `request_id` 的 `permission_decision` / `question_answer` 记录完成了 `blocks` 投影（`core/topic_task_store.py:314-366`），快照创建时**先投影、再按正白名单序列化 `blocks`**（不保存原始 `records`）：
- **消息外层**：只保留 `sender_type`、`type`、`status`、`content`、`seq_id`、`attachments`、`created_at`、`finished_at`、`blocks`；清空 `feedback`，剥离原 `topic_id`/`task_id`/`message_id`。
- **块级正白名单（`sanitize_blocks_for_share`）**：
  - `text` / `thinking`：仅保留 `type`、`content`。
  - `tool_use`：仅保留 `type`、`name`、`status`、`output`、`is_error`、`approval_status` 等展示安全字段；**对涉及审批/高危操作的工具块清空 `input`**（防止操作参数通过 `tool.started.input` 泄露），保留普通只读查询（SQL/图表/表格/文件输出）的展示结果。
  - `permission_request`：剥离 `payload_preview`、`request_id`、`tool_call_id`、`source` 等内部元数据，仅保留动作标题（`tool_title` / `summary`）与最终决策（`decision`）。
  - `question_request`：剥离 `request_id`，保留 `questions`、`answers`、`answered`。
  - 报错信息仅保留脱敏后的用户可见文案，不保留底层 provider 诊断堆栈。
- **GET 与 Fork 共用同一份 `messages_json`**；前端 SDK 的 `buildV2StateFromStoredBlocks` 直接水合渲染，无需改 SDK。

### 4. 工作区文件快照与简单原子发布

- **文件范围（与现有聊天页保持 100% 一致，零新依赖）**：
  - 后端直接复用 `core/topic_files.py:list_files(source_topic_id)` 拷贝工作区下全部非隐藏普通文件（本身已排除 `.claude/`、隐藏目录/文件与软链），**不引入 Markdown 解析库，不在后端重复维护交付物解析规则**。
  - 前端分享页直接复用现有的 `deliverableFiles.js`（`filterDeliverableFiles(files, extractLinkedWorkspacePaths(messages))`）过滤右侧「文件」侧栏展示，确保 A 在自己聊天页看到的交付物与正文内联链接，B 在分享页也能完全一致地查看与下载。
  - 容量上限：总大小 ≤ `100 MB`、文件数 ≤ `200`，超限返回 `400`。
- **文件快照生命周期（单目录、无世代表）**：
  - 目录：`<runtime_root>/shares/<share_id>/`。
  - **创建**：先分配 `share_id` 并拷贝 `list_files` 文件到目录 → 再 `INSERT INTO da_agent_topic_share`（若命中 `UNIQUE(source_topic_id)` 冲突或任意异常，删除刚拷贝的目录并回查返回已有分享或抛错）。
  - **撤销**：先在事务内 `DELETE FROM da_agent_topic_share WHERE share_id = %s` 提交 → 再删除 `<runtime_root>/shares/<share_id>/` 目录。
  - **下载**：校验 `share_id` 存在且 `rel_path` 在 `files_json` 清单内 → 经目录穿越/隐藏/软链校验后，复用 `api/topic_file_response.py` 的安全响应头返回。

### 5. 后端 API 契约（全部 `Depends(current_user)`）

全部 6 个路由挂在 `/api/v1/nl2sql`，统一依赖 `current_user`（拦截未登录 `401` 与 Widget 凭证 `403`）：

| 方法与路径 | 权限 | 说明与响应 |
|---|---|---|
| `POST /api/v1/nl2sql/topics/{topic_id}/share` | Topic 所有者（非 preview） | 已有生效分享直接幂等返回；否则校验无活跃任务且有已完成消息 → 拷贝交付物 + 写库 → 返回 `TopicShareSummary` |
| `GET /api/v1/nl2sql/topics/{topic_id}/share` | Topic 所有者 | 返回当前分享，无则返回 `{"share": null}` |
| `DELETE /api/v1/nl2sql/shares/{share_id}` | 分享所有者或管理员 | 硬删记录并清理目录，返回 `{"status": "ok"}`；无权 `403`，不存在 `404` |
| `GET /api/v1/nl2sql/shares/{share_id}` | 任意已登录平台用户 | 不存在返回 `404`；返回 `TopicShareDetail`（含 `messages`、`files`、`can_fork`、`cannot_fork_reason`、`can_revoke`）。不因无权访问智能体拒绝快照查看 |
| `GET /api/v1/nl2sql/shares/{share_id}/files/{rel_path:path}` | 任意已登录平台用户 | 校验白名单后从快照目录返回文件，支持 `?download=1` |
| `POST /api/v1/nl2sql/shares/{share_id}/fork` | 任意已登录且有权访问 `share.agent_id` 的用户 | 显式区分智能体不存在（`409`）与无权（`403`）；先分配 `new_topic_id` 拷贝交付物到新工作区，再单连接事务写入新 topic 与克隆消息 → 返回 `TopicDetail` |

### 6. Fork 写入原子性与澄清口径保留（零 Coordinator 改动）

1. 先分配 `new_topic_id`（`_new_id("topic")`）并将 `<runtime_root>/shares/<share_id>/` 文件拷贝到 `<runtime_root>/<new_topic_id>/workspace/`；
2. 在**单条数据库连接事务**内插入：
   - 新 `da_agent_topic`（`user_id = B.id`、标题 `来自分享 · {title}`（截断至列上限）、当前 `build_agent_snapshot(profile)`、`last_message_seq = len(messages)`）；
   - 克隆 `da_agent_message` 行（新 `message_id`、`task_id = NULL`、`feedback = ''`、`status = 'success'`、assistant 行写 `fork_blocks_json`）；
   - 若某轮 assistant 的 `blocks` 中存在已答的 `question_request`，在克隆写入的 `content` 末尾附加紧凑一行 `[澄清确认] {问题}: {用户选择}`（`fork_blocks_json` 保持原样用于界面展示）——这样既有 `TaskCoordinator._build_history` 无需任何改动即可在 B 首轮追问时把澄清选择带给 Pi；
3. 事务提交失败时回滚并调用 `delete_topic_workspace(new_topic_id)` 清理目录；
4. 不复制 `da_agent_session_checkpoint` 与 `approved_tools_json`，确保 B 的后续追问完全在自己的权限与新沙箱下运行。

## 权衡与已知局限

1. **不可变单快照（无原链接刷新）**：极大简化并发、存储与清理逻辑；若 A 想更新分享内容，取消后再分享一次即可（生成新链接）。
2. **存脱敏 `blocks` 而非 `records`**：大幅降低脱敏复杂度且完全兼容 SDK 现有水合逻辑；轻微代价是克隆轮次在前端按单轮渲染，不保留原始多 turn 分组细节。
3. **「接着问」为按钮跳转而非分享页内嵌输入框**：省掉分割线跨 4 层透传、SDK 改动与草稿恢复逻辑，体验与 ChatGPT「Continue this conversation」一致，仅通过标题前缀 `来自分享 ·` 标明来源。
4. **Pi 首轮上下文精度**：不复制 A 的 Pi checkpoint，首轮追问基于问答正文 + 澄清确认摘要 + 复制的工作区文件运行，不含前期原始 tool call JSON 轨迹。
5. **工作区文件全量可见性**：为保持实现最简（零新依赖、与现有聊天页后端接口一致），快照直接拷贝 `list_files` 的可见工作区文件并由前端 `deliverableFiles.js` 过滤侧栏展示；未在侧栏显示的中间脚本仍存于快照目录，团队内网已登录用户理论上可通过直连 API 或 Fork 看到。
