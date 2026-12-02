# DataAgent 单会话只追加日志与常驻循环运行时架构设计

日期：2026-12-01（重写 2026-11-28 控制面/数据面初稿，收敛为「单会话只追加日志 + 常驻循环」模型）
状态：已定稿（待按计划分 PR 实施）
关联计划：[2026-11-28-session-first-runtime-architecture-plan.md](../plans/2026-11-28-session-first-runtime-architecture-plan.md)
前置设计：[2026-11-03-agent-runtime-sandbox-architecture-design.md](./2026-11-03-agent-runtime-sandbox-architecture-design.md)

## 1. 现状与问题

### 1.1 继承 2026-11-03 四条安全与隔离红线（绝不倒退）

2026-11-03 改造将旧版多层嵌套收敛为清晰的安全边界，本次重构全部保留、绝不退回：

1. **凭据零进沙箱**：LLM API Key、MySQL 密码、MCP 凭据永不进入 `oda-sandbox`；沙箱保持零凭据、只读根分区、默认 `--network=none`、无 Docker socket。
2. **基础工具 100% 沙箱执行**：`bash/read/write/edit/ls/find/grep` 全部在 `oda-sandbox` 内执行，不回退宿主机，不加静态正则拦截。
3. **绝不跨 Topic 建共享温池**：沙箱容器严格按单个 `topic_id` 隔离，绝不跨会话复用。
4. **控制面零 Node / 零 Docker 权限（进一步加固）**：对外暴露的 `dataagent-backend`（纯 Python）不再安装 Node、不再挂载 `/var/run/docker.sock`，安全隔离进一步收紧。

### 1.2 现状问题与根源

当前运行链路的问题来自 11-03 的 SA-05「短命执行段」模型与**多份状态真相、双边写入**。具体表现（均已核实当前代码）：

1. **每张卡片销毁进程并全量重写快照**：弹卡片时 `cell.ts:157-161,503-511` 结束当前段并导出完整 `entries`，`session_checkpoint.py:27-68` 把整份 JSON 写入 MySQL（上限 8 MiB，长会话必撞 `SESSION_SNAPSHOT_TOO_LARGE`）。Python 侧 `pi_runtime.py`（544 行）与 Node 侧 `frames.ts`/`channel.ts`/`main.ts`（366 行）维护一整套 stdio 帧协议和子进程监管；11-28 初稿只是把 stdio 换成了内部 HTTP，执行段与双边编排本身未变。
2. **状态分散在 6 处且 Python/Node 双写**：Pi 内存、`da_agent_session_checkpoint`、`da_agent_task`、`da_agent_sdk_record`、`da_agent_message`、`da_agent_topic` 各自维护一部分状态，牵出 `claim_confirmed_operation` 写操作领取状态机（`session_checkpoint.py:70-117`）、跨段预算换算（`task_executor.py:101-120`）、答卡扫历史记录写回 checkpoint 再重新入队（`topic_task_store.py:1850-1944`）、分步创建任务与消息（`task_submission_service.py:91-122`）。
3. **单节点部署却背着伪分布式 Redis 租约与无用调度模块**：全仓仅 `task_coordinator.py` 使用 Redis（`deploy/docker-compose.yml:15-33`），维护租约、5s 心跳、2s 扫表恢复（`task_coordinator.py:377-405,430-527,634-716`）；心跳无异常兜底，MySQL 抖动会触发误判中断。另有一套前端零调用的消息队列与定时任务（`routes.py:632-799`、`task_coordinator.py:548-633`、`nl2sql.js:267-298`）。
4. **流空闲、沙箱超时与非交互入口存在既有缺陷**：`stream-fn-resolver.ts:112-142` 未拦截模型响应体中途卡死；`docker-sandbox-manager.ts:128-140` 在单条命令超时时直接 `close()` 删容器并导致整段失败；`experience.py:698-704` 提交每日总结时省略 `interactive`，按 `task_submission_service.py:68` 默认以有人值守执行。
5. **前后端 SSE 边界存在断连与竞态漏洞**：Nginx 将 `1860s` 挂在整个 `/api/v1/nl2sql/`（`default.conf.example:60-74`）；后端 `_stream_sdk_events`（`routes.py:343-481`）在事件循环里同步查 MySQL，且先查记录再查任务存在终态漏发窗口；前端 `nl2sql.js:68-69,254-258` 丢弃 `: ping` 且 `reader.read()` 无无字节超时，`nl2sqlTransport.js:176-182` 在流 EOF 后查状态遇 5xx 会误标任务失败。

## 2. 范围与固定决策

### 2.1 范围边界

- **本次包含**：运行链路重构为「单会话只追加日志 + Node 常驻循环」、Python 唯一对外入口与 SSE 转发、去掉 Redis、删除消息队列与定时任务、5 项独立修复、一次性存量历史迁移与切换、更新 `AGENTS.md` 与部署配置。
- **不在本次范围**：多智能体、每用户长期主会话、后台会话与收件箱的具体设计（仅在第 8 节确认当前模型不挡路）；账号/权限/Skill/评测/前端主体 UI 改造；历史已确认但另入 `docs/TODO.md` 的问题（经验总结标题判重与漏导入、评测 runner 显式无人值守参数）。
- **交付原则**：一步到位，不留旧 stdio / Redis / 双轨兼容分支，不做分阶段灰度。

