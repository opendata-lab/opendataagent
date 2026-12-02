# DataAgent 单会话只追加日志与常驻循环运行时实施计划

日期：2026-12-01（经复审修订：独立修复收敛至现行拓扑、补齐消息读者改造、修正切换与删入口顺序）
状态：待评审，暂不实施
关联设计：[2026-11-28-session-first-runtime-architecture-design.md](../design/2026-11-28-session-first-runtime-architecture-design.md)
影响范围：`dataagent-frontend/`、`dataagent-backend/`、`dataagent-runtime-pi/`、`deploy/`、`.github/workflows/`、`AGENTS.md`、`docs/`

## 1. 总体顺序与环境前提

- **阶段 A（PR-1 ～ PR-5）**：5 个独立修复小 PR，**全部基于现行拓扑验证与回退**，可先行合入。
- **阶段 B（PR-6 ～ PR-9）**：删队列/定时任务 → 建表与迁移工具 → Node 常驻运行时（不删旧入口）→ Python 控制面切流 + 删旧入口 + 镜像/部署/`AGENTS.md` 一步收口。
- **环境前提**（遵循 `AGENTS.md`）：Node 用 `.nvmrc`（`. "$HOME/.nvm/nvm.sh" && nvm use`）；Python 用 `dataagent-backend/.venv-py313`；本地 Docker MySQL `127.0.0.1:3326`（`dataagent` 库）；构建 `oda-sandbox:latest`。阶段 A 仍用本地 Redis；PR-9 完成后不再需要 Redis。

---

## 2. 阶段 A：独立修复（现行拓扑可独立验证与回退）

### PR-1：前端 SSE 心跳、无字节超时与 EOF 5xx 容错
- **文件**：`dataagent-frontend/src/api/nl2sql.js`、`dataagent-frontend/src/views/intelligence/nl2sqlTransport.js`、`dataagent-frontend/packages/agent-conversation/src/core/useConversation.js` 及单测。
- **任务**：`parseSseChunk` 与读取循环收到字节或 `:` 心跳行重置空闲计时并回调 `onHeartbeat`；`streamSdkEvents` 加 35s 无字节超时抛 `StreamInterrupted`；`useConversation.js` 收到事件或心跳重置 `attempt = 0`；流 EOF 后 `getTask` 遇网络错误/5xx 包装为 `StreamInterrupted` 不误标失败。
- **验证**：`nvm use` + Vitest 单测与前端构建；本地模拟 `: ping`、断流与 EOF 502 确认自动续传。**回退**：`git revert`。

### PR-2：Nginx 独立 SSE 路由、后端 SSE `to_thread` 与 `AGENTS.md:69` 同步
- **文件**：`deploy/docker/nginx/default.conf.example`、`deploy/README.md`、`dataagent-backend/api/routes.py`、`dataagent-frontend/packages/agent-conversation/docs/bff-protocol.md`、`AGENTS.md`（仅更新 L69 反代超时规则）及 SSE 测试。
- **任务**：Nginx 拆分精确 SSE `location ~ ^/api/v1/nl2sql/tasks/[^/]+/sdk-events/stream$`（关缓冲、`proxy_read_timeout 120s`、`proxy_send_timeout 60s`），普通 `/api/v1/nl2sql/` 恢复 60s；后端 `api_stream_sdk_events` 与 `_stream_sdk_events` 的同步鉴权、归属查询与 MySQL 查询移入 `asyncio.to_thread`；同步改 `AGENTS.md:69`（反代超时不再要求大于后端总超时，改靠心跳与重连）。
- **验证**：后端 SSE `pytest` + 本地经 Nginx 冒烟核对 10s `: ping` 与 60s REST。**回退**：`git revert` 并还原 Nginx 配置。

