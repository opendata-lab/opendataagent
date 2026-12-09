# 一个会话路由到所有助手设计

日期 2026-12-08，用户已确认四项决定，已按 Codex 两轮评审修订，待用户评审。关联计划 [2026-12-08-agent-routing-plan.md](../plans/2026-12-08-agent-routing-plan.md)。代码依据为本地 `HEAD` 与 `origin/main` 共同指向的 `4a50b11af0faadfdc9baded4a44671a44f42cf1d`。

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

- **助手与授权。** `da_agent_profile` 保存名称、描述、提示词、Skill、MCP、沙箱工具和可见性。`all` 对活跃登录用户开放，`selected` 查 `da_agent_grant` 中的用户或角色授权，活跃管理员可访问所有档案。当前聊天目录 `GET /api/v1/dataagent/agents` 对管理员直接返回全部档案，包含内置经验总结助手（`DIGEST_AGENT_ID`）。`dataagent-backend/core/agent_profile_service.py:287–294`、`dataagent-backend/core/agent_visibility.py:1–7`、`dataagent-backend/core/accounts/service.py:311–361`、`dataagent-backend/core/accounts/store.py:905–931`、`dataagent-backend/api/admin_routes.py:548–553`、`dataagent-backend/core/experience.py:43`
- **话题绑定、队列和执行快照。** 建话题时写入所选助手快照，快照包含提示词、Skill 目录、MCP ID、沙箱工具、环境变量和轮数上限。任务默认继承话题快照，执行时按 `topic_id` 跨轮读取检查点、将快照 `env_vars` 注入沙箱，并从话题加载已记住的 MCP 审批（即使 `interactive=False`）。发送时若 `agent_id` 与话题绑定不同会被拒绝。消息队列当前只保存 `message_type` 和 `message_content`，没有路由选项字段。`dataagent-backend/core/agent_profile_service.py:218–236`、`dataagent-backend/core/topic_task_store.py:583–628,1432–1494,2459`、`dataagent-backend/core/task_submission_service.py:81–122`、`dataagent-backend/core/task_executor.py:95–100,124–132,153–182`、`dataagent-runtime-pi/src/kernel/cell.ts:367–370`
- **Pi 和卡片。** 协调器复核话题所有者对任务助手的访问，使用任务租约及并发信号量，每段启动一个 Pi 子进程。沙箱按需启动，挂起交互后释放。MySQL 检查点以 `topic_id` 为主键，事务保存 Pi entries、版本、交互卡和任务等待状态。回答或审批把原任务置回 `waiting`，恢复时将答复或审批结果拼入 `prompt()`。当前 `run.completed` 会直接结束平台任务，租约过期的 `running` 任务统一置为 `suspended`；`sandbox_tools: []` 在 Pi 中被视为未限制而注册全部沙箱工具。`dataagent-backend/core/task_coordinator.py:35–51,172–259,458–475`、`dataagent-backend/core/pi_runtime.py:371–378,433–455,509–520`、`dataagent-backend/core/session_checkpoint.py:13–68,70–112`、`dataagent-backend/core/topic_task_store.py:1904–1937`、`dataagent-runtime-pi/src/kernel/cell.ts:184,466–482`
- **超时和流。** `agent_timeout_seconds` 默认 1800 秒，空闲超时默认 300 秒，SQL 读／写默认 300／60 秒。每段启动时扣除前段用量，并按剩余时间夹住工具超时。当前循环收到任意 Pi 帧都会刷新空闲计时 `last_activity`。前端 SSE 用 `fetch` 请求 `/tasks/{task_id}/sdk-events/stream`，主会话与远程 MCP 的代理示例均设 1860 秒读写超时。`dataagent-backend/config.py:35–49,91,218–235`、`dataagent-backend/core/task_submission_service.py:19–26`、`dataagent-backend/core/task_executor.py:112–131,185–191`、`dataagent-backend/core/pi_runtime.py:399–428`、`dataagent-frontend/src/api/nl2sql.js:234–247`、`deploy/docker/nginx/default.conf.example:66–92`
- **主站、Widget 与外部 SDK 消费方。** 主站已用共享 `<dataagent-conversation>`，话题列表、建话题和发消息仍按助手组织。Widget 建话题入口当前拒绝缺少 `agent_id` 的请求。Widget 统一（PR #116，[设计](2026-12-08-widget-conversation-unification-design.md)）把 Widget 接到共享 SDK 与 transport，是本次发布的前置条件。外部消费方如 OntoFoundry（本地 `origin/main` `94cff45d`）固定使用 SDK `0.4.0` 与自定义 transport，其 BFF 在建话题和发消息时均显式发送 `agent_id`。`dataagent-frontend/src/views/intelligence/NL2SqlChatV2.vue:216–246,696–722,1025–1053`、`dataagent-frontend/src/views/intelligence/nl2sqlTransport.js:90–109`、`dataagent-frontend/src/widget/WidgetChat.vue:515–544`、`dataagent-backend/api/routes.py:127–150`、`docs/design/2026-12-08-widget-conversation-unification-design.md:6–18`
- **对外 MCP。** 每个助手有 `/api/v1/remote-agents/{agent_id}/mcp`。令牌已归个人，连接时校验活跃账号、助手访问权及 `remote_mcp_enabled`（该开关由独立管理接口 `set_remote_mcp` 变更，草稿发布在更新已有档案时保留线上值）。`ask` 按助手与用户给幂等键划域，支持同键重放，运行采用 `interactive=False`。默认最多等待 900 秒，也可立即取 `run_id` 再用 `get_run`。旧单助手线程查询复用的 store scope 会对管理员放行其本人的网页草稿预览话题。`dataagent-backend/core/remote_mcp_policy.py:10–24`、`dataagent-backend/core/accounts/service.py:273–304`、`dataagent-backend/core/agent_draft_service.py:210–223`、`dataagent-backend/core/agent_profile_service.py:375–396`、`dataagent-backend/core/topic_task_store.py:484–495`、`dataagent-backend/api/remote_mcp.py:48–59,99–121,173–267,321–396,436–443`

