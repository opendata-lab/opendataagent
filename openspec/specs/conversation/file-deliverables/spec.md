# conversation/file-deliverables Specification

## Purpose

规定对话文件面板的交付物展示范围、主站与 SDK 共用的文件预览行为（含 CSV/Excel 表格与 Markdown 渲染/源码切换），以及 `sql_export` 工具卡片的工作区文件下载链接规则。

## Requirements

### Requirement: 会话文件面板只展示交付物
主站聊天页右侧「文件」面板 MUST 仅展示以下三类工作区文件：位于 `output/` 下的文件、位于 `uploads/` 下的文件，以及当前会话中助手消息通过工作区相对 Markdown 链接引用的任意目录文件。工作区其他目录中未被助手回答链接的临时脚本与中间文件 MUST NOT 展示。代码块或行内代码中的相对路径样例、外部 URL、根路径或页内锚点 MUST NOT 被视为交付物链接。过滤完全在前端基于既有文件列表与已加载消息完成；当过滤后无交付物时 MUST 显示空态提示。

#### Scenario: 面板仅显示交付物并隐藏临时文件
- **WHEN** 在主站聊天页 `NL2SqlChatV2` 中，工作区文件列表返回 `output/a.xlsx`、`uploads/b.csv`、`scratch/tmp.py`、`work/report.md`，且某条助手消息正文包含相对链接 `[报告](work/report.md)`，用户打开「文件」面板
- **THEN** 面板显示 `a.xlsx`、`b.csv`、`report.md`，不显示 `tmp.py`

#### Scenario: 代码块中的路径与相对链接变体处理
- **WHEN** 助手消息在正文包含 `./work/my%20report.md#summary`，并在代码块内包含 `` `[脚本](scratch/tmp.py)` ``
- **THEN** `work/my report.md` 被纳入交付物集合，`scratch/tmp.py` 不被纳入

#### Scenario: 仅存在临时文件时显示空态
- **WHEN** 工作区文件列表仅包含 `scratch/tmp.py` 且助手消息未链接该文件，用户打开「文件」面板
- **THEN** 面板不列出任何文件，显示「暂无文件」

### Requirement: CSV 与 Excel 交付物以表格预览
SDK 的 `AttachmentPreview`（同时服务于消息附件卡片、Widget 以及主站「文件」面板）MUST 支持预览 `.csv` 与 `.xlsx` 文件，并以表格形式展示其内容。CSV 解析 MUST 正确处理 UTF-8 BOM、带引号字段、字段内逗号、字段内换行与双引号转义。Excel（`.xlsx`）预览 MUST 按需懒加载解析器，为每个工作表提供可切换页签。表格预览 MUST 限制单次展示的数据行数上限（例如 200 行），当数据超出上限时 MUST 明确提示「前 N 行」并引导下载查看完整数据。当文件内容损坏或无法解析时 MUST 显示错误提示，不得白屏或抛出未捕获异常。

#### Scenario: 预览带引号字段和超长行的 CSV 文件
- **WHEN** 用户在消息附件卡片或主站「文件」面板预览包含带引号逗号字段、转义引号且超过 200 行数据的 `.csv` 文件
- **THEN** 预览区以表格呈现表头与单元格内容，不落入 `<iframe>` 或纯文本 `<pre>`，实际渲染的数据行不超过 200 行，并显示包含「前 200 行」的截断提示

#### Scenario: 预览多工作表 Excel 文件并切换页签
- **WHEN** 用户预览包含两个工作表（如 `汇总` 和 `明细`，其中后者超过 200 行）的 `.xlsx` 文件，并点击切换到第二个工作表页签
- **THEN** 预览区显示两个工作表页签，默认渲染第一个工作表表格；切换后渲染第二个工作表表格，最多展示 200 行数据并显示包含「前 200 行」的提示

#### Scenario: 损坏的 Excel 文件显示明确错误
- **WHEN** 用户预览字节内容损坏的 `.xlsx` 文件
- **THEN** 预览区显示错误提示信息（`role="alert"`），不渲染空白表格

### Requirement: Markdown 交付物支持渲染与源码切换预览
SDK 的 `AttachmentPreview` MUST 支持预览 `.md` / `.markdown` 文件：默认显示经转义净化后的 Markdown 渲染结果（与消息正文使用同一安全转义路径，原始 HTML 标签与 `<script>` 不得作为可执行 DOM 注入），并在预览顶栏提供切换按钮，允许用户在「渲染」与「源码」纯文本视图之间切换。

#### Scenario: 预览 Markdown 并切换至源码视图
- **WHEN** 用户预览包含标题、列表与 `<script>alert(1)</script>` 的 `.md` 文件，随后点击切换源码按钮，再点击切回渲染按钮
- **THEN** 初始展示渲染后的标题与列表且不包含可执行 `<script>` 元素；切换至源码后在 `<pre>` 中显示原始 Markdown 文本；再次点击切回渲染视图

### Requirement: 主站面板与消息附件共用唯一预览组件
`<dataagent-conversation>` MUST 公开 `previewFile(file)` 方法供宿主触发内置 `AttachmentPreview`，主站「文件」面板点击文件或预览按钮 MUST 复用该组件，不再维护第二套独立预览弹窗。对不支持预览的文件类型，打开预览后 MUST 显示不支持预览的提示并保留通过 transport `readFile` 的下载入口。

#### Scenario: 主站文件面板调用 SDK 预览组件
- **WHEN** 主站聊天页用户在右侧「文件」面板点击一个交付物文件（如 `work/report.md` 或 `output/a.xlsx`）
- **THEN** 页面通过 `<dataagent-conversation>` 的 `previewFile` 打开内置 `AttachmentPreview` 展示该文件，且主站模板中不再渲染独立的 `.v2-artifact-modal` 弹窗

### Requirement: SQL 导出工具卡片支持任意工作区相对路径链接
`ToolOutput` 渲染 `sql_export` 工具结果时，MUST 为任意合法的工作区相对路径生成下载链接（不限于 `output/` 与 `uploads/`），并兼容带工作区根目录前缀的绝对路径（如 `/workspace/...`、`/mnt/workspace/...`、`/dataagent_runtime/<id>/workspace/...` 以及旧格式 `/workspace/<id>/output/...`、`/ws/output/...`）。包含父目录穿越（`..`）、隐藏路径段（以 `.` 开头）或无工作区前缀的宿主绝对路径（如 `/etc/passwd`）MUST 被忽略而不生成链接。

#### Scenario: 导出到非 output 目录的相对路径与工作区绝对路径
- **WHEN** `sql_export` 工具结果的 `file_path` 为 `exports/sales.csv`、`/mnt/workspace/work/sales.csv` 或 `/dataagent_runtime/topic-1/workspace/reports/q1.xlsx`
- **THEN** 工具卡片渲染对应的下载链接，传入 `fileUrlResolver` 的相对路径分别为 `exports/sales.csv`、`work/sales.csv`、`reports/q1.xlsx`

#### Scenario: 拒绝不安全或非工作区路径
- **WHEN** `sql_export` 工具结果的 `file_path` 为 `../secret.csv`、`.claude/state.json` 或 `/etc/passwd`
- **THEN** 工具卡片不渲染下载链接
