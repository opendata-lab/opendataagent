# DataAgent 单会话只追加日志与常驻循环运行时架构设计

日期：2026-12-01（经复审修订：精简任务表、消息改由日志派生、反馈独立建表、修正切换与恢复契约）
状态：待评审，暂不实施
关联计划：[2026-11-28-session-first-runtime-architecture-plan.md](../plans/2026-11-28-session-first-runtime-architecture-plan.md)
前置设计：[2026-11-03-agent-runtime-sandbox-architecture-design.md](./2026-11-03-agent-runtime-sandbox-architecture-design.md)

## 1. 现状与问题

### 1.1 继承 2026-11-03 四条安全与隔离红线（绝不倒退）

1. **凭据零进沙箱**：LLM API Key、MySQL 密码、MCP 凭据永不进入 `oda-sandbox`；沙箱保持零凭据、只读根分区、默认 `--network=none`、无 Docker socket。
2. **基础工具 100% 沙箱执行**：`bash/read/write/edit/ls/find/grep` 全部在 `oda-sandbox` 内执行，不回退宿主机，不加静态正则拦截。
3. **绝不跨 Topic 建共享温池**：沙箱容器严格按单个 `topic_id` 隔离，绝不跨会话复用。
4. **控制面零 Node / 零 Docker 权限（进一步加固）**：对外暴露的 `dataagent-backend`（纯 Python）不再安装 Node、不再挂载 `/var/run/docker.sock`。

### 1.2 现状问题与根源

当前运行链路的问题来自 11-03 的 SA-05 短命执行段与**多份状态真相、双边写入**（均已核实当前代码）：

1. **成功挂起并提交的卡片都会销毁进程并全量重写快照**：弹卡时 `cell.ts:157-161,503-511` 结束当前段并导出完整 `entries`，`session_checkpoint.py:30-41,47-63` 把整份 JSON 写入 MySQL（8 MiB 硬顶，长会话必撞 `SESSION_SNAPSHOT_TOO_LARGE`）；`pi_runtime.py`（544 行）与 `frames.ts`/`channel.ts`/`main.ts`（366 行）维护整套 stdio 帧协议和子进程监管。
2. **状态分散在 6 处且双写**：Pi 内存、`da_agent_session_checkpoint`、`da_agent_task`、`da_agent_sdk_record`、`da_agent_message`、`da_agent_topic` 各自记录状态，牵出 `claim_confirmed_operation` 领取状态机（`session_checkpoint.py:70-117`）、跨段预算换算（`task_executor.py:101-120`）、答卡扫历史写 checkpoint 再重入队（`topic_task_store.py:1850-1944`）与分步创建任务/消息（`task_submission_service.py:91-122`）。
3. **单节点部署却背着伪分布式 Redis 租约与无用定时调度**：全仓仅 `task_coordinator.py` 用 Redis（`deploy/docker-compose.yml:15-33`）维护租约、5s 心跳与 2s 扫表恢复（`task_coordinator.py:377-405,430-527,634-716`）；另有一套前端零调用的消息队列与定时任务（`routes.py:632-799`、`nl2sql.js:267-298`）。
4. **既有执行缺陷**：`stream-fn-resolver.ts:112-142` 缺响应体空闲超时；`docker-sandbox-manager.ts:128-140` 单条命令超时直接毁容器；`experience.py:698-704` 提交每日总结省略 `interactive`，默认按有人值守执行（`task_submission_service.py:68`）。
5. **前后端 SSE 断连与终态竞态**：Nginx 将 `1860s` 挂在整个 `/api/v1/nl2sql/`（`default.conf.example:60-74`）；后端 `_stream_sdk_events`（`routes.py:343-481`）同步查库且先查记录再查任务存在终态漏发窗口；前端 `nl2sql.js:68-69,254-258` 丢弃 `: ping` 且无无字节超时，`nl2sqlTransport.js:176-182` 在 EOF 后 `getTask` 遇 5xx 误标失败。

## 2. 范围与固定决策

- **本次包含**：5 项独立修复；运行链路重构为「单会话只追加日志 + Node 常驻循环」；Python 唯一对外入口与 SSE 转发；去 Redis；删消息队列与定时任务；精简 `da_agent_task`、退役 `da_agent_message`/`da_agent_sdk_record`/`da_agent_session_checkpoint`、独立 `da_agent_message_feedback`；一次性存量迁移与切换；更新 `AGENTS.md` 与部署/镜像工作流。
- **不在本次范围**：长期主会话 / 后台会话 / 收件箱 / 多智能体具体设计（见第 8 节仅确认不挡路）；账号/权限/Skill/前端主体 UI 改造；已入 `docs/TODO.md` 的存量问题（经验总结标题判重与漏导入、评测 runner 显式无人值守参数）。**一步到位，不留双轨兼容分支与分阶段灰度。**

