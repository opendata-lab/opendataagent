# Proposal

## Why

当前主对话页顶栏 `···` 菜单中的「复制链接」仅复制携带私有 `topic_id` 的 `/chat` 地址，普通用户将其发给同事后对方因会话归属隔离无法打开，团队内无法复用已完成的分析问答与工作区产物，也无法在同事的分析结果上直接分叉继续提问。本次引入「会话只读快照分享与分叉续聊」能力，让已登录同事能够安全查看脱敏后的对话快照与交付物文件，并在有对应智能体权限时一键复制为自己名下的独立会话继续提问。

## Use Cases

适用部署：内网/团队部署，已登录平台用户之间分享日常分析会话（单会话约 2–30 轮问答与若干工作区文件）。

- **U1 生成与撤销只读快照**：内网/团队普通用户 A（偶发 1–3 次/天，2–30 轮会话）在本人非只读会话中点击顶栏 `···` →「分享会话」，生成不可变只读快照链接；重复分享幂等返回现存链接；A 后续在原会话继续对话不改动已生成的快照；A 可随时撤销分享（即使原会话正在运行或已被删除），撤销后原链接失效。
- **U2 任意已登录同事查看快照与下载文件**：已登录同事 B 打开 `/share/{share_id}`（未登录自动跳转 `/login?redirect=...` 并在登录后回跳），以只读方式完整查看脱敏后的问答、思考、工具输出、SQL、图表与已答澄清摘要，在右侧「文件」面板预览（支持类型）或下载快照工作区文件；即使 A 后续删除原会话，快照与文件仍可查看和下载。Widget 凭证与未登录请求不得访问。
- **U3 基于快照「接着问」（一键 Fork）**：同事 B 在有该智能体使用权限的前提下，点击只读分享页顶栏「接着问」，在 B 名下创建独立新会话（标题前缀 `来自分享 ·`，复制脱敏展示块与快照工作区文件，不复制 A 的 checkpoint 与工具白名单，保留已答澄清口径），自动跳转至主对话页后使用原生输入框继续提问，不影响 A 的原会话与原快照。
- **U4 无智能体权限或原智能体下线时的降级边界**：用户 A 将受限智能体的会话分享给无该智能体权限的同事 B（或原智能体后续被删除）；B 仍可正常查看脱敏快照与下载文件，但页面不展示「接着问」并提示仅支持只读查看；直接调用 Fork 接口时分别返回 `403`（无权限）或 `409`（智能体不存在）。

## Non-Goals

- 不做多人实时共聊、部分消息勾选、免登录公开访问、Widget 凭证访问。
- 不做原链接刷新或多版本世代（如需更新快照内容，撤销分享后重新生成新链接即可）。
- 不做分享页内嵌追问输入框，不做跨 SDK 的来源分割线（点击「接着问」直接进入主对话页续聊，通过标题前缀 `来自分享 ·` 标明来源）。
- 不做服务端 Markdown 链接解析或后端重复维护交付物过滤规则（与现有主对话页一致：后端按 `topic_files.list_files(topic_id)` 快照可见工作区文件，前端分享页复用 `deliverableFiles.js` 过滤右侧文件侧栏展示）。
- 不做过期时间、访问密码、访问统计、审计日志、管理后台分享汇总、PDF 内联预览。
- 不保留单独的「复制助手入口」（直接以「分享会话」替换原 `···` 菜单中的「复制链接」）。

## Size Estimate

- 总计约 **+500–600 行**（含定向单测；1 张新表 + 1 个可空列；**零新增第三方依赖、零 SDK 改动、零 Pi 运行时/Coordinator 改动**）：
  - 后端：约 +295 行（迁移、共享服务、store 读取 `fork_blocks_json`、Schema、文件响应头复用与 6 个 API 路由）。
  - 前端：约 +160 行（API 封装、只读 share transport、分享弹窗、`/share/:shareId` 页面、路由与 demo mock）。
  - 测试：约 +110 行（后端 `test_topic_share.py` 与前端 `NL2SqlChatV2.spec.js` / `TopicShareDialog.spec.js` / `SharedTopicView.spec.js`）。

