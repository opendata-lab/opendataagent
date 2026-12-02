# DataAgent 单会话只追加日志与常驻循环运行时实施计划

日期：2026-12-01
关联设计：[2026-11-28-session-first-runtime-architecture-design.md](../design/2026-11-28-session-first-runtime-architecture-design.md)
影响范围：`dataagent-frontend/`、`dataagent-backend/`、`dataagent-runtime-pi/`、`deploy/`、`AGENTS.md`、`docs/`

## 1. 总体顺序与环境前提

按两阶段推进，每个任务对应一个可独立评审与验证的 PR：
- **阶段 A（PR-1 ～ PR-5）**：5 个独立修复，无架构前置依赖，可先行合入并各自独立回退。
- **阶段 B（PR-6 ～ PR-10）**：删队列/定时任务 → 日志表 Schema 与迁移脚本 → Node 常驻运行时 → Python 控制面切流与去 Redis → `AGENTS.md` 与部署文档收口。

**本地环境前提**（遵循 `AGENTS.md`）：Node 使用 `.nvmrc`（`. "$HOME/.nvm/nvm.sh" && nvm use`）；Python 使用 `dataagent-backend/.venv-py313`；本地 Docker MySQL `dataagent-mysql`（`127.0.0.1:3326`，`dataagent` 库）；构建 `oda-sandbox:latest`。阶段 A 仍按现行拓扑（含本地 Redis）验收；PR-9 完成后不再需要 Redis。

---

## 2. 阶段 A：独立修复（先行，各自单独 PR）

### PR-1：前端 SSE 心跳、无字节超时与 EOF 5xx 容错
- **涉及文件**：
  - `dataagent-frontend/src/api/nl2sql.js`（`parseSseChunk`、`streamSdkEvents`）
  - `dataagent-frontend/src/views/intelligence/nl2sqlTransport.js`（`streamEvents`）
  - `dataagent-frontend/packages/agent-conversation/src/core/useConversation.js`（`subscribe`、`poll`）
  - 对应前端 Vitest 单测
- **实施要点**：
  1. `parseSseChunk` 与读取循环在收到任意字节或 `:` 注释行（`: ping`）时重置空闲计时并回调 `onHeartbeat`；
  2. `streamSdkEvents` 对 `reader.read()` 加 **35s 无字节超时**，超时抛 `StreamInterrupted`；
  3. `nl2sqlTransport.js` 向上 yield `{ type: 'heartbeat' }`，流 EOF 后 `getTask` 遇网络错误或 5xx 包装为 `StreamInterrupted`，绝不误标失败；
  4. `useConversation.js` 收到 `'event'` 或 `'heartbeat'` 时重置重连计数 `attempt = 0`，`poll()` 恢复升回 SSE 时复用 `resumeAfterSeq`。
- **验证**：`nvm use`，运行对应 Vitest 单测与前端构建；本地起服务模拟 `: ping`、断流与 EOF 502 验证自动续传。
- **回退**：直接 `git revert` 本 PR。

### PR-2：Nginx 独立 SSE 路由与后端 SSE 去阻塞
- **涉及文件**：
  - `deploy/docker/nginx/default.conf.example`、`deploy/README.md`
  - `dataagent-backend/api/routes.py`（`api_stream_sdk_events`、`_stream_sdk_events`）
  - `dataagent-frontend/packages/agent-conversation/docs/bff-protocol.md`
  - 后端 SSE 单测
- **实施要点**：
  1. Nginx 新增精确 SSE 路由 `location ~ ^/api/v1/nl2sql/tasks/[^/]+/sdk-events/stream$`（`proxy_buffering off`、`X-Accel-Buffering no`、`proxy_read_timeout 120s`、`proxy_send_timeout 60s`），普通 `/api/v1/nl2sql/` 恢复 60s；同步 `deploy/README.md` 与 `bff-protocol.md` 现场配置说明；
  2. `api_stream_sdk_events` 与 `_stream_sdk_events` 中全部同步鉴权、归属校验与 MySQL 查询（`get_task`、`_sdk_rows_upto`、`list_sdk_records`）移入 `asyncio.to_thread(...)`。