| 维度 | 决策 |
| :--- | :--- |
| 唯一真相 | 每会话一条 MySQL 只追加日志 `da_agent_session_entry`（线性 `seq`）；卡片、决定、取消、终态均为 Pi custom entry；消息列表、历史与附件直接从日志派生，公开 `message_id` 为受理时分配的全局 ID（非 Pi 8 位短 ID）。 |
| 表模型（参照服务端通行模式） | `da_agent_task` 瘦身为精简运行记录（`task_id`/`topic_id`/`task_status`/`request_key`/时间戳/`error_json`），仅在受理/起跑/发卡/答卡/终态与日志同事务更新；`da_agent_message` 退役；用户反馈迁至 Python 独占表 `da_agent_message_feedback`。 |
| 单写者与常驻循环 | Node 单实例、每活跃会话一个常驻循环，以 `expected_seq` 乐观锁防重叠写；旧实例确认退出是新实例启动及孤儿沙箱清理的前置条件。 |
| 卡片与写工具防重 | 热路径内存 `await`，冷路径从日志重建并用同一段工具代码应用决定；同批后续调用均标“未执行”。写工具严格按 `决定 → 授权复验并提交 tool_dispatch_started → 执行 → 结果`；有开始无结果 = “执行被中断，结果未知”，绝不重放。 |
| 通信与 `RunSpec` | Python 是唯一对外入口并 `httpx` 转发 SSE（不用 Nginx `auth_request`）；Node 仅内网可达，**起跑/冷恢复/超时结算统一由单一路径向 Python 拉取新鲜 `RunSpec`**（现解凭据与复验授权，首包不重复传 `RunSpec`），日志只存非秘密引用。内部协议带版本号。 |
| 超时策略 | 有人值守单一总上限 **1 天（86400s）**，从**最近一次用户输入（发消息或答卡）起算**；无人值守 **1800s**；模型流空闲用 `fetch` 包装进入 Pi 重试。 |
| 删减与保留 | 去 Redis；删消息队列与定时任务（含前端无用封装）；保留前端 `#45` 客户端队列；保留经验总结（单一触发者）。公开取消终态维持 `suspended`（`task_status.py:17-32`），`waiting_input`/`waiting_permission` 状态名保留。 |
| 切换与回退 | 停写 → 停旧协调器 → 终止非终态任务/卡 → 备份 → 建表 → 复制校验 → 闭写启新并冒烟 → 显式删源表 → 放量；回退恢复该备份。 |

## 3. 目标拓扑

```text
浏览器 / Widget / 嵌入 SDK / Remote MCP / 评测脚本
  │
  ▼  dataagent-frontend (Nginx)：SSE 独立路由（关缓冲、read 120s），普通 REST 60s
  │
  ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ 控制面：dataagent-backend（纯 Python，唯一对外入口，无 Node/docker.sock） │
│  - Cookie / JWT / Widget 鉴权、归属校验、业务表 CRUD、反馈表独占写入     │
│  - 转发运行命令（发消息/答卡/取消/删会话/MCP 探测）与 httpx 流式转 SSE    │
│  - 向内网提供 RunSpec 解析接口（现解凭据 + 复验执行授权）；经验总结单触发 │
└──────────────────┬───────────────────────────────────▲──────────────────┘
                   │ 内网 HTTP（命令 / SSE）            │ 内网 HTTP（按 task_id 拉 RunSpec）
                   │ Authorization: Bearer + X-DataAgent-Protocol-Version: 1
                   ▼                                   │
┌─────────────────────────────────────────────────────────────────────────┐
│ 数据面：dataagent-runtime（纯 Node 22，仅内网可达，持 docker.sock）       │
│  - 每活跃会话一个常驻循环（SessionActor），内存持 Pi AgentSession         │
│  - 独占 da_agent_session_entry、da_agent_topic 运行列与精简 da_agent_task │
│  - 内存推实时增量、按日志派生 SSE/历史事件；按 topic_id 管理温 oda-sandbox │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    │ docker exec --env（容器内进程组包装器）
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ 工具沙箱：oda-sandbox（零凭据、只读根分区、--init、默认无网、不跨会话）    │
└─────────────────────────────────────────────────────────────────────────┘
```

