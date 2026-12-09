# 一个会话路由到所有助手实施计划

日期 2026-12-08，已按 Codex 两轮评审修订，待用户评审。先定稿 [2026-12-08-agent-routing-design.md](../design/2026-12-08-agent-routing-design.md)。以下任务在一次交付中完成。

1. **验证 Pi 段切换与恢复契约闸门。** 在 `dataagent-runtime-pi/src/protocol/frames.ts`、`src/main.ts`、`src/kernel/cell.ts`、`src/kernel/sdk-session.ts` 与 `dataagent-backend/core/pi_runtime.py`、`core/session_checkpoint.py` 验证固定两层的最小委派链与恢复契约：
   - 主助手发委派工具调用并保存 checkpoint，专家触发卡片，重启后恢复专家，再按原 `toolCallId` 替换占位 `toolResult` 以原生工具结果语义恰好注入一次（非拼入 `prompt()`）恢复主助手；验证并列工具调用在段切换时的收尾与顺序保持、`Agent.continue()` 与 `AgentSession` 的重试／压缩行为、帧及双快照体积上限，以及每次切换后旧进程和沙箱释放；
   - 验证每次交接／挂卡／回写提交校验当前 `lease_owner` 与期望 `checkpoint_version`，验证专家段 `run.completed`／失败仅作段事件而不直接结束平台任务；
   - 补齐每个交接提交点前后两侧的崩溃恢复测试，以及前一段释放租约期间的快速答卡竞态测试。闸门全部通过后锁定协议。
2. **落地话题、队列、提交与统一公开助手授权。** 修改 `models/schemas.py`、`api/routes.py`、`api/admin_routes.py`、`core/task_submission_service.py`、`core/topic_task_store.py`，增加 Alembic 加法迁移，复用 `core/accounts/service.py`。
   - 抽出共享「公开助手」判定（排除 `core/experience.py:43` `DIGEST_AGENT_ID`、内部编排器标识与草稿预览），统一用于网页目录（`api/admin_routes.py:548`）、Widget、显式目标、委派候选及两条 MCP 入口；保持系统总结与管理端预览独立入口。
   - 实现自动话题（新话题默认自动，旧话题不转换）、Widget 创建矩阵（新版通用 Widget 显式 `routing_mode=auto` 且不传 `agent_id`；固定助手宿主继续传 `agent_id` 得 `fixed`；省略 `routing_mode` 默认 `fixed`，`api/routes.py:127`）、每轮目标、委派次数全局配置（默认 3）、事务级在途限制、文件引用与全局 MCP 请求幂等。
   - 扩展消息队列 API 与存储（`core/topic_task_store.py:2459`），持久化排队消息的 `target_agent_id` 与结构化文件引用，贯穿编辑、重试与出队派发，并在派发前复核目标权限；补排队目标在派发前被撤权的回归用例。定向测旧数据与旧请求、Widget 站点隔离、并发发送、撤权、禁用账号及同键重试。保留固定助手的队列、调度、预览及经验总结入口。