## 问题与方案选择

目前会话的助手字段同时决定历史归属和执行配置。需要从两个数据域取数再合成报告时，用户要换话题并转述中间结果。MCP 客户端也要分别配置 URL，由客户端发现和串联专家。直接在同一个话题里创建普通子任务会争用当前任务指针、会话检查点与工作区。

| 备选 | 在 DataAgent 中的取舍 |
| --- | --- |
| 每轮选一个助手 | 改动集中，能解决跨轮切换。单轮跨域查询、报告合成仍要用户拆题。 |
| Handoff | 专家直接追问较自然。交接后需要额外设计跨域历史传播、控制权回收和最终答复归属。 |
| 主助手加委派工具 | 同一轮能串多个专家，主助手负责最终答案，专家保留独立配置。需要实现可恢复的段切换、权限传播和统一事件投影。 |
| 完整个人助手或仅做 MCP 聚合 | 个人记忆会增加独立的数据生命周期。仅聚合 MCP 可减少配置，网页与外部客户端仍各自编排。 |

**推荐主助手编排，网页、Widget 和全局 MCP 复用同一后端执行入口。** 主助手持有当前话题上下文，用一个 `delegate_agent` 工具调用授权专家。单个用户回合对应一个平台任务、一个事件游标和一条最终助手消息。同一时刻只执行一段（串行），每轮最多委派次数由全局配置项控制，默认 3，可覆盖「A 域取数 → B 域取数或校验 → 出报告」（用户 2026-12-08 决定）。

## 架构取舍与主流对比

经架构评审确认，本方案整体为中高复杂度。**结论：保留主助手编排与串行 Pi 段交接，将实现收敛为固定两层的可恢复调用**——一个话题、一轮一个 `task_id`、一个主助手根、至多一个正在执行的专家，不引入通用调用栈或子任务调度。