**不用 Nginx `auth_request`**：对外 SSE 需同时覆盖 Cookie、JWT、Widget（含 `Origin`/`X-DataAgent-*` 与首访建号）、按 `task_id` 校验归属、跨域 `OPTIONS` 及本地直连 8900；由 Python 统一鉴权并用 `httpx` 流式转发可消除全部网关鉴权分叉。

## 4. 核心机制设计

### 4.1 单会话只追加日志与双维度分离

- **唯一真相**：每会话在 `da_agent_session_entry` 中按 `(topic_id, seq)` 严格线性递增。Pi 原生条目（`session` header、`message`、`compaction` 等）进模型上下文；平台自定义条目经 Pi `SessionManager.appendCustomEntry(customType, data)` 写入（不进模型上下文，已核实 Pi 1.4.0 `session-manager.d.ts:73-85,272-273`）。
- **线性 `seq` 与 Pi 树分离**：`appendCustomEntry` 会推进 Pi 内部 `leafId`，因此 SSE 游标与运行状态折叠一律按线性 `seq`，模型上下文分支由 `entry_id`/`parent_id` 与会话行 `committed_leaf_id` 维护；重建时显式 `manager.branch(committed_leaf_id)`（空叶子用 `resetLeaf()`）。
- **写入屏障**：在 `SessionManager` 追加边界拦截全部新条目，经每会话串行写队列落库；在**工具派发前、发卡前、终态前、空闲回收前**必须 `await queue.drain()`。

### 4.2 常驻循环（Actor）、单写者与并发控制

- **单实例前置条件与 `expected_seq` 兜底**：旧 Node 实例确认完全退出是新实例启动与孤儿沙箱清理的前置条件。每次追加日志仍在同事务执行 `UPDATE da_agent_topic SET last_seq = last_seq + 1, ... WHERE topic_id = ? AND last_seq = ?`；若影响行数为 0（异常重叠写），当前 actor **立即停止写入并停止后续工具派发**。
- **同串行边界仲裁**：Actor 串行化状态变更与命令仲裁，不把整轮推理锁在控制命令前。决策、取消与工具派发在同一 per-session 串行边界内校验当前卡及取消状态：Pi `abort()` 会等会话空闲（已核实 Pi 1.4.0 `agent-session.js:1971-1981`），因此卡片等待须同时监听用户决定、截止定时器与取消信号三方竞争。
- **并发槽与空闲回收**：全局信号量（默认 8），**等卡期间释放执行槽**，唤醒后重取（取槽前后复检取消与总超时，槽只还一次）。无活跃任务时按空闲 TTL（默认 20 分钟）释放 `AgentSession`、MCP 连接与温沙箱，回收与重建在同一串行边界内互斥。
- **温沙箱与动态配置**：按需懒启动，加 `--init` 并打 `oda.managed=true`/`oda.topic_id`/`oda.runtime_instance` 标签；绑定配置指纹（技能挂载 + 知识注入版本 + 网络/资源参数），每轮前指纹变即重建；动态变量（`DATAAGENT_ORIGINAL_QUESTION`、`DATAAGENT_PLAN_STATE`、SQL 超时）每次 `docker exec --env` 注入。命令经容器内进程组包装器（`start_new_session=True`）执行，超时仅 `os.killpg` 并确认清理完成后才复用容器。
- **多入口忙碌与排队**：同一会话已有活跃任务（按日志折叠最新未终态任务判定）时，Node 统一返回 `409 busy`（不设冗余 `busy_policy` 参数），由 Python 按入口映射：Remote MCP 返回 `thread_busy`（保留按 `(agent_id, user_id, request_key)` 幂等重试与轮询后令牌复验，`remote_mcp.py:173-266`）；Web/Widget/嵌入 SDK 返回 HTTP 409，由前端 `#45` 客户端队列继续排队（保留 `#45`，因 Pi `followUp()` 属同次运行、`steer()` 唤不醒等卡工具，`ConversationRoot.vue:251-345`）。交互能力由 Python 传入：Web/Widget/SDK 为 `interactive=true`，Remote MCP 与经验总结为 `interactive=false`（评测无人值守选项另在 `docs/TODO.md` 跟踪）。

### 4.3 卡片跨重启、写工具防重与 Pi 1.4.0 冷续跑边界