## What Changes

- **后端数据模型与迁移（`20261220_000056_topic_share.py`）**：
  - 新建 `da_agent_topic_share` 表（单会话唯一 `UNIQUE(source_topic_id)` 不可变快照，存脱敏消息块 `messages_json` 与可见文件清单 `files_json`）。
  - `da_agent_message` 新增可空列 `fork_blocks_json`（仅 Fork 克隆的 assistant 消息写入，配合 `task_id = NULL` 满足既有外键约束且不写假任务行）。
- **后端共享服务与 6 个 API 路由（全部 `Depends(current_user)`）**：
  - `POST /api/v1/nl2sql/topics/{topic_id}/share`（幂等创建不可变快照并拷贝可见工作区文件，校验容量上限 ≤ 100 MB、≤ 200 文件）与 `GET /api/v1/nl2sql/topics/{topic_id}/share`。
  - `DELETE /api/v1/nl2sql/shares/{share_id}`（所有者或管理员硬删记录并清理快照目录，允许原会话运行中或已删除后撤销）。
  - `GET /api/v1/nl2sql/shares/{share_id}`（任意已登录平台用户可读，返回脱敏消息、文件清单、`can_fork`、`cannot_fork_reason`、`can_revoke`）与 `GET /api/v1/nl2sql/shares/{share_id}/files/{rel_path:path}`（白名单与路径安全校验后复用安全响应头返回）。
  - `POST /api/v1/nl2sql/shares/{share_id}/fork`（校验智能体存在 `409` 与访问权限 `403`，拷贝工作区文件并在单连接事务内创建独立会话与克隆消息，将已答澄清摘要附加到克隆 `content` 以供既有 `_build_history` 续接）。
  - `TopicTaskStore` 读取 `fork_blocks_json` 作为 `task_id IS NULL` 克隆助手消息的 `blocks` 返回。
- **前端分享入口与只读查看页（零 SDK 改动）**：
  - 主对话页 `···` 菜单中将「复制链接」（`copy-link`）替换为「分享会话」（`share-topic`），接入 `TopicShareDialog.vue`。
  - 新增需登录路由 `/share/:shareId` 与 `SharedTopicView.vue`，复用 `<dataagent-conversation>` 只读模式、`createNl2SqlShareTransport` 与 `deliverableFiles.js`，提供「接着问」「文件」「取消分享」与只读提示 / 失效空态页。

## Capabilities

### New Capabilities
- `conversation/topic-share`: 会话不可变只读快照的生成与撤销、展示块脱敏、工作区文件快照与安全下载、已登录同事跨账号只读查看、无权限/智能体下线降级边界，以及基于快照的一键 Fork 续聊。

### Modified Capabilities
- （无现有 spec 需求变更）

## Impact

- 后端：`dataagent-backend/alembic/versions/20261220_000056_topic_share.py`、`dataagent-backend/core/topic_workspace.py`、`dataagent-backend/core/topic_share.py`、`dataagent-backend/core/topic_task_store.py`、`dataagent-backend/models/schemas.py`、`dataagent-backend/api/topic_file_response.py`、`dataagent-backend/api/routes.py`、`dataagent-backend/tests/test_topic_share.py`。
- 前端：`dataagent-frontend/src/api/nl2sql.js`、`dataagent-frontend/src/views/intelligence/nl2sqlTransport.js`、`dataagent-frontend/src/views/intelligence/TopicShareDialog.vue`、`dataagent-frontend/src/views/intelligence/NL2SqlChatV2.vue`、`dataagent-frontend/src/views/intelligence/SharedTopicView.vue`、`dataagent-frontend/src/router/index.js`、`dataagent-frontend/src/demo/mockServer.js` 及对应 Vitest 单测。
- SDK（`dataagent-frontend/packages/agent-conversation`）与 Runtime（`dataagent-runtime-pi`、`TaskCoordinator`）：无改动。
- 依赖：无新增依赖。
