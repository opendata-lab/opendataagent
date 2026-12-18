# 平台后端统一为 TypeScript + Pi 的选型评估

2026-12-15 · 待决策 · [跟踪 Issue #214](https://github.com/opendata-lab/opendataagent/issues/214) · [评估基线 094883b](https://github.com/opendata-lab/opendataagent/tree/094883be72b6fb0c4b387758b39f47e5dbd903ab)

**建议优先评估 TypeScript API + Pi Worker，保留独立的 Python 工具沙箱。** 如果主要目标是统一会话执行权、隔离 API 与执行进程，保留 FastAPI 并拆出 Pi 服务也能实现。全面迁移的额外收益主要来自前后端共享接口定义、减少两套后端工具链的维护。是否值得重写已有平台功能，要由兼容性验证和成本对比决定。

## 现有边界与三个选项

目前 FastAPI 负责账号、管理接口、任务协调、会话快照和 SSE。每个执行段由 Python 启动一个 Node.js 子进程，通过 stdio 交换 NDJSON 帧。Pi 负责模型循环、上下文压缩、出站 MCP 调用和沙箱工具。等待审批时平台保存快照并释放进程，用户答复后恢复同一任务。详见[后端入口](../../dataagent-backend/main.py)、[进程监管](../../dataagent-backend/core/pi_runtime.py)和 [Pi 会话初始化](../../dataagent-runtime-pi/src/kernel/sdk-session.ts)。

| 选项 | 直接收益 | 代价与约束 |
| --- | --- | --- |
| FastAPI + 每段一个 Pi 子进程（现状） | 保留已有接口与测试，每段有独立进程 | 每段初始化 Pi 和 MCP，维护跨语言帧协议、全量快照与状态同步 |
| FastAPI + 独立 TypeScript Pi 服务 | 复用平台功能，集中管理会话、工具和恢复，可单独扩容 | 维护两套后端工具链、内部服务协议和鉴权 |
| TypeScript API + Pi Worker | API、Worker、前端共享可公开的契约，Worker 直接调用 Pi SDK | 迁移 Python 平台功能及测试，进程间仍需命令传递、事件通信和故障恢复 |

统一语言后，只有在 Worker 内直接嵌入 Pi SDK，才能去掉当前 Python 与 Pi 之间的逐段启动和帧转换。多会话复用进程的收益需实测，尤其要检查内存增长和单个会话故障对其他任务的影响。

## 候选职责划分

建议使用一个 TypeScript 工作区管理模块，API 与 Worker 使用独立的进程入口。Fastify、TypeBox、pnpm workspace 是候选工具，选型重点是明确谁能改变运行状态。

| 模块 | 职责 |
| --- | --- |
| API | 登录与授权、Agent 和 Skill 配置、知识管理、定时触发、对外 MCP Server、文件访问、SSE 鉴权与转发 |
| Session 与 Worker | 统一接收 Web、Widget、Remote MCP、定时任务的请求。按会话串行执行，维护审批、取消、预算、恢复点和终态。不同会话可并发 |
| Pi SDK 与工具 | 管理 AgentSession、上下文压缩、模型调用和出站 MCP Client。按授权身份隔离连接与工具目录，记录工具派发和结果 |
| 数据与通信 | MySQL 保存可恢复的会话条目、任务和结果。Redis 负责唤醒与实时通知。客户端用持久化游标和生成中的文本快照重连 |
| 沙箱与文件 | Worker 侧管理 Docker，API 无需 Docker socket。工作区跟随会话，容器按需回收。沙箱默认断网，继续运行 Python、Bash、Pandas、OpenPyXL 和已有 Skill，模型和 MCP 凭据留在可信侧 |

会话可以比进程存活更久。恢复时要区分 Pi 原生上下文条目、平台执行记录和临时文本增量。已完成步骤复用已提交结果，外部写操作已派发但结果未知时暂停核查。切换语言本身无法保证这些行为。[当前快照事务](../../dataagent-backend/core/session_checkpoint.py) · [实时事件通道](../../dataagent-backend/core/live_events.py) · [沙箱实现](../../dataagent-runtime-pi/src/sandbox/docker-sandbox-manager.ts)

## 五个验收用例

以下负载是待确认的测试输入。三种选项应使用相同的模拟模型、MCP 服务、数据样本和机器规格，记录冷启动、首事件延迟、并发内存及故障影响范围。

| 用例与规模 | 操作与预期结果 |
| --- | --- |
| 1. 内网单机，一名用户每天多轮续聊，历史累计 1,000 轮 | 通过 `deliver-message` 生成累计超过 8 MiB 的历史，重启执行进程后追问。原会话可继续，最近工具结果和文件引用可用 |
| 2. 单机两个执行进程，约 20 个并发会话，用户每天离开页面数次 | Web 或 Widget 发起任务，从另一进程订阅 SSE，断线后按游标重连。可看到实时进度，最终回复完整且只展示一次 |
| 3. 内网用户每天一次定时任务，恰逢同一会话等待审批 | 触发 `current_topic` 并从另一客户端提交消息。原卡片可获批，原任务只恢复一次，后续请求按约定排队或返回忙碌。`new_topic` 可独立运行 |
| 4. 每次发布前，在单机模拟一次 Worker 退出 | 在 MCP 写入已派发、结果尚未记录时中断，验证恢复后外部调用计数仍为 1。再在回复落库与任务结束之间中断，验证已存回复和终态一致 |
| 5. 每次升级，用一份脱敏旧库和对应工作区演练 | 验证旧账号登录、Widget 续聊、Remote MCP 同键重试、定时收件箱和附件下载。运行内置报表 Skill，检查输出、跨会话文件隔离和凭据边界，再从备份回退并复查 |

## 成本与决策条件

基线按 Git 跟踪文件统计物理行，包含注释和空行。Python 的 `api/` 与 `core/` 合计 19,310 行，含 129 处 HTTP 路由装饰器声明。后端测试 20,494 行，Alembic 版本目录 55 个 Python 文件。现有 Pi 运行时 `src/` 共 2,907 行 TypeScript。路由声明数与线上公开端点数可能不同。

全面迁移属于万行级存量行为核对工作。估算时需分别核算账号与授权、管理与评测接口、会话与工具、历史数据和配置、镜像与离线升级、测试迁移。现有代码量用于界定审查范围，实际新增行数和工期需在典型路径验证后估算。

若独立 Pi 服务已满足用例，且共享契约与工具链的节省不足以抵消迁移成本，优先保留 FastAPI。若全 TypeScript 方案能通过兼容、恢复和回退验收，且维护收益覆盖迁移成本，再提交迁移决策和 OpenSpec 变更。

本次范围限于平台后端选型。Skill 语言改写、多租户 SaaS、跨机器文件迁移、向量库和多 Agent 编排均在范围外。相关讨论见 [Pi MCP 扩展 #185](https://github.com/opendata-lab/opendataagent/issues/185)、[个人助手 #212](https://github.com/opendata-lab/opendataagent/issues/212) 和 [跨实例流式输出 #140](https://github.com/opendata-lab/opendataagent/issues/140)。