1. **发卡提交**：排空挂起条目后，单事务追加 `da.card_requested`（含 `task_id`/`request_id`/`kind`/`tool_call_id`/`tool_name`/`server_identity`/`arguments`/`batch_tool_call_ids`/`plan_version`/`deadline_at`/`card_ui`），并更新 `da_agent_topic`（`waiting_input`/`waiting_permission` + `wait_deadline_at`）与精简 `da_agent_task.task_status`，再推 SSE。
2. **决定、取消与派发边界**：
   - 回答、自动超时（沿用 `interaction_policy.py:40-84`）与取消在同一串行边界内检查当前卡和取消状态；
   - `da.card_decided` 带唯一键 `(topic_id, card_request_id)` 落库，先到者胜，后到者幂等返回生效决定；非破坏性工具的“本会话记住”同事务写入 `da_agent_topic.approved_tools_json`。纯本地提问/计划回答可与补齐结果同批提交；
   - 写工具执行前（覆盖审批放行、记住权限、`acceptEdits`、`bypassPermissions`），在串行边界内复验未取消且工具服务身份/计划版本匹配，**必须先提交 `da.tool_dispatch_started` 成功后再发起外部调用**（绝不用 Pi 的 `tool_execution_start`，已核实 Pi 1.4.0 `agent-loop.js:384-390,499-519` 它早于 `beforeToolCall` 授权检查）；完成后追加 `toolResult` 与 `da.ui_tool_result`。
   - **崩溃防重**：有 `da.tool_dispatch_started` 无结果 = 写入“执行被中断，结果未知，请先核对外部状态再决定是否重做”，绝不重放；删掉 `claim_confirmed_operation`。
3. **热/冷路径统一与 Pi 1.4.0 入口核实**：
   - 保持 `session.agent.toolExecution = "sequential"`（`sdk-session.ts:55`），防止卡片后面的同批工具提前派发；热路径与冷路径对同批排在卡片之后的调用一律补“未执行”（`cell.ts:341-343,397` 文案）。
   - 冷路径先向 Python 拉取新鲜 `RunSpec` 并复验授权，从日志加载并**按 `tool_call_id` 逐调用恢复**：复用已有已提交 `toolResult`，仅补缺项；已有 `da.tool_dispatch_started` 但无结果的调用补“执行被中断，结果未知”且绝不再次派发；未派发的获批调用用与热路径同一段工具代码执行，同批后续缺失调用补“未执行”，推进 `committed_leaf_id`。
   - **Pi 1.4.0 源码核实**：`AgentSession` 公开方法仅有 `prompt()` / `sendCustomMessage()` / `sendUserMessage()`，**无公开 `continue()`**（`agent-session.d.ts:553,574,585`）；自动重试、自动压缩与收尾在私有 `_startRun()` / `_handlePostAgentRun()` 循环中（`agent-session.js:1423-1473,1531-1565`），而直接调 `session.agent.continue()`（`agent.js:254-276`）虽可从尾条 `toolResult` 继续，却会绕开 `_handlePostAgentRun()`。`sendCustomMessage(..., { triggerTurn: true })`（`agent-session.js:1844-1871`）是进入 `_startRun()` 的公开入口。**PR-8 第 1 步**须在真实 Pi 1.4.0 单测中比对并定型冷续跑入口（`sendCustomMessage` 续跑 vs 复用 `_handlePostAgentRun` 等价封装），确保冷续跑同样具备重试、压缩与收尾能力。

### 4.4 启动收敛（无日志扫描）与 `RunSpec` 拉取

1. 在确认旧 Node 实例已退出后，清理残留的 `oda.managed=true` 孤儿沙箱容器。
2. 仅按 `da_agent_topic(session_status, wait_deadline_at)` 索引查三类会话（不扫日志表）：
   - `accepted`：向 Python 拉取 `RunSpec`，首次执行前同事务原子推进 `accepted → running` 并写 `da_agent_task.started_at`（对齐 `topic_task_store.py:1696-1721`）；
   - `running`：按当前 `task_id` 与 **`tool_call_id` 逐调用**折叠日志——**决定“已消费”的定义为该批次每个 `tool_call_id` 均已有已提交结果**。① 若存在已提交但**未消费**的 `da.card_decided`（含提问/计划/写审批）：复用该批已提交结果、仅补缺项（已有 `da.tool_dispatch_started` 无结果的调用补“执行被中断，结果未知”且不再派发），其余缺项走冷恢复补齐并续跑；② 若决定**已消费**或无未消费决定：对任一已有 `da.tool_dispatch_started` 无结果的 `tool_call_id` 补“执行被中断，结果未知”，统一收敛为 `suspended`（`run_interrupted`），绝不重复应用已消费决定；
   - `waiting_input` / `waiting_permission` 且 `wait_deadline_at IS NOT NULL`：已过期则拉取 `RunSpec` 按 `interaction_policy` 结算并冷续跑，未过期则重建内存定时器；无截止的保持等待。