### 2.2 固定决策一览

| 维度 | 决策 |
| :--- | :--- |
| 唯一真相 | 每个会话一条 MySQL 只追加日志 `da_agent_session_entry`（按行带线性 `seq`）；卡片、决定、取消、终态均为 Pi custom entry；其余一切皆视图或同事务轻投影。 |
| 执行与单写者 | Node 内每个活跃会话一个常驻循环（Actor），是该会话日志的唯一写者；以 `expected_seq` 条件更新防发布重叠双写。 |
| 卡片跨重启 | 热路径内存 `await`，冷路径从日志重建并用同一段工具代码应用已存决定；同批后续调用在热/冷路径均标“未执行”；启动不扫日志，按会话行状态恢复。 |
| 写工具防重 | 严格顺序：决定 → 授权通过后自己追加 `tool_dispatch_started` → 执行 → 结果。有开始无结果 = “执行被中断，结果未知”，绝不重放；删除派发登记表。 |
| 控制/数据面 | Python 是唯一对外入口，保留全部鉴权与业务表，用 `httpx` 转发 SSE；Node 仅内网可达，**不用 Nginx `auth_request`**；内部协议带版本号。 |
| 超时策略 | 有人值守单一总上限 **1 天（86400s）**，从**最近一次用户输入（发消息或答卡）起算**；无人值守 **1800s**；模型流空闲用自定义 `fetch` 包装进入 Pi 既有重试。 |
| 删减与保留 | 去掉 Redis；删除消息队列与定时任务（含前端无用封装）；保留前端 `#45` 客户端排队；保留经验总结并固定单一触发者。 |
| 切换与回退 | 切换前**终止**（不走超时）全部挂起卡片，只迁移历史；回退靠升级前 MySQL 备份恢复。 |
| 公开读契约 | 保留旧 `task_id` 查状态与最终消息、每条对外 SSE 事件独立可续传游标、聚合后的用户历史视图、`waiting_input`/`waiting_permission` 状态名。 |

## 3. 目标拓扑与职责边界

```text
浏览器 / Widget / 嵌入 SDK / Remote MCP / 评测脚本
  │
  ▼  dataagent-frontend (Nginx)
     ├─ SSE 独立路由（^/api/v1/nl2sql/tasks/[^/]+/sdk-events/stream$）：关缓冲、read 120s
     └─ 普通 REST 路由：60s
  │
  ▼
┌────────────────────────────────────────────────────────────────────────┐
│ 控制面：dataagent-backend（纯 Python，唯一对外入口，无 Node/docker.sock）│
│  - Cookie / JWT / Widget 鉴权与按 task/topic 归属校验                   │
│  - 独占业务表：用户、角色、智能体、Skill、MCP 配置、知识、设置、反馈、评测 │
│  - 转发运行命令（发消息 / 答卡 / 取消 / 删会话 / MCP 探测）              │
│  - SSE 用 httpx 流式转发 Node（同步鉴权与查库走 asyncio.to_thread）      │
│  - 经验总结单一触发者 + 终态后候选收集                                   │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ 仅内网 HTTP（Bearer Token + 协议版本头）
                                    │ DATAAGENT_RUNTIME_URL=http://dataagent-runtime:8910
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│ 数据面：dataagent-runtime（纯 Node 22，仅内网可达，持 docker.sock）      │
│  - 每活跃会话一个常驻循环（SessionActor），内存持有 Pi AgentSession      │
│  - 独占运行日志 da_agent_session_entry 与会话/任务运行态投影写入 MySQL   │
│  - 持有实时 SSE 发布器（content.delta 仅内存推流）与 MCP 连接/探测       │
│  - 按 topic_id 懒启动/按指纹复用/空闲回收 oda-sandbox                   │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ docker exec --env（容器内进程组包装器）
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│ 工具沙箱：oda-sandbox（零凭据、只读根分区、--init、默认无网、不跨会话）   │
│  /mnt/workspace (rw) · /mnt/results (ro) · /opt/skills/* (ro)          │
└────────────────────────────────────────────────────────────────────────┘
```

**为何不用 Nginx `auth_request`**：对外 SSE 需同时兼容 Cookie、Bearer JWT、Widget（`X-DataAgent-Website-Id`、`Origin`、`X-DataAgent-User-Id` 与首访建号）、按 `task_id` 校验归属、跨域 `OPTIONS` 预检以及本地直连 8900 开发/评测路径（`accounts/service.py`、`routes.py:343-365`）。由 Python 统一鉴权并 `httpx` 流式转发，换取零网关鉴权分叉与 Node 100% 内网隔离。

## 4. 核心机制设计

### 4.1 单会话只追加日志与双维度分离

- **唯一真相**：每个会话对应 `da_agent_session_entry` 中按 `(topic_id, seq)` 严格线性递增的只追加序列。
- **条目构成**：
  - **Pi 原生条目**：`session`（header）、`message`（user / assistant / toolResult）、`compaction`、`branch_summary` 等，进入模型上下文。
  - **平台自定义条目**：经 Pi `SessionManager.appendCustomEntry(customType, data)` 写入（不进入模型上下文；基于前序 `notes.md` 核实 Pi SDK 1.4.0 `session-manager.d.ts:73-111,272-286`，本 worktree 未安装 `node_modules`，实施 PR 须用单测复验），承载任务受理、卡片请求、用户决定、工具派发开始、取消、模型重试、任务终态与 UI 工具结果元数据。
