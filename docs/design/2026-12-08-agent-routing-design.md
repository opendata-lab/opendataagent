# 一个会话路由到所有助手设计

日期 2026-12-08，用户已确认四项决定，待 Codex 评审。关联计划 [2026-12-08-agent-routing-plan.md](../plans/2026-12-08-agent-routing-plan.md)。代码依据为本地 `HEAD` 与 `origin/main` 共同指向的 `4a50b11af0faadfdc9baded4a44671a44f42cf1d`。

## 调研：几种方案对比

用户 2026-12-08 提出：在一个会话里完成所有事情，不用切换助手；MCP 只配一个全局入口，在用户有权限的助手之间路由。用户提到的 Muse 指 personal agent 方式。以下来源由 Codex 检索并标注。

| 方案 | 单会话体验与跨域能力 | 权限、成本、故障与 DataAgent 适配 |
| --- | --- | --- |
| **Router／意图分类** | 每轮选一个助手完成整轮。对话入口统一，适合退款、订单状态等边界明确的意图。Dialogflow CX 在当前会话状态内匹配意图并执行对应路由。 | 先按用户授权过滤候选，再分类，执行前复核。规则路由开销低，模型分类会多一次推理。误分会把整轮交给错误助手，跨域问题容易只回答一半。适合作为 DataAgent 单域任务的对照基线。 [Dialogflow CX 意图](https://docs.cloud.google.com/dialogflow/cx/docs/concept/intent) · [Anthropic 路由模式](https://www.anthropic.com/research/building-effective-agents#workflow-routing) |
| **Handoff／交接** | 分诊助手把本轮控制权交给专家，专家直接与用户交谈。适合下一步责任明确、需要专家连续追问的流程。多个专家都要参与时，需要额外约定谁负责汇总。 | 交接前复核目标权限并裁剪交接历史。每次交接可能增加模型调用、上下文和工具初始化。常见故障是来回交接、转交过多历史、用户不知道谁在处理。OpenAI Agents SDK 提供 handoff 输入过滤，Swarm 是该模式的教学实现。DataAgent 可借鉴上下文裁剪和清晰的助手归属。 [Agents SDK Handoffs](https://openai.github.io/openai-agents-python/handoffs/) · [Swarm](https://github.com/openai/swarm) |
| **主助手编排，专业助手作为工具** | 主助手始终负责对话和最终答复，可串行调用多个专家，将第一步的结果交给下一步。Claude Code 给子助手独立上下文和工具，Anthropic Research 由主助手拆题并汇总。LangGraph supervisor、OpenAI `Agent.as_tool()` 和 Google ADK `AgentTool` 都有这一模式。A2A 适用于专家部署在独立服务时。 | 每次委派都要单独验证用户、助手、工具和权限上限。额外模型调用、Pi 启动与上下文会增加延迟和用量。串行会累加耗时，并行会增加资源峰值及状态竞争。常见故障是重复委派、等待卡片、外部写入结果未知，以及汇总夸大子结果。Anthropic 报告其多智能体研究系统约用普通聊天的 15 倍 token，这是该产品的观测值。最适合 DataAgent 的跨域问数与报告。 [Claude Code 子助手](https://code.claude.com/docs/en/sub-agents) · [Anthropic Research](https://www.anthropic.com/research/multi-agent-research-system) · [LangGraph Supervisor](https://github.com/langchain-ai/langgraph-supervisor-py) · [OpenAI 编排](https://openai.github.io/openai-agents-python/multi_agent/) · [Google ADK AgentTool](https://adk.dev/tools/function-tools/#agent-as-a-tool) · [ADK A2A](https://adk.dev/a2a/intro/) |
| **个人助手／Muse 式入口** | 最吻合的公开产品是 Meta Muse。其设计团队描述了一个长期主对话、跨会话记忆和可同时进行的任务。OpenAI Dots 也公开了学习用户偏好的个人助手，其系统卡提及委派子助手。Meta 的公开资料没有说明 Muse 内部如何选择专业助手或传播权限。 | 这种产品形态可承载跨域工作。权限仍要绑定当前用户和每项能力，长期记忆会增加检索、上下文和维护成本。故障包括把过时偏好当成指令、把一个领域的数据带到另一个领域。DataAgent 可采用统一入口和当前话题上下文。跨会话记忆属于独立需求。 [Meta Muse 发布](https://about.fb.com/news/2026/09/introducing-muse-personal-ai-agent/) · [Muse 产品设计](https://introducing-muse.com/) · [OpenAI Dots](https://openai.com/index/introducing-dots/) · [GPT‑6 Astra 系统卡](https://deploymentsafety.openai.com/gpt-6-astra/gpt-6-astra.pdf#page=156) |
| **MCP 聚合** | 一个服务可为每个助手注册工具，也可固定提供 `list_agents` 和 `ask(question, agent_id?)`。前者让客户端直接选专家，工具数量随目录增长，跨域汇总由客户端负责。后者把自动委派放在服务端，显式查目录时多一次调用。Microsoft MCP Gateway 展示了动态路由工具的聚合方式，GitHub MCP Server 用 toolset 限制暴露面。 | `tools/list` 支持分页。2025-11-25 规范定义了 `listChanged` 和变更通知，2026-07-28 规范明确允许按请求凭据返回不同目录，并建议稳定排序。工具清单缓存、命名冲突、授权撤销后客户端仍持有旧清单，都要求调用时重新校验。固定入口更适合 DataAgent 复用网页的路由、权限和会话模型。 [Microsoft MCP Gateway](https://github.com/microsoft/mcp-gateway) · [GitHub MCP toolsets](https://docs.github.com/en/copilot/how-tos/copilot-in-your-ide/customize-copilot/extend-copilot-with-tools-and-context/configure-toolsets) · [MCP 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) · [MCP 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) |

来源说明：Meta Muse 是与描述最吻合的公开产品，其内部专家委派与授权机制无法从公开资料验证。

## 现状

- **助手与授权。** `da_agent_profile` 保存名称、描述、提示词、Skill、MCP、沙箱工具和可见性。`all` 对活跃登录用户开放，`selected` 查 `da_agent_grant` 中的用户或角色授权，活跃管理员可访问所有档案。聊天助手目录已按当前账号过滤。`dataagent-backend/core/agent_profile_service.py:287–294`、`dataagent-backend/core/agent_visibility.py:1–7`、`dataagent-backend/core/accounts/service.py:311–361`、`dataagent-backend/core/accounts/store.py:905–931`、`dataagent-backend/api/admin_routes.py:548–553`
- **话题绑定和执行快照。** 建话题时写入所选助手快照，快照包含提示词、Skill 目录、MCP ID、沙箱工具、环境变量和轮数上限。任务默认继承话题快照，执行时再按快照解析运行资源。发送时若 `agent_id` 与话题绑定不同会被拒绝。任务创建会更新话题唯一的 `current_task_id`，正常提交还会添加一条用户消息和一条助手占位。`dataagent-backend/core/agent_profile_service.py:218–236`、`dataagent-backend/core/topic_task_store.py:583–628,1432–1494`、`dataagent-backend/core/task_submission_service.py:81–122`、`dataagent-backend/core/task_executor.py:95–98,153–182`
- **Pi 和卡片。** 协调器复核话题所有者对任务助手的访问，使用任务租约及并发信号量，每段启动一个 Pi 子进程。沙箱按需启动，挂起交互后释放。MySQL 检查点以 `topic_id` 为主键，事务保存 Pi entries、版本、交互卡和任务等待状态。回答或审批把原任务置回 `waiting`，恢复时读取检查点。已审批的 MCP 操作有单次领取和结果记录。`dataagent-backend/core/task_coordinator.py:35–51,172–259`、`dataagent-backend/core/pi_runtime.py:371–378,433–444,509–520`、`dataagent-backend/core/session_checkpoint.py:13–68,70–112`、`dataagent-backend/core/topic_task_store.py:1904–1937`
- **超时和流。** `agent_timeout_seconds` 默认 1800 秒，空闲超时默认 300 秒，SQL 读／写默认 300／60 秒。每段启动时扣除前段用量，并按剩余时间夹住工具超时。前端 SSE 用 `fetch` 请求 `/tasks/{task_id}/sdk-events/stream`，主会话与远程 MCP 的代理示例均设 1860 秒读写超时。`dataagent-backend/config.py:35–49,91,218–235`、`dataagent-backend/core/task_submission_service.py:19–26`、`dataagent-backend/core/task_executor.py:112–131,185–191`、`dataagent-frontend/src/api/nl2sql.js:234–247`、`deploy/docker/nginx/default.conf.example:66–92`
- **主站和 Widget。** 主站已用共享 `<dataagent-conversation>`，话题列表、建话题和发消息仍按助手组织。Widget 建话题入口要求提供 `agent_id`。Widget 统一（PR #116，[设计](2026-12-08-widget-conversation-unification-design.md)）把 Widget 接到共享 SDK 与 transport，是路由 UI 的依赖。`dataagent-frontend/src/views/intelligence/NL2SqlChatV2.vue:216–246,696–722,1025–1053`、`dataagent-frontend/src/views/intelligence/nl2sqlTransport.js:90–109`、`dataagent-frontend/src/widget/WidgetChat.vue:515–544`、`dataagent-backend/api/routes.py:127–150`、`docs/design/2026-12-08-widget-conversation-unification-design.md:6–18`
- **对外 MCP。** 每个助手有 `/api/v1/remote-agents/{agent_id}/mcp`。令牌已归个人，连接时校验活跃账号、助手访问权及 `remote_mcp_enabled`。`ask` 按助手与用户给幂等键划域，运行采用 `interactive=False`。默认最多等待 900 秒，也可立即取 `run_id` 再用 `get_run`。线程、运行、附件按当前助手和所有者校验。`dataagent-backend/core/remote_mcp_policy.py:10–24`、`dataagent-backend/core/accounts/service.py:273–304`、`dataagent-backend/api/remote_mcp.py:48–59,99–121,173–267,321–396,436–443`

## 问题与方案选择

目前会话的助手字段同时决定历史归属和执行配置。需要从两个数据域取数再合成报告时，用户要换话题并转述中间结果。MCP 客户端也要分别配置 URL，由客户端发现和串联专家。直接在同一个话题里创建普通子任务会争用当前任务指针、会话检查点与工作区。

| 备选 | 在 DataAgent 中的取舍 |
| --- | --- |
| 每轮选一个助手 | 改动集中，能解决跨轮切换。单轮跨域查询、报告合成仍要用户拆题。 |
| Handoff | 专家直接追问较自然。交接后需要额外设计跨域历史传播、控制权回收和最终答复归属。 |
| 主助手加委派工具 | 同一轮能串多个专家，主助手负责最终答案，专家保留独立配置。需要实现可恢复的段切换、权限传播和统一事件投影。 |
| 完整个人助手或仅做 MCP 聚合 | 个人记忆会增加独立的数据生命周期。仅聚合 MCP 可减少配置，网页与外部客户端仍各自编排。 |

**推荐主助手编排，网页、Widget 和全局 MCP 复用同一后端执行入口。** 主助手持有当前话题上下文，用一个 `delegate_agent` 工具调用授权专家。单个用户回合对应一个平台任务、一个事件游标和一条最终助手消息。同一时刻只执行一段（串行），每轮最多委派次数由全局配置项控制，默认 3，可覆盖「A 域取数 → B 域取数或校验 → 出报告」（用户 2026-12-08 决定）。

## 执行、上下文与文件

1. **建话题和发消息。** 新的通用入口默认「自动」。自动话题以平台编排器为根，根只持有路由、计划和澄清能力。用户本轮显式 `@助手` 时，服务端验证 ID，固定本轮唯一的专家，主助手仍负责汇总。下一轮恢复自动。没有合适专家时，主助手可回答无需业务数据的问题，或询问缺少的业务范围。
2. **启动委派。** 后端校验调用方、目标、限额与文件引用，冻结目标助手的已发布快照。Pi 将委派请求和主助手 checkpoint 交回后端，结束当前段。后端用同一 `task_id` 启动独立的专家 Pi 段，使用目标快照解析 prompt、Skill、MCP、沙箱工具，以话题所有者的身份执行。专家段不注册委派工具。无需创建普通子 task 或子 topic，也无需在父段占住进程和并发配额时等待子段。
3. **交接上下文。** 主助手传子问题、必要背景和允许使用的文件引用。专家从独立上下文启动，接收前置专家结果时仅传满足本步所需的摘要或文件。回传状态、结论、来源／查询口径、图表或文件引用及已知限制。后端注入与原委派调用 ID 对应的有效工具结果，再恢复主助手。Pi 的 tool-call/result 恢复语义列为实施前闸门。
4. **工作区。** 话题对用户仍提供一个文件区。每次委派使用话题下的独立工作目录与结果目录，由后端按清单复制获准输入，输出经路径、大小和类型校验后发布到话题内按委派编号组织的目录。其它委派须显式引用已发布附件。避免直接给专家挂载整个话题的可写目录或旧 `/mnt/results`。新文件按委派 ID 与清单登记，重试不能重复发布。现有路径基线见 `dataagent-backend/core/topic_workspace.py:59–78`、`dataagent-backend/core/sandbox_config.py:61–70`、`dataagent-runtime-pi/src/sandbox/docker-sandbox-manager.ts:84–93`。
5. **持久化与失败。** 保留每话题一行 checkpoint。版本化 `state_json` 保存主助手暂停状态、当前专家状态、调用 ID、预算和待处理交互。一次交接事务写入下一状态与持久事件，同一委派 ID 可去重。已完成专家的 checkpoint 可释放，调用摘要和产物归属可审计。用户取消、租约丢失或总预算耗尽时结束整个任务。确定失败可交给主助手说明缺口并汇总已有结果。外部写入结果未知时挂起整轮，沿用当前避免盲目重放的语义。`dataagent-backend/core/task_coordinator.py:458–475`

## 权限与交互

- **目录和运行复核。** 主站与通用 Widget 使用活跃用户可访问的已发布助手，排除内部摘要助手及草稿预览。全局 MCP 与网页使用同一份可见目录，不再有逐助手的 MCP 开关（用户 2026-12-08 决定，见下方「MCP 发布开关」）。目录对模型和客户端只提供 ID、名称、描述。提交显式目标、接受委派、恢复卡片及执行已审批操作前重新验证。权限在等待期间撤销则关闭卡片，按权限错误结束对应执行。目标不可见、已删除或已取消发布统一返回不可用，避免泄露其身份。工具层继续使用各数据源自己的身份与授权。
- **权限模式上限。** 以本轮父级执行许可、入口策略和专家工具配置取交集，按具体操作判断。父级 `plan` 未批准时，专家仅可执行受控读取，禁用 shell、写文件和可变更的 MCP 操作。主助手统一发起计划审批，批准后可达 `acceptEdits` 的上限。`default` 的高风险动作仍需逐次审批，`acceptEdits` 仍确认破坏性动作。现有会话记住的工具许可不带入自动委派，专家卡片不提供「本会话记住」。`bypassPermissions` 仅随用户明确选择的父模式生效。恢复时可收紧既有上限，更宽的模式选择从下轮开始生效。现有权限判断与工具恢复入口见 `dataagent-runtime-pi/src/kernel/cell.ts:357–399,467–502`。
- **同一会话的卡片。** 专家问答和权限卡沿用原 `task_id` 和现有提交接口，卡片附带 `delegation_id`、专家名、`request_id`。事务校验卡片仍属于当前委派，仅接受一次，先恢复该专家，随后恢复主助手。卡片未处理时「调用 XX 助手」自动展开并可操作，重连后恢复同一张卡。自动话题的主计划须显式批准，普通问答沿用现有问答超时策略。现有路由与 SDK 提交点见 `dataagent-backend/api/routes.py:521–629`、`dataagent-frontend/packages/agent-conversation/src/ui/ConversationRoot.vue:164–189`。
- **MCP 无人值守。** MCP 发起的运行采用 `interactive=False` 和 `default` 上限，即使同一话题在网页中曾切换权限模式。需要用户回答或批准才能完成时，返回结构化的所需信息和下一步，用户可以补全输入或到网页发起交互轮。当前 MCP 调用不留下等待卡片。令牌撤销拒绝后续 MCP 请求。已受理运行继续遵守账号和助手的实时授权。

## 预算与超时

所有主助手段、专家段、段间准备与结果整理共用一个 `agent_timeout_seconds`、一个总轮数和一个总工具调用计数。专家取自身轮数上限与任务剩余轮数的较小值。卡片等待从执行预算中扣除计时，卡片有独立的交互策略。运行中复用现有空闲超时，只有真实模型、工具或持久化进度能续计，SSE 心跳只维持连接。

SQL／MCP 读写及 Bash 超时取配置值与剩余预算的较小值。保留当前默认值，部署校验 SSE 和 MCP 代理读写超时都大于任务上限。MCP 同步等待到上限后返回同一个 `run_id`，`get_run` 续取。优先通过精简目录、减少重复委派和缩短交接上下文降低延迟。`AGENTS.md:65–79`、`dataagent-backend/core/pi_runtime.py:408–415`、`dataagent-runtime-pi/src/kernel/cell.ts:161–166`

## 路由质量与界面

- 复用助手 `description`。发布界面提示写明业务范围、适用问题、可产出结果和易混边界，例如区分「工作流发布统计」和「工作流运行告警」。目录稳定排序。一问覆盖多个领域时先拆任务，范围不明时用卡片澄清。用真实问数样例测选对率、越权候选数、平均委派次数、P95 时间和模型用量。`dataagent-backend/models/schemas.py:366–377`、`dataagent-frontend/src/views/intelligence/AgentDetailView.vue:172–175`
- 自动话题的共享 Composer 提供「自动」和一轮有效的 `@助手`，通过目录选择绑定 ID。队列、编辑、重试、首个附件上传及输入法组合输入保留正确的本轮选择。宿主侧栏显示话题类型，选择专家不切换话题。已有指定助手话题、深链和预览继续按原绑定。
- 共享 SDK 在同一条助手消息里渲染可折叠的「调用 XX 助手」。显示执行中、等用户、完成或失败，展开可查看卡片和可展示的结果。委派状态、卡片和产物用同一持久事件重放，专家段终态只关闭自身区块，由主助手终态结束整轮。后端历史投影和前端实时 reducer 共用契约用例。`dataagent-backend/core/topic_task_store.py:82–391`、`dataagent-frontend/packages/agent-conversation/src/core/agentEvents/reducer.js:1–13`、`contracts/sdk-block-projection/cases.json`

## API、存储与全局 MCP

| 接口或数据 | 草案 |
| --- | --- |
| 话题 | `POST /api/v1/nl2sql/topics` 增加 `routing_mode: fixed\|auto`。缺省为 `fixed`，新版通用界面显式发送 `auto`。创建 `auto` 时不接受固定 `agent_id`。列表与详情返回 `routing_mode`。话题模式创建后固定，既有话题无需改写。Widget 按现有站点身份和所有者规则访问。 |
| 发送 | `deliver-message` 为自动话题增加可选 `target_agent_id` 与结构化文件引用。现有 `agent_id` 保留固定话题语义。自动话题同一时刻只接收一个未完成任务，事务锁定话题行并检查状态，避免两次发送争用同一检查点。状态、取消、事件和卡片 URL 沿用现有契约。 |
| 存储和事件 | `da_agent_topic` 增加 `routing_mode`，`da_agent_task` 保存每轮输入选项。自动话题使用保留的内部编排器标识和非空快照，标识不进入公开助手目录，也不触发默认助手回填。委派进度事件与卡片用 `delegation_id` 关联，保留 `engine_kind=pi_agent_core` 与原有顶层状态。任务级 prompt 审计保存主助手的 prompt 归属，专家快照单独关联委派，避免后启动的段覆盖任务指针。现有回填与审计写入见 `dataagent-backend/core/agent_profile_service.py:459–487`、`dataagent-backend/core/topic_task_store.py:1622–1656`。 |
| MCP 入口 | 新增 `POST /api/v1/remote-agents/mcp` 的 Streamable HTTP 入口，沿用同一 Bearer 个人令牌、Origin 校验和代理前缀。固定注册 `list_agents`、`ask`、`get_run`、`list_threads`、`get_thread`、`feedback`。`list_agents` 分页返回当前可用目录，`tools/list` 无需随助手增删变化。原助手 URL 保留既有客户端契约，产品界面默认给出统一地址。 |
| MCP 发送和重试 | `ask(question, agent_id?, request_key, thread_id?, background=false)`。省略 `agent_id` 时自动路由，指定时固定本轮专家。后续调用用同一个 `thread_id`，可以改变下一轮目标。键按用户和全局入口命名空间去重，校验问题、线程和目标参数一致。首次建话题、任务和消息须支持同键并发与断线重试。 |
| MCP 历史和附件 | 全局工具访问本人经全局入口创建的自动话题。取历史、运行和附件时复核贡献专家的当前访问权，防止撤权后通过 `run_id` 或下载路径绕开检查。任一贡献助手被撤权的线程从全局 MCP 列表隐藏。网页所有者可查看已交付历史，新一轮的候选仍用当前权限。通过网页续聊远程自动话题时按当前可见目录路由。 |

## 代价与已定事项

- 每次委派要保存和恢复 Pi 段，启动开销对短问答更明显。验收短问与多助手任务的延迟、用量及结果完整性。
- **MCP 发布开关（已决定）。** 用户 2026-12-08 决定去掉逐助手的「MCP 访问」开关（`da_agent_profile.remote_mcp_enabled`）：用户在网页上能看到、能用的助手，经个人令牌在 MCP 里同样可用，全局入口按这份目录路由；单助手 URL 也只校验账号与助手访问权。理由：可见性与授权（`all`／`selected` 授权）已经决定谁能用哪个助手，再加一个开关是第二套规则，容易与网页不一致。删除开关需要 Alembic 迁移删列，并去掉配置页开关、管理接口与草稿发布中的该字段。
- **旧会话不转换（已决定）。** 用户 2026-12-08 决定：既有话题保持原绑定助手，不原地转换为自动话题，也不在全局 MCP 内续接旧单助手 MCP 线程；新建话题默认「自动」。旧 MCP URL 与显式指定助手的 Widget 宿主保持可用。会话列表用标签区分「自动」与固定助手。理由：旧话题的执行快照、历史和权限按单助手保存，原地转换要改数据并可能改变既有行为，收益小，用户新开会话即可使用自动路由；不迁移数据，回退简单。
- **撤权不追溯，新动作按当前权限（已决定）。** 用户 2026-12-08 决定：会话所有者在网页仍可查看、下载已交付的回答和文件，与现在撤权不删除已有会话的行为一致；撤权后新一轮不再路由到该助手，等待中的卡片关闭，经 MCP 读取历史、运行和附件时按当前权限重新校验。主助手后续上下文中已有的结果不追溯清除（用户已获得这些内容）。跨会话个人记忆不在本次交付范围。
- **委派次数（已决定）。** 默认每轮最多 3 次，作为全局配置项，不按助手配置；只做串行，不做并行（并行会争用同一话题的检查点与工作区）。上线后按实际委派次数分布和耗时调整；所有段共用 `agent_timeout_seconds`，调高次数不会突破单轮总时长。