3. **`RunSpec` 拉取失败收敛**：连接失败、超时或 `5xx`（如 Python 尚未启动就绪）保持待执行状态并在当前运行总预算内按指数退避重试；返回 `403`/`404` 或预算耗尽则写入明确 `da.run_terminal` 终态。

### 4.5 超时模型与模型流空闲看门狗

- **单一总超时**：有人值守（`interactive=true`）默认 **1 天（86400s）**，**从最近一次用户输入（发消息或答卡）起算**（同步修改 `AGENTS.md:78` “卡片等待不计入运行预算”）；无人值守（Remote MCP、经验总结）默认 **1800s**。
- **运行级空闲看门狗**：保留，兜底自身代码挂起。
- **模型流空闲看门狗（`fetch` 包装）**：在 `stream-fn-resolver.ts` 给 Pi provider 传入自定义 `fetch` 包装，监测响应体流 N 秒（默认 180s）无字节即中止底层请求并抛可重试超时错误，同时透传 `timeoutMs` 覆盖响应头前超时，直接进入 Pi 现有 10 次退避重试；外层用户取消立即中止不重试。
- **代理与前端解耦**：Nginx SSE 路由改按 10s `: ping` 配 120s 读超时（PR-2 同步修改 `AGENTS.md:69`），前端靠 35s 无字节检测 + 心跳重置重连计数 + 游标续传保活。

## 5. 接口与数据模型

### 5.1 MySQL 表结构

**1. `da_agent_session_entry`（新表，唯一真相）**
列：`id` (BIGINT PK)、`topic_id` (FK `ON DELETE CASCADE`)、`seq` (BIGINT NOT NULL)、`task_id` (VARCHAR(64) NULL)、`message_id` (VARCHAR(64) NULL，全局唯一公开消息 ID)、`entry_kind` (`pi`|`custom`)、`entry_type` (VARCHAR(64))、`entry_id` (VARCHAR(64)，Pi 会话内树节点 ID)、`parent_id` (VARCHAR(64) NULL)、`idempotency_key` (VARCHAR(128) NULL)、`card_request_id` (VARCHAR(128) NULL)、`payload_json` (LONGTEXT)、`created_at` (TIMESTAMP(3))。
索引：`UNIQUE (topic_id, seq)`、`UNIQUE (topic_id, idempotency_key)`、`UNIQUE (topic_id, card_request_id)`、`KEY (task_id, seq)`、`KEY (message_id)`。

**平台自定义条目（`entry_kind = 'custom'`，不进模型上下文）**：
- `da.task_accepted`：`task_id`、`prompt`、`user_message_id`、`assistant_message_id`、`agent_id`、`agent_snapshot_json`（或引用）、`provider_id`、`model`、`system_prompt_sha256`、`timeout_seconds`/`sql_*_timeout_seconds`、`interactive`、`source`、`workspace_baseline`（附件 diff 基线；**不含任何凭据**；存量旧任务删列前逐任务回填于此）。
- `da.card_requested` / `da.card_decided` / `da.tool_dispatch_started` / `da.ui_tool_result`（折叠前完整图表/表格结果）/ `da.run_retrying`（含 `discard_turn_id`）/ `da.run_cancel_requested` / `da.run_terminal`（`status` 为 `finished`/`error`/`suspended`，含 `assistant_message_id`、`final_content`、`usage`、`attachments`、`error`）/ `da.legacy_sdk_record`（存量一次性迁移用，承载原 `task_id`、顺序与原公开 `legacy_cursor`）。

**2. `da_agent_topic` 会话行同事务投影列**
新增 `session_status`（`idle`/`accepted`/`running`/`waiting_input`/`waiting_permission`）、`last_seq`（乐观锁列）、`committed_leaf_id`、`wait_deadline_at`（UTC）及索引 `idx_topic_session_status_deadline (session_status, wait_deadline_at)`；保留 `current_task_id`、`current_task_status`（`agent_draft_service.py:171,239` 等使用）与 `approved_tools_json`。