- **线性 `seq` 与 Pi 树分离**：`appendCustomEntry()` 在 Pi 内部也会推进 `leafId`。因此物理表按 `(topic_id, seq)` 线性递增，供 SSE 游标与运行状态折叠；Pi 的 `entry_id`/`parent_id` 与会话行 `committed_leaf_id` 仅描述模型上下文分支。重建 `AgentSession` 时显式 `manager.branch(committed_leaf_id)`（空叶子则 `resetLeaf()`），避免误用最后一条自定义条目或失败分支作为上下文叶子。
- **同步追加与异步落库边界**：Pi 的 `SessionManager` 同步追加，仅听 `message_end` 会漏掉 compaction 等条目。应在 `SessionManager` 追加边界捕获全部新条目并排入该会话的串行异步写队列；在**工具派发前、发卡片前、提交终态前、空闲回收前**必须 `await queue.drain()` 落库。

### 4.2 常驻循环（Actor）、单写者兜底与并发控制

- **单写者乐观锁兜底**：单 Node 实例部署；每次追加日志条目在同一 MySQL 事务中执行条件更新：
  `UPDATE da_agent_topic SET last_seq = last_seq + 1, ... WHERE topic_id = ? AND last_seq = ?`（预期序号匹配）。若影响行数为 0（例如发布切换期间短暂出现两个 Node 实例重叠），当前循环立即停止写入并退出该 actor，彻底防止分叉。
- **控制命令不被运行阻塞**：Actor 串行化的是**日志状态变更与命令仲裁**，而非把整轮推理同步锁死在命令队列前。运行或等卡期间收到答卡、取消请求时，直接追加对应条目并立即唤醒内存等待者。由于 Pi `abort()` 会等待会话空闲（前序核实 Pi 1.4.0 `agent-session.js:1971-1981`），卡片等待必须同时监听取消信号、用户回答与截止定时器三方竞争，收到取消立即退出等待以便 `abort()` 收敛。
- **并发槽位与空闲回收**：
  - Node 维护全局并发信号量（默认 8，沿用 `config.py:50`）。**等卡片期间释放执行槽位**，唤醒后重新申请；重新取槽前/后先检查取消与总超时，并保证执行槽只归还一次。
  - 空闲回收：无运行中任务且无待答卡片（或等卡超过短热缓存 TTL 后可释放内存与温沙箱，靠日志冷恢复）时，按空闲 TTL（默认 20 分钟）释放 `AgentSession`、MCP 连接和温沙箱，并设驻留上限控制内存。回收与重建在同一 `topic_id` 串行边界内互斥，同一时刻至多一个实例。
- **温沙箱与动态配置**：
  - 沙箱按需懒启动（调用沙箱工具时创建），容器加 `--init` 防僵尸耗尽 `--pids-limit`；打 `oda.managed=true`、`oda.topic_id`、`oda.runtime_instance` 标签。
  - 温沙箱绑定配置指纹（技能挂载集合 + 知识注入版本 + 网络/资源参数）；每轮开始前若配置或指纹变化，先销毁旧容器再按新配置懒建。动态环境变量（`DATAAGENT_ORIGINAL_QUESTION`、`DATAAGENT_PLAN_STATE`、SQL 读写超时）改由每次 `docker exec --env` 注入。
  - 命令超时与任务取消分离（取消同时覆盖容器启动阶段）：命令经容器内 Python 进程组包装器（`start_new_session=True`）启动，超时仅 `os.killpg`（SIGTERM → SIGKILL）；仅在确认清理完成后才复用容器，否则强制 `docker rm -f` 并在本次工具错误中提示 `/tmp` 已重置、`/mnt/workspace` 保留。
- **多入口忙碌与排队策略**：
  - Python 按入口明确传入 `interactive`（Web/Widget/嵌入 SDK = `true`；Remote MCP、经验总结、评测 = `false`）与 `busy_policy`。
  - 同一会话已有活跃任务（按日志折叠最新未终态任务判定，不能只看末条是否为工具结果）时：Remote MCP 返回 `thread_busy` 并保留按 `(agent_id, user_id, request_key)` 的幂等重试与轮询后令牌复验（`remote_mcp.py:173-266`）；交互入口返回 `409 Conflict`，由前端 `#45` 客户端队列（`ConversationRoot.vue:251-345`）继续排队（保留 `#45`，因 Pi `followUp()` 属于同一次运行且 `steer()` 无法唤醒等卡工具）。

### 4.3 卡片透明跨重启与写工具防重（热/冷一致）

