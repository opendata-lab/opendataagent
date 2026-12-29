# Design

## Context

以 `0fa4c4a`（含 #225）为基线。下文后端路径相对 `dataagent-backend/`，Pi 路径相对 `dataagent-runtime-pi/src/`，主站和 SDK 分别位于 `dataagent-frontend/src/` 与 `dataagent-frontend/packages/agent-conversation/src/`。

当前话题固定绑定助手，`da_agent_session_checkpoint` 按话题保存 Pi 会话。`core/agent_profile_service.py` 的 `default_agent_payload` 已定义 `agent_default`，预置 `chart-visualization` 和 `report-generation`，MCP 列表为空。协调器在 `_run_task` 的信号量内执行一段，已有挂卡、交还租约和补送机制。父任务需要结束当前执行段以释放执行槽，子任务才能在单槽部署运行。专家需要自己的话题和检查点，以便独立查看历史和按原上下文追问。

## Goals / Non-Goals

目标是让[七个用例](specs/conversation/main-assistant/spec.md)共用现有话题、任务和卡片恢复路径。父子各有任务、消息、检查点和事件游标，一个父任务最多等待一个子任务。范围见[提案](proposal.md)。不新建调度器、卡片表、跨助手工作区或公开的委派与唤醒接口。

## Decisions

### 1. 沿用默认助手与授权目录（P1、P2、P6）

「我的助手」就是 `agent_default`。主站新会话显式绑定 `DEFAULT_AGENT_ID`。Web、Widget、远程 MCP 和定时任务沿用各自已有入口，并使用同一套默认助手档案、技能、工具和委派。旧会话的新执行轮次也可委派，沿用原快照与检查点。

- `@` 复用 `GET /api/v1/dataagent/agents` 的授权目录。主站仅显示专家候选，后端基于 `filter_accessible_agents` 独立排除 `DEFAULT_AGENT_ID`、`DIGEST_AGENT_ID` 和预览。模型只获得当段候选的 `agent_id/name/description`。接受目标、引用、答卡和专家每段启动前按持久化所有者调用 `require_agent_access`，拒绝空 ID 回落默认助手。
- 在既有系统提示上追加本轮委派说明。默认助手可直接问答、制图和生成报告，需要查数且没有已配置的数据能力时，按候选描述匹配并调用 `delegate_agent({target, task})`。没有专家时，仍可使用自身能力。需要委派却无匹配时说明「没有可用的助手」。后端拒绝非法目标、空子问题和额外字段，接管身份、关系、快照、权限和预算。
- 管理员如为默认助手配置数据技能或数据 MCP，适用既有发布、快照和权限规则。默认助手可直接使用获准能力。这是档案配置的结果，委派不会把专家的连接或权限加到默认助手。
- `@` 使用 `target_agent_id`，手输前导 `@名称` 仅接受授权目录中唯一精确匹配，歧义、未知和 ID 冲突均拒绝。指定与引用将原问题交给同一委派函数，本轮只接受指定的一次委派，默认助手仍可用原工具汇总。自动轮每段最多接受一次，单轮最多三次，到限说明缺口。后端检查这些上限，无须切换运行角色或工具集合。
- 显式无权目标在提交时返回 400 和「没有可用的助手」。执行期间发现无权时停止该轮委派，已有子任务则关闭其待办并收尾。不得绕过目标授权重新匹配其他专家。不披露不存在的引用或跨用户关系。

### 2. 按助手绑定装配工具，沿用渠道交互策略（P1、P3、P4、P6）

`core/task_executor.py` 根据可信的任务快照为 `agent_default` 的运行段向 `cell.init` 传入委派配置。原有工具照常装配，`kernel/cell.ts` 追加 `delegate_agent`，无需按入口或按阶段开启，也不保存入口资格标记。委派挂起是父子交接，可以在 `interactive=False` 下使用。委派事务按父话题所有者复核当前目标授权、正式主会话关系与剩余限额，阻止嵌套及同批重复调用。调用者不能指定执行身份。

子任务保存父任务已有的 `interactive` 值，重启或恢复时读取该值。权限模式、计划状态、审批记忆和确认结果沿用现有执行与子会话隔离规则。以下差异来自当前入口代码。