**3. `da_agent_task`（瘦身为精简运行记录）**
- **保留列**：`task_id` (PK)、`topic_id` (FK)、`task_status`、`request_key`（跨 Topic 唯一索引，支撑 Remote MCP 幂等，`20261119_000038_remote_mcp.py:22-23`）、`cancel_requested_at`、`started_at`、`finished_at`、`error_json`、`created_at`、`updated_at`。仅由 Node 在受理、起跑（`accepted→running` + `started_at`）、发卡、答卡、终态同事务更新。
- **删除列（已逐列核实当前表结构）**：PR-6 删 `source_queue_id`、`source_schedule_id`、`source_schedule_log_id` 及对应 3 个索引；PR-7 建表修订先将待删无默认值 `NOT NULL` 列（`prompt`/`provider_id`/`model_name`，`20260323_000004_magic_task_model.py:46-61`，及其余待删列）放宽为可空/带默认值，保证删表前冒烟可按精简列插入；PR-9 删表修订在同一维护窗口内删 `heartbeat_at`、`prompt`、`provider_id`、`model_name`、`agent_id`、`agent_snapshot_json`、`timeout_seconds`、`sql_read_timeout_seconds`、`sql_write_timeout_seconds`、`interactive`、`system_prompt_sha256`（`debug_enabled`/`last_event_seq`/`from_task_id`/`database_hint` 已由 `000046`/`000048` 删除）。删列前已逐任务回填至 `da.task_accepted`；公开 `TaskStatusResponse`（`models/schemas.py:660-675`、`topic_task_store.py:1519-1527`）与管理端系统提示查询（`topic_task_store.py:1669-1674`）统一从 `da.task_accepted` 读取，`heartbeat_at` 返回 `null`。

**4. `da_agent_message` 退役 & `da_agent_message_feedback` 新建（Python 独占）**
- 退役 `da_agent_message`：Pi 默认 `generateId` 仅生成 8 位十六进制且只在单会话内去重（已核实 Pi 1.4.0 `session-manager.js:20-28`），**不作为全局消息 ID**。公开 `message_id` 在受理时分配全局唯一 ID（`user_message_id` 与 `assistant_message_id`，沿用现有规则）写入日志条目 `message_id` 列，存量迁移原样保留旧 `message_id`。消息列表按 `(topic_id, seq)` **先筛选可见用户/助手消息（剔除历史 `show_in_ui=0` 行、内部自定义条目与重试废弃回合）再计数分页**，保留原排序、归属校验与清空反馈语义（`topic_task_store.py:1024-1046,1385-1411`）。
- 新建 Python 独占表 `da_agent_message_feedback`：`message_id` (VARCHAR(64) PK，对应上述全局 `message_id`)、`topic_id` (VARCHAR(64) NOT NULL)、`feedback` (VARCHAR(16) NOT NULL)、`feedback_at` (DATETIME NULL)、`updated_at` (DATETIME NOT NULL)，索引 `(topic_id)`、`(feedback_at)`。切换时一次性迁入存量非空反馈。

### 5.2 SSE 契约与独立可续传游标

- **统一游标规则（SSE 与分页同源）**：迁移出的 `da.legacy_sdk_record` 保留原始公开游标 `legacy_cursor`；新事件采用 `cursor = cursor_base + entry_seq * 1000 + sub_index`，其中 `cursor_base` 取该任务最大迁移游标（新任务为 `0`；且迁移前所有旧任务均已终止不再追加），从而保证新旧游标严格递增、永不重叠碰撞，无需额外事件计数表。
- **正确回放边界**：订阅实时通道、捕获已提交上界 `snapshot_seq = topic.last_seq` 与未完成块快照 `open_blocks` 在同一同步事件循环边界内完成。回放时**先按 `seq <= snapshot_seq` 查询日志行**，投影游标后**再按 `cursor > after_id` 过滤**，随后输出无游标的按块替换快照（复用现有 `content.delta` 带 `text` 字段格式，`pi_event_writer.py:185-207`、`reducer.js:124-132`），再接实时队列。
- **终态闭合与重连**：统一关闭条件为**任务行 `da_agent_task.task_status` 已处于终态（`finished`/`error`/`suspended`）且读方已越过该任务的最终回放上界**（对齐现有 `routes.py:447-480`），同时覆盖新任务与迁移旧任务（包括零事件任务及切换终止后仅含卡片事件、无 `da.run_terminal` 的任务）；客户端以已达或超过最终游标的 `after_id` 重连时立即正常关闭。每 10s 无输出发 `: ping\n\n`。

### 5.3 Node ↔ Python 内网 HTTP 契约（带协议版本）

内网双向请求均携带 `Authorization: Bearer <DATAAGENT_RUNTIME_TOKEN>` 与 `X-DataAgent-Protocol-Version: 1`，版本不匹配直接返回 `426 Upgrade Required`。