1. **发卡前原子提交**：排空未落库条目后，在同一事务内追加 `card_requested` 条目（含 `task_id`、`request_id`、`kind`、`tool_call_id`、参数、`server_identity`/`tool_name`、计划版本、当前批次待处理调用清单、`deadline_at`），并更新 `da_agent_topic` 的 `session_status`（`waiting_input` / `waiting_permission`）与 `wait_deadline_at`，提交后再对外推 SSE。
2. **多端答卡 / 超时 / 取消唯一仲裁**：`card_decided` 条目携带 `card_request_id` 唯一键（`UNIQUE (topic_id, card_request_id)`）并与 `expected_seq` 同事务提交；先到者胜出，后到者幂等返回已生效决定。保留 `interaction_policy.py:40-84` 规则（提问到期取推荐项/跳过、`plan_timeout_action=approve` 到期自动批准）。勾选“本会话记住”的非破坏性 MCP 写工具（破坏性与计划忽略 `remember`），与获胜批准决定同一事务写入 `da_agent_topic.approved_tools_json`。
3. **写工具严格执行顺序（含记住权限、`acceptEdits`、`bypassPermissions`）**：
   - `card_decided`（需审批时）→ 授权与工具服务身份/计划版本校验通过 → **由我们自己追加 `tool_dispatch_started` 自定义条目**（**绝不采用 Pi 的 `tool_execution_start`**，前序核实 Pi 1.4.0 `agent-loop.js:384-390,499-519` 它早于 `beforeToolCall` 授权检查）→ 实际调用工具 → 追加工具结果（`toolResult` + `ui_tool_result`）。
   - **崩溃防重**：重放日志发现某 `tool_call_id` 存在 `tool_dispatch_started` 但无结果，一律合成“执行被中断，结果未知，请先核对外部状态再决定是否重做”的结果，**绝不重放已开始的工具**。彻底删掉 `claim_confirmed_operation` 派发登记表。
4. **热路径与冷路径统一行为**：
   - **热路径**（Actor 在内存）：批准/回答后直接由同一段工具执行逻辑按第 3 步执行并产出结果；同一助手消息批次中排在该卡片之后的其余工具调用一律标为未执行（沿用 `cell.ts:341-343,397` 文案），确保热/冷两种路径行为完全一致。
   - **冷路径**（重启、崩溃或内存回收后）：
     1. 从 `da_agent_session_entry` 加载日志并定位未完成的工具批次与 `card_decided` 决定；
     2. 调用与热路径**同一段**工具执行代码（遵守 `tool_dispatch_started` → 执行 → 结果；若已有 `tool_dispatch_started` 无结果则写入“结果未知”；拒绝则写入拒绝说明；纯提问/计划直接写入用户回答）；
     3. 同批排在后面的其余工具调用一律补写入“未执行”的 `toolResult`；
     4. 提交所有补齐条目并推进 `committed_leaf_id`，再用更新后的日志新建/同步 `AgentSession`（保证 transcript 末条为 `toolResult` 而非 `assistant`，满足 Pi `Agent.continue()` 前置条件），调用 `AgentSession` 的续跑入口继续执行（复用重试、compaction 与收尾流程）。

### 4.4 启动收敛（不扫描日志表）

Node 启动时执行一次确定性清理与收敛：
1. 扫描并 `docker rm -f` 非本实例的 `oda.managed=true` 孤儿沙箱容器。
2. 仅按 `da_agent_topic(session_status, wait_deadline_at)` 索引查询三类会话（**不扫 `da_agent_session_entry`**）：
   - `session_status = 'accepted'`：已受理未起跑（含回包后立刻崩溃的后台任务），立即拉起 Actor 执行。
   - `session_status = 'running'`：读该会话尾部日志——若存在已提交未消费的 `card_decided` 则走冷恢复；若存在未闭合 `tool_dispatch_started` 或无恢复边界则写入终态 `suspended`（`run_interrupted`），绝不盲目重放。
   - `session_status IN ('waiting_input', 'waiting_permission')` 且 `wait_deadline_at IS NOT NULL`：已过期则按 `interaction_policy` 结算并冷续跑；未过期则重建内存截止定时器。`wait_deadline_at IS NULL` 的会话保持等待，待用户答卡或取消时按需加载。

### 4.5 超时模型与模型流空闲看门狗

- **总超时（单一预算）**：
  - 有人值守（`interactive=true`）：默认 **1 天（86400s）**，**从最近一次用户输入（发消息或答卡）起算**，不再跨卡片累计与换算剩余预算（须同步修改 `AGENTS.md:78` “卡片等待不计入运行预算”规则）。
  - 无人值守（Remote MCP、经验总结、评测）：默认 **1800s**（支持调用方指定上限）。
- **运行级空闲看门狗**：保留，兜底自身代码或外部进程挂起（工具执行期间靠内部活动心跳续期）。
- **模型流空闲看门狗（`fetch` 包装）**：Pi 原生 `timeoutMs` 仅覆盖收到响应头前。在 `stream-fn-resolver.ts` 给 Pi provider 传入自定义 `fetch` 包装，监测响应体流连续 N 秒（默认 180s）无字节即中止底层请求并抛出命中重试模式的超时错误，同时把 `timeoutMs` 透传下去，直接进入 Pi 既有的 10 次指数退避重试（替代 11-28 初稿第 4.2 节的外层流代理）。用户主动取消（外层 `AbortSignal`）立即中止且不重试。
- **代理与前端超时解耦**：Nginx SSE 路由不再需要大于后端总超时（同步改 `AGENTS.md:69`），按 10s `: ping` 心跳配 120s 读超时，由前端 35s 无字节超时 + 心跳重置重连计数 + 游标续传兜底长连接。

