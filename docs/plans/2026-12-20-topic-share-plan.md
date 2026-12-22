# 会话只读快照分享与分叉续聊实施计划

日期：2026-12-20。状态：二轮评审精简定稿。配套设计：[2026-12-20-topic-share-design.md](../design/2026-12-20-topic-share-design.md)。单步交付，后端与前端在一个 PR 内闭环上线，**总改动控制在约 +500–600 行，零新增依赖、零 SDK 改动、零 Pi 运行时/Coordinator 改动**。

## 1. 数据库迁移与共享服务（后端，约 +210 行）

- **改动文件**：
  - 新增迁移 `dataagent-backend/alembic/versions/20261220_000056_topic_share.py`（`down_revision = "20261215_000055"`）：
    - 新建 `da_agent_topic_share` 表（`share_id` PK、`source_topic_id` UNIQUE、`owner_user_id`、`owner_display_name`、`agent_id`、`agent_name`、`title`、`messages_json`、`files_json`、`created_at`）。
    - 在 `da_agent_message` 新增可空列 `fork_blocks_json` `LONGTEXT NULL`。
  - `dataagent-backend/core/topic_workspace.py`：新增 `resolve_share_root(share_id)` 与 `delete_share_root(share_id)`。
  - 新增 `dataagent-backend/core/topic_share.py`：
    - `sanitize_messages_for_share(messages)`：基于已投影的 `blocks` 执行正白名单脱敏（剥离内部 ID、`feedback`、审批类工具 `input`、权限卡 `payload_preview` 与诊断堆栈；保留文本、思考、SQL/图表输出与已答澄清卡）。
    - `create_or_get_share(topic_id, user)`：幂等返回现存分享；否则校验所有者、无活跃任务且至少有 1 条已完成消息 → 直接复用 `topic_files.list_files(topic_id)` 校验容量上限（≤ 100 MB、≤ 200 文件）并拷贝可见工作区文件到 `<runtime_root>/shares/<share_id>/` → 插入 `da_agent_topic_share`（唯一键冲突或异常时清理目录）。
    - `get_active_share_for_topic(topic_id, user)`、`get_share_detail(share_id, user)`（独立解析智能体存在与权限，计算 `can_fork`、`cannot_fork_reason`、`can_revoke`）、`revoke_share(share_id, user)`（硬删记录提交后再删目录，允许原会话运行中撤销）。
    - `resolve_share_file(share_id, rel_path)`：校验记录存在且 `rel_path` 在 `files_json` 清单内，做目录穿越/隐藏/软链防护。
    - `fork_share(share_id, user)`：独立校验智能体存在（`409`）与 `require_agent_access`（`403`）；先分配 `new_topic_id` 拷贝快照工作区文件到新工作区，再在**单连接事务**内插入新 `da_agent_topic`（标题前缀 `来自分享 ·`）与克隆 `da_agent_message`（`task_id=NULL`、`fork_blocks_json`、`feedback=''`；有已答澄清卡时把紧凑摘要拼入 `content` 供既有 `_build_history` 使用）；异常回滚并清理新工作区。
  - `dataagent-backend/core/topic_task_store.py`：仅在 `list_topic_messages` / `list_topic_messages_page` / `_normalize_message_row` 读出 `fork_blocks_json`；当 assistant 消息 `task_id IS NULL` 且 `fork_blocks_json` 非空时直接将其作为 `blocks` 返回（`records = []`）。

## 2. 后端 Schema、路由与文件响应（约 +85 行）

- **改动文件**：
  - `dataagent-backend/models/schemas.py`：新增 `TopicShareSummary`、`TopicShareLookupResponse`、`TopicShareDetail`（含 `can_fork`、`cannot_fork_reason`、`can_revoke`）。不修改 `TopicSummary` 与 `TopicDetail`。
  - `dataagent-backend/api/topic_file_response.py`：抽出 `file_response_for_path(path, *, download)` 供私有与快照文件共用统一安全响应头（`X-Content-Type-Options: nosniff`、`Cache-Control: private, no-store`）。
  - `dataagent-backend/api/routes.py`：注册 6 个路由（`POST/GET /topics/{topic_id}/share`、`DELETE/GET /shares/{share_id}`、`GET /shares/{share_id}/files/{rel_path:path}`、`POST /shares/{share_id}/fork`），**全部使用 `Depends(current_user)`**。

## 3. 前端分享弹窗与 `/share/:shareId` 页面（约 +160 行，零 SDK 改动）