| 方向与接口 | 用途 | 关键输入 / 输出 |
| :--- | :--- | :--- |
| **Python → Node** `GET /internal/v1/health` | 探针 | `200`：`{ status, protocol_version, docker_ok, active_actors, warm_sandboxes }` |
| **Python → Node** `POST /internal/v1/sessions/{topic_id}/messages` | 受理任务（不传 `busy_policy`，不重复传 `RunSpec`） | 入：`task_id`/`idempotency_key`/`request_key`/`prompt`/`interactive`/`user_message_id`/`assistant_message_id`/`agent_id`/`provider_id`/`model`/`system_prompt_sha256`/`workspace_baseline`；出：`200`（受理/幂等命中）或 `409`（忙碌） |
| **Python → Node** `POST /internal/v1/sessions/{topic_id}/decisions` | 答卡/审批 | 入：`task_id`/`request_id`/`kind`/`decision` 或 `answers`/`note`/`remember`；出：`200`（生效决定，幂等）或 `409` |
| **Python → Node** `POST /internal/v1/sessions/{topic_id}/cancel` | 取消任务 | 入：`task_id`/`reason`；出：`200` |
| **Python → Node** `GET /internal/v1/tasks/{task_id}/stream?after_id=` | SSE 实时流（Python `httpx` 透传） | `text/event-stream` |
| **Python → Node** `GET /internal/v1/tasks/{task_id}/events?after_id=&limit=` | 分页事件（与 SSE 同源派生与游标） | `200`：`{ task_status, next_after_id, has_more, records }` |
| **Python → Node** `DELETE /internal/v1/sessions/{topic_id}` | 删会话前停写清资源 | `200`（关闭准入、取消在飞、销毁 actor 与温沙箱） |
| **Python → Node** `POST /internal/v1/mcp/probe` | 管理端 MCP 探测 | 入：MCP 配置；出：`200`（工具与注解） |
| **Node → Python** `GET /internal/v1/tasks/{task_id}/run-spec` | **唯一 `RunSpec` 入口**（首跑/冷恢复/超时结算） | 出：`200`（已复验执行授权的最新模型+凭据、系统提示、技能、MCP、权限模式、预算、`runtime_env`）、`403/404`（终止）或 `5xx`/超时（预算内退避重试） |

## 6. 写入归属矩阵

| 资源 / 表 | 唯一写者 | 读方 | 约束 |
| :--- | :--- | :--- | :--- |
| `da_agent_session_entry` | **Node** | Node、Python（日志派生读与迁移） | `expected_seq` 乐观锁 |
| `da_agent_topic` 运行列（`session_status`/`last_seq`/`committed_leaf_id`/`wait_deadline_at`/`current_task_*`/`approved_tools_json`） | **Node** | Node、Python | 与日志追加同事务 |
| `da_agent_task`（精简运行记录） | **Node** | Node、Python | 仅受理/起跑/发卡/答卡/终态同事务更新 |
| `da_agent_topic` 业务列（建删会话/`title`/`permission_mode`） | **Python** | Python、Node | 删会话前须先调 Node `DELETE /internal/v1/sessions/{id}` 确认停写 |
| `da_agent_message_feedback`、`da_system_prompt` 及全部业务表（用户/角色/智能体/Skill/MCP/知识/设置/评测） | **Python** | Python | Node 零写业务表；经验总结单一触发，终态后由 Python 收集候选 |
| Schema 迁移（Alembic） | **Python** | — | 统一由 `dataagent-backend/alembic` 管理 |
| 共享卷 `/dataagent_runtime/<topic_id>/{workspace,results}` | Python（上传/建删目录）、Node/沙箱（执行产出/大结果） | 双方 | 附件 diff 基线存 `da.task_accepted`，终态由 Node 写入 `da.run_terminal` |

## 7. 代码、表与组件删减清单

下列行数均已通过 `wc -l` 核实：

- **整文件与服务删除（1,404 行 + Redis）**：`pi_runtime.py`(544)、`pi_event_writer.py`(226)、`session_checkpoint.py`(117)、`live_events.py`(99)、`task_control.py`(6)、`frames.ts`(164)、`channel.ts`(107)、`main.ts`(95)、`probe-cli.ts`(46)（**`main.ts` 与 `probe-cli.ts` 在切换 PR-9 中与旧后端一并删除，避免破坏现网构建**）；删除 `deploy/docker-compose.yml` 中的 `redis` 服务。
- **整块删减（~1,900–2,200 行）**：`task_coordinator.py`(725→删 ~620)、`task_executor.py`(247→删 ~160)、`cell.ts`(582→删 ~150)、`topic_task_store.py`(3,178→删 ~950，含队列/定时/停靠/快照及 `da_agent_message` 写路径)、`routes.py`(844→删 ~300，含旧 SSE 循环与 `queue_router`/`schedule_router`)、`nl2sql.js`(删 `messageQueueApi`/`scheduleApi` ~35 行)。
- **删表**：`da_agent_message_queue`、`da_agent_message_schedule`、`da_agent_message_schedule_log`（PR-6）；`da_agent_session_checkpoint`、`da_agent_sdk_record`、`da_agent_message`（PR-9 切换并校验完成后删除）。
- **简化验收指标**：普通卡片回答触发的新进程数 = **0**，全量历史重写次数 = **0**，跨服务恢复往返数 = **0**。