## 5. 接口与数据模型

### 5.1 MySQL 日志表与会话行投影

**1. 核心只追加日志表 `da_agent_session_entry`（唯一真相）**

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `BIGINT PK AUTO_INCREMENT` | 物理主键 |
| `topic_id` | `VARCHAR(64) NOT NULL` | 会话 ID（外键 `da_agent_topic` `ON DELETE CASCADE`） |
| `seq` | `BIGINT NOT NULL` | 会话内严格连续递增序号（1, 2, ...），SSE 与折叠顺序依据 |
| `task_id` | `VARCHAR(64) NULL` | 关联任务 ID（`session` header 可空），支撑旧 `task_id` 查寻 |
| `entry_kind` | `VARCHAR(16) NOT NULL` | `pi`（进上下文）或 `custom`（平台自定义条目，不进上下文） |
| `entry_type` | `VARCHAR(64) NOT NULL` | Pi `type` 或 `customType` |
| `entry_id` | `VARCHAR(64) NOT NULL` | Pi 条目 ID |
| `parent_id` | `VARCHAR(64) NULL` | Pi 树父节点 ID |
| `idempotency_key` | `VARCHAR(128) NULL` | 外部受理请求幂等键（仅 `task_accepted` 填写） |
| `card_request_id` | `VARCHAR(128) NULL` | 卡片决定唯一仲裁键（仅 `card_decided` 填写） |
| `payload_json` | `LONGTEXT NOT NULL` | 完整 Pi Entry / CustomEntry JSON 负载 |
| `created_at` | `TIMESTAMP(3) NOT NULL` | UTC 写入时间 |

索引与唯一约束：
- `UNIQUE uk_session_entry_topic_seq (topic_id, seq)` — 单会话严格线性序。
- `UNIQUE uk_session_entry_idempotency (topic_id, idempotency_key)` — 外部请求幂等。
- `UNIQUE uk_session_entry_card_decision (topic_id, card_request_id)` — 一卡仅一决。
- `KEY idx_session_entry_task_seq (task_id, seq)` — 按旧 `task_id` 回放事件、查状态与最终消息。

**2. 平台自定义条目类型（`entry_kind = 'custom'`，均不进模型上下文）**

| `entry_type`（`customType`） | 关键 payload 字段 | 作用 |
| :--- | :--- | :--- |
| `da.task_accepted` | `task_id`, `prompt`, `user_message_id`, `assistant_message_id`, `interactive`, `source`, `request_key`, `provider_id`, `model`, `limits` | 任务受理锚点，追加即受理 |
| `da.card_requested` | `task_id`, `request_id`, `kind`(`question`/`plan`/`permission`), `tool_call_id`, `tool_name`, `server_identity`, `arguments`, `batch_tool_call_ids`, `plan_version`, `deadline_at`, `card_ui` | 卡片持久化边界 |
| `da.card_decided` | `task_id`, `request_id`, `kind`, `decision`/`answers`, `note`, `remember`, `source`(`user`/`auto_timeout`), `resolved_at` | 卡片决定（唯一键仲裁） |
| `da.tool_dispatch_started` | `task_id`, `tool_call_id`, `tool_name`, `server_identity`, `arguments_hash`, `started_at` | 授权通过后、实际调用前的不可重放凭证 |
| `da.ui_tool_result` | `task_id`, `tool_call_id`, `tool_name`, `output`, `output_meta`, `is_error`, `awaiting_approval`, `not_executed` | 保留折叠前完整 UI 结果（图表/表格）供历史与 SSE 派生 |
| `da.run_retrying` | `task_id`, `attempt`, `max_attempts`, `delay_ms`, `error_message`, `discard_turn_id` | 标记重试废弃回合，供历史视图剔除 |
| `da.run_cancel_requested` | `task_id`, `reason`, `requested_at` | 取消意图记录 |
| `da.run_terminal` | `task_id`, `status`(`finished`/`error`/`cancelled`/`suspended`), `error_code`, `error_message`, `final_content`, `usage`, `attachments` | 终态事件与最终回答/附件原子落盘 |

**3. `da_agent_topic` 会话行同事务投影列**

在现有 `da_agent_topic` 上新增/维护以下列（与追加日志同一事务更新）：
- `session_status`：`idle` | `accepted` | `running` | `waiting_input` | `waiting_permission`
- `last_seq`：`BIGINT NOT NULL DEFAULT 0`（`expected_seq` 乐观锁列）
- `committed_leaf_id`：`VARCHAR(64) NULL`（已提交的 Pi 上下文叶子）
- `wait_deadline_at`：`TIMESTAMP NULL`（当前挂起卡片的 UTC 截止时间）
- 保留 `current_task_id`、`current_task_status`（供现有列表筛选、`agent_draft_service.py:171,239` 及 Remote MCP 兼容读取）与 `approved_tools_json`。
- 新增索引 `idx_topic_session_status_deadline (session_status, wait_deadline_at)` 支撑启动查询。

**4. 兼容读投影（保留旧 `task_id` / `message_id` 公开契约）**

