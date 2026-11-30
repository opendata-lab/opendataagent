# DataAgent Session-First 控制面/数据面分离与长会话架构设计

日期：2026-11-28（2026-11-29 结合双轮评审与控制面/数据面分离决策定稿）
状态：已定稿（待编写实施计划）
关联计划：`docs/plans/2026-11-28-session-first-runtime-architecture-plan.md`（待补充）
前置设计：[2026-11-03-agent-runtime-sandbox-architecture-design.md](./2026-11-03-agent-runtime-sandbox-architecture-design.md)

## 1. 背景与现状问题

### 1.1 继承 2026-11-03 改造的四条安全与隔离红线（绝不倒退）

2026-11-03 的大改造将旧版 5 层嵌套（Python backend → Python runner → 子容器 Python → 子容器 Node → bash，且凭据进子容器）收敛为清晰的安全边界。以下 4 条红线**全部保留，一条不退回**：

1. **凭据零进沙箱**：LLM API Key、MySQL 密码、MCP 凭据永远不进入 `oda-sandbox`；`oda-sandbox` 保持零凭据、只读根分区、默认 `--network=none`、无 Docker socket。
2. **基础工具直通容器**：`bash/read/write/edit/ls/find/grep` 100% 在 `oda-sandbox` 内执行，不回退宿主机，不引入静态正则拦截。
3. **绝不跨 Topic 建共享 `WARM_POOL`**：沙箱容器严格按单个 Topic 隔离，绝不跨会话复用。
4. **控制面零 Docker 权限（进一步加固）**：本次将控制面与数据面拆成两个独立服务后，对外暴露的 `dataagent-backend`（Python）不再安装 Node、不再挂载 `/var/run/docker.sock`，安全隔离比 2026-11-03 更进一步。

### 1.2 当前残留的结构性病灶

当前实现仍把长对话硬塞在“短命 RPC 任务 + Python 通过 stdin/stdout 微操临时 Node 子进程”的范式里，衍生出 5 类顽疾：

1. **双脑短命子进程胶水过重**：Python `pi_runtime.py`（24 KB）每段 `spawn` 新 Node 进程并维护自研 `frames.ts` 帧协议；`sdk-session.ts` 覆盖替换 `session.agent.streamFunction`，绕开了 Pi SDK 原生的 `httpIdleTimeoutMs`，导致模型返回响应头后流卡死无法触发重试。
2. **全量快照塞 MySQL 撞 8 MiB 硬顶**：`session_checkpoint.py` 每次暂停/结束都将 `sdk.manager.getEntries()` 全量序列化写入 MySQL（上限 8 MiB），而 Pi 的 compaction 只追加摘要不删旧条目，长会话必然触发 `SESSION_SNAPSHOT_TOO_LARGE`。
3. **短命沙箱把单条命令超时升级为整轮失败**：`docker-sandbox-manager.ts` 在 `SANDBOX_COMMAND_TIMEOUT` 时直接 `close()` 删容器并置 `closed = true`，同时控制面保留 `PI_RUN_TIMEOUT`（1800s）和 `PI_RUN_IDLE_TIMEOUT`（300s），复杂任务动辄被强杀作废。
4. **单节点却承担“伪分布式 Redis 租约”的脑裂风险**：全仓库仅 `task_coordinator.py` 使用 Redis；其 `_heartbeat_loop` 先同步写 MySQL 再非原子续 Redis 租约且无异常捕获，一次 MySQL 抖动就会静默丢失心跳、30 秒后把健康任务标成 `suspended` 造成脑裂。
5. **前后端 SSE 边界存在断连漏洞**：Nginx 将 `1860s` 作用在整个 `/api/v1/nl2sql/`；后端 SSE 协程同步查 MySQL 会阻塞 10s `: ping`；前端丢弃 `: ping`、`reader.read()` 无无字节超时、流 EOF 调 `getTask` 遇 502 会直接把运行中的任务误标成 `failed`。

## 2. 已确认的架构决策（2026-11-28 / 2026-11-29 用户拍板）