- **验证**：运行后端 SSE `pytest`；本地经 Nginx 冒烟确认 10s `: ping` 准时送达、普通 REST 保持 60s。
- **回退**：`git revert` 并还原 Nginx 配置。

### PR-3：沙箱命令超时仅杀进程组与 `--init` 防僵尸
- **涉及文件**：
  - `dataagent-runtime-pi/src/sandbox/docker-sandbox-manager.ts`
  - `dataagent-runtime-pi/src/sandbox/sandbox-tools.ts`
  - `dataagent-runtime-pi/src/kernel/cell.ts`
  - `dataagent-runtime-pi/test/` 沙箱单测
- **实施要点**：
  1. 容器启动加 `--init`，防止孤儿孙进程耗尽 `--pids-limit`；
  2. 分离“单条命令超时”与“任务取消”（取消同时覆盖容器启动阶段）；
  3. 容器内通过进程组包装器（`start_new_session=True`）启动命令，超时仅 `os.killpg`（SIGTERM → 宽限期 → SIGKILL），并校验进程清理完成后才复用容器（清理失败才强删）；
  4. 单条命令超时返回 `isError: true` 工具结果（提示可能留有部分写入），不置 `segment_failed`、不销毁容器；明确处理容器 `sleep` 到期、挂载指纹变化与可联网配置（`networkEnabled`/`networkMode`）。
- **验证**：`nvm use && npm test`（真实 Docker 沙箱用例：超时仅杀进程组、跨进程组后代清理验证、启动期取消、连续执行复用同容器、僵尸进程数不增长）。
- **回退**：`git revert` 本 PR。

### PR-4：模型流空闲超时 `fetch` 包装与 `timeoutMs` 透传
- **涉及文件**：
  - `dataagent-runtime-pi/src/providers/stream-fn-resolver.ts`
  - `dataagent-runtime-pi/src/kernel/sdk-session.ts`
  - `dataagent-runtime-pi/test/` 新增流空闲与重试测试（迁入此前原型验证脚本 `exp.mjs` 覆盖点）
- **实施要点**：
  1. 为 Pi provider 注入自定义 `fetch` 包装，监控响应体 `ReadableStream` 连续 N 秒（默认 180s）无数据即中止底层请求并抛可重试超时错误，同时把 `timeoutMs` 透传覆盖响应头前超时；
  2. 区分外层用户取消（立即中止不重试）与流空闲超时（进入 Pi 现有 10 次退避重试），明确 provider SDK 与 `AgentSession` 应用层重试预算。
- **验证**：`nvm use && npm test`，覆盖：无响应头超时、响应体中途停顿、经 `AgentSession` 重试恢复、重试耗尽报错、取消中止，以及后续冷续跑路径复用 `AgentSession` 重试。
- **回退**：`git revert` 本 PR。

### PR-5：经验总结显式传 `interactive=False`
- **涉及文件**：
  - `dataagent-backend/core/experience.py`（L698-704）
  - `dataagent-backend/core/task_coordinator.py`（若 PR-6 尚未合入，同步补 L611-619）
  - 对应 `pytest` 用例
- **实施要点**：`_start_digest` 调用 `submit_message_task` 时显式传 `interactive=False`，确保每日总结无人值守、不弹卡片且拒绝需审批写操作。
- **验证**：定向 `pytest` 验证提交参数与非交互行为。
- **回退**：`git revert` 本 PR。

---

## 3. 阶段 B：单会话只追加日志与常驻运行时重构