- `da_agent_task`：保留为任务索引表（Node 在 `da.task_accepted` / `da.card_requested` / `da.card_decided` / `da.run_terminal` 同一事务中同步写状态与 `request_key` 唯一索引），保证旧 `task_id` 鉴权、`GET /tasks/{id}`、Remote MCP `find_task_by_request_key` 与经验总结 `agents_with_tasks` 不破坏。`heartbeat_at` 停写，公开 schema（`models/schemas.py:671`）继续返回 `null`。
- `da_agent_message`：保留用户/助手汇总行与稳定 `message_id`（Node 在受理与终态同一事务更新最终内容与附件），保证 `GET /topics/{id}/messages`、`GET /tasks/{id}/message` 与 `PUT /topics/{id}/messages/{message_id}/feedback`（`routes.py:238-263`）契约不变；消息展开过程（`records` / `blocks`）从 `da_agent_session_entry` 按 `task_id` 聚合派生、剔除重试废弃回合，不裸渲染 Pi 中间 `assistant` 消息。

### 5.2 SSE 契约与独立可续传游标

- **独立游标**：一条 Pi 条目可能派生多个对外事件（如 `turn_end` 派生 `usage.updated` + `turn.completed`，见 `event-normalizer.ts:232-245`）。对外事件游标编码为严格单调整数 `cursor = entry_seq * 1000 + sub_index`（每条日志条目最多 1000 个派生事件，远超实际），每个 SSE 事件带独立 `seq_id = cursor`，客户端以 `after_id` 续传时绝不跳过同一条目内的剩余事件。
- **回放与实时衔接**：客户端连接 `GET /internal/v1/tasks/{task_id}/stream?after_id=<cursor>` 时，Node 在同一同步边界内完成：① 注册内存订阅；② 记录当前已提交上界 `snapshot_seq`；③ 截取内存未完成块快照 `open_blocks`。随后依次输出：`after_id < cursor <= snapshot_seq` 的已落库派生事件 → `open_blocks` 快照 → 实时增量（`content.delta` 仅走内存）与后续已落库派生事件。
- **终态闭合**：只有当游标追过日志中落盘的 `da.run_terminal` 对应事件后才关闭 SSE 流，彻底消除当前 `routes.py:447-480` “空事件页 + 读到终态提前关闭”的漏发竞态。每 10s 无输出发 `: ping\n\n`。
- **Python 转发**：`GET /api/v1/nl2sql/tasks/{task_id}/sdk-events/stream` 在 `asyncio.to_thread` 中完成鉴权与归属校验后，用 `httpx` 流式转发 Node 响应，透传 `: ping` 与 `X-Accel-Buffering: no`。

### 5.3 Node ↔ Python 内部 HTTP 契约（带协议版本）

所有请求仅走内网，携带 `Authorization: Bearer <DATAAGENT_RUNTIME_TOKEN>` 与 `X-DataAgent-Protocol-Version: 1`。Node 启动与每次请求均校验协议版本，不匹配返回 `426 Upgrade Required`（含双方版本号），避免双镜像版本错配。

| 接口 | 用途 | 关键输入 / 输出 |
| :--- | :--- | :--- |
| `GET /internal/v1/health` | 存活与能力探针 | `200`：`{ status, protocol_version, docker_ok, active_actors, warm_sandboxes }` |
| `POST /internal/v1/sessions/{topic_id}/messages` | 受理并启动消息（合并现三层运行 DTO 为单一版本化 `RunSpec`） | 入：`task_id`, `idempotency_key`, `request_key`, `prompt`, `interactive`, `busy_policy`(`reject`/`409`), `model+apiKey+baseUrl`, `system_prompt`, `skills`, `mcp_servers`, `permission_mode`, `limits`, `runtime_env`；出：`200`（受理/幂等命中）或 `409`（`thread_busy`） |
| `POST /internal/v1/sessions/{topic_id}/decisions` | 提交提问回答或计划/权限决定 | 入：`task_id`, `request_id`, `kind`, `decision`/`answers`, `note`, `remember`；出：`200`（已生效决定，幂等）或 `409`（非等待状态） |
| `POST /internal/v1/sessions/{topic_id}/cancel` | 取消指定任务 | 入：`task_id`, `reason`；出：`200`（写取消条目并中断运行/唤醒卡片等待） |
| `GET /internal/v1/tasks/{task_id}/stream?after_id=<cursor>` | 任务 SSE 实时流（供 Python `httpx` 转发） | `text/event-stream`，含 `seq_id` 游标与 10s `: ping` |
| `GET /internal/v1/tasks/{task_id}/events?after_id=<cursor>&limit=<n>` | 分页读取派生事件（供 `GET /tasks/{id}/sdk-events` 与评测轮询，保证与 SSE 同源派生） | `200`：`{ task_status, next_after_id, has_more, records }` |
| `DELETE /internal/v1/sessions/{topic_id}` | 删会话前停写并清理运行资源 | `200`：关闭该会话准入、取消在飞任务、销毁 actor 与温沙箱后返回 |
| `POST /internal/v1/mcp/probe` | 管理端 MCP 连通性探测 | 入：单个 MCP 服务配置；出：`200`（工具列表与注解） |