| 编号 | 决策项 | 拍板结论 |
| :--- | :--- | :--- |
| **SR-01** | 服务拆分与部署形态 | **拆分为控制面（`dataagent-backend`，纯 Python）与数据面（`dataagent-runtime`，纯 Node）两个独立服务**。单机 1+1 起步，移除 `redis` 容器，总容器数维持 3 个（`frontend` + `backend` + `runtime`）；为未来数据面 1+N 水平扩展预留清晰契约（`topic_id` 一致性哈希粘性路由 + 共享卷）。 |
| **SR-02** | 通信方向 | **100% 严格单向依赖（`Control Plane ──► Data Plane ──► oda-sandbox`）**，零 Node 反向回调 Python，零 `DATAAGENT_CONTROL_PLANE_URL`。 |
| **SR-03** | 演进方式 | **一步到位**，不保留旧 stdio 协议或 Redis 过渡兼容分支。 |
| **SR-04** | 单一归属边界 | Python 独占业务对象、MySQL 真相源、鉴权、调度与对外 SSE；Node 独占 Pi 执行、磁盘 `session.jsonl`、MCP 执行/探测与 `oda-sandbox` 生命周期。 |

## 3. 目标拓扑与职责边界

### 3.1 总体拓扑（标准控制面 / 数据面 / 沙箱三层分工）

```text
浏览器 / Widget / 嵌入 SDK / Remote MCP（统一走控制面入口）
  │
  ▼  dataagent-frontend (Nginx)
     ├─ SSE 独立路由：proxy_read_timeout 120s, proxy_send_timeout 60s, 关缓冲
     └─ 普通 REST 路由：60s
  │
  ▼
┌──────────────────────────────────────────────────────────────────────┐
│ 1. 控制面：dataagent-backend（纯 Python 镜像，无 Node，无 docker.sock）│
│    - 鉴权 / Widget 站点 / SDK / Remote MCP / Agent & Skill & MCP 管理  │
│    - MySQL 唯一写入者（Topic / Message / Task / SDK Record / 卡片事务）│
│    - 单节点内存调度（per-Topic 串行锁 → 全局 Semaphore）& 定时任务     │
│    - 对外提供统一 SSE 流（live_events + MySQL 回放，10s : ping）      │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ 100% 单向内网 HTTP（Bearer Token）
                                │ DATAAGENT_RUNTIME_URL=http://dataagent-runtime:8910
                                ▼
┌──────────────────────────────────────────────────────────────────────┐
│ 2. 数据面：dataagent-runtime（纯 Node 镜像，仅内网可达，持 docker.sock）│
│    - 独占 /dataagent_runtime/<topic_id>/session.jsonl（Pi 原生追加树）│
│    - 按单次 run 实例化并 dispose() 原生 Pi AgentSession               │
│    - 外层流代理实现 180s 首包/流内空闲超时（覆盖生成 + compaction）    │
│    - 独占 @modelcontextprotocol/sdk（执行 + 连通性探测）              │
│    - 按 Topic 懒启动/空闲回收 oda-sandbox 容器（不跨 Topic 共享）      │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ docker exec --env (容器内 Python setsid 包装器)
                                ▼
┌──────────────────────────────────────────────────────────────────────┐
│ 3. 工具沙箱：oda-sandbox（零凭据、只读根分区、--init、默认无网）        │
│    /mnt/workspace (rw) · /mnt/results (ro) · /opt/skills/* (ro)      │
│    与 backend/runtime 共享本地卷 /dataagent_runtime（未来可换 NFS）   │
└──────────────────────────────────────────────────────────────────────┘
```

### 3.2 详细职责边界（单一归属矩阵）

