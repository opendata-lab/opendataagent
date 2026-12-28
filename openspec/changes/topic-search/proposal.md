# Proposal

## Why

当前平台主对话页（`NL2SqlChatV2.vue`）和嵌入式 Widget（`WidgetChat.vue`）侧栏的搜索框仅在浏览器内存中按标题过滤已加载的会话列表（`useTopicList.js`），既无法检索历史消息正文，也覆盖不到未加载的旧会话。本次引入服务端会话搜索能力，让用户能够在当前智能体下按标题与消息正文快速找回历史问答，并一键跳转定位到命中的具体消息。

## Use Cases

适用部署：内网/团队部署，少量管理员与业务分析人员日常使用（单用户数百个会话、数千条消息）。

- **U1 查找旧回答**：业务用户（每周数次，数百个会话、数千条消息）在当前智能体下按会话标题和可见消息正文进行服务端搜索。
  - 验收锚点：一周前的会话消息包含「华东区退货率」，在该智能体下搜索「退货率」可列出该会话并展示带关键词高亮的消息片段。
- **U2 跳转定位命中消息**：点击搜索结果后关闭弹窗、打开对应会话并滚动至命中的消息，高亮该消息（约 2 秒）并标注命中关键词；即使目标消息早于首屏分页加载范围也能正常加载并定位。
  - 验收锚点：点击命中结果 → 目标消息滚动进入视口并高亮展示，关键词被标记。
- **U3 仅搜索当前智能体下本人会话（每次搜索生效）**：其他用户的会话、其他智能体的会话，以及用户已无权使用的智能体下的会话绝不出现；管理员同样仅检索本人会话（不复用管理后台全员会话列表筛选）。
  - 验收锚点：用户 B 搜索仅存在于用户 A 会话中的词 → 无结果；本人智能体 X 下的会话内容在智能体 Y 中搜索时不出现；无权限智能体请求被拒绝。
- **U4 中文检索可用**：支持两字及以上中文词匹配。
  - 验收锚点：搜索「退货」能命中包含「退货率」的会话标题或消息正文。
- **U5 Widget 复用搜索与跳转**：Widget 历史抽屉中的「搜索话题」输入框改为触发按钮，点击在 Widget 内打开同一搜索弹窗，限定搜索当前 Widget 智能体下当前用户的会话，并支持相同的跳转定位与高亮。
  - 验收锚点：在 Widget 中搜索「退货率」→ 列出命中结果 → 点击后在 Widget 对话区定位并高亮该消息。

## Non-Goals

- 不搜索工具输入/输出、思考过程、执行步骤、工作区文件或知识库内容。
- 不做语义/向量检索。
- 不做跨智能体（「全部助手」）搜索。
- 不做管理员跨用户搜索。
- 不做单会话内查找（find-in-chat）。
- 不做网页搜索（S2）或全局搜索（S3）。

## Size Estimate

- 总计约 **+550–650 行**生产代码（不含测试，符合 ~500–700 行预期；零新增第三方依赖、零 Pi 运行时改动）：
  - 后端：约 +240 行（Alembic 迁移添加 MySQL `FULLTEXT ... WITH PARSER ngram` 与复合索引、`TopicTaskStore.search_topics`、摘要片段与高亮偏移生成、Pydantic Schema、`GET /api/v1/nl2sql/topics/search` 路由）。
  - 前端与对话 SDK：约 +360 行（`topicApi.searchTopics`、共享弹窗 `TopicSearchModal.vue`、`NL2SqlChatV2.vue` 侧栏重构与 `⌘K`/`Ctrl+K` 快捷键、`WidgetChat.vue` 历史抽屉接入、`MessageList.vue` `focusMessage` 修复自动滚底竞态与 2 秒关键词高亮）。
  - 测试：约 +350 行（后端单元与真实 MySQL 8 `ngram` 集成测试、前端与 Widget Vitest 单测）。

## What Changes

- **数据库迁移与全文索引**：新增 Alembic 迁移 `20261227_000057_topic_search_fulltext.py`，在 `da_agent_topic(title)` 与 `da_agent_message(content)` 上创建 MySQL 8 `FULLTEXT INDEX ... WITH PARSER ngram`，并在 `da_agent_topic(user_id, agent_id, updated_at)` 上补充复合索引。
- **服务端搜索接口**：新增 `GET /api/v1/nl2sql/topics/search`（同时支持平台会话 Cookie/Bearer JWT 与 Widget 请求头认证），强制校验 `agent_id` 访问权限与当前用户本人归属（含管理员），仅检索 `is_agent_preview = 0` 会话的标题与 `show_in_ui = 1` 且 `sender_type IN ('user', 'assistant')` 的可见消息正文；按「每会话一行、标题命中优先于正文命中、同组按更新时间倒序」返回，支持游标分页与服务端高亮片段生成。
- **平台主对话页侧栏与快捷键**：`NL2SqlChatV2.vue` 侧栏顶部原行内搜索框替换为全宽「搜索会话 ⌘K」按钮；原筛选/排序气泡图标移至新增的「最近」列表标题右侧；聊天页聚焦期间支持 `⌘K` / `Ctrl+K` 打开居中搜索弹窗。
- **平台与 Widget 共享搜索弹窗**：新增无 Element Plus 依赖的 `TopicSearchModal.vue`，支持空输入展示当前智能体本人最近会话、防抖服务端搜索、标题与「我/助手：…」正文片段高亮、键盘 `↑`/`↓`/`Enter`/`Esc` 与点击遮罩关闭、「加载更多」分页、空态提示与作用域页脚；`WidgetChat.vue` 历史抽屉原「搜索话题」输入框改为按钮并在 Widget 容器内复用该弹窗。
- **跨页跳转与关键词高亮**：复用现有全量分页加载链路，并扩展 `agent-conversation` 的 `focusMessage(messageId, { query })`，修复加载后 `scrollToBottom` 覆盖定位的竞态，在约 2 秒的高亮期内标出命中关键词并自动还原 DOM。

## Capabilities

### New Capabilities
- `conversation/topic-search`: 当前智能体下本人会话标题与可见消息正文的服务端搜索（含中文 `ngram` 匹配与严格权限隔离）、平台与 Widget 共享搜索弹窗与侧栏入口改造，以及跨分页跳转定位与消息关键词高亮。

### Modified Capabilities
- （无现有 spec 需求变更）

## Impact

- 后端：`dataagent-backend/alembic/versions/20261227_000057_topic_search_fulltext.py`、`dataagent-backend/core/topic_task_store.py`、`dataagent-backend/models/schemas.py`、`dataagent-backend/api/routes.py`、`dataagent-backend/tests/test_topic_search.py`。
- 前端与 SDK：`dataagent-frontend/src/api/nl2sql.js`、`dataagent-frontend/src/views/intelligence/TopicSearchModal.vue`、`dataagent-frontend/src/views/intelligence/NL2SqlChatV2.vue`、`dataagent-frontend/src/widget/WidgetChat.vue`、`dataagent-frontend/src/widget/styles.js`、`dataagent-frontend/packages/agent-conversation/src/ui/MessageList.vue`、`dataagent-frontend/packages/agent-conversation/src/ui/ConversationRoot.vue`、`dataagent-frontend/packages/agent-conversation/types/index.d.ts` 及对应 Vitest 单测。
- 依赖与运行时：无新增依赖，无 Pi 运行时或 `TaskCoordinator` 改动。