| 复杂点 | 同等用户结果下收敛边界 |
| --- | --- |
| **Pi 段切换和 checkpoint 回交** | 全程顺利时同进程 `await` 可省去父段重启与中间快照往返，但要保留等卡释放资源、重启恢复与未知写入不重放，仍须持久化父调用与专家状态。沿用现有段生命周期，仅存一个待完成的父调用和一个活跃专家。 |
| **专家卡片上浮** | 复用原 `task_id`、卡片提交接口与等待事务，仅补委派归属及答卡／审批前的授权复核。同一时刻只挂一张卡；全局 MCP 维持无人值守并返回结构化需求。 |
| **工作区和清单** | 保留专家独立挂载（避免可写 Bash 越权读取未显式交接的目录）。清单只记录获准输入与已发布产物，以 `delegation_id` 和确定性路径去重，文件落盘校验后再登记为可见。 |
| **事件投影** | 保留单个任务游标，沿用卡片与工具事件并补委派归属及起止状态。后端统一映射专家段终态，由任务层在主助手结束时发出整轮终态；实时与历史投影共用契约用例。 |
| **全局 MCP** | 固定工具集已足够简单：`list_agents` 复用统一公开目录，`ask` 走同一任务入口，旧 URL 复用同一授权服务。核心工作量在同键并发去重，以及续问、重放、`get_run`、历史和附件读取时的实时来源授权复核。 |
| **统一权限与预算** | 后端持有一份任务级剩余时长、轮数、工具次数与委派次数，每段只消费余额并扣除卡片等待时长。能力交集同时落在注册与执行两处，严格区分旧配置的空列表与计算出的空交集。 |