### PR-3：沙箱命令超时仅杀进程组与 `--init` 防僵尸（现行拓扑）
- **文件**：`dataagent-runtime-pi/src/sandbox/docker-sandbox-manager.ts`、`src/sandbox/sandbox-tools.ts`、`src/kernel/cell.ts` 及沙箱单测。
- **任务**：容器启动加 `--init`；分离单条命令超时与任务取消（含容器启动期取消）；容器内用 Python 进程组包装器（`start_new_session=True` + `os.killpg`）终止超时命令，确认清理成功才复用容器（否则强删）；单条超时返回错误结果但不置 `segment_failed`、不毁容器。（温沙箱指纹与跨轮复用留到 PR-8。）
- **验证**：`nvm use && npm test`（真实 Docker：进程组清理、启动期取消、同段后续命令复用容器、僵尸进程不累积）。**回退**：`git revert`。

### PR-4：模型流空闲超时 `fetch` 包装与 `timeoutMs` 透传（现行拓扑）
- **文件**：`dataagent-runtime-pi/src/providers/stream-fn-resolver.ts`、`src/kernel/sdk-session.ts` 及新增测试（迁入 `exp.mjs` 覆盖场景）。
- **任务**：传自定义 `fetch` 包装监控响应体连续 N 秒（默认 180s）无数据即中止并抛可重试超时错误，同时透传 `timeoutMs` 覆盖首包前超时；区分用户取消与空闲超时；明确 provider SDK 与 `AgentSession` 重试预算。（冷续跑重试验收留到 PR-8。）
- **验证**：`nvm use && npm test`（无响应头、响应体停顿、经 `AgentSession` 重试恢复、重试耗尽、取消）。**回退**：`git revert`。

### PR-5：经验总结显式传 `interactive=False`
- **文件**：`dataagent-backend/core/experience.py`（L698-704）及定向 `pytest`。
- **任务**：仅修改 `_start_digest` 显式传 `interactive=False`（不改即将删除的定时任务分支）。
- **验证**：`pytest` 断言经验总结以非交互模式提交。**回退**：`git revert`。

---

## 3. 阶段 B：单会话只追加日志与常驻运行时重构

### PR-6：删除消息队列与定时任务
- **文件**：`dataagent-backend/api/routes.py`、`core/task_coordinator.py`、`core/topic_task_store.py`、`core/task_submission_service.py`、`models/schemas.py`、`config.py`、新 Alembic 迁移（drop `da_agent_message_queue`/`da_agent_message_schedule`/`da_agent_message_schedule_log` 及 `da_agent_task.source_queue_id/source_schedule_*` 列与索引）、`dataagent-frontend/src/api/nl2sql.js`（删 `messageQueueApi`/`scheduleApi`，保留 `#45` 客户端队列）、清理关联测试。
- **验证**：后端 `pytest`、前端构建与测试、`grep` 零残留、本地实库 `alembic upgrade head`。**回退**：代码 `git revert` + 恢复备份（删表 DDL 不可逆）。

### PR-7：新建日志/反馈表 Schema 与一次性迁移核对工具（不删源表）
- **文件**：新 Alembic 迁移（建 `da_agent_session_entry` 与索引/唯一键、建 `da_agent_message_feedback`、`da_agent_topic` 加 `session_status`/`last_seq`/`committed_leaf_id`/`wait_deadline_at` 及索引；**不删任何源表**）、`scripts/migrate-session-log.py`（含停服终止挂起卡、搬历史与校验）、迁移集成测试。
- **任务**：实现三步命令——① 终止全部非终态任务与挂起卡片（置 `suspended`，绝不走超时）；② 一次性迁移 `da_agent_session_checkpoint`、`da_agent_sdk_record`（带原 `task_id`/顺序/游标）与 `da_agent_message`（保原 `message_id`）至 `da_agent_session_entry`，迁非空反馈至 `da_agent_message_feedback`；③ 核对条目数、叶子可达性与 4 类样本（图表、答卡、失败/重试轮、无快照主题）。
- **验证**：独立测试库跑完建表 → 造 4 类样本 → 终止卡 → 备份 → 迁移校验 → 恢复备份演练。**回退**：切流前可 `alembic downgrade`；切流后靠备份。

