# Design

## Context

动机、4 个使用场景与非目标见 `proposal.md`，外部行为契约见 `specs/conversation/topic-share/spec.md`。以下是直接约束实现方案的现有代码事实：

- **外键约束**：`da_agent_message.task_id` 可空，且挂有外键 `fk_da_agent_message_task REFERENCES da_agent_task(task_id) ON DELETE CASCADE`（`dataagent-backend/alembic/versions/20260323_000004_magic_task_model.py:111-113`），因此 Fork 克隆消息不能写入伪造 `fork_*` 任务 ID。
- **认证与智能体权限边界**：`core/accounts/service.py:242-254` 的 `current_user` 仅接受平台登录会话并对 Widget 凭证返回 `403`；`api/routes.py:906-910` 的 `_require_agent_profile` 将 `AgentAccessDeniedError` 统一转为 `400`，无法区分 `403` 与 `409`。
- **SDK 历史块水合契约**：`dataagent-frontend/packages/agent-conversation/src/core/message.js:154-277` 的 `buildV2StateFromStoredRecords` 在 `records` 为空时自动回落到 `buildV2StateFromStoredBlocks`，并严格按后端投影字段名解析（`main_text`/`thinking` 读取 `text`、`tool_use` 读取 `tool_id`/`tool_name`/`tool_title`/`input`/`output`/`output_meta`/`is_error`/`approval_status`、`permission_request` 读取 `title`/`summary`/`tool_name`/`tool_title`/`risk_level`/`destructive`/`decision`/`note`/`remember`/`decided_at`、`question_request` 读取 `questions`/`answers`/`answered`/`answered_at`）。
- **SDK 只读模式**：参考 `createNl2SqlAuditTransport`（`dataagent-frontend/src/views/intelligence/nl2sqlTransport.js:301-324`）与 `NL2SqlChatV2.vue:237-246,2264-2265`，不定义 `submitFeedback` 即不渲染评分按钮，配合非空 `endpoint`、`disabled` 与 `.is-readonly::part(composer)` / `::part(suggestions)` 隐藏输入与推荐区。
- **文件范围与预览**：后端 `core/topic_files.py:161-178` 的 `list_files(topic_id)` 列出工作区全部非隐藏普通文件（已排除 `.claude/` 与软链）；前端 `dataagent-frontend/src/views/intelligence/deliverableFiles.js` 提供 `extractLinkedWorkspacePaths` 与 `filterDeliverableFiles`；SDK `previewKind.js` 支持 image/html/markdown/csv/xlsx/text 预览，PDF 仅下载。
- **Pi 历史续接**：当 topic 无 `da_agent_session_checkpoint` 时，`TaskCoordinator._build_history`（`core/task_coordinator.py:413-430`）直接读取 `da_agent_message.content` 构造历史消息传给 Pi；任务成功终态为 `finished`（`core/task_status.py:23-27`）。
- **迁移链起点**：当前 Alembic head 为 `20261215_000055`（`20261215_000055_topic_daily_digest_key.py`）。

## Goals / Non-Goals

**Goals:**
- 在单个 PR 内交付后端迁移、分享/Fork 服务、6 个 API、前端弹窗与 `/share/:shareId` 只读页，总规模控制在约 `+500–600` 行。
- 保持零 SDK 改动、零 Pi 运行时改动、零 `TaskCoordinator` 改动、零新增第三方依赖。
- 保证快照不可变性、展示块正白名单脱敏以及 DB 与文件系统操作的清理一致性。

**Non-Goals:**
- 不修改 `da_agent_topic`、`da_agent_task`、`da_agent_sdk_record` 与 `da_agent_session_checkpoint` 表结构。
- 不修改 `TopicSummary` 与 `TopicDetail` 既有响应模型。
- 不为旧「复制链接」保留过渡分支或兼容开关。

## Decisions

### 1. 不可变单快照与硬删除（无 `refresh` / `snapshot_gen` / `revoked_at`）
- **决策**：新建 `da_agent_topic_share` 表，以 `share_id VARCHAR(64) PRIMARY KEY`（`shr_` + `secrets.token_urlsafe(16)`）和 `UNIQUE KEY uq_share_source_topic (source_topic_id)` 约束单会话至多一条生效分享；快照文件存放于单一不可变目录 `<runtime_root>/shares/<share_id>/`（在 `core/topic_workspace.py` 新增 `resolve_share_root` / `delete_share_root`）。
- **原子发布与清理顺序**：
  - 创建：先分配 `share_id` 并拷贝文件到快照目录 → 再执行 `INSERT INTO da_agent_topic_share`；若命中 `UNIQUE(source_topic_id)` 并发冲突或任意异常，立即删除刚拷贝的目录并回查返回已有分享或抛出错误。
  - 撤销：先在事务内 `DELETE FROM da_agent_topic_share WHERE share_id = %s` 提交 → 再删除 `<runtime_root>/shares/<share_id>/` 目录。