- **主流架构对比。**
  - **Claude Code／Agent SDK**：为子助手提供独立上下文和工具范围；前台子助手阻塞主会话并上浮权限提示，Agent SDK 还描述了后台启动、需要结果时再等待的模式。公开文档确认了等待与回传契约，未说明子助手的 OS 进程布局。[Claude Code 子助手](https://code.claude.com/docs/en/sub-agents#run-subagents-in-foreground-or-background) · [Agent SDK 子助手](https://code.claude.com/docs/en/agent-sdk/subagents#choose-whether-claude-waits-for-subagents)
  - **OpenAI Agents SDK**：`Agent.as_tool()` 在工具内 `await Runner.run()` 并由主助手汇总；Handoff 切换当前负责回答的 agent。嵌套工具审批可上浮至外层 `RunState`，序列化状态内含嵌套恢复信息——表明同进程等待也能支持持久恢复，前提是框架自建完整嵌套恢复协议。[编排文档](https://openai.github.io/openai-agents-python/multi_agent/) · [工具实现](https://github.com/openai/openai-agents-python/blob/main/src/agents/agent.py#L1011) · [审批与恢复](https://openai.github.io/openai-agents-python/human_in_the_loop/)
  - **LangGraph**：`langgraph-supervisor` 原采用图内 handoff，项目当前推荐多数场景直接将专家包装为工具；可中断子图依赖父图 checkpointer 为每次调用保存独立状态。DataAgent 的串行段切换承担相同的持久化职责。[Supervisor 项目](https://github.com/langchain-ai/langgraph-supervisor-py) · [子图持久化](https://docs.langchain.com/oss/python/langgraph/use-subgraphs#subgraph-persistence)
  - **Google ADK**：常规 `AgentTool` 在本地启动嵌套 `Runner` 和临时 session，源码处理了未完成的长交互，但临时 session 丢弃后该路径无法续接；A2A 面向独立部署、网络通信的专家，本案无此需求。[AgentTool 源码](https://github.com/google/adk-python/blob/main/src/google/adk/tools/agent_tool.py#L326) · [长交互处理](https://github.com/google/adk-python/blob/main/src/google/adk/tools/agent_tool.py#L436) · [A2A 适用场景](https://adk.dev/a2a/intro/)
- **为何保留串行段交接而非同进程 `await`。** 当前控制面为每段启动一个 Pi，挂卡前在事务内提交 checkpoint 与等待状态，Pi 退出前关闭沙箱与 MCP（`dataagent-backend/core/pi_runtime.py:366`、`dataagent-backend/core/session_checkpoint.py:27`、`dataagent-runtime-pi/src/kernel/cell.ts:563`）。同一 Pi 内嵌双 session 仅在全程顺利时省去 Node 启动、父 session 重建与中间往返（专家模型调用和专属资源初始化仍在）；一旦遇卡片，进程内 Promise 无法跨重启，仍须持久化两份会话状态和调用位置再释放资源。把嵌套调度与恢复引入 Cell 改动面更大，且目前没有实测收益支撑。
- **Pi 1.4.0 复用与边界。** Pi 1.4.0 公开 SDK 和内置工具无原生子助手或可持久恢复嵌套调度，附带的 `subagent` 仅是通过 `spawn` 启动 `pi --mode json -p --no-session` 的示例扩展。本方案直接复用现有组件：
  - `createDataAgentSession` 按 session 实例化独立 prompt、Skill loader、内存 manager 和自定义工具（`dataagent-runtime-pi/src/kernel/sdk-session.ts:9`）；
  - 按连接返回的 MCP client 集（`dataagent-runtime-pi/src/mcp/mcp-client.ts:265`）；
  - 按实例构造的沙箱与结果目录（`dataagent-runtime-pi/src/kernel/cell.ts:161`、`dataagent-runtime-pi/src/context/result-files.ts:6`）；
  - 卡片 `park` 与后端 checkpoint 等待事务（`dataagent-runtime-pi/src/kernel/cell.ts:390`、`dataagent-backend/core/session_checkpoint.py:27`）；
  - `UiToolResultRegistry` 与 normalizer 展示结果缓存（`dataagent-runtime-pi/src/kernel/ui-tool-result-registry.ts:11`、`dataagent-runtime-pi/src/kernel/event-normalizer.ts:195`）。
  - **改造注意点**：`main.ts` 和帧协议当前面向单活动 Cell，provider 凭据 resolver 从进程环境读取（`dataagent-runtime-pi/src/main.ts:16`、`dataagent-runtime-pi/src/protocol/frames.ts:17`、`dataagent-runtime-pi/src/providers/stream-fn-resolver.ts:112`）；每个 `RunStateMachine` 从零计数，直接合流两个实例会触发后端序号去重（`dataagent-runtime-pi/src/kernel/run-state-machine.ts:21`、`dataagent-backend/core/pi_event_writer.py:63`），因此由后端继续统一段间事件游标与序号映射；`sandbox_tools: []` 在 `dataagent-runtime-pi/src/kernel/cell.ts:184` 当前表示全部工具，空权限交集必须单独显式表达。

## 执行、上下文与文件

1. **建话题和发消息。** 新的通用入口默认「自动」。自动话题以平台编排器为根，根只持有路由、计划和澄清能力。用户本轮显式 `@助手` 时，服务端验证 ID，固定本轮唯一的专家，主助手仍负责汇总。下一轮恢复自动。没有合适专家时，主助手可回答无需业务数据的问题，或询问缺少的业务范围。
2. **启动委派。** 后端校验调用方、目标、限额与文件引用，冻结目标助手的已发布快照。Pi 将委派请求、原委派 `toolCallId` 和主助手 checkpoint 交回后端，结束当前段。后端用同一 `task_id` 启动独立的专家 Pi 段，使用目标快照解析 prompt、Skill、MCP、沙箱工具，以话题所有者的身份执行。专家段不注册委派工具。无需创建普通子 task 或子 topic，也无需在父段占住进程和并发配额时等待子段。
3. **交接上下文与原生工具结果恢复。** 主助手传子问题、必要背景和允许使用的文件引用。专家从独立上下文启动，接收前置专家结果时仅传满足本步所需的摘要或文件。回传状态、结论、来源／查询口径、图表或文件引用及已知限制。若主助手同一 assistant turn 中同时发出 `delegate_agent` 和其它并列工具调用，须在交接前收尾本批非委派调用；恢复主助手时，在恢复分支上按原 `toolCallId` 替换委派占位 `toolResult`（保持同批工具结果顺序），以原生工具结果语义恰好注入一次（exactly-once），而不是像现有卡片恢复那样把结果拼入新的 user `prompt()`（`dataagent-runtime-pi/src/kernel/cell.ts:466–482`）。Pi 的 `Agent.continue()` 与 `AgentSession` 重试、压缩及收尾行为列为实施前闸门。
4. **工作区与文件登记契约。** 话题对用户仍提供一个文件区。每次委派使用话题下的独立工作目录与结果目录，由后端按清单复制获准输入；输出经路径、大小和类型校验落盘后，再在事务内按 `delegation_id` 和确定性路径登记为话题可见产物。其它委派须显式引用已发布附件，避免直接给专家挂载整个话题的可写目录或旧 `/mnt/results`。重试以已登记结果为准，不重复发布；显式处理「文件已落盘但登记事务未提交」场景（对外不可见，可安全清理或按幂等路径重登）。现有路径基线见 `dataagent-backend/core/topic_workspace.py:59–78`、`dataagent-backend/core/sandbox_config.py:61–70`、`dataagent-runtime-pi/src/sandbox/docker-sandbox-manager.ts:84–93`。
5. **持久化与恢复契约。** 保留每话题一行 checkpoint（`dataagent-backend/core/session_checkpoint.py:27`），明确两层状态边界与故障恢复协议：
   - **持久状态划分**：版本化 `state_json` 区分跨轮保留的根主助手 entries（只保留已完成轮次与已回交的委派结果），与单轮在途的活跃专家状态（`delegation_id`、原委派 `toolCallId`、专家快照标识、专家 checkpoint `entries/leaf_id`、待处理交互卡、累计预算与轮次）；同一时刻至多一个活跃专家，专家完成后可释放其 checkpoint，调用摘要和产物归属持续留存供审计与权限复核。
   - **提交校验**：每次交接、挂卡或回写 checkpoint 事务必须同时校验当前 `lease_owner` 与期望 `checkpoint_version`，租约丢失或版本冲突时拒绝写入并终止当前段。
   - **段终态与任务终态分离**：专家段的 `run.completed` 或失败是**段事件**，不直接结束平台任务（区别于当前 `dataagent-backend/core/pi_runtime.py:451`）；只有主助手段终态才完成整轮任务。
   - **崩溃恢复边界**：已提交「待启动专家」「专家等待卡片」「专家结果已落库待恢复主助手」三类交接点在进程崩溃或租约过期后可按幂等状态恢复续跑；未提交点按幂等判定或挂起；外部写入结果未知时挂起整轮，沿用当前避免盲目重放的语义（`dataagent-backend/core/task_coordinator.py:458–475`）。用户取消、租约丢失或总预算耗尽时结束整个任务；确定的专家失败可交回主助手说明缺口并汇总已有结果。实施闸门须覆盖每个交接提交点前后两侧的崩溃测试，以及前一段释放租约期间的快速答卡竞态测试。

## 权限与交互

- **统一公开助手判定与运行复核。** 抽出一份共享的「公开助手」判定，统一用于网页助手目录（替换当前 `dataagent-backend/api/admin_routes.py:548–553` 对管理员返回全量档案的行为）、Widget、显式目标（`@助手`）、委派候选、全局 MCP 与旧单助手 MCP 入口。判定同时要求活跃账号、助手可见／已授权、已发布，并排除内部经验总结助手（`dataagent-backend/core/experience.py:43` `DIGEST_AGENT_ID`）、内部编排器标识与草稿预览；系统每日总结与管理端草稿预览保持独立入口。两条 MCP 入口在查询线程、运行和附件下载时强制增加 `is_agent_preview = 0` 条件，不复用向管理员暴露自身预览话题的 store scope（`dataagent-backend/core/topic_task_store.py:484–495`）。目录对模型和客户端只提供 ID、名称、描述。提交显式目标、接受委派、恢复卡片及执行已审批操作前重新验证；等待期间撤权则关闭卡片并按权限错误结束对应执行；不可见、已删除或已取消发布统一返回不可用，避免泄露身份。工具层继续使用各数据源自己的身份与授权。
- **权限模式上限与空交集语义。** 以本轮父级执行许可、入口策略和专家工具配置取交集，按具体操作判断，并同时落在工具注册与工具执行两处校验。**空权限交集必须显式表示为零工具授权**（不注册任何沙箱工具），与当前 `dataagent-runtime-pi/src/kernel/cell.ts:184` 将 `sandbox_tools: []` 视为未配置而注册全部沙箱工具的旧语义严格区分。父级 `plan` 未批准时，专家仅可执行受控读取，禁用 shell、写文件和可变更的 MCP 操作；主助手统一发起计划审批，批准后可达 `acceptEdits` 上限。`default` 的高风险动作仍需逐次审批，`acceptEdits` 仍确认破坏性动作。现有会话记住的工具许可不带入自动委派，专家卡片不提供「本会话记住」。`bypassPermissions` 仅随用户明确选择的父模式生效。恢复时可收紧既有上限，更宽的模式选择从下轮开始生效。现有权限判断与工具恢复入口见 `dataagent-runtime-pi/src/kernel/cell.ts:357–399,467–502`。
- **同一会话的卡片。** 专家问答和权限卡沿用原 `task_id` 和现有提交接口，卡片附带 `delegation_id`、专家名、`request_id`。事务校验卡片仍属于当前委派，仅接受一次，先恢复该专家，随后恢复主助手。卡片未处理时「调用 XX 助手」自动展开并可操作，重连后恢复同一张卡。自动话题的主计划须显式批准，普通问答沿用现有问答超时策略。现有路由与 SDK 提交点见 `dataagent-backend/api/routes.py:521–629`、`dataagent-frontend/packages/agent-conversation/src/ui/ConversationRoot.vue:164–189`。
- **MCP 无人值守与去开关安全加固。** 全局 MCP 与旧单助手 URL 发起的运行均采用 `interactive=False` 和 `default` 上限（即使同一话题在网页中曾切换权限模式），并**强制忽略话题历史已记住的工具审批**（不加载 `approved_tools`，修正当前 `dataagent-backend/core/task_executor.py:166` 与 `dataagent-runtime-pi/src/kernel/cell.ts:367–370` 在非交互下仍放行已记住审批的行为）。需要用户回答或批准才能完成时，返回结构化的所需信息和下一步，不留下等待卡片。去掉 `remote_mcp_enabled` 后既有个人令牌（尤其管理员令牌）可调用原先关闭 MCP 开关的助手，而 `dataagent-backend/core/task_executor.py:132` 会将快照 `env_vars` 注入沙箱；切流前须盘点所有原关闭开关的助手档案，将可复用凭据从模型可见的沙箱 `env_vars` 迁出至受控连接器／独立 MCP 服务，无法迁出者书面记录风险并经确认，并用既有管理员令牌验证普通管理员可见助手在无人值守下仍无法执行需审批操作。令牌撤销拒绝后续 MCP 请求，已受理运行继续遵守账号和助手的实时授权。

## 预算与超时

所有主助手段、专家段、段间准备与结果整理共用一个 `agent_timeout_seconds`、一个总轮数和一个总工具调用计数。专家取自身轮数上限与任务剩余轮数的较小值。卡片等待从执行预算中扣除计时，卡片有独立的交互策略。运行中复用现有空闲超时，但**委派工具或运行时的定时心跳帧不得刷新 `last_activity`**（修正当前 `dataagent-backend/core/pi_runtime.py:399–428` 收到任意帧即续计的行为）：只有真实模型输出、工具调用推进或持久化进度才能续计空闲超时，防止专家停滞被心跳掩盖；SSE 心跳只维持连接。

SQL／MCP 读写及 Bash 超时取配置值与剩余预算的较小值。保留当前默认值，部署校验 SSE 和 MCP 代理读写超时都大于任务上限。MCP 同步等待到上限后返回同一个 `run_id`，`get_run` 续取。优先通过精简目录、减少重复委派和缩短交接上下文降低延迟。`AGENTS.md:65–79`、`dataagent-backend/core/pi_runtime.py:408–428`、`dataagent-runtime-pi/src/kernel/cell.ts:161–166`

## 路由质量与界面

- 复用助手 `description`。发布界面提示写明业务范围、适用问题、可产出结果和易混边界，例如区分「工作流发布统计」和「工作流运行告警」。目录稳定排序。一问覆盖多个领域时先拆任务，范围不明时用卡片澄清。用真实问数样例测选对率、越权候选数、平均委派次数、P95 时间和模型用量。`dataagent-backend/models/schemas.py:366–377`、`dataagent-frontend/src/views/intelligence/AgentDetailView.vue:172–175`
- 自动话题的共享 Composer 提供「自动」和一轮有效的 `@助手`，通过目录选择绑定 ID。队列（扩展持久化每条排队消息的 `target_agent_id` 与结构化文件引用，`dataagent-backend/core/topic_task_store.py:2459`）、编辑、重试、首个附件上传及输入法组合输入均保留本轮选择；排队消息在出队派发前重新校验目标助手访问权，目标被撤权时按权限错误拒绝出队，不静默回退自动路由。宿主侧栏显示话题类型，选择专家不切换话题。已有指定助手话题、深链和预览继续按原绑定。共享 SDK 的路由能力对外部消费方为 opt-in，现有固定 SDK `0.4.0` 的消费方（如 OntoFoundry）保持固定话题兼容。
- 共享 SDK 在同一条助手消息里渲染可折叠的「调用 XX 助手」。显示执行中、等用户、完成或失败，展开可查看卡片和可展示的结果。委派状态、卡片和产物用同一持久事件重放，专家段终态只关闭自身区块，由主助手终态结束整轮。后端历史投影和前端实时 reducer 共用契约用例，显式覆盖卡片重连与专家段终态不结束整轮。`dataagent-backend/core/topic_task_store.py:82–391`、`dataagent-frontend/packages/agent-conversation/src/core/agentEvents/reducer.js:1–13`、`contracts/sdk-block-projection/cases.json`

## API、存储与全局 MCP

| 接口或数据 | 草案 |
| --- | --- |
| 话题与 Widget 矩阵 | `POST /api/v1/nl2sql/topics` 增加 `routing_mode: fixed\|auto`。创建矩阵：API 省略 `routing_mode` 默认保持 `fixed`；新版主站与新版通用 Widget 显式发送 `routing_mode=auto` 且不传 `agent_id` 创建自动话题；固定助手的既有 Widget 宿主继续发送 `agent_id` 获得 `fixed` 话题；Widget 省略 `routing_mode` 且缺 `agent_id` 仍按旧契约拒绝（`dataagent-backend/api/routes.py:127–135`）。创建 `auto` 时不接受固定 `agent_id`。列表与详情返回 `routing_mode`，模式创建后固定，既有话题不改写。Widget 按现有站点身份和所有者规则访问，Widget 统一（PR #116）为发布前置条件。 |
| 发送与队列 | `deliver-message` 为自动话题增加可选 `target_agent_id` 与结构化文件引用；现有 `agent_id` 保留固定话题语义。消息队列接口与持久化同步保存 `target_agent_id` 与文件引用（`dataagent-backend/core/topic_task_store.py:2459`），编辑、重试、出队派发透传并在派发时复核目标权限。自动话题同一时刻只接收一个未完成任务，事务锁定话题行并检查状态，避免两次发送争用同一检查点。状态、取消、事件和卡片 URL 沿用现有契约。 |
| 存储和事件 | `da_agent_topic` 增加 `routing_mode`，`da_agent_task` 保存每轮输入选项，`da_agent_message_queue` 保存排队消息的路由目标与文件引用。自动话题使用保留的内部编排器标识和非空快照，标识不进入公开助手目录，也不触发默认助手回填。委派进度事件与卡片用 `delegation_id` 关联，保留 `engine_kind=pi_agent_core` 与原有顶层状态。任务级 prompt 审计保存主助手的 prompt 归属，专家快照单独关联委派，避免后启动的段覆盖任务指针。现有回填与审计写入见 `dataagent-backend/core/agent_profile_service.py:459–487`、`dataagent-backend/core/topic_task_store.py:1622–1656`。 |
| MCP 入口 | 新增 `POST /api/v1/remote-agents/mcp` 的 Streamable HTTP 入口，沿用同一 Bearer 个人令牌、Origin 校验和代理前缀。固定注册 `list_agents`、`ask`、`get_run`、`list_threads`、`get_thread`、`feedback`。`list_agents` 分页返回共享「公开助手」目录，`tools/list` 无需随助手增删变化。原助手 URL 复用同一公开助手判定并保留既有客户端契约，两条入口的线程／运行／下载查询均强制 `is_agent_preview = 0`。产品界面默认给出统一地址。 |
| MCP 发送和重试 | `ask(question, agent_id?, request_key, thread_id?, background=false)`。省略 `agent_id` 时自动路由，指定时固定本轮专家。后续调用用同一个 `thread_id`，可以改变下一轮目标。键按用户和全局入口命名空间去重，校验问题、线程和目标参数一致。首次建话题、任务和消息须支持同键并发与断线重试；带 `thread_id` 的续问与同键重放（`dataagent-backend/api/remote_mcp.py:261–267`）均须先通过下方来源权限复核。 |
| MCP 历史、续问和附件 | 全局工具访问本人经全局入口创建的自动话题。由于执行器按 `topic_id` 跨轮复用根检查点（`dataagent-backend/core/task_executor.py:95–100`），全局 MCP 续问（`thread_id`）、同键重放、`get_run`、`get_thread` 与附件下载前，都必须复核保留上下文中全部历史贡献专家的当前访问权，防止撤权后经 `run_id`、下载路径、同键重放或续问间接读出已撤权专家输出。任一贡献专家被撤权的线程从全局 MCP 列表隐藏，上述调用返回既有不可用响应并提示调用方新建 MCP 线程。网页所有者仍可查看、下载已交付历史并按当前可见目录续聊。 |

## 代价与已定事项

- 每次委派要保存和恢复 Pi 段，启动开销对短问答更明显。验收短问与多助手任务的延迟、用量及结果完整性。
- **MCP 发布开关（已决定）。** 用户 2026-12-08 决定去掉逐助手的「MCP 访问」开关（`da_agent_profile.remote_mcp_enabled`）：用户在网页上能看到、能用的助手，经个人令牌在 MCP 里同样可用，全局入口按同一份共享「公开助手」目录路由，旧单助手 URL 亦复用该判定（不再保留独立开关）。理由：可见性与授权（`all`／`selected` 授权）已经决定谁能用哪个助手，再加一个开关是第二套规则，容易与网页不一致。现行代码由独立管理接口 `set_remote_mcp`（`dataagent-backend/core/agent_draft_service.py:210–223`）修改该开关，草稿发布更新已有档案时保留线上值（`dataagent-backend/core/agent_profile_service.py:375–396`）；删除开关需要停旧进程后通过 Alembic 迁移删列（并备份原值支持回退），同步移除配置页开关、独立设置接口及档案读写查询中的该字段，并在切流前完成原关闭开关助手的 `env_vars` 凭据盘点与无人值守忽略历史审批加固。
- **旧会话不转换（已决定）。** 用户 2026-12-08 决定：既有话题保持原绑定助手，不原地转换为自动话题，也不在全局 MCP 内续接旧单助手 MCP 线程；新建话题默认「自动」。旧 MCP URL 与显式指定助手的 Widget 宿主保持可用。会话列表用标签区分「自动」与固定助手。理由：旧话题的执行快照、历史和权限按单助手保存，原地转换要改数据并可能改变既有行为，收益小，用户新开会话即可使用自动路由；不迁移数据，回退简单。
- **撤权不追溯，新动作按当前权限（已决定）。** 用户 2026-12-08 决定：会话所有者在网页仍可查看、下载已交付的回答和文件并在网页续聊，与现在撤权不删除已有会话的行为一致；撤权后新一轮不再路由到该助手，等待中的卡片关闭，主助手在网页端后续上下文中已有的结果不追溯清除（用户已获得这些内容）。经全局 MCP 续问、同键重放、读取历史、运行和附件时则按当前权限复核线程保留上下文的全部贡献专家，任一被撤权即返回不可用并提示新建 MCP 线程。跨会话个人记忆不在本次交付范围。
- **委派次数（已决定）。** 默认每轮最多 3 次，作为全局配置项，不按助手配置；只做串行，不做并行（并行会争用同一话题的检查点与工作区）。上线后按实际委派次数分布和耗时调整；所有段共用 `agent_timeout_seconds`，调高次数不会突破单轮总时长。
