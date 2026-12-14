# Proposal: 会话文件面板只展示交付物并支持表格与 Markdown 预览

## Why

当前主站会话右侧的「文件」面板直接展示整个工作区文件列表，会把代理执行过程中产生的临时脚本与中间文件一并暴露给业务用户；同时，业务用户最常查看的 CSV、Excel（`.xlsx`）和 Markdown 交付物目前无法以表格或渲染后的文档形式预览，且主站面板与 SDK 消息附件卡片各自维护了一套预览弹窗。此外，`sql_export` 工具卡片目前只截取 `output/` 或 `uploads/` 下的路径，导出到工作区其他目录的文件无法生成下载链接。

## Use Cases

- **U1 交付物筛选**：内网部署中的业务用户打开主站聊天页右侧「文件」面板（每次分析结束后查看，单会话通常数个至数十个文件），只看到交付物：`output/` 下的文件、`uploads/` 下的文件，以及助手在回答中通过工作区相对 Markdown 链接引用的任意目录文件；其他目录的临时脚本与中间文件不展示。保持单文件下载与运行结束刷新。
- **U2 表格与 Markdown 预览**：内网业务用户在主站「文件」面板或消息下方的附件卡片（主站与 Widget 共用 SDK `MessageAttachments` → `AttachmentPreview`）点击预览 CSV、Excel（`.xlsx`）或 Markdown 文件：CSV/Excel 以表格形式展示（Excel 按工作表分页签、限制展示行数并提示「前 N 行」），Markdown 默认展示渲染结果并可切换查看源码。
- **U3 SQL 导出工具卡片链接**：内网业务用户或分析师展开 `sql_export` 工具卡片时，无论导出文件位于 `output/`、`uploads/` 还是工作区其他相对路径，均可正常生成下载链接。

## Non-Goals

- 不支持打包下载（zip/文件夹下载）。
- 不支持运行期间实时刷新文件列表（保持运行结束刷新与手动刷新）。
- 不在 Widget 中新增独立文件面板。
- 不支持 PDF / Word / PPT 预览。
- 不支持文件编辑、面板内上传或删除。
- 不修改后端文件下载权限与路径限制策略。

## Size Estimate

- 前端主站 + `@opendataagent/agent-conversation` SDK 合计约 +300 行（不含测试）；若实现超过约 600 行则停止并汇报。

## What Changes

- 主站「文件」面板在前端基于已有文件列表与已加载消息中的助手 Markdown 相对链接过滤交付物，不修改后端接口。
- 扩展 SDK `AttachmentPreview` 与 `previewKindFor`，新增 CSV 表格预览、Excel（`.xlsx`）多工作表表格预览（懒加载解析库、行数截断提示）和 Markdown 渲染/源码切换预览。
- 在 `<dataagent-conversation>` 上公开 `previewFile(file)` 方法，主站「文件」面板复用 SDK 的唯一预览组件，移除 `NL2SqlChatV2.vue` 中重复的预览弹窗与文件类型判断逻辑。
- 放宽 `ToolOutput.vue` 中 `sql_export` 的路径解析，支持任意合法的工作区相对路径与工作区绝对路径。

## Capabilities

### New Capabilities

- `conversation/file-deliverables`: 规定会话文件面板的交付物过滤规则、统一的附件与文件预览行为（含 CSV/Excel 表格与 Markdown 渲染/源码切换），以及 `sql_export` 工具卡片的工作区相对路径下载链接规则。

### Modified Capabilities

无（现有 `conversation/*` 规范均未覆盖会话文件列表与文件预览）。

## Impact

- `dataagent-frontend/src/views/intelligence/NL2SqlChatV2.vue` 及新增交付物过滤辅助模块
- `dataagent-frontend/packages/agent-conversation/`（`previewKind.js`、`AttachmentPreview.vue`、`ConversationRoot.vue`、`ToolOutput.vue`、`element.js`、`types/index.d.ts`、`README.md` 及新增表格解析模块）
- `dataagent-frontend/package.json` & `package-lock.json`（新增 MIT 许可的懒加载 `.xlsx` 解析依赖 `read-excel-file`）
- 无后端、数据库或运行时改动