| 场景 / 操作 | 归属方 | 衔接链路与约束 |
| :--- | :--- | :--- |
| **建会话（`POST /topics`）** | **纯 Python**（Node 0 参与） | Python 鉴权 → 写 MySQL `da_agent_topic` → 创建空目录 `/dataagent_runtime/<topic_id>/{workspace,results}` → 返回 `topic_id`。不通知 Node、不建 `session.jsonl`、不拉沙箱。 |
| **查列表 / 历史 / 附件上传下载 / 改配置** | **纯 Python**（Node 0 参与） | Python 直接读写 MySQL 与共享卷上的 `workspace/`、`results/`。 |
| **发消息与执行（`POST /deliver-message`）** | **Python 协调 → Node 执行** | ① Python 校验并在 `create_task` 事务中 `FOR UPDATE` 防同 Topic 并发冲突，落库 user message + task(`waiting`) 立即返 `task_id`。<br>② Python 调度器按序拿 **per-Topic 锁 → 全局并发槽**，拼装自包含执行请求（`topic_id`、`task_id`、`committed_leaf_id`、`prompt`、`model+apiKey+baseUrl`、`system_prompt`、`skills`、`mcp_servers`、`permission_mode`、`plan_approved`、`budget`、`runtime_env`）单向调 Node `POST /internal/runs`。<br>③ Node 懒初始化/打开 `session.jsonl` → 按 `committed_leaf_id` 分支对齐 → 创建干净 `AgentSession` 执行推理与工具 → 通过同一 HTTP 响应流推回事件与最终 `new_leaf_id`。<br>④ Python 边收流边推内存 `live_events`（供前端 SSE）并落 MySQL `da_agent_sdk_record`；收到终态/卡片帧后在单个 MySQL 事务里原子提交 `leaf_id` + `state_json` + 终态消息/卡片。 |
| **卡片暂停 & 用户回答** | **Python 管事务 → Node 续跑** | 弹卡片时 Node 结束流并返回 `parked + new_leaf_id + interaction`，立刻 `dispose()` `AgentSession`（沙箱温留，20 分钟空闲回收）；Python 原子落库卡片与 `leaf_id` 并释放并发槽；用户回答后 Python 入队再次调 `POST /internal/runs` 续跑。 |
| **已批准的 MCP 写操作执行** | **Python 编排 → Node 单向执行** | ① Python `claim_confirmed_operation`（`ready → executing`），记 `tool.started`；<br>② Python 单向调 Node `POST /internal/mcp/execute` 执行该单条工具并拿回结果（大结果由 Node 落盘 `results/`）；<br>③ Python 落库 `save_confirmed_operation_result`（`executing → done`）并记 `tool.completed`；<br>④ Python 把结果拼进 `prompt` 再调 `POST /internal/runs` 继续推理（写进 `session.jsonl` 的内容与现版完全一致）。**彻底消除反向回调。** |
| **管理端 MCP 连通性探测** | **Python → Node 单向调用** | `mcp_admin_service.py` 改调 `POST /internal/mcp/probe`，彻底删除 Python 本地 `spawn` `probe-cli.js`。 |
| **取消任务（`POST /tasks/{id}/cancel`）** | **Python 记库 → Node 秒停** | Python 写库 `cancel_requested_at` → 立刻单向调 Node `POST /internal/runs/{task_id}/cancel` → Node 毫秒级 `abort()` 模型请求并触发容器内进程组终止（不毁容器）。 |
| **删会话（`DELETE /topics/{id}`）** | **Python 主导 → Node 清沙箱** | `api_delete_topic` 改为 async：先取消活跃任务、拿 per-Topic 锁、单向调 Node `DELETE /internal/topics/{topic_id}` 销毁温沙箱，最后再删 MySQL 记录与磁盘目录。 |
| **对外 SSE 实时流** | **纯 Python 对外** | 前端永远只连 Python 的 `GET /api/v1/nl2sql/tasks/{task_id}/sdk-events/stream`，由 Python 统一负责多端观看、断线续传与历史回放。 |

## 4. 关键机制设计（逐条闭合 Codex & Argon 评审发现）

### 4.1 磁盘 `session.jsonl` 与 MySQL 事务一致性（解决 8 MiB 墙与双写失步）

- **职责分离**：
  - `/dataagent_runtime/<topic_id>/session.jsonl`（Node 独占）：Pi 原生追加树，存放 LLM 上下文与 compaction 摘要，彻底消灭 8 MiB `SESSION_SNAPSHOT_TOO_LARGE`。
  - MySQL `da_agent_session_checkpoint`（Python 独占）：不再写 `header_json`/`entries_json`，仅在每次段完成或停卡片的同一事务中原子更新 **`leaf_id`、`state_json`（~1 KB，含 `plan_approved`/`interaction`/`workspace_baseline`）与 `version`**。
- **利用 Pi 追加树实现零截断事务回滚**：
  - `SessionManager.open()` 在每个 `message_end` 会实时 `appendFileSync`，且打开文件时默认将 `leafId` 指向最后一行。
  - 每次 `POST /internal/runs` 启动时，Node 严格按 `SessionManager.open(sessionFile, topicDir, "/mnt/workspace")` 打开会话（传入第 3 参数 `cwdOverride = "/mnt/workspace"`，避免写入宿主目录），随后**立即按 Python 传入的 `committed_leaf_id` 执行 `manager.branch(committed_leaf_id)`**（若尚无已提交 `leaf_id` 但文件已有未提交残留条目，则调用 `manager.resetLeaf()`）。
  - 任何因崩溃、并发取消或 MySQL 事务回滚导致的磁盘未提交条目（含悬空卡片回合），下次运行时都会自动成为无人引用的死分支，无需截断 JSONL 文件即可保证磁盘与数据库严格一致。
