# Tasks

## 1. 数据库索引迁移

- [x] 1.1 新增 `dataagent-backend/alembic/versions/20261227_000057_topic_search_fulltext.py`（`down_revision = "20261220_000056"`），幂等创建 `da_agent_topic(title)` 与 `da_agent_message(content)` 的 MySQL 8 `FULLTEXT INDEX ... WITH PARSER ngram` 及 `da_agent_topic(user_id, agent_id, updated_at)` 复合索引；验证：在本地 Docker MySQL 上运行 `cd dataagent-backend && .venv-py313/bin/alembic upgrade head` 并检查 `SHOW INDEX FROM da_agent_topic` 与 `SHOW INDEX FROM da_agent_message` 含上述 3 个索引。

## 2. 后端会话搜索接口与隔离

- [x] 2.1 在 `dataagent-backend/core/topic_task_store.py` 实现 `search_topics`（两段 Keyset 游标分页、标题命中优先于正文命中且每会话去重、`ngram` + `LIKE` 精确校验与短词/停用词/特殊字符安全分支、仅查 `is_agent_preview = 0` 与 `show_in_ui = 1` 且 `sender_type IN ('user', 'assistant')`、服务端摘要截取与码点高亮区间计算），在 `dataagent-backend/models/schemas.py` 新增 `TopicSearchSnippet` / `TopicSearchItem` / `TopicSearchResponse`，并在 `dataagent-backend/api/routes.py` 的 `/{topic_id}` 之前注册 `GET /api/v1/nl2sql/topics/search`（`current_account_context` + `require_agent_access` + 管理员本人隔离）；同步编写单元测试与 `DATAAGENT_TEST_MYSQL=1` 真实 MySQL 8 `ngram` 集成测试 `dataagent-backend/tests/test_topic_search.py`（覆盖 U1/U3/U4 全部场景与边界）。验证：`cd dataagent-backend && .venv-py313/bin/python -m pytest -q tests/test_topic_search.py` 以及 `DATAAGENT_TEST_MYSQL=1 .venv-py313/bin/python -m pytest -q tests/test_topic_search.py` 全部通过。

## 3. 对话 SDK 定位高亮与前端 API

- [x] 3.1 在 `dataagent-frontend/src/api/nl2sql.js` 新增 `topicApi.searchTopics(params)`；扩展 `dataagent-frontend/packages/agent-conversation/src/ui/MessageList.vue`、`ConversationRoot.vue` 与 `types/index.d.ts` 中的 `focusMessage(messageId, { query })`，修复定位后被 `scrollToBottom` 拉回底部的竞态，并使用 CSS Custom Highlight API（`new Highlight(...ranges)`、`CSS.highlights.set('dac-search', ...)`、`::highlight(dac-search)`，不支持时仅保留 `.is-focused` 边框高亮）临时高亮关键词约 2 秒后清除；补充 `packages/agent-conversation/src/__tests__/messageActions.spec.js` 单测验证防滚底竞态、Highlight 注册/清除及降级路径。验证：`. "$HOME/.nvm/nvm.sh" && cd dataagent-frontend && nvm use && npx vitest run packages/agent-conversation/src/__tests__/messageActions.spec.js`。

## 4. 平台与 Widget 共享搜索弹窗及侧栏接入

- [x] 4.1 新建无 Element Plus 依赖的共享组件 `dataagent-frontend/src/views/intelligence/TopicSearchModal.vue`（支持 `contained` 内嵌/全屏两种定位、空态最近会话、220ms 防抖与过期响应丢弃、标题与「我/助手：…」片段码点切片高亮、`↑`/`↓`/`Enter`/`Esc`/遮罩关闭、「加载更多」游标分页、无命中文案与当前智能体页脚），并补充 `dataagent-frontend/src/views/intelligence/__tests__/TopicSearchModal.spec.js`。验证：`. "$HOME/.nvm/nvm.sh" && cd dataagent-frontend && nvm use && npx vitest run src/views/intelligence/__tests__/TopicSearchModal.spec.js`。
- [x] 4.2 改造 `dataagent-frontend/src/views/intelligence/NL2SqlChatV2.vue`：侧栏顶部以全宽「搜索会话 ⌘K / Ctrl K」按钮替换原行内搜索输入框，将既有筛选/排序气泡图标移至「最近」标题右侧；绑定仅在主对话页工作区生效的 `⌘K`/`Ctrl+K` 快捷键；接入 `TopicSearchModal`（管理员空态通过 `topicApi.listTopics({ agent_id })` 拉取本人最近会话），点击结果处理跨会话（`pendingFocus` + `dataagent-ready` + `ensureTopicListed`）与当前会话直接 `focusMessage(messageId, { query })`；更新 `dataagent-frontend/src/views/intelligence/__tests__/NL2SqlChatV2.spec.js`。验证：`. "$HOME/.nvm/nvm.sh" && cd dataagent-frontend && nvm use && npx vitest run src/views/intelligence/__tests__/NL2SqlChatV2.spec.js`。
- [x] 4.3 改造 `dataagent-frontend/src/widget/WidgetChat.vue` 与 `dataagent-frontend/src/widget/styles.js`：历史抽屉原「搜索话题」输入框改为触发按钮，在 `.query-workbench` 内挂载 `TopicSearchModal`（`:contained="true"`），复用 Widget 认证的 `api.topicApi.searchTopics`（demo 模式本地回退），点击结果关闭弹窗与历史抽屉并在 `dataagent-ready` 或当前会话直接定位高亮目标消息与关键词；更新 `dataagent-frontend/src/widget/__tests__/WidgetChat.spec.js`。验证：`. "$HOME/.nvm/nvm.sh" && cd dataagent-frontend && nvm use && npx vitest run src/widget/__tests__/WidgetChat.spec.js`。

## 5. 全量校验、构建与本地端到端冒烟

- [x] 5.1 运行完整相关测试套件与前端/Widget 构建，并在本地 Docker MySQL + 前后端服务上执行端到端冒烟（覆盖 U1–U5：MySQL 8 中文两字搜索、权限隔离、跨页消息跳转高亮、平台 `⌘K` 与 Widget 历史抽屉搜索，记录场景通过表），最后通过 `openspec validate topic-search --strict`。验证：
  - `cd dataagent-backend && .venv-py313/bin/python -m pytest -q`
  - `cd dataagent-backend && DATAAGENT_TEST_MYSQL=1 .venv-py313/bin/python -m pytest -q tests/test_topic_search.py`
  - `. "$HOME/.nvm/nvm.sh" && cd dataagent-frontend && nvm use && npm test -- --run && npm run build && npm run build:widget`
  - `openspec validate topic-search --strict`

## Workflow follow-up

- 在评审通过并准备合并 PR 前，于同一 PR 内执行 `openspec archive topic-search --yes` 与 `openspec validate --all --strict`，并在 PR 描述中附场景验证表。
