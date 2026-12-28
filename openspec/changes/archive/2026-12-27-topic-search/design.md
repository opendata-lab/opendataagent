# Design

## Context

参见 [proposal.md](./proposal.md) 了解背景与用例（U1–U5）。当前代码基线的关键事实（经源码核实）：

- **数据表与内容模型**：
  - `da_agent_topic`（InnoDB，`utf8mb4_unicode_ci`）存储 `topic_id`、`title`（`VARCHAR(255)`）、`agent_id`、`user_id`、`source`（`web`/`widget`/`remote`）、`website_id`、`is_agent_preview`、`created_at`、`updated_at`；删除会话采用硬删除（`DELETE FROM da_agent_topic`，`da_agent_message` 通过外键 `ON DELETE CASCADE` 级联删除），无软删列。
  - `da_agent_message`（InnoDB，`utf8mb4_unicode_ci`）存储 `message_id`、`topic_id`、`task_id`、`sender_type`（`user`/`assistant`）、`type`、`content`（`LONGTEXT`）、`seq_id`、`show_in_ui`（`TINYINT(1)`）。经核实 `core/task_executor.py`、`core/task_coordinator.py`、`core/topic_share.py` 及迁移 `20261127_000048_drop_dead_columns.py`：`content` 仅存用户提问文本与助手最终可见回复（`outcome.answer or outcome.error_message`），工具输入/输出、思考过程、权限卡与提问卡均存于 `da_agent_sdk_record` 或 `fork_blocks_json`，不在 `content` 中。
- **鉴权与会话隔离**：
  - `core/accounts/service.py` 的 `current_account_context(request)` 已统一处理平台会话（`da_session` Cookie / Bearer JWT）与 Widget 凭证（`X-DataAgent-Client: widget` + `X-DataAgent-Website-Id` + `Origin` 白名单 + `X-DataAgent-User-Id`）。
  - `TopicTaskStore._topic_context_predicate(context, alias="t")` 始终按 `t.user_id = %s` 隔离用户本人会话（即使 `is_admin=True` 也不跨用户）；`require_agent_access(user.id, agent_id)` 校验智能体存在且当前用户有权访问。
- **前端加载与定位现状**：
  - 平台（`NL2SqlChatV2.vue`）和 Widget（`WidgetChat.vue`）均通过 `<dataagent-conversation>` / `<dataagent-widget-conversation>`（`@opendataagent/agent-conversation`）与 `createNl2SqlTransport` 加载消息。
  - `nl2sqlTransport.js` 的 `loadAllMessages` 已按 `page_size=500` 循环分页拉取 `GET /api/v1/nl2sql/topics/{topic_id}/messages` 直至全量加载完成，之后才触发 `dataagent-ready`。
  - `MessageList.vue` 已暴露 `focusMessage(messageId)`，但目前存在两个缺口：① 未关闭 `autoScroll` / 取消排队中的 `scrollToBottom`，切换长会话时易被后续渲染帧拉回底部；② 仅加外框 `.is-focused`，未标出命中关键词。
  - Widget 挂载在 Shadow DOM 内（`entry.js` 注入 `WIDGET_STYLES` 并加载编译后的 `style.css`），不能使用会 Teleport 到 `document.body` 的 Element Plus 弹窗组件。

## Goals / Non-Goals

**Goals:**
- 以最小改动、零新增外部依赖，在 MySQL 8.0 上交付支持中文两字及以上分词的服务端会话搜索接口。
- 平台与 Widget 共享一套无 Element Plus 依赖的搜索弹窗组件与同一搜索接口。
- 保证跨页历史消息与当前已打开会话均可可靠滚动定位并高亮目标消息与关键词约 2 秒。
- 将生产代码增量控制在提案估算的 ~500–700 行范围内。

**Non-Goals:**
- 不引入外部搜索引擎（Elasticsearch / Meilisearch）或冗余搜索影子表。
- 不新增独立的「按 `message_id` 定位页码」后端接口（复用既有全量分页加载链路）。
- 不修改管理后台全员会话列表（`admin_list_topics`）的既有筛选/翻页行为。

## Decisions

### 1. 搜索 API 契约与权限校验

- **路由与声明顺序**：新增 `GET /api/v1/nl2sql/topics/search`，**必须**在 `dataagent-backend/api/routes.py` 中声明于 `@topic_router.get("/{topic_id}")` 之前，避免 FastAPI 将 `"search"` 匹配为 `topic_id`。
- **请求参数**：
  - `agent_id: str`（必填，去空白后非空，否则返回 `400`）。
  - `q: str = ""`（最大长度 200，去首尾空白；为空时直接返回空页 `{ items: [], next_cursor: null, has_more: false }`）。
  - `limit: int = 20`（范围 `1..50`）。
  - `cursor: str | None = None`（不透明 base64url JSON 游标，编码 `{"r": 0|1, "u": "<ISO datetime>", "t": "<topic_id>"}`，非法游标返回 `400`）。