- **存量会话懒迁移**：当旧 Topic 首次进入且磁盘尚无 `session.jsonl` 时，Python 在首次请求中附带旧版快照或历史文本消息，Node 一次性写出合法的 `{"type":"session","id":...}` header 及初始条目并恢复原 `leaf_id`；此后完全追加写盘。
- **同 Topic 跨任务状态保持**：`plan_approved` 等 Topic 级状态在 `state_json` 中按 Topic 延续，不再因开启新 `task_id` 被清空（仅任务级 `interaction` 与 `usage` 按 `task_id` 隔离）。

### 4.2 Pi 1.4.0 流空闲超时与重试协议修复（覆盖普通生成 + Compaction）

针对 Pi 1.4.0 源码核实出的三处机制约束（`anthropic-messages.js:716`、`openai-completions.js:504`、`retry.js:156,203`、`compaction.js:486`）：

1. **凭据与 SDK 超时配置**：`resolveStreamFn` 接收每次 `POST /internal/runs` 下发的动态 `apiKey` / `baseUrl`（不再读常驻进程 `process.env`），调用底层 `streams.streamSimple` 时显式以真实 `apiKey` 覆盖 `options.apiKey`（避免 compaction 注入占位串）；`SettingsManager.inMemory` 显式配置 `httpIdleTimeoutMs: llmStreamIdleTimeoutSeconds * 1000`（默认 180s，避免 SDK 默认 120s 提前截断首包）。
2. **外层 `AssistantMessageEventStream` 代理 + 独立 `innerAbortController`**：
   - 在 `streamSimple` 封装层返回一个外层 `AssistantMessageEventStream` 代理对象，并在后台 producer 循环中持续拉取内层 provider 流，**同时覆盖普通生成的 `for await` 与 compaction 的 `.result()` 两条消费路径**。
   - producer 维护单块空闲计时器（默认 `DATAAGENT_LLM_STREAM_IDLE_TIMEOUT_SECONDS = 180`），收到任意 chunk 即重置。
   - **区分“用户取消”与“流空闲超时”**：
     - 外层用户 `options.signal` abort → 透传中止内层请求并正常输出 `stopReason: "aborted"`（立即结束不重试）；
     - 空闲计时器到期且外层用户未取消 → 仅 abort 传给底层 HTTP 请求的独立 `innerAbortController`，**拦截内层因 abort 产出的 `"aborted"` 事件**，改写并向外层流 `push({ type: "error", reason: "error", error: { ...output, stopReason: "error", errorMessage: "LLM stream idle timeout after 180s" } })` 后 `end()`（不从迭代器抛未捕获异常，且 `"timeout"` 词元精确命中 `retry.js` 的 `RETRYABLE_PROVIDER_ERROR_PATTERN`）。
   - 由此，普通生成与 compaction 在首包超时或流中途断流时，都能平稳进入已配置的 10 次指数退避重试（`run.retrying`），既不永久卡死，也不污染 `EventNormalizer` 状态。

### 4.3 常驻 Node 进程的内存边界

- Node 内存中按 `topic_id` **仅常驻**：per-Topic 执行互斥锁、当前运行 `AbortController`、以及该 Topic 的 `DockerSandboxManager`（带 20 分钟空闲 TTL）。
- **不跨运行缓存 `AgentSession`**：每次 `POST /internal/runs` 从磁盘 `session.jsonl` 毫秒级实例化干净的 `AgentSession`（绑定本次最新的模型、凭据、`system_prompt`、`permission_mode`、`plan_approved`、MCP 连接与事件流），并在 `finally` 中立即调用 `sdk.session.dispose()` 与 `mcpBridge.close()` 释放闭包与 V8 堆内存。

### 4.4 Session 级按需长驻沙箱与容器内进程组超时