### PR-6：删除消息队列与定时任务
- **涉及文件**：
  - `dataagent-backend/api/routes.py`（删 `queue_router`/`schedule_router` 与 8 个路由）
  - `dataagent-backend/core/task_coordinator.py`（删 `_schedule_loop`、`_fire_schedule`、schedule 锁）
  - `dataagent-backend/core/topic_task_store.py`（删队列/定时 CRUD 及 `finish_task` 联动）
  - `dataagent-backend/models/schemas.py`、`dataagent-backend/config.py`、`dataagent-backend/core/task_submission_service.py`
  - `dataagent-backend/alembic/versions/`（新迁移：drop `da_agent_message_queue`、`da_agent_message_schedule`、`da_agent_message_schedule_log` 及 `da_agent_task` 对应外键/列）
  - `dataagent-frontend/src/api/nl2sql.js`（删 `messageQueueApi`/`scheduleApi`，**保留 `#45` 客户端队列** `ConversationRoot.vue:251-345`）
  - 清理关联单测
- **验证**：后端 `pytest`、前端 `npm run build` / `npm test`、`grep` 确认零残留引用；本地实库验证 `alembic upgrade head`。
- **回退**：代码 `git revert` + 恢复升级前 MySQL 备份（删表 DDL 不可逆）。

### PR-7：单会话日志表 Schema、会话行投影与存量迁移工具
- **涉及文件**：
  - `dataagent-backend/alembic/versions/`（新迁移：建 `da_agent_session_entry` 与 4 个索引/唯一键；`da_agent_topic` 增 `session_status`、`last_seq`、`committed_leaf_id`、`wait_deadline_at` 及 `idx_topic_session_status_deadline`）
  - `scripts/migrate-session-log.py`（一次性迁移 + 切流前核对脚本）
  - `dataagent-backend/tests/` 迁移集成测试
- **实施要点**：
  1. 提供“终止全部存量挂起卡片”命令（将 `waiting_input`/`waiting_permission` 置为 `suspended` 并写明切换终止，**绝不走超时自动批准**）；
  2. 拆分 `da_agent_session_checkpoint` 的 `header_json` + `entries_json` 按原序写入 `da_agent_session_entry`，保留 `entry_id`、`parent_id`、`seq` 与 `committed_leaf_id`；无 checkpoint 的旧 Topic 从 `da_agent_message` 回填；
  3. 校验脚本自动核对条目数一致、全部非空 `committed_leaf_id` 沿父链可达、旧 `task_id` 索引完备。
- **验证**：在本地独立 MySQL 测试库跑通 `alembic upgrade head` → 注入含挂起卡片/多分支/无快照会话的样例数据 → 执行迁移与核对脚本 → 演练备份与恢复。
- **回退**：切流前仅增表增列，可 `alembic downgrade`；切流后靠备份恢复。

### PR-8：Node 常驻运行时核心（单日志存储、SessionActor、热/冷保卡、SSE 与内部 HTTP）
- **涉及文件**：
  - 新增：`dataagent-runtime-pi/src/server.ts`、`src/store/mysql-session-store.ts`、`src/actor/session-actor.ts`、`src/actor/actor-manager.ts`、`src/actor/sse-stream.ts`、`src/actor/event-projector.ts`、`dataagent-runtime-pi/Dockerfile`
  - 重构：`src/kernel/cell.ts`、`src/kernel/sdk-session.ts`、`src/kernel/event-normalizer.ts`、`src/sandbox/docker-sandbox-manager.ts`、`dataagent-runtime-pi/package.json`（引入 `mysql2`）
  - 删除：`src/protocol/frames.ts`、`src/protocol/channel.ts`、`src/main.ts`、`src/mcp/probe-cli.ts`
  - 对应 `dataagent-runtime-pi/test/` 单元与集成测试
- **实施要点**：
  1. `MySqlSessionStore`：实现 `expected_seq` 乐观锁追加、同事务更新 `da_agent_topic` 投影与兼容 `da_agent_task`/`da_agent_message` 行、唯一键决策仲裁与外部请求幂等键；
  2. `SessionActor`：在 `SessionManager` 追加边界捕获全部新条目并经串行写队列落库（关键屏障 `drain()`）；热路径内存 `await` + 释放并发槽 + 同批后续调用标 `not_executed`；写工具严格执行 `card_decided` → 授权/身份校验 → `da.tool_dispatch_started` → 执行 → 结果；冷路径用同一段工具代码补齐批次并更新日志后重建/同步 `AgentSession` 调用续跑；
  3. 启动仅按 `da_agent_topic(session_status, wait_deadline_at)` 恢复 `accepted`/`running`/有截止时间等待卡片并清理孤儿沙箱；
  4. 落实单一总超时（有人值守 1 天从最后用户输入起算；无人值守 1800s）、温沙箱按指纹复用与 `docker exec --env` 动态注入；
  5. 实现 `/internal/v1/*` 协议（Bearer + `X-DataAgent-Protocol-Version: 1`，版本不匹配返回 426）、独立可续传 SSE 游标（`entry_seq * 1000 + sub_index`）与同步快照衔接、`/internal/v1/mcp/probe`。
