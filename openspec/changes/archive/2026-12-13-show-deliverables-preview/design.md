# Design: 会话文件面板交付物筛选与表格/Markdown 预览

## Context

- 主站 `NL2SqlChatV2.vue` 挂载了 Web Component `<dataagent-conversation>`（来自 `packages/agent-conversation`），且 Vite 配置对 `packages/agent-conversation/src/**/*.vue` 启用了 `customElement: true`，样式编译到 Shadow DOM 而非 `document.head`。
- 后端 `list_files(topic_id)` 返回工作区全部非隐藏文件（`name`、`rel_path`、`size`、`modified_at`、`content_type`、`kind`），前端无需后端改动即可过滤交付物。
- Widget 与主站都通过 `<dataagent-conversation>` 渲染消息附件卡片（`MessageAttachments` → `AttachmentPreview`），因此把表格和 Markdown 预览做在 SDK 的 `AttachmentPreview` 中可以让主站面板、主站消息卡片和 Widget 同时受益。

## Decisions

### 1. 交付物集合在前端从已加载消息与文件列表派生

- 新增纯函数模块 `dataagent-frontend/src/views/intelligence/deliverableFiles.js`：
  - `extractLinkedWorkspacePaths(messages)`：遍历 `role === 'assistant'` 的消息文本（`content`、`blocks` 中的 `main_text`/`text`、`records` 回放后的文本块），复用 SDK 的 `parseMarkdown` 得到的 `<a href="...">` 链接，并沿用 `isWorkspaceFileHref` 同等规则（排除带 scheme、`/` 开头、`#` 开头、含 `..` 或隐藏段），去掉 `?query`、`#hash` 和前导 `./` 并逐段 `decodeURIComponent`。借助 `marked` 解析天然忽略代码块与行内代码中的路径示例。
  - `filterDeliverableFiles(files, linkedPaths)`：保留 `rel_path` 以 `output/` 或 `uploads/` 开头，或命中 `linkedPaths` 的文件。
- 在 `NL2SqlChatV2.vue` 的 `conversationTransportFactory` 中包装 `transport.loadConversation()`：每次加载或运行结束刷新消息快照时，若 `topicId === activeTopicId.value` 即更新 `linkedWorkspacePaths` ref；切换话题时清空。这样无需在 SDK 新增消息暴露接口，也天然消除 `listFiles` 与 `getTopicMessages` 并行竞态（任意一方先返回后，计算属性 `deliverableArtifacts` 都会自动收敛）。

### 2. 唯一预览组件：通过 `<dataagent-conversation>.previewFile(file)` 复用 SDK `AttachmentPreview`

- 备选方案 A：在 `NL2SqlChatV2.vue` 中直接 import `AttachmentPreview.vue` 放入 `<Teleport to="body">`。缺点：该 SFC 处于 `customElement: true` 匹配路径下，样式不会注入 `document.head`，需要额外破坏打包边界或复制样式。
- 备选方案 B（采用）：在 `ConversationRoot.vue` 和 `element.js` 公开 `previewFile(file)` 方法，复用 Shadow DOM 内已有的唯一 `<AttachmentPreview>`。
  - 主站移除 `.v2-artifact-modal` 及其 100 余行重复状态、类型判断和样式，`openArtifact(file)` 直接调用 `conversationRef.value?.previewFile(...)`。
  - 外部 SDK 宿主（如有自己的文件侧栏）也能通过统一公开 API 触发预览；切换话题时 `onReset` 自动关闭预览。
- SDK 版本说明：自 `#122` 起 `@opendataagent/agent-conversation` 与主应用共享版本号（当前 `0.6.2`），由发版 PR 统一更新并与 `v*` tag 对齐；本功能 PR 更新 `types/index.d.ts`、`tests/types/consumer.tsx` 和 `README.md`，不提前修改 `package.json` 版本号。

### 3. Excel / CSV / Markdown 预览实现与依赖选型

- **Excel 解析库选型**：选用 `read-excel-file`（v9.x，MIT 许可，持续活跃维护，底层为纯 JS 的 `fflate` + `saxen`，无 SheetJS 历史高危漏洞、无需 Node polyfill）。
  - 通过动态 `import('read-excel-file/browser')` 懒加载，仅在用户实际打开 `.xlsx` 预览时加载；在主站 `vite.config.js` 的 `manualChunks` 中单独拆 chunk（避免进入主入口包），并通过 `npm run build` 检查打包产物大小。
  - 仅对 `.xlsx` 返回 `'xlsx'` 预览类型，不对旧版二进制 `.xls` 误报可预览。
- **CSV 解析**：在 `packages/agent-conversation/src/core/tabularPreview.js` 实现轻量的 RFC 4180 状态机解析器（~60 行，零依赖），处理 UTF-8 BOM、CRLF/LF/CR、引号包裹的逗号/换行与 `""` 转义，并把表格数据统一规范为 `{ columns: string[], rows: string[][], totalRows: number, truncated: boolean }`，用列下标而非对象键渲染以规避原型键名问题。
- **行数上限**：CSV 与每个 Excel 工作表均限制最多渲染 `PREVIEW_MAX_ROWS = 200` 行数据；超出时在表格上方展示清晰提示（如 `仅展示前 200 行（共 N 行），完整数据请下载查看`）。Excel 读取工作表列表后缓存已解析工作表，切换页签时按需加载并复用缓存。
- **Markdown 预览**：在 `previewKindFor` 中将 `md`/`markdown` 归为 `'markdown'`，在 `AttachmentPreview.vue` 中复用 `parseMarkdown`（先 `escapeHtml` 再 `marked.parse`，并额外禁止 `javascript:`/`vbscript:`/`data:` 危险链接协议），默认渲染视图，顶栏提供「源码 / 渲染」切换按钮。

### 4. `sql_export` 路径解析

- 在 `packages/agent-conversation/src/core/exportPath.js`（或 `ToolOutput.vue` 内聚 helper）实现 `resolveExportFileRelPath(filePath)`：
  - 非 `/` 开头的相对路径：规范化反斜杠与前导 `./`，拒绝含 `..`、`.` 开头隐藏段或 URL scheme 的路径，其余任意相对路径直接返回。
  - `/` 开头的绝对路径：优先保留对 `/output/`、`/uploads/` 的兼容截取（保证既有 `/workspace/topic-1/output/result.csv` 与 `/ws/output/export 1.csv` 行为不变），其次按最后一个 `/workspace/` 截取工作区相对路径（覆盖 `/mnt/workspace/...`、`/dataagent_runtime/<id>/workspace/...`、`/workspace/...`），再做同样的安全段校验；不匹配的宿主绝对路径返回空字符串。

## Risks / Trade-offs

- **Widget IIFE 包体积**：`vite.widget.config.js` 启用了 `inlineDynamicImports: true`，因此 `read-excel-file/browser` 会内联进 Widget 单文件包，而主站应用和 SDK ESM 包会按独立异步 chunk 懒加载。`read-excel-file` + `fflate` + `saxen` 体积远小于 `exceljs` / SheetJS，将在构建后核对实际增量并记录在交付报告中。
- **消息快照时序**：运行结束时 `dataagent-complete` 与 `refreshMessages`（调用 `loadConversation`）并发执行；因为 `deliverableArtifacts` 是由 `artifacts` 和 `linkedWorkspacePaths` 派生的响应式计算属性，两者无论谁先完成，面板都会立即更新到一致状态。