3. **实现委派生命周期。** 修改 `core/task_coordinator.py`、`core/task_executor.py`、`core/session_checkpoint.py`、`core/pi_event_writer.py`，以及 Pi 段协议、沙箱工具与运行时配置。落实总预算、权限上限（显式区分空权限交集零沙箱工具与旧配置未指定，修正 `cell.ts:184` `sandbox_tools: []` 语义，并在注册与执行两处校验）、空闲超时不被委派／工具心跳刷新（修正 `pi_runtime.py:399–428`）、无人值守运行忽略已记住审批（不加载 `approved_tools`，`task_executor.py:166`、`cell.ts:367`）、工作区清单、卡片事务、审计和取消。扩展 `test_session_checkpoint.py`、`test_task_executor.py`、`test_task_coordinator.py`、`test_pi_runtime_contract.py` 及 Pi 定向用例，覆盖空权限交集、专家停滞空闲超时、文件已落盘但登记事务未提交、专家终态不结束整轮、等待期间撤权、重复答卡、额度耗尽、取消与审批竞态，以及外部写入结果未知时不重放。
4. **接入共享 SDK。** 以 **Widget 对话统一（PR #116）作为本次发布前置条件**。修改 `dataagent-frontend/packages/agent-conversation/src/ui/Composer.vue`、`ConversationRoot.vue`、`MessageItem.vue`、`core/streamParser.js`、`core/agentEvents/reducer.js`、`core/useConversation.js`，以及宿主 `NL2SqlChatV2.vue`、`WidgetChat.vue`、`nl2sqlTransport.js` 和 API 客户端。扩展 `contracts/sdk-block-projection/cases.json` 及两端投影测试，显式覆盖卡片重连、专家段终态只关闭自身区块不结束整轮。验收 `@` 键盘／IME、队列编辑／重试保留 `@助手` 与附件、首个附件上传、折叠区状态和固定话题回归。保持 SDK 路由能力对外部消费方为 opt-in；SDK 与应用同版本，随同一个 `v<版本>` tag 发布到 npm（`.github/workflows/npm-publish-sdk.yml`，自 0.5.1 起，见 `CONTRIBUTING.md`）。
5. **安全盘点与接入全局 MCP。** 修改 `api/remote_mcp.py`、`core/remote_mcp_policy.py` 和 `main.py` 的挂载与生命周期。
   - **切流前安全盘点**：梳理全部当前 `remote_mcp_enabled=0` 的助手档案，将可复用凭据从注入沙箱的 `env_vars`（`core/task_executor.py:132`）迁出至受控连接器／独立 MCP 服务，无法迁出者书面记录风险并确认审批；留存按 `agent_id` 记录的原开关值清单供回退恢复使用。
   - **去掉逐助手「MCP 访问」开关**：Alembic 迁移删除 `da_agent_profile.remote_mcp_enabled`，删除 `core/agent_profile_service.py:287,375`、`core/agent_draft_service.py:210`（独立管理接口 `set_remote_mcp`，草稿发布更新时原保留线上值而非改写）、`api/admin_routes.py`、`api/remote_mcp.py` 中对它的读写与校验，以及 `AgentDetailView.vue` 的开关和对应测试。
   - **统一授权、预览隔离与来源复核**：全局入口与单助手 URL 共用同一「公开助手」判定，在线程、运行和附件下载查询中强制 `is_agent_preview = 0`（不复用 `core/topic_task_store.py:484` 暴露管理员预览话题的 scope），两条入口无人值守一律忽略已记住审批。全局 MCP 续问（`thread_id`）、同键重放（`api/remote_mcp.py:261`）、`get_run`、`get_thread` 与附件下载前校验线程保留上下文中全部历史贡献专家的当前访问权，含已撤权贡献时返回既有不可用响应并引导新建线程（网页端已交付历史与续聊不受影响）。
   - 更新 `ChatMcpConfigDialog.vue`、`McpTokenCreateDialog.vue`、配置生成工具及 API 文档。扩展 `tests/test_remote_mcp.py`，覆盖授权目录、自动和显式目标、同线程跨助手续问、同键并发、同步进度／后台轮询、撤销令牌、撤权后续问与同键重放拒绝、附件、跨账号拒绝、旧 URL、既有管理员令牌调用原关闭 MCP 开关的普通管理员可见助手且需审批操作仍被拒绝，以及管理员令牌凭已知 ID 访问 `DIGEST_AGENT_ID` 与预览话题均被拒绝。