1. **防僵尸进程耗尽 `--pids-limit=512`**：启动 `oda-sandbox` 时添加 `--init`（或以 `python -c "import signal,time; signal.signal(signal.SIGCHLD, signal.SIG_IGN); time.sleep(10**9)"` 作为 PID 1），保证所有孤儿孙进程被内核/init 立即回收，绝不累积 `<defunct>` 进程。
2. **启动自检清理孤儿容器**：容器打标签 `oda.managed=true`、`oda.topic_id=<id>`、`oda.runtime_instance=<id>`，不再依赖易误杀活跃任务的 `sleep 86400`。`dataagent-runtime` 启动时扫描并 `docker rm -f` 所有 `oda.managed=true` 且非本实例的残留容器。
3. **动态环境变量每命令注入**：`DATAAGENT_PLAN_STATE`、`DATAAGENT_ORIGINAL_QUESTION`、SQL 读写超时等动态变量改由每次 `docker exec --env KEY=VAL` 注入，彻底解决长驻容器冻结首轮环境变量的问题。
4. **容器内 Python 进程组包装器（满 PID 也可杀）**：
   - 每次 `docker exec` 在容器内由极简 Python 包装器以 `subprocess.Popen(..., start_new_session=True)` 启动业务命令（`proc.pid` 即容器内独立 PGID）。
   - 当命令超时（默认 `agent_bash_timeout_seconds = 600`）或宿主机取消断开 stdin/管道时，**由已占好 PID 槽位的容器内包装器直接执行 `os.killpg(proc.pid, SIGTERM)` → 宽限期 → `os.killpg(proc.pid, SIGKILL)`**，绕开“满 PID 时无法从外部 `docker exec kill`”的限制。
   - 单条命令超时后返回 `isError: true` 的工具结果（含已截断输出与“命令可能已留下部分工作区写入”提示），**不设 `segment_failed: true`，不销毁容器**，由模型自行调整方案继续。
5. **容器损坏自愈与空闲 TTL 回收**：
   - 若容器因 OOM 或外部原因消失导致 `docker exec` 异常，先 `docker rm -f` 确认旧容器已清除并重置 manager 状态，允许后续工具调用按需重建新容器（在本次错误中明确提示 `/mnt/workspace` 保留、`/tmp` 临时状态已重置）；仅 Docker daemon 不可用或清理失败才中止任务。
   - 默认 `DATAAGENT_SANDBOX_IDLE_TTL_SECONDS = 1200`（20 分钟）：当 Topic 无活跃运行与活跃命令（含等待卡片超时未答）满 20 分钟，自动 `docker rm -f` 回收容器释放内存；下次发消息或回答卡片无缝懒重建。

### 4.5 分层超时与两类入口预算模型

彻底移除 `PI_RUN_TIMEOUT`（1800s）与 `PI_RUN_IDLE_TIMEOUT`（300s），按入口是否有人值守（`interactive`）二分：

| 入口类别 | 包含场景 | 总墙钟上限（`timeout_seconds`） | 轮次 / 工具上限 | 交互卡片 |
| :--- | :--- | :--- | :--- | :--- |
| **有人交互（`interactive=True`）** | 主会话、Widget、嵌入 SDK | **`0`（无总墙钟上限）** | 默认上调至 `agent_max_turns = 100`、`agent_max_tool_calls = 500`（Agent 页可覆盖） | 启用 |
| **无人值守（`interactive=False`）** | Remote MCP（`api/remote_mcp.py`）、定时任务（`source_schedule_id`）、评测（`eval_routes.py`） | **显式预算**（默认 `1800s`，可由调用方指定） | 支持调用方显式指定 | **完全禁用**：移除 `AskUserQuestion` 与 `ExitPlanMode`，并在 `beforeToolCall` 直接 `tool.denied` 拦截需审批写操作，绝不 `park("permission")` |

- **消除 `0` 值裁剪陷阱**：`task_executor.py` 明确 `total_timeout_seconds == 0` 代表无总时长上限；仅当 `> 0` 时才扣减 `elapsed_seconds` 并参与工具预算 `min()` 裁剪。
- **MCP 边界清理**：删除 `mcp-client.ts` 中硬编码的 `1800_000` 兜底封顶，直接使用单次 `readTimeoutMs`（300s）/ `writeTimeoutMs`（60s）；`connect` 超时显式 `close()` 超时客户端；`listTools()` 与 `close()` 设明确有界超时；`MCP_WRITE_FAILED` 维持整段中止保护。

### 4.6 单节点去 Redis 调度与防竞态