- **鉴权与 Widget 调用**：
  - 路由使用 `ctx: AccountContext = Depends(current_account_context)`，与 `GET /api/v1/nl2sql/topics` 保持完全一致：平台通过 `da_session` Cookie / Bearer JWT 认证；Widget 通过既有 `createNl2SqlApiClient` 携带 `X-DataAgent-Client: widget`、`X-DataAgent-Website-Id`、`X-DataAgent-User-Id` 与 `Origin` 认证，未登录自动返回 `401`（Widget 返回 `WIDGET_LOGIN_REQUIRED` 触发既有登录引导）。
  - 校验 `ctx.user` 后立即调用 `require_agent_access(ctx.user.id, agent_id)`；若抛出 `AgentAccessDeniedError`，返回 `404`（`detail="agent not found"`，与 `GET /api/v1/nl2sql-admin/agents/{agent_id}` 一致，不泄露受限智能体是否存在）。
  - Store 层 `TopicTaskStore.search_topics` 复用 `_topic_context_predicate(ctx.to_store_context(), alias="t")` 并**显式强制** `t.user_id = %s AND t.agent_id = %s AND t.is_agent_preview = 0`（拒绝 `context=None` 或 `system_digest` 绕过）。管理员同样仅检索自己名下会话。
- **响应结构（`TopicSearchResponse`）**：
  ```json
  {
    "items": [
      {
        "topic_id": "topic_xxx",
        "title": "月度运营复盘",
        "title_highlights": [],
        "updated_at": "2026-12-20T08:30:00Z",
        "match_kind": "content",
        "message_id": "msg_123",
        "sender_type": "assistant",
        "snippet": {
          "text": "…华东区退货率环比上升 1.8 个百分点…",
          "highlights": [[4, 7]]
        }
      }
    ],
    "next_cursor": "eyJyIjoxLCJ1IjoiLi4uIiwidCI6InRvcGljX3h4eCJ9",
    "has_more": true
  }
  ```
  - **为什么选 `text + highlights` 偏移而非 `pre/hit/post` 三段**：`highlights: list[list[int]]`（半开区间 `[start, end)`，按 Unicode 码点索引）可统一处理单关键词与多关键词（空格分隔）高亮，同时适用于 `title`（`title_highlights`）与 `snippet.text`（`snippet.highlights`）。前端用 `Array.from(text)` 按码点切片并以纯 Vue 模板渲染 `<mark>`，既避免 Python 码点与 JS UTF-16 代理对（emoji）偏移错位，又彻底杜绝 `v-html` XSS 风险。
- **排序与两段游标分页**：
  - 排序固定为 `(match_rank ASC, t.updated_at DESC, t.topic_id DESC)`，其中 `match_rank = 0` 为标题命中、`match_rank = 1` 为仅正文命中（每会话去重仅占一行）。
  - 执行最多两条轻量查询：① 当 `cursor` 为空或 `cursor.r == 0` 时，查标题命中 `LIMIT limit + 1`；② 若未满 `limit + 1`（或 `cursor.r == 1`），查正文命中（排除标题同时命中的会话，按 `t.topic_id` 分组取 `MAX(m.seq_id) AS hit_seq_id`）补齐至 `remaining + 1`，最后仅对本页命中的至多 `limit` 条 `(topic_id, hit_seq_id)` 回表读取 `message_id, sender_type, content` 生成摘要。
  - **备选方案对比**：若用单条 `UNION` + `OFFSET`，不仅需要把所有命中行的 `LONGTEXT` 扫出排序，而且翻页过程中有新消息写入会产生重复或漏项；两段 Keyset 游标无需改表结构、不扫描非本页 `LONGTEXT`、翻页稳定。

### 2. MySQL 8 `FULLTEXT ... WITH PARSER ngram` 索引与查询策略

- **为什么用 MySQL 8 `FULLTEXT (ngram)` 而非纯 `LIKE`**：
  - 业务规模为单用户数百会话、数千条 `LONGTEXT` 消息，团队合计可达数万至十余万条消息。纯 `LIKE '%q%'` 无法利用 B-Tree 索引，每次防抖击键都会对目标用户的全部消息执行离页 LOB 扫描。
  - 项目数据库已锁定为 MySQL 8.0（CI 与本地部署均为 `mysql:8.0`），InnoDB 原生内置 `ngram` 分词器（默认 `ngram_token_size = 2`），无需额外组件即可在毫秒级通过倒排索引裁剪候选集，并原生支持两字及以上中文词匹配（如「退货」命中「退货率」）。