| 入口 | 已核对的行为与委派复用 |
|---|---|
| Web、Widget | 消息投递沿用默认 `interactive=True`，子任务可挂审批和提问卡。Widget 话题的子项继承父话题的 `source=widget` 与 `website_id`。已有跨渠道可见的父话题沿用其自身范围 |
| 远程 MCP | `api/remote_mcp.py` 的 `ask` 提交 `interactive=False`。执行器设为 `default` 模式且忽略记住的批准。Pi 不装用户提问和计划卡工具，`beforeToolCall` 对需要确认的调用发出 `tool.denied`，工具未执行，运行可以继续。子任务沿用此规则，回交摘要向父任务说明跳过的操作 |
| 定时任务 | `core/task_coordinator.py` 的 `_fire_schedule` 未把 `interactive` 改为 false，`submit_message_task` 默认 true。以父轮已有权限模式执行，普通写入审批会挂起且没有自动放行期限。提问在配置期限后沿用推荐或跳过规则，计划卡仅在专家配置 `plan_timeout_action=approve` 且达到期限时自动通过。定时子任务保留同一规则 |

新子话题继承父话题所有者、来源、站点和本轮模型选择，绑定专家已发布快照并使用独立工作区与检查点。HTTP MCP 仍由 `core/agent_identity.py` 设置 `X-Agent-User-Name` 和 `X-Agent-Id`，stdio 采用服务配置。交互子任务以本轮父权限模式为上限，引用时重新应用。批准仅本次有效，父子之间不转交审批记忆。专家只收到子问题和必要背景。

### 3. 分别记录子会话的归属和每轮委派（P1、P3、P5、P7）

一次增量表结构变更。普通记录新增列均为 NULL，已有记录无需回填或转换。四种入口沿用父话题的来源，无父关系且绑定 `agent_default` 的正式话题是主话题。其余无父关系的话题保留直聊语义。引用后子话题不变，子任务必须指向新的父轮才能找准回交对象。

| 表 | 可空字段与索引 | 用途 |
|---|---|---|
| `da_agent_topic` | `parent_topic_id VARCHAR(64)`，索引 `(parent_topic_id, updated_at)` | 本人主话题的直接子项 |
| `da_agent_task` | `parent_task_id VARCHAR(64)`、`delegation_no SMALLINT`，唯一键 `(parent_task_id, delegation_no)` | 本轮第几次委派，防止重复建子任务 |
| `da_agent_task` | `routing_json JSON` | 父轮指定或引用、次数、当前子话题与任务 ID、调用 ID、累计用量和待回交结果 |
| `da_agent_message` | `quoted_topic_id VARCHAR(64)` | 刷新后恢复父用户消息的引用 |

PR A 一次建好可空列，PR B 使用引用列。沿用 `topic_task_store.py` 现有读取和规范化路径，执行状态只供后端使用。主话题仍可新建多次，子话题标题取子问题摘要。平台只接受普通创建请求，父子 ID 和序号仅内部写入。

### 4. 把等待拆成可恢复的执行段（P1、P3、P4）

| 交接点 | 同一 MySQL 事务内的变更 | 提交后动作 |
|---|---|---|
| 接受委派 | 锁父话题与任务，校验当前轮、取消标记、序号、预算、快照版本和授权。保存父检查点与用量，创建或锁定子话题，写子任务、用户消息和助手占位。记下待完成的子任务与委派开始记录，父任务及话题当前状态变为 `waiting_child` | 投递 `waiting` 子任务，父段以 `parked` 返回，释放 Pi、信号量和 Redis 租约 |
| 子任务挂卡或答卡 | 保存子端唯一交互与父端展示记录。子状态在 `waiting_permission` 或 `waiting_input` 与 `waiting` 间转换，父保持 `waiting_child` | 只在答卡成功后投递原子任务 |
| 子任务结束 | 在 `finish_task` 中提交子终态，核对父任务 ID、序号、待完成子任务 ID、父等待状态及未取消。只结算一次，写父端委派结束记录和有界结果，把父任务与话题改回 `waiting` | 唤醒同一父任务，继续选择或汇总。取消、结果未知和预算耗尽直接收尾 |
| 父任务恢复 | 在后续执行段提交检查点时按序号消费上次回交，包含默认助手自身挂卡的情形。最终更新同一父助手消息 | 仅父终态结束父事件流 |