6. **定向验证与真实冒烟。** 先执行 Python 3.13 定向 pytest，按 `.nvmrc` 执行 `nvm use` 后运行 Pi 协议用例、共享 SDK／宿主 Vitest 和所需构建。再按 `AGENTS.md:81–189` 走真实入口。
   - 使用 Docker MySQL `127.0.0.1:3326` 的 `dataagent` schema、本地 Redis `127.0.0.1:6379`、`dataagent-backend/.venv-py313`。迁移，配置真实 provider，构建 Pi 和 `oda-sandbox:latest`，启动 `main:app` 和前端，验证登录以及真实 `POST /api/v1/nl2sql/topics`。
   - 用具备两个授权专家的普通用户提一轮真实跨域问数，例如查询最近 30 天工作流发布趋势并生成图表或报告。再在同一话题 `@` 专家追问。核对 `deliver-message` 返回 `accepted=true`、协调器接手、状态 `waiting → running → finished`、SDK SSE、最终消息持久化、附件和 `engine_kind=pi_agent_core`。在真正等待的专家卡片处刷新并重启后端，分别验证问答、确认／拒绝、权限撤销和取消。取消后核对 `suspended` 及无法重复提交卡片。
   - 分别用两种 Widget 配置（新版通用 Widget `routing_mode=auto` 与固定助手 Widget 传 `agent_id`）冒烟验证登录站点、建话题、历史恢复、首个附件上传和同组件卡片。
   - **OntoFoundry 兼容性验收**：使用 OntoFoundry 本地 `origin/main`（`94cff45d`）固定的 SDK `0.4.0`、自定义 transport 与显式传 `agent_id` 的 BFF 对接新后端，验收固定话题创建、流式输出、卡片与附件无回归。
   - 通过 Nginx 和标准 MCP 客户端，使用一枚个人令牌连接统一 URL，验证目录、实问、同一 `thread_id` 下跨专家续聊、断线同键恢复、`get_run` 和文件下载。覆盖超过 30 秒的同步工具调用、后台调用和令牌吊销。目标 ZCode 桌面端长等待已列在 `docs/TODO.md:27`，若验收环境仍无法运行，记录具体未覆盖范围。
   - 报告 MySQL schema、Redis 启动方式、解释器、模型及凭据类型、通过与跳过的用例。清理冒烟话题，停止本次启动的服务。确认的延期项和未完成的环境验证记入 `docs/TODO.md`，附日期、依据和关联报告。
7. **部署、文档与删列回退演练。** 同一次发布更新迁移、后端、Pi、主站及 Widget（前提：Widget 统一 PR #116 已就绪）。保留 `/api/v1/remote-agents/` 代理前缀，核对两处 Nginx 读写超时和关闭缓冲。更新 `docs/handbook/api.md`（补充通用 Widget 与固定助手 Widget 两种接入示例、SDK 路由 opt-in 说明与外部消费方升级／发版指引）与 `deploy/README.md`。
   - **升级与回退顺序（`remote_mcp_enabled` 删列兼容）**：旧版 `SELECT`/`INSERT`（`core/agent_profile_service.py:287,375`）仍读写 `remote_mcp_enabled`，且容器入口启动即执行 `alembic upgrade head`（`dataagent-backend/docker-entrypoint.sh:27`），不能让旧镜像直接连接已删列的库。
     1. 升级切流：先停止全部旧版应用进程，按 `agent_id` 导出备份原 `remote_mcp_enabled` 值，再执行 Alembic 删列迁移并启动新版应用；
     2. 回退操作：先停止新自动提交，用新版协调器完成或取消活跃自动任务并停止新版应用进程，执行回退 revision（恢复 `remote_mcp_enabled` 列并按 `agent_id` 回填原开关值，切流后新建的档案在恢复旧策略下默认关闭 `0`），确认库结构就绪后再启动旧版应用（防止容器入口将库重新升级到删列 head）。
   - **发布前实库演练**：完整演练升级与回退，覆盖原开关值为 `0` 和 `1` 的两类助手档案及切流后新建档案。保留自动话题、事件和文件供新功能恢复后读取，并验收旧应用对保留的内部编排器 ID 拒绝执行、固定话题及旧 MCP URL 可用。