- **彻底移除 Redis**：`deploy/docker-compose.yml` 删除 `redis` 服务；`config.py` 移除 Redis 配置；同步清理 `main.py` 启动日志与 `api/routes.py`（`/health`）对 `cfg.redis_host` / `cfg.redis_port` 的引用。
- **防同 Topic 并发建任务**：`create_task` 事务中 `SELECT current_task_id, current_task_status FROM da_agent_topic WHERE topic_id=%s FOR UPDATE`：若已有未终态任务（`waiting` / `running` / `waiting_input` / `waiting_permission`），交互入口返回 HTTP `409 Conflict`（前端 `useConversation.js` 已原生支持 `409`），定时任务 `_fire_schedule` 仅写入 `da_agent_message_queue` 保持 `queued` 等待消费，绝不覆写活跃 `current_task_id` 与卡片 checkpoint。
- **严格锁序防饥饿**：`_run_task` 严格按 **“先拿 per-Topic 锁 → 再拿全局 `asyncio.Semaphore(task_max_concurrency)`”** 加锁，防止单一 Topic 连续任务占满全部全局并发槽；停靠卡片释放并发槽与 Topic 锁。
- **卡片快答与状态收敛唯一写入者**：
  - 保留 `_task_done` 移出 `_active_tasks` 后对 `waiting` 状态的二次重检，防止卡片毫秒级快答漏调度；
  - `_recover_parked_tasks` 用 `task_id in self._active_tasks or task_id in self._queued_task_ids` 替代原 `_lease_exists`；
  - `_run_task` 是任务终态的唯一写入者：当 `POST /internal/runs` 的 HTTP 流在未收到终态事件前意外中断（如 `dataagent-runtime` 崩溃重启导致连接重置 / EOF）时，统一写入 `run.suspended` 并落库 `task_status = "suspended"`（绝不误标为 `error`）；
  - `dataagent-backend` 启动时做一次确定性收敛：将重启前遗留的 `running` 任务标为 `suspended`，重投 `waiting` 任务。

### 4.7 Nginx 路由隔离与前端零感知续传闭环

1. **Nginx 路由隔离（`deploy/docker/nginx/default.conf`）**：
   - 新增精确 SSE `location ~ ^/api/v1/nl2sql/tasks/[^/]+/sdk-events/stream$`：`proxy_buffering off`、`X-Accel-Buffering no`、`proxy_read_timeout 120s`、`proxy_send_timeout 60s`；
   - 普通 `/api/v1/nl2sql/` REST 路由恢复 `proxy_read_timeout 60s`、`proxy_send_timeout 60s`；
   - 同步在 `agent-conversation` SDK 文档中声明第三方宿主代理（如 OntoFoundry）需对 SSE 路由关闭缓冲并透传 `: ping`。
2. **后端 SSE 协程去阻塞（`dataagent-backend/api/routes.py`）**：
   - `_stream_sdk_events` 内所有同步 MySQL 查询（`_sdk_rows_upto`、`get_task`）移入 `asyncio.to_thread(...)`，保证 10s `: ping` 按时发出。
3. **前端重连闭环（`nl2sql.js` / `nl2sqlTransport.js` / `useConversation.js`）**：
   - `parseSseChunk` 遇到 `:` 注释行触发 `onHeartbeat?.()`，`nl2sqlTransport.js` 向上 yield `{ type: 'heartbeat' }`，`useConversation.js` 收到 `'event'` 或 `'heartbeat'` 时原地重置 `attempt = 0`；
   - `streamSdkEvents` 的 `reader.read()` 加 **35 秒无字节超时**，主动识别半开 TCP 连接并抛 `StreamInterrupted`；
   - `nl2sqlTransport.js` 流 EOF 后调 `getTask(taskId)` 遇到网络错误或 5xx 时包装为 `StreamInterrupted`，严禁把仍在运行的任务误标成 `failed`；
   - `useConversation.js` 在 `StreamInterrupted` 自动重连及 `poll()` 恢复期间不调用 `fail(error)`；`poll()` 确认任务仍在运行准备升回 SSE 时，复用 `load()` 的 `_v2state` reactive 激活与 `resumeAfterSeq` 续传逻辑。

## 5. 内部 HTTP 契约（100% 单向：控制面 ──► 数据面）

所有内部请求均携带 `Authorization: Bearer <DATAAGENT_RUNTIME_TOKEN>`（容器内网共享密钥）：

