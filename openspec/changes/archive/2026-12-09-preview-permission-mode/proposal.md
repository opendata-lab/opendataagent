# Proposal

## Why

智能体配置页的「对话调试」与主对话、Widget 使用同一个对话组件 `<dataagent-conversation>`，但组件显示哪些功能由各页面传入的 `composerConfig` 决定。主对话（`NL2SqlChatV2.vue`）和 Widget（`WidgetChat.vue`）各自复制了一份四种权限模式的列表并传入，调试预览（`AgentDetailView.vue` 的 `previewComposerConfig`）没有传，后端 `POST /agents/{id}/preview-tasks` 的请求体也不接收 `permission_mode`。结果是管理员在调试时只能用默认模式「Default」，无法验证助手在计划模式或自动执行下的表现。同样的漏传还导致调试预览没有部署默认上下文窗口，未配置窗口的模型在调试里不显示容量环。

## What Changes

- 在前端应用内新建一份共享的权限模式选项列表（`dataagent-frontend/src/views/intelligence/permissionModes.js`），主对话、Widget、调试预览三处都从这里取，不再各自维护。
- 调试预览的输入框显示权限模式选择器；新调试会话默认 Default，重新打开已有调试会话时恢复该会话保存的模式；并像主对话一样传入部署默认上下文窗口。
- `POST /api/v1/dataagent/agents/{agent_id}/preview-tasks` 新增可选字段 `permission_mode`；在预留调试成功之后、提交任务之前，把预览会话的权限模式更新为该值。被拒绝的提交（例如上一个调试任务尚未结束）不改动模式。
- 会话中途切换模式沿用现有的 `updateTopic` 接口（预览传输层已具备）。

## 使用场景

1. **调试计划模式**：内网部署的 1–3 名管理员在配置一个会写数据的助手时，每周几次在对话调试里切到「Plan mode」，发一条需要写操作的问题，确认助手先给出计划、批准后才执行。单次调试 1–5 轮。
2. **调试自动执行**：同一批管理员把模式切到「Bypass permissions」或「Accept edits」，确认写操作不再逐个弹确认卡片，与正式会话中用户选择同一模式时的表现一致。
3. **中途切换模式**：管理员在同一个调试会话里先用 Default 跑一轮，再切到 Plan 继续提问，后一轮按新模式执行。
4. **三处一致**：分析师在主对话或 Widget、管理员在调试预览，看到的权限模式选项（名称、说明、顺序）完全相同。
5. **调试中查看上下文用量**：管理员调试一个未配置上下文窗口的模型时，输入框旁的容量环按部署默认窗口显示。

## 非目标

- 不把输入框的其他配置（模型列表、技能命令、建议问题、上传）统一成一个共享配置对象；只共享权限模式列表。
- 不在对话组件包里新增公开导出（三处界面都在本应用内，应用内共享即可）。
- 不为各权限模式的执行语义新增自动化测试：语义由现有正式会话的代码和测试覆盖，调试预览复用同一套任务执行与审批接口；计划卡片在调试预览中的表现由端到端冒烟确认。
- 不改变各模式的执行语义、审批卡片或计划批准流程。
- 不改预览会话的创建接口 `preview-topics`；首条消息的模式随 `preview-tasks` 带上。
- 不在调试面板里额外展示当前模式的历史或审计记录。

## 规模估算

- 前端：约 +35 / −15 行（共享选项文件、三个页面改为引用、调试预览配置、恢复已保存模式、提交参数）。
- 后端：约 +10 行（请求体字段、提交前更新会话）。
- 测试：约 +90 行（后端预览接口含冲突用例；前端三处渲染出的选项一致、调试预览恢复模式、切换后保存、容量环可见）。

## Capabilities

### New Capabilities

- `conversation/permission-mode`: 对话界面（主对话、Widget、智能体调试预览）提供的权限模式选项，以及所选模式对后续任务生效的方式。

### Modified Capabilities

（无。）

## Impact

- 前端：`dataagent-frontend/src/views/intelligence/permissionModes.js`（新）、`dataagent-frontend/src/views/intelligence/NL2SqlChatV2.vue`、`dataagent-frontend/src/widget/WidgetChat.vue`、`dataagent-frontend/src/views/intelligence/AgentDetailView.vue`。
- 后端：`dataagent-backend/models/schemas.py`（`AgentPreviewMessageRequest`）、`dataagent-backend/api/admin_routes.py`（`submit_agent_preview`）。
- 公开接口：`preview-tasks` 请求体新增可选字段，向后兼容。对话组件包不变。
- 无数据库变更。
