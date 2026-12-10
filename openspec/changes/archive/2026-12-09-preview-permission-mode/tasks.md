# Tasks

## 1. 应用内共享权限模式选项

- [x] 1.1 新建 `dataagent-frontend/src/views/intelligence/permissionModes.js` 导出 `PERMISSION_MODE_OPTIONS`（四项，内容与现有 `NL2SqlChatV2.vue` 中的列表一致）；`NL2SqlChatV2.vue` 与 `src/widget/WidgetChat.vue` 删除各自的列表改为引用。验证：`cd dataagent-frontend && . "$HOME/.nvm/nvm.sh" && nvm use && npx vitest run src/views/intelligence/__tests__/NL2SqlChatV2.spec.js src/widget/__tests__/WidgetChat.spec.js`。

## 2. 调试预览前端

- [x] 2.1 `AgentDetailView.vue` 的 `previewComposerConfig` 增加 `permissionModes: PERMISSION_MODE_OPTIONS`、`permissionMode`（预览会话保存的模式；新会话为 `default`）和 `defaultContextWindow: runtimeConfig.default_context_window`；恢复已有调试会话时读取会话详情并用其 `permission_mode` 初始化；`previewTransportFactory` 改写的 `deliverMessage` 把 `data.permission_mode` 作为 `permission_mode` 传给 `submitAgentPreview`。
- [x] 2.2 前端测试（`src/views/intelligence/__tests__/AgentDetailView.spec.js`，必要时在 `NL2SqlChatV2.spec.js`、`src/widget/__tests__/WidgetChat.spec.js` 中补充）：新调试会话渲染出选择器且选中 Default；三处展开选择器后渲染的名称、说明、顺序一致；重新打开 `bypassPermissions` 的调试会话时选择器显示 Bypass 且发送请求带该值；切换到 Plan 时调用会话更新接口；未配置窗口的模型、上下文 16000、默认窗口 64000 时容量环可见且为 25%。验证：`npx vitest run src/views/intelligence/__tests__/AgentDetailView.spec.js src/views/intelligence/__tests__/NL2SqlChatV2.spec.js src/widget/__tests__/WidgetChat.spec.js`。

## 3. 后端预览接口

- [x] 3.1 `dataagent-backend/models/schemas.py` 的 `AgentPreviewMessageRequest` 增加 `permission_mode: Optional[str] = None`；`dataagent-backend/api/admin_routes.py` 的 `submit_agent_preview` 在会话归属检查和 `reserve_preview` 都成功之后、`submit_message_task` 之前，若提供了 `permission_mode`，调用 `get_topic_task_store().update_topic(topic_id, permission_mode=..., context=_preview_owner_context(user))`。
- [x] 3.2 `dataagent-backend/tests/test_agent_drafts.py` 增加：带 `plan` 时会话被更新且返回 200；不带时不调用更新；`reserve_preview` 抛出冲突时返回 409 且不调用更新；正式会话返回 404 且不调用更新。验证：`dataagent-backend/.venv-py313/bin/python -m pytest tests/test_agent_drafts.py`。

## 4. 全量验证与归档

- [x] 4.1 前端 `npm test`、`npm run build`、`npm run build:widget`、`npm run build:sdk`；后端全量 `pytest`；`openspec validate preview-permission-mode --strict`，然后 `openspec archive preview-permission-mode --yes` 与 `openspec validate --all --strict`。PR 中按场景列出通过/未运行；「先 Default 再切到 Plan」的端到端冒烟需要真实模型，未获用户批准时写明未运行。