| 接口 | 用途 | 响应形式 |
| :--- | :--- | :--- |
| `GET /internal/health` | 数据面存活探针、Docker 可用性检查、活跃运行与温沙箱数 | JSON `200` |
| `POST /internal/runs` | 执行一轮对话或卡片恢复（携带 `topic_id`、`task_id`、`committed_leaf_id`、懒迁移种子、模型+凭据、提示词、MCP 清单、权限模式、预算、动态 `runtime_env`） | NDJSON/SSE 实时事件流，末帧携带 `terminal_status`、`new_leaf_id`、`interaction`、`usage` |
| `POST /internal/runs/{task_id}/cancel` | 立即打断指定运行（`AbortController` + 容器内进程组终止） | JSON `200` |
| `DELETE /internal/topics/{topic_id}` | 删会话时销毁对应 Topic 温沙箱与内存状态 | JSON `200` |
| `POST /internal/mcp/execute` | 控制面编排执行单次已批准的 MCP 写操作（大结果落盘 `results/`） | JSON `200`（含 `result` 或错误） |
| `POST /internal/mcp/probe` | 管理端检测 MCP 连通性与发现工具（取代 `probe-cli.js`） | JSON `200` |

**对外 HTTP / SSE API（`/api/v1/nl2sql/*` 与 Remote MCP）及前端组件契约 100% 保持兼容。**

## 6. 代码删减与部署变化

- **整块删除**：
  - `dataagent-backend/core/pi_runtime.py`（24 KB stdin/stdout 进程监督）
  - `dataagent-runtime-pi/src/protocol/frames.ts`、`src/protocol/channel.ts`、`src/main.ts`（stdio 入口）与 `src/mcp/probe-cli.ts`
- **大幅瘦身**：
  - `dataagent-backend/core/task_coordinator.py`（移除全部 Redis 客户端、非原子租约、5s 心跳协程与过期恢复扫描）
  - `dataagent-backend/core/session_checkpoint.py`（移除 8 MiB 校验与 `entries_json` 全量读写，仅保留 `leaf_id` + ~1 KB `state_json` 与写操作领取事务）
  - `dataagent-backend/core/task_executor.py`（改为组装请求并消费 `dataagent-runtime` HTTP 流）
  - `dataagent-backend/Dockerfile`（移除 Node 22、`dataagent-runtime-pi` 构建产物与 Docker CLI，变成纯 Python 轻量镜像）
- **新增 / 演进**：
  - `dataagent-runtime-pi/src/server.ts`（常驻 HTTP/SSE 服务入口）与 `dataagent-runtime-pi/Dockerfile`（纯 Node 22 + Docker CLI + `gosu` entrypoint，负责宿主机源路径探测与孤儿清理）
  - `deploy/docker-compose.yml`：移除 `redis`，新增 `dataagent-runtime`（与 `dataagent-backend` 共享 `/dataagent_runtime` 与 `dataagent-skills` 卷，仅内网通信）
  - `AGENTS.md`：同步更新超时规范、本地 smoke 方法（去 Redis、起双服务或用 `scripts/dev.sh`）与架构说明。

## 7. 取舍、风险与未来水平扩展路径

1. **单机起步 vs 未来数据面 1+N 水平扩展**：当前按单机 1+1 落地，控制面只配置单一 `DATAAGENT_RUNTIME_URL`，零分布式复杂度；未来若并发突破单机承载，只需将 `/dataagent_runtime` 切换为共享卷（NFS/EFS）并在控制面按 `topic_id` 一致性哈希路由到 N 个 `dataagent-runtime` 实例，协议与业务代码零推翻。
2. **数据面单进程故障半径**：常驻 Node 进程 OOM 会影响同一实例上同时运行的活跃任务（默认并发 ≤ 8）。通过工具全在带 `--memory` 的 `oda-sandbox` 执行、16 KB 大输出自动落盘、`AgentSession` 每 run 结束即 `dispose()`、以及为 Node 设置 `--max-old-space-size` 将内存控制在低位；若极端崩溃，Docker 自动拉起新实例，控制面立即将受影响任务收敛为 `suspended`。
3. **回退边界**：MySQL 表结构无破坏性 DDL，对外 API 无破坏性变更；如需回退旧版镜像，恢复旧 `docker-compose.yml`（含 Redis）并启动旧版镜像即可（历史消息与事件完整保留，新 `session.jsonl` 会在旧版中退化为从 `da_agent_message` 重建文本历史）。
