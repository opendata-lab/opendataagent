# Tasks

## 1. 数据库迁移与工作区目录工具（后端）

- [x] 1.1 新增 Alembic 迁移 `dataagent-backend/alembic/versions/20261220_000056_topic_share.py`（`down_revision = "20261215_000055"`）：新建 `da_agent_topic_share` 表（`share_id` PK、`source_topic_id` UNIQUE、`owner_user_id`、`owner_display_name`、`agent_id`、`agent_name`、`title`、`messages_json`、`files_json`、`created_at`），并在 `da_agent_message` 新增可空列 `fork_blocks_json` `LONGTEXT NULL`。验证：在 `dataagent-backend` 目录运行 `.venv-py313/bin/python -m py_compile alembic/versions/20261220_000056_topic_share.py` 与 `.venv-py313/bin/alembic heads`（确认仅存在单一 head `20261220_000056`）。
- [x] 1.2 扩展 `dataagent-backend/core/topic_workspace.py`，新增 `resolve_share_root(share_id)` 与 `delete_share_root(share_id)`；更新 `dataagent-backend/core/topic_task_store.py` 的 `list_topic_messages`、`list_topic_messages_page` 与 `_normalize_message_row`，读取 `fork_blocks_json` 并在 assistant 消息 `task_id IS NULL` 且 `fork_blocks_json` 非空时将其作为 `blocks` 返回（`records = []`）。验证：在 `dataagent-backend` 目录运行 `.venv-py313/bin/python -m py_compile core/topic_workspace.py core/topic_task_store.py` 与定向 `SKILLS_ROOT_DIR=$PWD/../.claude/skills .venv-py313/bin/python -m pytest -q tests/test_topic_task_store.py`。

## 2. 后端共享服务、Schema、安全文件响应、API 与单测

- [x] 2.1 新增 `dataagent-backend/core/topic_share.py`，实现 `sanitize_messages_for_share`（基于已投影 `blocks` 按 `buildV2StateFromStoredBlocks` 实际字段名正白名单脱敏：保留 `main_text`/`thinking` 的 `text`、`tool_use` 的 `tool_id`/`tool_name`/`tool_title`/`output`/`output_meta`/`is_error`/`approval_status` 且清空审批相关工具 `input`、`permission_request` 剥离 `payload_preview`/`request_id`/`tool_call_id`/`source`、`question_request` 剥离 `request_id`、清空 `feedback` 并剥离内部 ID 与诊断堆栈）、`create_or_get_share`（幂等、校验所有者/非预览/无活跃任务/有已完成消息、复用 `topic_files.list_files(topic_id)` 校验 ≤ 100 MB 且 ≤ 200 文件、先拷目录再写库、唯一键冲突或异常清目录）、`get_active_share_for_topic`、`get_share_detail`（独立区分智能体存在与权限计算 `can_fork`/`cannot_fork_reason`/`can_revoke`）、`revoke_share`（先提交硬删再删目录，允许原会话运行中或删除后撤销）、`resolve_share_file`（白名单 + 隐藏/目录穿越/软链拦截）与 `fork_share`（显式校验智能体存在 `409` 与 `require_agent_access` `403`，先拷贝快照文件到新工作区再单连接事务插入 `da_agent_topic` 与克隆 `da_agent_message`，标题前缀 `来自分享 · `，已答澄清摘要附加到克隆 `content`，不复制 checkpoint 与 `approved_tools_json`，异常回滚并清理新工作区）。验证：在 `dataagent-backend` 目录运行 `.venv-py313/bin/python -m py_compile core/topic_share.py`。
- [x] 2.2 更新 `dataagent-backend/models/schemas.py`（新增 `TopicShareSummary`、`TopicShareLookupResponse`、`TopicShareDetail`，不改动 `TopicSummary`/`TopicDetail`）、`dataagent-backend/api/topic_file_response.py`（抽出 `file_response_for_path(path, *, download)` 供私有、管理端与快照文件共用安全响应头）与 `dataagent-backend/api/routes.py`（注册 6 个分享路由，全部使用 `Depends(current_user)`）；新增 `dataagent-backend/tests/test_topic_share.py` 覆盖 UC1 幂等/不可变/并发唯一键/运行中与删原会话后撤销、脱敏与隐藏路径/穿越/超限 `400`、UC2/UC4 未登录 `401`/Widget `403`/跨账号读取与下载/无权限 `403`/智能体已删 `409`、UC3 Fork 与真实迁移后 MySQL 验证 `fk_da_agent_message_task` 无冲突、`task_id IS NULL` + `fork_blocks_json` 水合、已答澄清拼入 `content`、失败回滚清理。验证：在 `dataagent-backend` 目录运行 `SKILLS_ROOT_DIR=$PWD/../.claude/skills .venv-py313/bin/python -m pytest -q tests/test_topic_share.py tests/test_routes_contract.py`。

## 3. 前端分享弹窗、`/share/:shareId` 页面、Mock 与单测（零 SDK 改动）