- **索引定义与迁移（`20261227_000057_topic_search_fulltext.py`，`down_revision = "20261220_000056"`）**：
  - `da_agent_topic`：`FULLTEXT INDEX idx_da_agent_topic_title_ft (title) WITH PARSER ngram` + 复合 B-Tree 索引 `idx_da_agent_topic_user_agent_updated (user_id, agent_id, updated_at)`。
  - `da_agent_message`：`FULLTEXT INDEX idx_da_agent_message_content_ft (content) WITH PARSER ngram`。
  - **回填与锁表说明**：MySQL InnoDB 为 `da_agent_message` 首次创建 `FULLTEXT` 索引时会重建该表以新增隐藏列 `FTS_DOC_ID`（同样适用于无显式 `FTS_DOC_ID` 的 `da_agent_topic`），并在 DDL 执行期间自动完成存量数据的倒排索引构建，无需独立回填脚本或同步任务；后续 `INSERT`/`UPDATE`/`DELETE` 由 InnoDB 自动增量维护。生产/本地 MySQL 的 `ngram_token_size` **必须保持默认值 `2`**（改动该参数会导致 2 字中文分词失效）。迁移脚本先通过 `inspect(bind)` 幂等检查索引是否存在（与 `20261127_000048` 一致），并在非 MySQL 方言（如本地 SQLite 单测）跳过 `WITH PARSER ngram` DDL。
- **查询谓词与 `ngram` 边界处理（单层明确分支）**：
  - 将 `q` 按空白拆分为去重词项（最多 5 个词，多词取 AND 语义）。
  - 过滤布尔模式保留运算符（`+ - > < ( ) ~ * " @`）以防止 `IN BOOLEAN MODE` 抛出 `1064` 语法错误。
  - **常规路径（所有词项均可被 ngram 索引：长度 `>= 2` 且非 InnoDB 默认 2 字符英文停用词，且清洗后非空）**：使用 `MATCH(col) AGAINST(%s IN BOOLEAN MODE)`（每个词项包裹为短语 `+"term"`）**叠加** `col LIKE %s ESCAPE '\\'`。MySQL 优先走 FULLTEXT 倒排索引剪枝，再由 `LIKE` 精确剔除 ngram 停用词/标点跨界假阳性，保证服务端摘要必能定位原文。
  - **短词/停用词/纯符号路径（存在单字词、2 字符英文停用词或清洗后无有效 FT token）**：跳过 `MATCH`，直接依赖 `idx_da_agent_topic_user_agent_updated` 限定当前用户与智能体的数百个会话后执行 `col LIKE %s ESCAPE '\\'`。这样单字搜索（如「率」）与特殊符号输入均稳定返回准确结果，不引入复杂回退链。
- **索引内容边界**：仅查询 `da_agent_topic.title` 与 `da_agent_message.content`（附加 `m.show_in_ui = 1 AND m.sender_type IN ('user', 'assistant')`），天然排除 `da_agent_sdk_record` 中的工具输出、思考块与步骤。
- **服务端摘要片段生成**：
  - 将命中的 `content` 空白折叠为单空格（`re.sub(r"\s+", " ", text).strip()`），查找任意查询词的首次忽略大小写命中位置 `pos`。
  - 取 `[max(0, pos - 25), min(len, pos + hit_len + 55)]` 窗口，左右截断处分别拼接 `…`，再在截取后的字符串上扫描全部查询词生成不重叠的 `highlights: [[start, end], ...]` 区间。

### 3. 跨分页跳转定位与 2 秒关键词高亮

- **分页加载策略（复用既有链路，不加后端新参数）**：
  - 经核实 `nl2sqlTransport.js` 的 `loadConversation()` 已在打开任意会话时通过 `loadAllMessages`（`page_size=500`）循环拉取全部历史分页，直至所有消息就绪后才派发 `dataagent-ready`。因此在提案规模下（单会话数百条消息），点击搜索结果打开会话时，即便是早于首屏分页（第 1 页之外）的历史消息也必然已在 `dataagent-ready` 触发时完成渲染，无需新增后端「按 `message_id` 返回所在页」接口。
  - 若目标 `topic_id` 不在侧栏当前已加载的列表中（例如用户有 > 50 个会话，或管理员侧栏首屏混排了其他用户会话），`NL2SqlChatV2.vue` 复用既有 `ensureTopicListed(topicId)`，`WidgetChat.vue` 补充 `ensureTopicListed` 拉取该会话摘要并置入列表。