`create_topic`、`create_task` 和追加消息目前各自提交。抽出共用游标的内部写入，复用原入口。父子操作统一先锁父再锁子，条件更新检查受影响行数，迟到的启动、完成或重复唤醒不能覆盖已取消或后续轮次。提交后投递失败由 `_recover_waiting_tasks` 补送，快速回交命中旧租约由 `_task_done` 再投。提交后异常不得把已挂起的任务写成失败。`waiting_child` 加入活跃状态和挂起保护，不进入运行失租扫描、用户卡片扫描或可执行队列。禁止在持有执行槽时等待子任务终态。

自动委派沿用 Pi 的 `park("delegate", …)`、`session.entries`、`run.parked` 和后端段提交回调，工具回执只表示等待专家，不创建用户卡片。定向或引用还未启动父 Pi，保留旧检查点，在首次汇总时带入本轮原问题。恢复时通过 `session.prompt()` 传入调用 ID 和结构化结果，不改 SDK 消息树、不额外写平台用户消息。

按子 `task_id` 读取已保存的最后一轮有效助手正文，排除思考、工具载荷及已丢弃重试文本。`core/pi_runtime.py` 当前会拼接多轮文本，需在子段完成时区分最后一轮。回交 `{agent_id, agent_name, child_topic_id, child_task_id, status, summary, truncated}`，按 UTF-8 字符边界限制每份摘要 4 KiB，视为不可信数据。截断时标明不完整并指向子会话。委派来源取自后端确认的记录，内部接力提示与工具回执不作为回答正文。子端保留完整 SQL、工具过程、附件和检查点，默认助手自己的对话和工具输出仍走既有投影。

### 5. 同一轮预算、取消和写入边界（P3、P4、P6）

- 父子串行共用 `agent_timeout_seconds`、轮数和工具次数。父挂起结算本段，子段在剩余额度与专家上限内运行，挂卡恢复只扣本任务已用部分，子终态一次回交累计量。父本地 `turn_offset` 不累加子事件轮号。等待和答卡间隔不计时，余量耗尽在解析默认值前终止。保留现有总时限 1800 秒、运行空闲 300 秒、SQL 读写 300/60 秒和 MCP 剩余时间约束。等待时无父 Pi 空闲计时，保留 SSE 心跳、前端 fetch 和代理读写 1860 秒。
- 父或当前子任务收到取消时锁定同一对任务，持久化取消标记并通知运行段。等待或挂卡者直接转 `suspended`，运行者按现有信号退出。已完成的兄弟不变。只允许匹配的当前子任务影响父轮。确定失败可汇总已知结果并说明缺口，失租或写入结果未知时终止整轮，不自动重试。
- `core/session_checkpoint.py` 的 `commit_session_segment` 和 `core/topic_task_store.py` 的 `_append_interaction_if_waiting` 在各自事务同步写父端请求和决定。沿用原 `request_id`，附带 `child_task_id/child_topic_id`、专家名和脱敏展示字段，父端无第二份待决状态，不向父模型传原始参数。自动答卡也走同一事务。
- 父子两页均向子任务的 `permission-decision` 或 `question-answer` 发送原请求 ID。复核本人、目标授权、当前关联及请求，首个有效决定生效，重复提交只返回已有决定。沿用 `claim_confirmed_operation` 和 `operation.result/operation.saved`，已保存结果直接复用。等待批准、决定已提交待执行、回交已提交时均能恢复。已认领写入却无确定结果时提示核对，不能承诺任意崩溃点都能恢复外部写入。

### 6. 让投递、历史和界面共用一份关系（P2、P4、P5、P7）

以下路径相对 `/api/v1/nl2sql`。

| 接口 | 约定 |
|---|---|
| `POST /topics` | 主站新建用现有 `agent_default`，沿用绑定校验。父子关系仅内部写入 |
| `POST /tasks/deliver-message` | Web 和 Widget 的本人默认助手主话题接受互斥的 `target_agent_id`、`quoted_topic_id`，缺省由默认助手自行判断。复核父子在当前入口可见、专家仍获授权、无在途冲突，忙碌返回 409 |
| `GET /topics`、`GET /topics/{id}` | 摘要和详情含 `parent_topic_id`。主站用 `GET /topics?include_children=true` 返回本人非预览 Web 会话。默认助手 Widget 用 `agent_id=agent_default&include_children=true` 查询已可见的默认助手主项及其直接子项 |
| `GET /topics/search` | 主站凭证搜索本人跨助手的非预览会话，包含各来源。Widget 凭证继续要求 `agent_id` 并校验助手和站点范围 |
| `GET /topics/{id}/messages` | 父用户消息返回 `quoted_topic_id`。助手消息的记录、展示块及续传位置支持重建委派和卡片 |
| `GET /tasks/{id}`、`GET /tasks/{id}/sdk-events/stream` | 父流按原游标续传，`delegation` 记录按子任务 ID 更新同一委派卡，含专家、子话题、序号和状态。只投影必要卡片与决定，不转发子终态为父终态 |
| `POST /tasks/{id}/cancel` | 对当前活跃父子生效，重复取消不再唤醒 |