## 6. 写入归属矩阵

| 资源 / 表 | 唯一写者 | 读方 | 约束与交接 |
| :--- | :--- | :--- | :--- |
| `da_agent_session_entry` | **Node** | Node（恢复/派生）、Python（仅迁移脚本） | `expected_seq` 乐观锁 + 同事务更新 `da_agent_topic` 投影 |
| `da_agent_topic`（运行投影列：`session_status`/`last_seq`/`committed_leaf_id`/`wait_deadline_at`/`current_task_*`/`approved_tools_json`） | **Node** | Python / Node | 与日志追加同事务 |
| `da_agent_topic`（业务元信息：`title`/`permission_mode`/建删会话） | **Python** | Python / Node | 删会话前必须先调 Node `DELETE /internal/v1/sessions/{id}` 确认停写 |
| `da_agent_task` | **Node** | Python / Node | Node 在受理/卡片/终态同事务维护；Python 不再直接改状态 |
| `da_agent_message`（`content`/`status`/`usage`/`error`/`attachments`） | **Node** | Python | Node 在受理与终态（含工作区附件 diff）同事务写入 |
| `da_agent_message.feedback` / `feedback_at` | **Python** | Python | 用户反馈字段归 Python，不与 Node 运行列冲突 |
| `da_system_prompt` | **Python** | Python | 组装 `RunSpec` 时记录 |
| 业务表（`da_user*`、`da_role*`、`da_agent_profile`、`da_agent_grant`、Skill、MCP 配置、知识 `da_agent_experience`、设置、评测） | **Python** | Python | Node 零接触业务表；经验总结候选收集由 Python 轮询/等待终态后执行 |
| 数据库 Schema 迁移（Alembic） | **Python** | — | 统一由 `dataagent-backend/alembic` 管理 |
| 共享卷 `/dataagent_runtime/<topic_id>/{workspace,results}` | Python（上传/建目录）、Node/沙箱（执行产出/大结果） | 双方 | 删会话由 Python 在 Node 确认停写后清理目录 |

## 7. 代码、表与组件删减清单

下列行数均已在本 worktree 通过 `wc -l` 核实：

### 7.1 整文件与整服务删除（1,404 行 + Redis 服务）

| 目标 | 核实行数 | 删除职责 |
| :--- | ---: | :--- |
| `dataagent-backend/core/pi_runtime.py` | 544 | 逐段 spawn 子进程、stdio 帧读写、1s 取消轮询、`probe-cli` 调用 |
| `dataagent-backend/core/pi_event_writer.py` | 226 | Python 侧消费事件写 `da_agent_sdk_record` 与 `live_events` |
| `dataagent-backend/core/session_checkpoint.py` | 117 | 8 MiB 全量快照读写、`claim_confirmed_operation` 派发状态机 |
| `dataagent-backend/core/live_events.py` | 99 | Python 进程内 delta 广播通道（迁入 Node 内存） |
| `dataagent-backend/core/task_control.py` | 6 | `PARKED_TASK_STATUSES`、`CancelReason` |
| `dataagent-runtime-pi/src/protocol/frames.ts` | 164 | stdio 帧协议与 `run.parked`/`operation.*` |
| `dataagent-runtime-pi/src/protocol/channel.ts` | 107 | stdin/stdout NDJSON 帧通道 |
| `dataagent-runtime-pi/src/main.ts` | 95 | 短命子进程 stdio 入口 |
| `dataagent-runtime-pi/src/mcp/probe-cli.ts` | 46 | 临时子进程 MCP 探测 CLI |
| `deploy/docker-compose.yml:15-33,50-51,63-65` | — | 整个 `redis` 容器服务与后端 Redis 依赖 |

### 7.2 模块整块删减与删表（再删 ~1,800–2,100 行）

- `dataagent-backend/core/task_coordinator.py`（725 行，删 ~620 行）：删 Redis 租约、心跳循环、2s 恢复扫表、队列消费与 `_schedule_loop`/`_fire_schedule`，仅留经验总结单一触发循环（可并入 `experience.py`）。
- `dataagent-backend/core/task_executor.py`（247 行，删 ~160 行）：删跨段恢复、预算扣减、`commit`/`operation_result` 回调，与 `pi_runtime.py` 合并为单一 `runtime_client.py`（组装单一版本化 `RunSpec`）。
- `dataagent-runtime-pi/src/kernel/cell.ts`（582 行，删 ~150 行）：删 `park()` 停靠、`resume_operation` 补跑分支、8 MiB 快照导出校验。
- `dataagent-backend/core/topic_task_store.py`（3,178 行，删 ~780 行）：删 `list_waiting/running/parked_tasks`、`heartbeat_task`、`_append_interaction_if_waiting` 跨段胶水（L1850-1944）、消息队列与定时任务全部方法（L2380-2940 及 normalize 方法）。
- `dataagent-backend/api/routes.py`（844 行，删 ~300 行）：删旧 SSE 轮询 `_sdk_rows_upto`/`_stream_sdk_events`（L368-500，改为 ~35 行 `httpx` 转发）及 `queue_router`/`schedule_router`（L72-73,632-799）。
- `dataagent-frontend/src/api/nl2sql.js`（382 行，删 ~35 行）：删零调用的 `messageQueueApi`/`scheduleApi`（L267-298,370-371）。
- **删表**：`da_agent_session_checkpoint`（迁移完成后删）、`da_agent_message_queue`、`da_agent_message_schedule`、`da_agent_message_schedule_log`。新运行不再写 `da_agent_sdk_record`（对外事件由日志实时派生；旧表待存量历史只读核验等价后再评估删除）。
- **简化验收指标**：普通卡片回答触发的新进程数 = **0**，全量历史重写次数 = **0**，跨服务恢复往返数 = **0**。