- **备选方案与取舍**：曾考虑支持原链接刷新（`snapshot_gen` 世代目录 + 软删 `revoked_at`）。因内网偶发分享场景下「撤销后重新分享」已完全满足更新诉求，采用不可变单快照 + 硬删除消除了多世代并发清理、目录垃圾回收与状态字段冗余。

### 2. 先投影、再按正白名单脱敏保存 `blocks`（而非保存原始 `records`）
- **决策**：
  - 快照表 `messages_json` 与 `da_agent_message.fork_blocks_json`（可空 `LONGTEXT NULL`）统一保存经正白名单脱敏的展示 `blocks`，不保存原始 `records`。
  - 创建快照时直接读取 `list_topic_messages` 已投影完成的 `blocks`（已完成 `permission_decision` / `question_answer` 与 `request_id` 合并），再通过 `sanitize_messages_for_share` 按正白名单过滤字段，严格对齐 `buildV2StateFromStoredBlocks`（`dataagent-frontend/packages/agent-conversation/src/core/message.js:212-267`）期望的字段形态：
    - `main_text` / `thinking`：仅保留 `type`、`text`。
    - `tool_use`：保留 `type`、`tool_id`、`tool_name`、`tool_title`、`output`、`output_meta`、`is_error`、`approval_status` 等展示安全字段；**对涉及审批/高危操作的工具块清空 `input`**（防止审批参数经 `tool.started.input` 泄露），保留普通只读查询（SQL/图表/表格/文件）的展示结果。
    - `permission_request`：剥离 `payload_preview`、`request_id`、`tool_call_id`、`source`，仅保留动作标题与决策字段（`type`、`title`、`tool_title`、`summary`、`tool_name`、`risk_level`、`destructive`、`decision`、`note`、`remember`、`decided_at`）。
    - `question_request`：剥离 `request_id`，保留 `type`、`questions`、`answers`、`answered`、`answered_at`。
    - 消息外层仅保留 `sender_type`、`type`、`status`、`content`、`seq_id`、`attachments`、`created_at`、`finished_at`、`blocks` 与脱敏后的用户可见错误文案，清空 `feedback`，剥离 `topic_id`/`task_id`/`message_id`。
  - `TopicTaskStore` 仅在 `list_topic_messages` / `list_topic_messages_page` / `_normalize_message_row` 读出 `fork_blocks_json`；当 assistant 消息满足 `task_id IS NULL` 且 `fork_blocks_json` 非空时，直接输出为 `blocks` 且 `records = []`。
- **备选方案与取舍**：曾考虑克隆并脱敏原始 `da_agent_sdk_record`（存 `fork_records_json`）。因原始事件含 `run.started`、`tool.started.input`、`permission_request.payload_preview` 与 `request_id` 关联，脱敏复杂度高且容易漏字段；改存脱敏 `blocks` 与 SDK 现有 `buildV2StateFromStoredBlocks` 零改造对接，同时以 `task_id = NULL` 满足 `fk_da_agent_message_task` 外键约束，避免构造假 `da_agent_task` 行。

### 3. 「接着问」按钮跳转主对话页（而非分享页内嵌输入框与分割线）
- **决策**：
  - `/share/:shareId`（`SharedTopicView.vue`）为纯只读页，复用 `<dataagent-conversation>`（非空 `:endpoint="`share:${shareId}`"`、`disabled`、`.is-readonly` 隐藏 composer/suggestions、`createNl2SqlShareTransport` 省略 `submitFeedback` 等写方法）。
  - 顶栏提供「接着问」主按钮（`can_fork` 为真时显示），点击调用 `POST /shares/{share_id}/fork` 后经 `router.push(conversationLocation({ agent_id, topic_id }))` 跳转主对话页使用原生输入框续聊，通过新会话标题前缀 `来自分享 · ` 标明来源。
  - 分享链接统一通过 `router.resolve({ name: 'SharedTopic', params: { shareId } })` 拼接 `window.location.origin`，兼容 `/dataagent/` 等非根 `BASE_URL`。
- **备选方案与取舍**：曾考虑在分享页底部内嵌追问输入框，并在主对话页增加跨 Schema/Store/Transport/SDK 4 层透传的「以上来自分享」分割线。改为单按钮跳转 + 标题前缀后，体验与主流对话产品一致，且彻底免除了 SDK 改动、草稿恢复与 `da_agent_topic` 表扩展。