- **改动文件**：
  - `dataagent-frontend/src/api/nl2sql.js`：新增 `shareApi`（`getTopicShare`、`createTopicShare`、`revokeShare`、`getShareDetail`、`forkShare`、`shareFileUrl`、`fetchShareFileBlob`）。
  - `dataagent-frontend/src/views/intelligence/nl2sqlTransport.js`：新增 `createNl2SqlShareTransport(shareApi, shareDetail)`，完全对齐 `createNl2SqlAuditTransport`（不定义 `submitFeedback` 等可选写方法，`loadConversation` 返回 `{ messages, run: null }`，`fileUrl`/`readFile` 指向快照文件接口）。
  - 新增 `dataagent-frontend/src/views/intelligence/TopicShareDialog.vue`：极简分享弹窗，经 `router.resolve({ name: 'SharedTopic', params: { shareId } })` 生成完整链接，支持生成并复制、复制现存链接、取消分享。
  - `dataagent-frontend/src/views/intelligence/NL2SqlChatV2.vue`：`···` 菜单中将「复制链接」（`command="copy-link"`）替换为「分享会话」（`command="share-topic"`），移除原 `copy-link` 分支，接入 `TopicShareDialog.vue`。
  - 新增 `dataagent-frontend/src/views/intelligence/SharedTopicView.vue`：
    - 顶栏：返回按钮、标题、分享元信息、**「接着问」**主按钮（`can_fork` 时展示，点击 Fork 并经 `router.push(conversationLocation({ agent_id, topic_id }))` 跳转）、**「文件」**开关、**「取消分享」**次按钮（`can_revoke` 时展示）。
    - 主体：复用 `<dataagent-conversation>`（非空 `:endpoint="`share:${shareId}`"`、`:transportFactory.prop`、`disabled`、`.is-readonly` 隐藏 composer/suggestions）与只读文件侧栏 + 预览弹窗（复用 `deliverableFiles.js` 过滤侧栏交付物展示；image/html/markdown/csv/xlsx/text 可预览，PDF 仅下载）。
    - 无权续聊显示只读原因提示；`404` 显示失效空态页。
  - `dataagent-frontend/src/router/index.js`：新增 `/share/:shareId`（`name: 'SharedTopic'`，需登录）。
  - `dataagent-frontend/src/demo/mockServer.js`：补齐最小 share mock 路由。

## 4. 聚焦测试（约 +110 行）

- **后端 `dataagent-backend/tests/test_topic_share.py`**：
  - UC1：幂等创建、并发唯一键、原会话追加/删除后快照与文件不变、运行中撤销与删除原会话后撤销返回 `404` 且清理目录。
  - 脱敏与文件安全：含 `run.started`（`topic_id`）、审批工具 `input`、权限卡 `payload_preview` 与已答澄清卡的 fixture 经快照后内部字段不泄露、已答澄清保留；隐藏路径（`.claude/`）、软链与目录穿越被排除与拦截；容量超限返回 `400`。
  - UC2/UC4：`TestClient` 验证未登录 `401`、**Widget 凭证访问详情/文件返回 `403`**、A/B 跨账号读取与下载、无智能体权限返回 `can_fork=false` 且 `/fork` 返回 `403`、智能体已删返回 `409`。
  - UC3：Fork 校验（含真实迁移后 MySQL 验证 `fk_da_agent_message_task` 无冲突、`task_id IS NULL` + `fork_blocks_json` 重载还原块、已答澄清拼入 `content`、拷贝失败回滚清理、无假 `da_agent_task`、清空 `feedback`）。
- **前端单测与构建**：
  - 更新 `NL2SqlChatV2.spec.js`（`copy-link` → `share-topic`）。
  - 新增 `TopicShareDialog.spec.js` 与 `SharedTopicView.spec.js`（针对真实 `<dataagent-conversation>` 自定义元素验证无评分/无重试/隐藏 composer、`router.resolve` 链接生成、「接着问」经 `conversationLocation({ agent_id, topic_id })` 跳转、`can_revoke` 撤销、`can_fork=false` 提示与 404 态）。
  - `. "$HOME/.nvm/nvm.sh" && nvm use` 后跑定向 `vitest`、全量 `npm test` 与 `npm run build`。

## 5. 本地全链路冒烟验证（按 `AGENTS.md`）

- 环境：本地 Docker MySQL（`127.0.0.1:3326`，库 `dataagent`）、Redis（`127.0.0.1:6379`）、`dataagent-backend/.venv-py313`、编译后的 `dataagent-runtime-pi`、`oda-sandbox:latest`、前端 dev server。
- 冒烟路径（账号 A 与普通用户 B）：
  1. A 对已完成会话（含图表/SQL、交付物文件、以及一轮已答澄清卡）点 `···` →「分享会话」生成并复制链接，随后 A 在原会话追加新消息。
  2. B 未登录打开 `/share/{share_id}` → 跳转 `/login?redirect=...` → 登录后跳回，核对仅显示快照消息、无评分/输入框、文件侧栏按 `deliverableFiles.js` 正常展示并可预览/下载交付物。
  3. B 点击「接着问」→ 跳转到 `/chat?agent_id=...&topic_id=...`（标题含 `来自分享 ·`），发送依赖前述澄清口径的追问，核对 `/api/v1/nl2sql/tasks/{task_id}` 状态流转 `waiting → running → finished`、SSE 流式输出、最终消息持久化且延续口径，刷新后克隆块完整保留；A 原会话与原快照无变化。
  4. A 在分享页或原会话弹窗点「取消分享」→ B 刷新 `/share/{share_id}` 见失效页，而 B 已 Fork 的会话仍可正常续聊。
  5. 受限智能体场景：无权限账号 B 打开分享链接可看可下，不显示「接着问」，直接调 `/fork` 返回 `403`。
- 冒烟完成后清理临时会话、分享与工作区目录。

## 6. 发布与回退

- **发布**：CI 全绿合入 PR → `scripts/backup-db.sh` → `alembic upgrade head`（`20261220_000056_topic_share.py`）→ 滚动更新后端与前端静态资源。
- **回退**：切回上一版本镜像即可（旧版不读 `da_agent_topic_share` 与 `da_agent_message.fork_blocks_json`，无需回滚迁移）；按需清理 `<runtime_root>/shares/` 目录。