### PR-8：Node 常驻运行时核心（保留旧入口，独立可测）
- **文件**：新增 `dataagent-runtime-pi/src/{server.ts,store/mysql-session-store.ts,actor/session-actor.ts,actor/actor-manager.ts,actor/sse-stream.ts,actor/event-projector.ts}`、`dataagent-runtime-pi/Dockerfile`；更新 `src/kernel/{cell.ts,sdk-session.ts,event-normalizer.ts}`、`src/sandbox/docker-sandbox-manager.ts`（补温沙箱指纹与 `docker exec --env`）、`package.json` + `package-lock.json`（引入 `mysql2`）；新增单元与集成测试。**本 PR 保留 `src/main.ts`、`src/mcp/probe-cli.ts` 及旧 build 入口，不破坏现网后端与 CI。**
- **任务**：
  1. **首要任务（Pi 1.4.0 冷续跑定型）**：基于真实 Pi 1.4.0 比对并选定冷续跑入口（`sendCustomMessage({ triggerTurn: true })` vs 复用 `_handlePostAgentRun` 重试/压缩/收尾逻辑），保持 `session.agent.toolExecution = "sequential"`；
  2. 实现 `MySqlSessionStore`（`expected_seq` 乐观锁、同事务更新 `da_agent_topic` 运行列与精简 `da_agent_task`、唯一键仲裁）；
  3. 实现 `SessionActor`：在 `SessionManager` 追加边界捕获全部条目（含 compaction）并按关键屏障 `drain()`；决定/取消/派发同串行边界仲裁；`da.tool_dispatch_started` 提交后再调用；冷热统一工具代码与同批后续 `not_executed`；起跑/冷恢复/超时结算经 `GET /internal/v1/tasks/{id}/run-spec` 向 Python 拉取新鲜 `RunSpec`；1 天（从最后用户输入起算）/ 1800s 总超时；启动按状态列收敛；
  4. 实现 `/internal/v1/*`（协议版本 426 校验、统一返回 `409` 忙碌）与 SSE 游标（`seq <= snapshot_seq` 取行 → `cursor > after_id` 过滤 → 块替换快照 → 实时增量 → 终态闭合）。
- **验证**：`nvm use && npm test`（覆盖 Pi 1.4.0 追加边界、冷续跑重试/压缩/收尾、热冷答卡一致、`dispatch_started` 崩溃不重放、`expected_seq` 冲突停写与停派发、SSE 断连与终态后重连关闭、426 版本错配、200+ 条目长会话冷启动基准）+ 现有后端 CI 全绿。**回退**：未切流，直接 `git revert`。

### PR-9：Python 控制面切流、删旧入口、日志读者改造、部署/CI 与 `AGENTS.md` 收口
- **文件**：
  - 新增：`dataagent-backend/core/runtime_client.py`（`RunSpec` + `httpx` SSE 转发）、内部接口 `GET /internal/v1/tasks/{task_id}/run-spec`；
  - 改造全部 `da_agent_message`/`da_agent_task` 读者：`core/topic_task_store.py`（消息列表/分页/单条查询改由日志派生，反馈改写 `da_agent_message_feedback`）、`core/experience.py`（L161-165,575-581 问答题干与回答改读日志；单一触发者 + 终态后收集候选）、`core/agent_draft_service.py`（L54-61 预览快照改读日志/`da_agent_topic`）、`api/{routes.py,admin_routes.py,remote_mcp.py}`（`DELETE /topics/{id}` 先调 Node 停写；`get_task_system_prompt` 改读日志；Remote MCP 映射 409→`thread_busy`）、`core/{task_submission_service.py,task_coordinator.py,task_executor.py,mcp_admin_service.py}`、`main.py`、`config.py`；
  - 删除：`dataagent-backend/core/{pi_runtime.py,pi_event_writer.py,session_checkpoint.py,live_events.py,task_control.py}`、`dataagent-runtime-pi/src/{main.ts,mcp/probe-cli.ts,protocol/frames.ts,protocol/channel.ts}`（同步改 `package.json` build 脚本与 `package-lock.json`）；
  - 删表迁移（**独立修订号，仅在切换脚本复制校验完成后手动执行**）：drop `da_agent_session_checkpoint`、`da_agent_sdk_record`、`da_agent_message` 及 `da_agent_task` 冗余列；
  - 部署与 CI：`dataagent-backend/Dockerfile`（纯 Python）、`deploy/docker-compose.yml`（删 `redis`、加 `dataagent-runtime`）、`.github/workflows/docker-build.yml`（增加 `oda-runtime` 镜像构建）、`deploy/README.md`；
  - 文档：`AGENTS.md`（更新超时规则为 1 天从最后用户输入起算/1800s，删除本地冒烟中的全部 Redis 步骤并补 `dataagent-runtime`）、`docs/TODO.md`（验收后将本次重构、定时任务与多实例流式直推三项移入“已完成”）。