- **验证**：`nvm use && npm test`（覆盖真实 Pi 1.4.0）：
  - `SessionManager` 追加边界（含 compaction）无漏条目；
  - 卡片热/冷路径行为与同批后续工具 `not_executed` 完全一致；
  - `da.tool_dispatch_started` 后崩溃标“结果未知”且绝不重放；
  - 并发答卡唯一仲裁、取消唤醒卡片等待、`expected_seq` 双写冲突立即停写；
  - 协议版本错配返回 426；200+ 条目长会话冷启动耗时与内存基准。
- **回退**：尚未切流，直接 `git revert`。

### PR-9：Python 控制面切流、SSE 转发、去 Redis 与部署更新
- **涉及文件**：
  - 新增：`dataagent-backend/core/runtime_client.py`（单版本化 `RunSpec` + `httpx` SSE 流式转发）
  - 重构：`dataagent-backend/api/{routes.py,remote_mcp.py}`、`dataagent-backend/core/{task_submission_service.py,task_coordinator.py,task_executor.py,topic_task_store.py,experience.py,mcp_admin_service.py}`、`dataagent-backend/main.py`、`dataagent-backend/config.py`
  - 删除：`dataagent-backend/core/{pi_runtime.py,pi_event_writer.py,session_checkpoint.py,live_events.py,task_control.py}`、`dataagent-backend/alembic/versions/`（迁移完成后 drop `da_agent_session_checkpoint`）
  - 部署：`dataagent-backend/Dockerfile`（纯 Python，移除 Node 与 Docker CLI）、`deploy/docker-compose.yml`（移除 `redis`，新增内网 `dataagent-runtime` 并挂载共享卷与 `docker.sock`）
- **实施要点**：
  1. Python 仅保留对外鉴权、业务表 CRUD、命令转发与 SSE `httpx` 转发；`GET /tasks/{id}/sdk-events` 与 `GET /topics/{id}/messages` 验证历史聚合视图与旧 `task_id` / `message_id` / 反馈 / 附件契约等价；
  2. `DELETE /topics/{id}` 改为先调 Node `DELETE /internal/v1/sessions/{id}` 确认停写后再删库和目录；
  3. 经验总结改为单一触发者（去掉 Redis 日锁），终态后由 Python 执行 `collect_candidates`；
  4. 清理 `main.py` 与 `/health` 对 Redis 的所有引用；`heartbeat_at` 停写但公开 schema 兼容返回 `null`。
- **验证**：后端全量 `pytest` + Node `npm test` + 前端构建/测试 + 第 4 节完整本地端到端冒烟。
- **回退**：停新 `backend`/`runtime` → 恢复升级前 MySQL 备份 → 切回旧版 `docker-compose.yml`（含 Redis）与旧镜像。

### PR-10：更新 `AGENTS.md` 与运维/待办文档（可并入 PR-9 或紧随合入）
- **涉及文件**：`AGENTS.md`、`deploy/README.md`、`docs/TODO.md`
- **实施要点**：
  1. 更新 `AGENTS.md` 超时规则：移除“卡片等待不计入运行预算”与“反代超时必须大于后端超时”，改为单一总超时（有人值守 1 天从最后用户输入起算、无人值守 1800s）+ 模型流空闲看门狗 + SSE 心跳重连；
  2. 更新 `AGENTS.md` 本地冒烟方法与运行引擎说明：删除全部 Redis 前提与步骤，补充启动 `dataagent-runtime` 服务、`DATAAGENT_RUNTIME_URL`/`DATAAGENT_RUNTIME_TOKEN` 与 `da_agent_session_entry` 核对项；
  3. 更新 `deploy/README.md` 拓扑与升级说明；实施全部完成后在 `docs/TODO.md` 将本项与定时任务删除项移入“已完成”。