### 4. Fork 写入原子性、权限区分与零 Coordinator 改动的澄清口径保留
- **决策**：
  - `get_share_detail` 与 `fork_share` 均不走把 `AgentAccessDeniedError` 压平为 `400` 的 `_require_agent_profile`，而是显式先查 `get_agent_profile(share.agent_id)`（不存在则 `can_fork=false` / `/fork` 返回 `409`），再调 `require_agent_access(user.id, share.agent_id)`（无权限则 `can_fork=false` / `/fork` 返回 `403`）。
  - Fork 写入顺序：先分配 `new_topic_id`（`_new_id("topic")`）并将 `<runtime_root>/shares/<share_id>/` 拷贝至 `<runtime_root>/<new_topic_id>/workspace/` → 再在**单条数据库连接事务**内插入新 `da_agent_topic`（`user_id = B.id`、`source = "web"`、`website_id = ""`、`is_agent_preview = 0`、标题 `来自分享 · {title}` 截断至 255 字符、当前 `build_agent_snapshot(profile)`、`last_message_seq = len(messages)`）与克隆 `da_agent_message` 行（`task_id = NULL`、`feedback = ''`、`status = 'success'`、assistant 写 `fork_blocks_json`）→ 任一步异常即回滚并调用 `delete_topic_workspace(new_topic_id)` 清理目录。
  - 不复制 `da_agent_session_checkpoint` 与 `approved_tools_json`，确保 B 的后续追问在自身权限与全新沙箱下运行。
  - 若某轮克隆 assistant 的 `blocks` 中存在已答的 `question_request`，在克隆写入的 `da_agent_message.content` 末尾附加紧凑一行 `[澄清确认] {问题}: {用户选择}`（`fork_blocks_json` 保持原样供界面展示）。既有 `TaskCoordinator._build_history` 无需任何修改即可将澄清选择带入 B 的首轮追问上下文。
- **备选方案与取舍**：曾考虑复制 Pi checkpoint 或改动 `TaskCoordinator._build_history` 专门读取克隆块。不复制 checkpoint 可彻底杜绝跨用户沙箱/权限串用；将已答澄清拼入克隆 `content` 实现了零 Coordinator 改动。

### 5. 工作区文件全量快照 + 前端复用 `deliverableFiles.js`（Option A）
- **决策**（用户 2026-12-20 确认）：
  - 后端创建快照时直接复用 `core/topic_files.py:list_files(source_topic_id)` 拷贝工作区下全部非隐藏普通文件（已排除 `.claude/`、隐藏文件/目录与软链），校验总大小 ≤ `100 MB` 且文件数 ≤ `200`，将元信息清单写入 `files_json`。后端不引入 Markdown 解析库，不重复维护交付物过滤规则。
  - 前端 `SharedTopicView.vue` 直接复用 `dataagent-frontend/src/views/intelligence/deliverableFiles.js`（`filterDeliverableFiles(files, extractLinkedWorkspacePaths(messages))`）过滤右侧「文件」面板展示，与主对话页保持完全一致。
  - `api/topic_file_response.py` 抽出共享辅助函数 `file_response_for_path(path, *, download)`，由私有文件、管理端文件与快照文件接口共用统一的 `X-Content-Type-Options: nosniff`、`Cache-Control: private, no-store` 与 inline/attachment 规则。
- **备选方案与取舍**：曾考虑引入 `markdown-it-py` 在后端解析助手正文链接生成服务端交付物白名单。权衡后选择零新增依赖、与主对话页文件接口保持一致的 Option A，降低维护成本。

## Risks / Trade-offs

- **[不可变单快照无原链接刷新]** → 若用户 A 续聊后希望更新分享内容，撤销原分享并重新分享即可（生成新链接），已在弹窗文案中明确告知。
- **[存脱敏 `blocks` 而非原始 `records`]** → 克隆轮次在前端通过 `buildV2StateFromStoredBlocks` 渲染为单 turn 视图，不保留原始多 turn 分组细节；对只读查阅与 Fork 续聊影响可忽略，换取脱敏简洁与零 SDK 改动。
- **[不复制 Pi checkpoint 导致首轮上下文略简]** → B 的首轮追问基于问答正文 + 附加的 `[澄清确认]` 摘要 + 复制的工作区文件运行，不含前期原始 tool call JSON 轨迹；可满足分析续聊且避免跨用户状态污染。
- **[工作区文件全量可见性]** → 按 Option A 后端快照 `list_files` 全部非隐藏普通文件、前端仅在侧栏展示交付物；未在侧栏列出的中间脚本仍存在于快照目录中，内网已登录同事理论上可通过文件清单直连或 Fork 工作区看到，符合内网团队互信场景的权衡。
- **[撤销分享时目录删除失败]** → 先提交数据库硬删除再删目录，确保分享链接立即失效；目录删除异常记录日志，不影响撤销结果与访问阻断。

## Migration Plan

1. 合并 CI 全绿的 PR 后，先执行 `scripts/backup-db.sh` 备份数据库。
2. 在后端环境执行 `alembic upgrade head` 应用 `20261220_000056_topic_share.py`（接 `20261215_000055`，纯增量建表与加可空列）。
3. 滚动更新后端与前端构建产物。
4. **回退**：直接切回上一版本前后端镜像即可（旧版不读 `da_agent_topic_share` 与 `da_agent_message.fork_blocks_json`，无需回滚迁移）；按需清理 `<runtime_root>/shares/` 目录。
