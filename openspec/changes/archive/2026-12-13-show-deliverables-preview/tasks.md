# Tasks

## 1. 依赖安装与表格/路径解析核心模块

- [x] 1.1 在 `dataagent-frontend` 安装 `read-excel-file` 并核对 `read-excel-file/browser` 导出接口，同时检查 `vite.config.js` 拆包配置；验证：`cd dataagent-frontend && node -e "import('read-excel-file/browser').then(m => console.log(Object.keys(m)))"` 成功输出导出项
- [x] 1.2 实现 `packages/agent-conversation/src/core/previewKind.js` 分类扩展（`csv`、`xlsx`、`markdown`）与 `tabularPreview.js`（RFC 4180 CSV 解析、行截断与懒加载 Excel 工作表解析）；验证：`cd dataagent-frontend && npx vitest run --cache=false packages/agent-conversation/src/__tests__/attachmentPreview.spec.js`
- [x] 1.3 更新 `packages/agent-conversation/src/ui/ToolOutput.vue` 的 `sql_export` 路径解析以支持任意工作区相对路径及工作区绝对路径（含非 `output/` 目录与非法路径拒绝），并在 `src/views/intelligence/__tests__/ToolOutputRenderer.spec.js` 添加对应单元测试（锚点 U3）；验证：`cd dataagent-frontend && npx vitest run --cache=false src/views/intelligence/__tests__/ToolOutputRenderer.spec.js`

## 2. SDK 统一预览组件与公开方法

- [x] 2.1 扩展 `packages/agent-conversation/src/ui/AttachmentPreview.vue`，支持 CSV 表格预览、Excel 多工作表页签与「前 N 行」截断提示、Markdown 安全渲染与源码切换及损坏文件错误态；同步补充 `packages/agent-conversation/src/__tests__/attachmentPreview.spec.js` 中的 csv / xlsx / md 组件测试（锚点 U2，含测试内构造的 `.xlsx` 夹具）；验证：`cd dataagent-frontend && npx vitest run --cache=false packages/agent-conversation/src/__tests__/attachmentPreview.spec.js`
- [x] 2.2 在 `ConversationRoot.vue`、`element.js` 公开 `previewFile(file)` 方法，更新 `types/index.d.ts`、`tests/types/consumer.tsx` 与 `README.md`；验证：`cd dataagent-frontend && npx vitest run --cache=false packages/agent-conversation/src/__tests__/package-contract.spec.js packages/agent-conversation/src/__tests__/package-boundary.spec.js`

## 3. 主站交付物过滤与复用唯一预览组件

- [x] 3.1 新增 `dataagent-frontend/src/views/intelligence/deliverableFiles.js` 并在 `NL2SqlChatV2.vue` 接入交付物过滤（`output/`、`uploads/` + 助手消息相对 Markdown 链接）与 `conversationRef.value?.previewFile(...)`，移除重复的 `.v2-artifact-modal` 预览弹窗；更新 `workspaceFileLinks.spec.js` 与 `NL2SqlChatV2.spec.js` 补充 U1 锚点及面板复用预览测试；验证：`cd dataagent-frontend && npx vitest run --cache=false src/views/intelligence/__tests__/NL2SqlChatV2.spec.js src/views/intelligence/__tests__/workspaceFileLinks.spec.js`

## 4. 全量测试、构建与契约验证

- [x] 4.1 运行全量测试两遍（无 Errors）、主站构建、Widget 构建、SDK 构建与 SDK 类型检查：`cd dataagent-frontend && npx vitest run --cache=false && npx vitest run --cache=false && npm run build && npm run build:widget && npm run build:sdk && npm run test:sdk-types`

## Workflow follow-up

- 验证 OpenSpec 变更：`openspec validate show-deliverables-preview --strict`
- 归档并校验全部规范：`openspec archive show-deliverables-preview --yes && openspec validate --all --strict`
- 在当前分支提交改动并输出交付结果报告