- **同会话与跨会话定位时机**：
  - 跨会话跳转：保存 `pendingFocus = { messageId, query }`，切换 `topicId` 后在 `handleConversationReady()` 中消费并调用 `conversationRef.value?.focusMessage?.(messageId, { query })`。
  - 同会话跳转（`targetTopicId === activeTopicId`）：`<dataagent-conversation>` 不会重新触发 `dataagent-ready`，因此直接调用 `focusMessage(messageId, { query })`。
  - 纯标题命中（`message_id` 为空）：仅切换并打开会话，不调用 `focusMessage`。
- **修复 `MessageList.vue` 滚动竞态与临时关键词高亮（CSS Custom Highlight API）**：
  - 向后兼容扩展 `focusMessage(messageId, options = {})`（签名更新同步至 `ConversationRoot.vue`、`types/index.d.ts`）。
  - 在 `focusMessage` 内立即置 `autoScroll = false`、清除 `followScroll`/`forceScroll` 及挂起的 `scrollFrame`，避免会话刚加载完时的 `scrollToBottom()` 帧或 `<MarkdownText @rendered>` 把视口拉回底部。
  - **为什么不用 DOM 包裹 `<mark>`**：用户消息气泡（`MessageItem.vue:11`）是 Vue 托管的单个文本节点 `{{ message.content }}`，直接拆分包裹 DOM 节点会与 Vue 虚拟 DOM patch 冲突。改用浏览器原生 **CSS Custom Highlight API**：在目标 `[data-message-id]` 内的 `.dac-bubble` 元素中用 `TreeWalker(NodeFilter.SHOW_TEXT)` 扫描不区分大小写的关键词命中区间，为每处命中创建只读 `Range`（不修改 DOM 树），以 `new Highlight(...ranges)` 注册到 `CSS.highlights.set('dac-search', highlight)`，并在 SDK 样式表中声明 `::highlight(dac-search)`（随组件样式表注入 Shadow DOM，平台与 Widget 均生效）。
  - 滚动定位：优先将目标消息元素 `scrollIntoView({ block: 'center', behavior: 'smooth' })`，若命中 `Range` 存在且位于超长消息内部，可按首个 `Range` 的几何位置微调滚动容器居中；若运行环境不支持 `CSS.highlights` / `Highlight`，则单层降级为仅保留消息容器 `.is-focused` 聚焦边框高亮。
  - 清理：约 2000ms 后、下一次调用 `focusMessage` 前或组件卸载时，移除 `.is-focused` 并仅在当前注册项仍为本次 `Highlight` 实例时执行 `CSS.highlights.delete('dac-search')`。

### 4. 侧栏布局调整、快捷键与平台/Widget 共享弹窗

- **平台侧栏（`NL2SqlChatV2.vue`）**：
  - `.v2-sidebar-toolbar` 中移除原 `<input v-model="searchKeyword" class="v2-search-input">`，改为全宽按钮 `.v2-search-trigger`（文案「搜索会话」+ `<kbd>` 快捷键标识：macOS 显示 `⌘K`，非 macOS 显示 `Ctrl K`）。
  - 在会话列表上方新增 `.v2-session-section-head` 行：左侧显示「最近」，右侧放置既有筛选/排序 `<el-popover>` 按钮（保留全部来源/用户/状态/排序/重置逻辑）。
  - 在 `onMounted` 注册 `window.addEventListener('keydown', handleSearchShortcut)`、`onBeforeUnmount` 注销；仅当 `hasWorkspace` 为真且 `(event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === 'k'` 时 `preventDefault()` 并打开弹窗（因为 `keydown` 跨 Shadow DOM 冒泡，焦点在对话输入框内同样生效；离开主对话页后监听器已卸载，绝不劫持其他页面）。
  - **管理员空态最近会话隔离**：非管理员直接将 `topics` 传入弹窗作为空输入「最近会话」；管理员因侧栏 `topics` 来自跨用户的 `admin_list_topics`，在弹窗打开时通过既有 `topicApi.listTopics({ agent_id })` 拉取当前智能体下管理员本人的最近会话传入弹窗，确保 U3 在空输入下同样严格成立。