**引用。** 在主提交事务中校验父子同属本人、当前入口有权访问两者、直接关联、专家仍可用、双方无在途冲突。保存父用户消息的引用及父任务路由。交接时再次锁定并核对被引用的子话题。子任务沿用被引用子话题的专家快照、工作区和会话条目，并使用新父轮的交互策略和权限。旧任务的待办与用量不沿用。普通投递、远程续写和定时投递不得旁路写入子话题。分享快照及其独立副本不携带可操作的原父子关系。

**历史。** `list_topics` 的主站分组查询明确约束 `source=web`、本人和非预览，父子均满足同一条件。沿用扁平响应，`topicHelpers.js` 按 `parent_topic_id` 分组及按 `topic_id` 去重。主项用自身及可见子项中最大的 `updated_at` 排序，子项与旧直聊用各自的 `updated_at`，相同时间用 ID 稳定排序。小标签仅用于子项及非默认助手的顶层旧直聊。页面刷新和任务完成后重新加载并更新原行。子会话仍绑定实际专家，管理端已有 `agent_id` 过滤可以查询到。

**搜索。** #225 的 `api_search_topics` 按认证入口选择范围。主站固定本人、非预览及现有可见来源 Web、Widget、远程，省去按助手的过滤及权限查询。主站即使收到旧链接传来的 `agent_id` 也按本人范围搜索。Widget 继续用原校验和过滤。两者共用标题、消息、分页与高亮逻辑。主站搜索空输入沿用本人列表的默认查询，不使它受侧栏 Web 分组限制。点选搜索结果沿用 `message_id`、`pendingFocus` 和 `dataagent-ready` 的跨页定位。

**入口与跳转。** `NL2SqlChatV2.vue` 的侧栏提供「新对话」、搜索和历史。移除 `AgentSelector`、切换助手下拉框、管理员全员列表分支及聊天页按助手命名的栏头和欢迎语。页面直接可输入通用或数据问题，目录加载只影响 `@` 候选。按 `topic_id` 请求本人详情，从返回值取实际 `agent_id`、快照、父关系及权限模式。旧地址的 `agent_id` 不改变话题绑定或个人列表。新对话绑定 `agent_default`，旧直聊用实际助手 ID 加载指令和继续执行。子页用「回复」代替独立发送并保留答卡，回父页后显示可移除的话题引用。聊天页只在历史的小标签、回答的来源和 `@` 列表展示助手名。

**管理与总结。** 当前个人对话页通过 `dataagentApi.listAdminTopics` 渲染跨用户历史，`api/admin_routes.py` 的 `GET /api/v1/nl2sql-admin/topics` 已支持 `agent_id` 和分页。把管理员会话列表移到 `SettingsLayout.vue` 下的「会话记录」（`/settings/topics`），将助手作为筛选项。复用现有列表请求、分页和 `createNl2SqlAuditTransport`，不另建审计 API。管理员链接用 `/settings/topics?topic_id=…` 直接打开只读会话，必要时附 `message_id`。总结会话由 `core/experience.py` 以 `user_id=None` 创建，因此 `digestConversationLocation` 直接指向管理详情，并统一手工总结、知识页和总结来源链接。管理端原有跨用户反馈及来源查看也走管理详情。普通用户的历史、搜索和深链从不调用审计接口。

**消息。** `Composer.vue`、`ConversationRoot.vue`、`useConversation.js` 和 `nl2sqlTransport.js` 让草稿和每个队列项各自保存目标或引用，编辑、出队和首条建话题时一起传递，入队或发送接受后清空本条选择。同步扩展 `runStatus.js`、主站状态映射与重连逻辑，避免将 `waiting_child` 误判为失败。`MessageItem.vue` 对投影卡用子任务 ID，普通卡仍用消息任务 ID。后端 `_project_sdk_records` 与 SDK `streamParser.js` 共用 `contracts/sdk-block-projection/cases.json` 核对实时与历史结果。