## 8. 对后续产品方向的支撑（不在本次范围）

长期主会话、后台会话（每日经验总结即首个形态）、用户级收件箱主动推送（审批仅写引用、回答仍写回源会话日志唯一仲裁）与多智能体委派均复用同一「单会话只追加日志 + 常驻循环」原语，无需新增状态机；具体设计不在本次范围。

## 9. 切换、一次性迁移与回退顺序（严格按序）

1. **停写**：维护窗口关闭对外写请求、Remote MCP 写入与每日总结触发入口。
2. **停旧协调器**：停止旧 `dataagent-backend`（确保零旧协调器、零恢复/超时自动批准循环存活）。
3. **终止非终态任务与卡片**：将所有非终态任务（含 `waiting`/`running`/`waiting_input`/`waiting_permission`）**一律置为 `suspended` 终止，绝不触发旧版超时自动批准**（`interaction_policy.py:79-84`、`task_coordinator.py:497-507`）。
4. **全量备份 MySQL**：执行 `scripts/backup-db.sh`（**备份在终止挂起卡片之后拍摄**，作为回退基线）。
5. **显式建新表、放宽待删列约束**：运行 PR-7 建表 Alembic 修订（建 `da_agent_session_entry`、`da_agent_message_feedback`、`da_agent_topic` 新列，并放宽 `da_agent_task` 待删 `NOT NULL` 列如 `prompt`/`provider_id`/`model_name` 为可空/带默认值，使删表前冒烟可按精简列写入；**不删源表**；`docker-entrypoint.sh:21-27` 已移除启动自动 `alembic upgrade head`）。
6. **一次性复制与数据校验**：运行迁移脚本——① 逐任务从 `da_agent_task` 回填元数据（`prompt`/模型/助手/`system_prompt_sha256`/预算等）到 `da.task_accepted`；② 搬迁 `da_agent_session_checkpoint`、`da_agent_sdk_record`（保原 `task_id`/顺序/`legacy_cursor`）与 `da_agent_message`（保原 `message_id` 与可见标记）至 `da_agent_session_entry`；③ 迁非空反馈至 `da_agent_message_feedback`；核对条目总数与所有非空 `committed_leaf_id` 可达性。
7. **闭写启新并冒烟**：保持外部写流量关闭，确认旧后端与 `redis` 已停，启动单实例新版 `dataagent-runtime` + `dataagent-backend`（核对健康检查与协议版本）；**用新版 API 实测 4 类迁移样本**（图表、已答卡片、失败/重试轮、无快照主题，含**非零旧 `after_id` 续传**、旧任务详情与管理端系统提示查询）**+ 1 轮真实新请求**（不留旧表读回退）。
8. **显式删源表与死列**：冒烟通过后，由运维/切换命令**显式执行** PR-9 删表修订，drop `da_agent_session_checkpoint`、`da_agent_sdk_record`、`da_agent_message` 及 `da_agent_task` 冗余列。
9. **放开外部流量**。
10. **回退**：停新服务 → `scripts/restore-db.sh` 恢复第 4 步备份 → 启动旧版镜像与 Redis（升级后新增对话会丢失）。

## 10. 取舍、已知代价与待核实项

- **已知代价**：Node 引入 `mysql2` 直连 MySQL（靠第 6 节单写边界控风险）；常驻内存与温沙箱靠空闲 TTL 与上限控制；发布切换需确认旧实例退出后再启新；需要一次停服维护窗口与存量迁移。
- **待核实项**：① PR-8 第 1 步在真实 Pi 1.4.0 上定型并验证冷续跑入口（确保重试/压缩/收尾完整触发）及 `SessionManager` 追加边界无漏条目（含 compaction）；② 200+ 条目长会话全量加载的冷启动耗时与内存基准（一期全量加载，实测为未来主会话是否按 `compaction` 边界加载提供依据）。