- **验证**：后端全量 `pytest`、Node `npm test`、前端构建与测试、完整本地端到端冒烟（见第 4 节）。**回退**：停新服务 → 恢复切换前 MySQL 备份 → 回切旧镜像与 Redis。

---

## 4. 本地端到端冒烟与简化验收（遵循 `AGENTS.md`）

**环境**：本地 Docker MySQL `127.0.0.1:3326`（`dataagent` 库，无 Redis）、`oda-sandbox:latest`、`dataagent-runtime`（Node 22）、`dataagent-backend`（`.venv-py313`）。

1. **基础全链**：`POST /auth/login` → `POST /topics` → `POST /tasks/deliver-message` → SSE 流与中途 `after_id` 续传 + 10s `: ping` + 终态后重连立即关闭 → `GET /tasks/{id}` → `GET /topics/{id}/messages`（核对附件）→ `PUT /topics/{id}/messages/{id}/feedback`。
2. **卡片热/冷与边界**：热答卡（释放并发槽、同批后续标 `not_executed`、记住权限）；等卡期间重启 Node 后冷答卡续跑（含重试）；等卡期间取消秒级收敛；多端并发答卡唯一仲裁；`da.tool_dispatch_started` 后崩溃不重放并报结果未知。
3. **多入口与经验总结**：Remote MCP `ask`/`get_run`/`thread_busy`/`request_key` 幂等；经验总结 `interactive=False` 跑通并收集候选；迁移后的 4 类历史样本 API 等价核验。
4. **简化量化指标**：普通卡片回答触发的**新进程数 = 0**、**全量历史重写次数 = 0**、**跨服务恢复往返数 = 0**。

---

## 5. 生产切换（Cutover）与回退清单（严格按序）

- [ ] **1. 停全部提交入口**：关闭对外写流量、Remote MCP 写入与每日总结触发。
- [ ] **2. 停旧后端协调与恢复循环**：停止旧 `dataagent-backend`（确认零旧协调器/恢复/自动批准循环运行）。
- [ ] **3. 排空或终止未终态任务**：运行工具将全部未终态任务与挂起卡片置为 `suspended` 终止（**严禁**走原超时自动批准）。
- [ ] **4. 备份 MySQL**：执行 `scripts/backup-db.sh` 并校验备份可读（此备份包含第 3 步卡片终止结果，作为回退基线）。
- [ ] **5. 建新表与新列**：执行 PR-7 建表 Alembic 修订（**不执行** PR-9 删表修订）。
- [ ] **6. 一次性复制与校验**：运行 `scripts/migrate-session-log.py` 迁入日志与反馈表；校验总数、叶子可达性与 4 类样本 API（图表、答卡、失败/重试、无快照）。
- [ ] **7. 删源表与死列**：校验通过后执行 PR-9 删表 Alembic 修订（`alembic upgrade head`）。
- [ ] **8. 启新放量**：确认旧后端与 `redis` 已停，启动单实例新版 `dataagent-runtime` + `dataagent-backend`，核对 `/internal/v1/health` 与协议版本后恢复流量并做冒烟。
- [ ] **9. 回退预案**：停新服务 → `scripts/restore-db.sh` 恢复第 4 步备份 → 启动旧镜像与 Redis（切换后新对话丢失）。