- **共享弹窗（`TopicSearchModal.vue`）**：
  - 使用纯原生 HTML/CSS（零 Element Plus 依赖），通过 `contained` prop 切换两种承载方式：
    - 平台（`contained=false`）：`position: fixed; inset: 0; z-index: 2000`，居中悬浮于全页变暗遮罩之上。
    - Widget（`contained=true`）：`position: absolute; inset: 0; z-index: 40`，渲染在 `.query-workbench` 内部，完全留在 Widget Shadow DOM 中且不溢出宿主页面。
  - 通过回调函数 props（`searchTopics`、`recentTopics`、`agentName`、`agentId`）解耦 API 与宿主差异：防抖 220ms 发起检索，用自增请求序号 `requestSeq` 丢弃乱序过期响应；支持 `↑`/`↓` 循环选中、`Enter` 触发 `select`、`Esc` 或点击遮罩触发关闭、底部展示「仅搜索「<agentName>」下的本人会话」、无命中显示「「<agentName>」里没有包含「<q>」的会话」、`has_more` 时展示「加载更多」。
- **Widget 接入（`WidgetChat.vue` & `styles.js`）**：
  - 历史侧栏原 `<input v-model="searchKeyword" class="query-search-input">` 替换为按钮「搜索话题」（`data-testid="widget-search-trigger"`），点击打开内嵌 `TopicSearchModal`（`:contained="true"`）。
  - `demoMode` 下回退为对 `demoStore` 的内存标题/消息匹配，非 demo 走 `api.topicApi.searchTopics({ agent_id, q, cursor, limit })`。
  - 选中结果后立即关闭搜索弹窗并调用 `closeHistory()`（满足 `widget/history-sidebar` 在窄容器内联和悬浮模式下选中后自动收起抽屉的要求），再切换会话并定位高亮。

### 5. 代码规模预估核对

| 模块 | 文件 | 预估生产代码行数 |
| --- | --- | --- |
| 数据库迁移 | `alembic/versions/20261227_000057_topic_search_fulltext.py` | ~45 |
| 后端检索与摘要 | `core/topic_task_store.py` | ~140 |
| 后端 Schema 与路由 | `models/schemas.py`、`api/routes.py` | ~55 |
| 前端 API 与 SDK | `src/api/nl2sql.js`、`packages/agent-conversation/...` | ~70 |
| 共享弹窗 | `src/views/intelligence/TopicSearchModal.vue` | ~210 |
| 平台与 Widget 集成 | `NL2SqlChatV2.vue`、`WidgetChat.vue`、`widget/styles.js` | ~90 |
| **合计（不含测试）** | | **~610 行（在 500–700 行预算内）** |

## Risks / Trade-offs

- **[InnoDB `ngram` 停用词导致纯停用词 2 字符英文查询在 FT 中返回空]** → 查询构建器检测长度 `< 2` 或命中 InnoDB 默认 2 字符英文停用词集合（`a/an/as/at/be/by/in/is/it/of/on/or/to` 等）的词项时，走按 `(user_id, agent_id)` 索引限定的 `LIKE` 分支，确保查询准确且范围始终受限于单用户单智能体。
- **[SQLite 内存单测不支持 MySQL `FULLTEXT ... WITH PARSER ngram`]** → 单元测试覆覆盖路由鉴权、查询词解析、游标编解码、片段高亮偏移与 fake store 行为；同时新增 `DATAAGENT_TEST_MYSQL=1` 真实 MySQL 8.0 集成测试验证迁移、真实 `ngram` 中文匹配与隔离 SQL，在本地 Docker MySQL 与 CI 中运行。
- **[超长助手回复或含异步渲染图表时 `scrollToBottom` 与 `focusMessage` 冲突]** → `focusMessage` 主动置 `autoScroll = false` 并取消挂起帧，避免被后续 `@rendered` 回调拉回底部。
- **[Widget 面板窄宽度下搜索弹窗显示空间受限]** → `TopicSearchModal` 在 `contained` 模式下使用响应式宽度（`width: min(520px, calc(100% - 24px))`、`max-height: calc(100% - 24px)`），在悬浮窗与窄内联容器中均保持可滚动且不溢出。

## Migration Plan

1. 升级部署前确认 MySQL `ngram_token_size` 保持默认值 `2`，并按标准流程备份数据库（`scripts/backup-db.sh`）。
2. 在 `dataagent-backend` 执行 `alembic upgrade head`，应用 `20261227_000057_topic_search_fulltext.py`（幂等添加 2 个 `FULLTEXT ... WITH PARSER ngram` 索引与 1 个复合 B-Tree 索引）。注意：**首次在 `da_agent_message` 上添加 `FULLTEXT` 索引会触发 InnoDB 重建表以增加隐藏列 `FTS_DOC_ID`**，历史数据量较大时建议在低峰期执行；索引创建完成后存量数据即自动可检索。
3. 无破坏性表结构变更，旧版应用与新版索引完全兼容；如需回滚按仓库既有规范停止服务并恢复升级前备份（`scripts/restore-db.sh`）。