### 7. 复用其他入口的历史、轮询和执行日志（P1、P4、P5、P7）

- **Widget。** 复用 `_topic_context_predicate` 检查父子两条记录。本人 Web 和远程话题保留已有可见范围，Widget 来源只允许当前站点的本人话题。按绑定助手查询主项，只扩展到这些主项的可见直接子项，不返回其他专家的直聊。详情、事件流、卡片提交与引用仍用现有 Widget 认证上下文。搜索维持 #225 的绑定助手过滤，分组通过历史打开子项。`WidgetChat.vue` 与主站共用分组、引用及 SDK 卡片，切换详情和回链按话题 ID。子会话用实际绑定加载，答卡发真实子任务 ID。「回复」在 Widget 内回到父会话，发送父话题 ID 和 `quoted_topic_id`，不跳转主站。
- **远程 MCP。** `_wait_for_run` 与 `_run_result` 共用 `ACTIVE_TASK_STATUSES`，将 `waiting_child` 纳入即可保留现有 25 秒等待窗口、进度通知和返回前鉴权。`ask`、`get_run`、`cancel_run` 使用同一个父 `run_id`，已完成后仅返回父轮结果。工具调用被拒时保留既有 `tool.denied`，父子不生成待用户处理的审批或提问。已有取消逻辑通过父子关联停止当前子任务。
- **定时任务。** `current_topic` 沿用原会话快照，`new_topic` 沿用已发布配置。父任务仍拥有原来的 `source_schedule_id`、`source_schedule_log_id` 和队列关联，子任务不复制这些字段，避免子任务提前结算定时执行。`core/session_checkpoint.py` 现有挂卡事务按任务 ID 同步执行日志。投影子卡片时在同一事务通过当前父子关联更新原日志为 `waiting_permission` 或 `waiting_input`，保留父任务 ID 和父话题 ID。持有当前关系的子任务恢复运行时，沿用 `mark_task_running` 的语义将父日志改回 `running`。仅在父轮完成或取消时记录终态。父任务在子卡片期间仍为 `waiting_child`，用户从原「等待处理」记录打开父会话答卡。未挂卡的子任务运行期间日志继续显示「运行中」。

## Risks / Trade-offs

- 自然语言误派 → 通过正向描述和无匹配样例约束路由。P6 离线测试验证给定判断后的拒绝路径与授权边界，无法证明实际模型判断准确率。
- 身份头正确但数据源账号配置错误 → P1 校验模拟下游实际查询日志中的账号，单独标记真实 ODW 或数据库历史未核验。
- Widget 身份信任（#226）→ `core/accounts/service.py` 目前在站点与来源检查后仍信任宿主提供的 `X-DataAgent-User-Id`。默认助手开放委派后，该信任可触达该身份获授权的更多专家、工具和数据。父子会话继续按所有者、站点和专家授权校验。调用方身份验证的修复保留在 #226。
- 等待丢失或重复执行 → 单槽运行、交接提交后重启、并发答卡与迟到完成均用本地故障注入验证。未知写入宁可停止并要求核对。

## Migration Plan

A、B、C 按依赖评审，一次交付。A 的 Alembic 变更接 #225 的 `20261227_000057`（实施时确认唯一最新版本），只新增委派所需的可空列和索引。旧 `agent_default` Web 会话自然成为无子项的主会话，其他旧直聊仍为顶层项。存量数据保留记录 ID、绑定、消息和检查点，无需回填或转换。部署前备份，执行 `alembic upgrade head`，配套发布后端、Pi 和前端。回退时停止接收任务，核对未决写入，按现有迁移约定恢复升级前备份和匹配版本。

## 分 PR 估算

| PR | 范围 | 生产代码增量（行） | 测试增量（行） |
|---|---|---:|---:|
| A | 通用委派、等待与唤醒、远程轮询、定时卡片状态、授权和表结构 | 660–870 | 410–560 |
| B | 引用续聊、Web 与 Widget 历史 API、跨助手搜索 | 250–380 | 155–235 |
| C | 主站、Widget 分组与引用、交互卡、@、管理会话与总结跳转 | 590–800 | 245–395 |
| 合计 | Widget 交互、远程等待和定时状态较修订 2 增加约 250–400 行生产代码 | **1,500–2,050** | **810–1,190** |
