# 架构

## 系统组成

```
浏览器（dataagent-frontend 管理台 / 问答页，或宿主页面里的 widget）
    │  HTTP + SSE
    ▼
dataagent-backend（FastAPI :8900）
    ├── API 层            会话、任务、消息、管理接口
    ├── Task Coordinator  异步任务调度，内嵌在 main.py，不需要单独的 worker
    ├── 运行时            Pi SDK（pi-coding-agent 1.4.0），每个执行段一个 Node 子进程
    ├── Skill / MCP       通用内置 Skill + 管理员导入的 Skill；智能体显式绑定的 MCP
    └── 存储              MySQL（dataagent schema）、Redis（任务协调）
    └── Pi Cell 按话题租约通过 Docker CLI 启动/重连 oda-sandbox
        ├── bash/read/write/edit/ls/find/grep（固定启用）
        ├── 当前 topic workspace 读写、results 与稳定 /opt/skills 只读
        └── 无网络、无凭据、无 Docker socket；跨段复用，取消/超时停进程组，空闲回收或删话题时销毁
```

DataAgent 不内置任何数据平台。访问外部系统只通过智能体显式绑定的 MCP；对每个 HTTP MCP，后端都附加
标识头 `X-Agent-User-Name`（会话所有者的账号名；
widget 会话按宿主上报的用户名绑定同名账号，所以就是宿主传入的用户名）和 `X-Agent-Id`（当前智能体）。DataAgent 的整数账号 ID 不外发。这两个头由后端从会话填写，
覆盖 MCP 记录里同名的配置，不来自模型参数（独立前端的会话用 DataAgent 登录用户，宿主内嵌的 widget 会话用宿主上报的用户）；MCP 自身的访问凭证是 MCP 记录里管理员配置的普通 header。没有归属用户的内置任务（如知识总结）发送空值。是否按标识头授权由各 MCP 决定：OpenDataWorks 用凭证里的服务账号 Token 认证，按 `X-Agent-User-Name` 的用户名和此人在各空间的角色查数，`X-Agent-Id` 仅记审计；因此能查的范围跟着用户走，不随服务账号或 MCP 记录变化。

管理页支持 stdio 和 Streamable HTTP，不接受旧式 SSE 服务。每个服务默认直接声明工具。勾选「按需加载」（JSON 配置为 `deferred: true`）后，从下一执行段起由 Pi 提供服务摘要，模型通过 `tool_search` 搜索后才加载匹配的工具。两种方式都遵循智能体发布时保存的选择。检测仍列出服务的完整目录（最多展示 100 项）。

Pi 将工具命名为 `mcp__服务名__工具名`。规范化后同名的工具都会带哈希后缀，未勾选的工具也参与消歧。审批按服务身份和工具原名恢复，切换加载方式不改变授权。只读且非破坏性调用默认上限为 300 秒，其他为 60 秒，均受任务剩余时间限制。大结果保存在话题的 results 目录，Pi 的临时预览随执行段退出清理。

## 核心流程

1. 前端创建会话：`POST /api/v1/nl2sql/topics`。
2. 用户发送消息：`POST /api/v1/nl2sql/tasks/deliver-message`，返回 `task_id`，任务进入 `waiting`。
3. Task Coordinator 拾取任务（`running`），按智能体配置启动 Pi Cell；编排和 MCP 留在控制面，基础工具全部在沙箱中执行。
4. 运行时事件写入 `da_agent_sdk_record`，前端通过 `GET /api/v1/nl2sql/tasks/{task_id}/sdk-events/stream` 实时读取。
5. 结束后任务进入 `finished` / `error` / `suspended`，助手消息写入会话。卡片等待使用 `waiting_input` / `waiting_permission`，会话快照与卡片在同一事务提交后释放 Pi 进程、沙箱租约占用及并发槽位（保留话题容器供续用）；回答后同一 task_id 转回 waiting，以新执行段重连续聊。
6. 主站已打开的文件面板在当前话题收到 `tool.completed` 事件后合并刷新宿主文件列表，并在段末消息可见后再次刷新回答所链接的交付物。
6. 默认助手（`agent_default`）的正式主会话在 Pi 工具装配阶段追加 `delegate_agent({target, task})` 与获授权专家目录（不含默认助手、经验总结及预览）。自动委派通过 `park("delegate", ...)` 结束当前执行段并释放信号量与 Redis 租约，与指定委派共用同一事务落库子话题、子任务、`delegation` 记录及 `waiting_child`；子任务在独立工作区和专家权限下串行执行，子卡片同步投影到父事件流与父定时执行日志，子任务在 `finish_task` 事务中结算末轮有效摘要（UTF-8 上限 4 KiB）和用量并唤醒同一父任务继续汇总。