## 8. 对后续产品方向的支撑（不在本次范围）

本模型为后续个人智能体与多智能体演进预留了自然落点，**不需新增状态机**，具体设计不在本次范围：
- **长期主会话与后台会话**：均是普通 `da_agent_topic` + `SessionActor`（`experience` 每日总结即首个后台会话形态）；
- **用户级收件箱与主动推送**：收件箱即用户级只追加日志，后台审批仅写引用事件，回答仍写回源会话日志唯一仲裁；
- **多智能体协作**：子智能体通过带幂等键的投递接口向父会话单写者追加，不直写他会话日志。

## 9. 切换、存量迁移与回退策略

1. **停准入与收敛**：进入维护窗口，停止外部新任务准入，等待在飞短任务结束；对所有处于 `waiting_input`/`waiting_permission` 的存量任务**一律终止（置 `suspended`）**，**绝不触发旧版超时结算**（旧 `interaction_policy.py:79-84` 与 `task_coordinator.py:497-507` 会在到期时自动批准计划或自动答卡）。
2. **备份**：执行 `scripts/backup-db.sh` 全量备份 MySQL 并校验可读。
3. **一次性历史迁移**：执行 Alembic 建表与索引，再运行一次性迁移脚本：
   - 对已有 `da_agent_session_checkpoint` 的会话，按原顺序拆分 `header_json` 与 `entries_json` 写入 `da_agent_session_entry`，保留 `entry_id`、`parent_id`、`seq` 与 `committed_leaf_id`；
   - 对无 checkpoint 的旧会话，从 `da_agent_message` 一次性回填历史用户/助手文本条目；
   - 迁移后自动校验：条目总数一致、所有非空 `committed_leaf_id` 均可沿父链到达根节点、抽样旧 `task_id` 与历史消息接口返回一致。
4. **切流**：先停旧版 `dataagent-backend` 与 `redis`（保证无旧写者），再启动单实例新版 `dataagent-runtime` 与 `dataagent-backend`，核对 `/internal/v1/health` 与协议版本后恢复流量。
5. **回退**：升级无双轨兼容。若切换异常，停止新版服务，使用第 2 步备份执行 `scripts/restore-db.sh` 恢复 MySQL，并回切旧镜像与 Redis（已知代价：切换窗口后的新对话会丢失）。

## 10. 取舍、已知代价与待核实项

### 10.1 已知代价

- **Node 直连 MySQL**：引入 `mysql2` 依赖，通过第 6 节严格按表划分单写归属控制边界；迁移 DDL 仍归 Python Alembic。
- **常驻内存占用**：活跃会话 `AgentSession` 与温沙箱常驻内存，靠空闲回收 TTL、按需建沙箱与驻留上限控制；OOM 影响半径为单进程内活跃任务（默认并发 ≤ 8），通过 `--max-old-space-size`、沙箱 `--memory` 与 16 KB 大结果落盘收敛。
- **单写者部署窗口**：发布升级须停旧启新避免双写重叠，并由 `expected_seq` 乐观锁兜底防脑裂。
- **冷路径仍在**：简化收益来自“普通答卡留在内存零往返 + 冷路径复用同一段工具代码与通用 `continue()`”，不是消灭卡片持久化。
- **推翻 SA-05**：需一次停服维护窗口与存量数据迁移。

### 10.2 待核实项（实施阶段以测试实证）

1. **Pi 1.4.0 真实行为复验**：本 worktree 未安装 `dataagent-runtime-pi/node_modules`，本文中关于 Pi 1.4.0 内部行为（`appendCustomEntry`、`abort()` 等待空闲、`tool_execution_start` 早于 `beforeToolCall`、`Agent.continue()` 前置条件）沿用前序 `notes.md` / `codex-v2` / `codex-v3` 对本机 Pi 1.4.0 的核实结论，实施 PR-8 时须用真实 Pi 1.4.0 单元测试逐条验证，特别是 `SessionManager` 追加边界捕获（含 compaction）与冷路径经 `AgentSession` 续跑时的重试/收尾行为。
2. **日志派生视图与旧 `da_agent_sdk_record` 退场范围**：核实前端历史回放与 `_project_sdk_records`（`topic_task_store.py:82-425`）切为“按 `da_agent_session_entry` 派生事件”的精确工作量及历史等价性，确认何时可完整删除 `da_agent_sdk_record` 存量表。
3. **长会话全量重放冷启动耗时**：按已定方案一期全量加载会话条目，实施 PR-8 时需对 200+ 条目长会话做冷启动延迟与内存基准测试，为未来长期主会话是否引入按 `compaction` 边界加载提供实测数据。