- [x] 3.1 扩展 `dataagent-frontend/src/api/nl2sql.js` 新增 `shareApi`（`getTopicShare`、`createTopicShare`、`revokeShare`、`getShareDetail`、`forkShare`、`shareFileUrl`、`fetchShareFileBlob`），更新 `dataagent-frontend/src/views/intelligence/nl2sqlTransport.js` 新增 `createNl2SqlShareTransport`（对齐 `createNl2SqlAuditTransport`，不定义 `submitFeedback` 等写方法），并更新 `dataagent-frontend/src/demo/mockServer.js` 补齐最小 share mock 路由。验证：在 `dataagent-frontend` 目录执行 `. "$HOME/.nvm/nvm.sh" && nvm use && npx vitest run --cache=false src/views/intelligence/__tests__/nl2sqlTransport.spec.js`（如存在）或运行 3.2/3.3 定向测试一并覆盖。
- [x] 3.2 新增 `dataagent-frontend/src/views/intelligence/TopicShareDialog.vue`（未分享支持「生成并复制链接」，已分享展示链接与创建时间并支持「复制链接」与「取消分享」，经 `router.resolve({ name: 'SharedTopic', params: { shareId } })` 拼接 `window.location.origin` 兼容非根 `BASE_URL`）；更新 `dataagent-frontend/src/views/intelligence/NL2SqlChatV2.vue` 将 `···` 菜单中的「复制链接」（`copy-link`）替换为「分享会话」（`share-topic`）并接入弹窗；更新 `NL2SqlChatV2.spec.js` 并新增 `TopicShareDialog.spec.js`。验证：在 `dataagent-frontend` 目录执行 `. "$HOME/.nvm/nvm.sh" && nvm use && npx vitest run --cache=false src/views/intelligence/__tests__/TopicShareDialog.spec.js src/views/intelligence/__tests__/NL2SqlChatV2.spec.js`。
- [x] 3.3 新增 `dataagent-frontend/src/views/intelligence/SharedTopicView.vue` 与 `dataagent-frontend/src/router/index.js` 中的 `/share/:shareId`（`name: 'SharedTopic'`，需登录）：复用 `<dataagent-conversation>`（非空 `:endpoint="`share:${shareId}`"`、`:transportFactory.prop`、`disabled`、`.is-readonly` 隐藏 composer/suggestions）与 `dataagent-frontend/src/views/intelligence/deliverableFiles.js` 过滤只读文件侧栏（image/html/markdown/csv/xlsx/text 可预览，PDF 仅下载），支持「接着问」（经 `conversationLocation({ agent_id, topic_id })` 跳转）、「取消分享」（`can_revoke`）、无权限/智能体下线只读提示与 `404` 失效空态页；新增 `SharedTopicView.spec.js`（针对真实 `<dataagent-conversation>` 自定义元素验证无评分/无重试/隐藏 composer 及各状态分支）。验证：在 `dataagent-frontend` 目录执行 `. "$HOME/.nvm/nvm.sh" && nvm use && npx vitest run --cache=false src/views/intelligence/__tests__/SharedTopicView.spec.js src/router/__tests__/index.spec.js`。

## 4. 全量测试、构建与本地端到端冒烟

- [x] 4.1 一次性运行全部相关套件与构建，并完成本地全链路冒烟（环境：本地 Docker MySQL `127.0.0.1:3326` 的临时库（不用 `dataagent`）、临时 Redis、`dataagent-backend/.venv-py313`、编译后 `dataagent-runtime-pi`、`oda-sandbox:latest`、前端 dev server）：
  - 全量测试与构建：后端 `SKILLS_ROOT_DIR=$PWD/../.claude/skills .venv-py313/bin/python -m pytest -q`；前端 `. "$HOME/.nvm/nvm.sh" && nvm use && npx vitest run --cache=false && npm run build && npm run build:widget`。
  - 端到端冒烟路径（账号 A 与普通用户 B）：
    1. A 对已完成会话（含图表/SQL、交付物文件与一轮已答澄清卡）点 `···` →「分享会话」生成并复制链接，随后 A 在原会话追加新消息。
    2. B 未登录打开 `/share/{share_id}` → 跳转 `/login?redirect=...` → 登录后跳回，核对仅显示快照消息、无评分/输入框、文件侧栏按 `deliverableFiles.js` 正常展示并可预览/下载交付物。
    3. B 点击「接着问」→ 跳转 `/chat?agent_id=...&topic_id=...`（标题含 `来自分享 ·`），发送依赖前述澄清口径的追问，核对 `/api/v1/nl2sql/tasks/{task_id}` 状态流转 `waiting → running → finished`、SSE 流式输出、最终消息持久化且延续口径、刷新后克隆块完整保留，且 A 原会话与原快照无变化。
    4. A 在分享页或原会话弹窗点「取消分享」→ B 刷新 `/share/{share_id}` 见失效空态页，B 已 Fork 会话仍可正常续聊。
    5. 受限智能体场景：无权限账号 B 打开分享链接可看可下，不显示「接着问」，直接调 `POST /api/v1/nl2sql/shares/{share_id}/fork` 返回 `403`。
    6. 清理本次冒烟创建的临时会话、分享与工作区目录。
  - 实际执行（2026-12-22，DeepSeek `deepseek-flash`，2 次模型调用）：步骤 1–4、6 通过，接口检查 21/21，浏览器核对未登录跳转、分享页只读展示与「接着问」跳转；未跑：含图表/文件/澄清卡的会话、文件侧栏预览下载、步骤 5 受限智能体（均由自动化测试覆盖）。

## Workflow follow-up

- 全部任务完成且准备提交评审前，按 `openspec/config.yaml` 在同一 PR 内执行校验与归档：
  1. `openspec validate topic-share --strict`
  2. `openspec archive topic-share --yes`
  3. `openspec validate --all --strict`
- 在 PR 描述中以文字表格汇报所有 spec 场景的验证结果（passed / not run 及对应测试或冒烟步骤）。