- **验证**：检查目录放置、文件名、交叉链接与 `AGENTS.md` 内部一致性。
- **回退**：`git revert`。

---

## 4. 本地端到端冒烟与简化验收（遵循 `AGENTS.md`）

**环境**：本地 Docker MySQL `127.0.0.1:3326`（`dataagent` 库，**无 Redis**）、`oda-sandbox:latest`、`dataagent-runtime`（Node 22）、`dataagent-backend`（`.venv-py313`）、`dataagent-frontend`（必要时）。

**必跑冒烟场景**：
1. **基础全链**：`POST /auth/login` → `POST /topics` → `POST /tasks/deliver-message` → `GET /tasks/{id}/sdk-events/stream`（含中途断开按 `after_id` 续传与 10s `: ping`）→ `GET /tasks/{id}` → `GET /topics/{id}/messages`（核对聚合视图、附件与 `PUT /messages/{id}/feedback`）。
2. **卡片热/冷与并发**：
   - 热路径答提问卡 / 计划卡 / 写审批卡（核对并发槽释放、同批后续工具标 `not_executed`、“本会话记住”写入 `approved_tools_json`）；
   - 卡片等待期间重启 `dataagent-runtime`，重启后正常答卡完成续跑（冷路径）；
   - 卡片等待期间调用 `POST /tasks/{id}/cancel` 秒级收敛不卡死；
   - 两端并发提交同一 `request_id`，确认仅一次生效、另一端返回生效决定。
3. **写工具崩溃防重**：模拟 `da.tool_dispatch_started` 落库后进程退出，重启后确认不重放且向模型/用户报告结果未知。
4. **多入口与经验总结**：Remote MCP `ask` / `get_run` / `thread_busy` / `request_key` 幂等；经验总结以 `interactive=False` 跑通并收集候选。
5. **简化量化验收**：观测日志确认普通卡片回答触发的**新进程数 = 0**、**全量历史重写次数 = 0**、**跨服务恢复往返数 = 0**。

---

## 5. 生产切换（Cutover）与回退清单

- [ ] **1. 停准入**：进入维护窗口，关闭外部写入口/任务准入，等待在飞短任务自然结束。
- [ ] **2. 终止挂起卡片**：运行迁移工具终止全部 `waiting_input` / `waiting_permission` 存量卡片（置 `suspended`，**严禁**触发旧版超时自动批准）。
- [ ] **3. 全量备份**：执行 `scripts/backup-db.sh` 备份 MySQL 并验证备份文件完整可读。
- [ ] **4. Schema 与历史迁移**：执行 `alembic upgrade head` 及 `scripts/migrate-session-log.py`（迁入 `da_agent_session_entry` 与 `da_agent_topic` 投影列）。
- [ ] **5. 切换前核对**：校验迁移条目总数、每个活跃会话 `committed_leaf_id` 沿父链可达、抽样旧 `task_id` 与历史消息视图一致。
- [ ] **6. 停旧启新**：停止旧版 `dataagent-backend` 与 `redis`（确认无旧写者进程），拉起单实例新版 `dataagent-runtime` 与 `dataagent-backend`；验证 `/internal/v1/health` 与协议版本通过。
- [ ] **7. 恢复流量与冒烟**：放开外部流量，用真实请求验收发消息、SSE 续传、提问/审批卡、旧历史查看。
- [ ] **8. 回退预案（如切换失败）**：立即停新 `backend` + `runtime` → 执行 `scripts/restore-db.sh` 还原第 3 步备份 → 恢复旧版 `docker-compose.yml`（含 Redis）与旧镜像（已知代价：切换窗口后的新对话丢失）。