## 运行预算

所有任务使用同一档预算：总超时默认 1800 秒，另有 300 秒的无活动超时；等待用户回答卡片的时间不计入。
会话可以长期存在，但单次运行有上限，不能靠继续拉长单次运行来容纳超长分析。
预算的配置位置见 [部署指南](../../deploy/README.md#运行配置)。

## 数据存储

主要表（`dataagent` schema，由 Alembic 管理）：

| 表 | 说明 |
| --- | --- |
| `da_agent_topic` | 会话（来源 `web` / widget、所属用户、绑定智能体） |
| `da_agent_message` | 会话消息 |
| `da_agent_session_checkpoint` | SDK 会话条目、叶节点、交互批准及累计预算 |
| `da_agent_task` | 任务状态与执行快照 |
| `da_agent_sdk_record` | 运行时事件流（`engine_kind` 标明实际运行的引擎） |
| `da_agent_profile` / `da_agent_draft` | 智能体及其草稿 |
| `da_model_provider` | 模型供应商与凭据 |
| `da_mcp_server` | MCP 连接配置 |
| `da_skill_document` / `da_skill_document_version` | 导入的 Skill |
| `da_agent_message_queue` / `da_agent_message_schedule` | 排队消息与定时消息 |
| `da_agent_settings` | 全局设置（含 widget 站点白名单） |
| `da_topic_sandbox_lease` | 话题级沙箱租约（提供方、实例 ID、创建 UUID、占用与空闲回收） |

topic 文件位于宿主机 `DATAAGENT_HOST_ROOT/<topic_id>/`；workspace 供上传和产物使用，results 保存未经预览截断的原始 JSON/文本（沙箱只读 `/mnt/results`），skills 存放按租约同步的启用技能与知识注入（沙箱只读 `/opt/skills`）。具体 MCP 写操作批准绑定服务、工具和原参数，只领取一次；结果未知时中止并等待核查，不自动重放。

## 前端图表渲染边界

图表由内置 `chart-visualization` 技能的 `build_chart_spec.py` 生成 `chart_spec` 契约 JSON，前端会话组件（`dataagent-frontend/packages/agent-conversation/src/core/chartSpec.js` 与 `ChartSpecView.vue`）按以下边界校验并渲染：

- 前端是唯一图表渲染器；后端和脚本不生成 PNG、SVG 或静态图片 URL。
- `table` 必须显式提供 `columns`。
- `bar` / `line` / `area` / `scatter` / `combo` / `radar` 必须显式提供 `x_field` 和 `series`。
- `pie` / `funnel` 必须且只能提供 1 个 `series`。
- `gauge` 必须且只能提供 1 个 `series`，`x_field` 可选（取首行单值）。
- `combo` 的 `series[].axis` 取 `left`/`right`，`series[].type` 取 `bar`/`line`。
- `scatter` 的 `x_field` 必须是数值字段。
- `dataset` 顺序由技能决定，前端按原顺序渲染。
- 数值为 `null` 时前端画成断点，不当作 0。
- 系列超过 3 个时图例移到底部并可滚动；调色板 12 色，与系列上限一致。
- `version` 当前固定为 `1`。

## 相关文档

- [会话 API](api.md)
- [Widget 嵌入](widget.md)
- [部署指南](../../deploy/README.md)
