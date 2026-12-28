# Changelog

本文件记录对使用者可见的变更，格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [Unreleased]

对话组件包 `@opendataagent/agent-conversation` 与应用同版本发布（0.9.0）。

**0.9.0 升级须知**：新增迁移 `20261220_000056`（新建会话分享表，`da_agent_message` 加一个可空列）与 `20261227_000057`（为 `da_agent_topic.title` 与 `da_agent_message.content` 新增 MySQL 8 `FULLTEXT ... WITH PARSER ngram` 索引及复合索引；首次在 `da_agent_message` 上添加 `FULLTEXT` 索引会触发 InnoDB 重建表以增加隐藏列 `FTS_DOC_ID`，且 MySQL `ngram_token_size` 须保持默认值 `2`），升级前先运行 `scripts/backup-db.sh`。HTTP MCP 调用不再发送 `X-Agent-User-Id`，只发 `X-Agent-User-Name` 和 `X-Agent-Id`；接 OpenDataWorks 时需要 2.1.0 之后的 OpenDataWorks 版本（含 [opendataworks#686](https://github.com/opendata-lab/opendataworks/pull/686)，按 `X-Agent-User-Name` 识别用户），请先升级 OpenDataWorks 再升级 DataAgent。远程 MCP 的 `ask` 最多等 25 秒（原来 900 秒），未完成时返回 `status: "in_progress"` 和 `run_id`，调用方需要再调 `get_run` 继续等待。

**0.8.0 升级须知**：新增迁移 `20261213_000053`、`20261214_000054`、`20261215_000055`（只加列和索引，000053 另回填运行记录的会话 ID；降级需恢复备份），升级前先运行 `scripts/backup-db.sh`。stdio MCP 子进程的默认环境变量由 `HOME`、`LOGNAME`、`PATH`、`SHELL`、`TERM`、`USER` 收窄为 `PATH`、`HOME`（另加该 MCP 记录里配置的 env），依赖 `USER` 等变量的 stdio MCP 需要把变量写进 MCP 配置；已移除 SSE 传输方式（HTTP MCP 请使用 Streamable HTTP）。

### Added

- 会话搜索：支持在当前智能体下服务端搜索本人会话标题与可见消息正文（MySQL 8 `ngram` 全文索引，支持两字及以上中文词匹配，管理员同样仅搜索本人会话）；平台侧栏原搜索框改为全宽「搜索会话 ⌘K / Ctrl K」按钮，筛选图标移至「最近」标题右侧，聊天页聚焦期间按 `⌘K`/`Ctrl+K` 打开居中搜索弹窗；Widget 历史抽屉复用同一弹窗；点击命中项跳转会话、自动加载历史分页并滚动高亮目标消息与关键词约 2 秒。迁移 `20261227_000057`。

- 会话分享（[#220](https://github.com/opendata-lab/opendataagent/pull/220)）：会话菜单「分享会话」（替代「复制链接」）生成只读快照链接 `/share/<id>`，同一会话重复分享返回同一链接，运行中、空会话和智能体预览会话不能分享。已登录的同事可只读查看对话和产物文件；有该智能体权限的同事可点「接着问」，在自己的新会话里带着原对话继续提问（不复制审批和运行状态）。会话所有者或管理员可撤销链接，撤销后链接失效，已接着问的会话不受影响。迁移 `20261220_000056`。
- 远程 MCP 新增 `cancel_run(run_id)`（[#221](https://github.com/opendata-lab/opendataagent/issues/221)，[#223](https://github.com/opendata-lab/opendataagent/pull/223)）：取消一次运行，与 Web 端「停止」共用同一逻辑，取消后 Web 端显示已取消；只能取消自己能看到的运行，对已结束的运行直接返回终态。
- 定时任务（[#141](https://github.com/opendata-lab/opendataagent/issues/141)，[#209](https://github.com/opendata-lab/opendataagent/pull/209)）：会话顶部「定时」按钮按当前会话预填名称、消息、周期（每天/每周/每月或 5 段 cron）、时区和运行方式——「回到当前会话」（每次追加到本会话，保留上下文）或「每次新开会话」（同一智能体、同一所有者新建会话）。「定时任务」页列出我的定时任务（启停、编辑、删除、下次运行、最近状态）和最近运行记录，未读运行带标记，侧栏显示未读数。运行以会话所有者身份走正常发送流程，状态分成功、失败、等待处理（停在提问或审批卡片）。迁移 `20261213_000053`。
- MCP 服务「按需加载」（[#185](https://github.com/opendata-lab/opendataagent/issues/185)，[#213](https://github.com/opendata-lab/opendataagent/pull/213)）：管理台可对单个 MCP 服务勾选按需加载，模型开始时只看到 `tool_search`，需要时搜索再调用，工具多的服务不再占满上下文。默认关闭，已有服务不变。迁移 `20261214_000054`。
- 智能体按服务勾选 MCP 工具（[#151](https://github.com/opendata-lab/opendataagent/issues/151)，[#200](https://github.com/opendata-lab/opendataagent/pull/200)）：智能体配置页在每个绑定的 MCP 服务下列出工具（名称、说明、只读/写入/破坏性标签）。默认「全部（含未来新增）」；切到「仅选中」后，只有勾选的工具交给模型，未勾选的工具模型看不到，服务以后新增的工具也不会自动加入。正在等待审批的任务按它开始时的选择执行。管理台「MCP 检测」结果新增工具说明。新增迁移 `20261213_000052`（`da_agent_profile` 只加一列），升级前先运行 `scripts/backup-db.sh`。
- 对话组件与运行时新增自动压缩进行中提示：长会话触发上下文压缩期间，运行中状态行显示「正在压缩会话…」，压缩完成、恢复输出或运行结束后自动清除。运行时新增 `context.compaction_started` 与 `context.compaction_completed` 中性事件并同步事件契约（见[设计](docs/design/2026-12-09-context-compaction-small-window-design.md)）。
- 知识修改历史：生效知识每次变化（新建、编辑、通过更新提案、停用/启用、恢复）都保存完整版本，知识抽屉底部「修改历史」可查看任一版本并恢复；升级前已有的知识在第一次变化时先保存原内容。新增迁移 `20261210_000051`（只新增一张表）。
- 知识总结提质（[#124](https://github.com/opendata-lab/opendataagent/pull/124)，见[设计](docs/design/2026-12-09-knowledge-digest-design.md)）：
  - **总结输入**：总结读取完成和报错的任务，以及当天收到点赞或点踩的早先任务。保留失败调用与修复它的那次调用的对应关系，同一工具、同一脚本的重试才标为修复。同时带上已有知识的快照，避免重复。
  - **知识类型与提案**：知识分为 6 类，即操作方法、排障经验、事实、业务口径、踩坑、偏好约定。每条都写明验证来源（用户确认、工具实测或权威文档）。总结结果是新增、更新、停用三种提案，全部进待审核，不会自动生效。
  - **审核页**：显示提案类型；更新类提案与当前生效的条目并排对照，按钮为「通过并更新」「通过并停用目标」。业务域和业务对象可以修改。
  - **加载**：会话开始时，知识目录按「业务域 → 业务对象」分组注入，表名和服务名只作为锚点。目录放不下的条目由 agent 按需读取全文。
  - **手动总结**：在知识页按日期或按会话 ID 触发，管理员也可以在会话菜单里点「总结这段会话」。不依赖每日定时开关，同一天可以重复总结。
  - **导出评估**：在知识页选择日期范围，导出每次总结的原始提案、最终内容和审核结论。
  - 新增迁移 `20261209_000050`，只增加可空或带默认值的列。升级前先运行 `scripts/backup-db.sh`。
- 每次 HTTP MCP 调用新增请求头 `X-Agent-User-Name`：会话所有者的账号名（widget 会话即宿主传入的用户名），与 `X-Agent-Id` 一样由后端填写并覆盖 MCP 记录里的同名配置，下游 MCP 可据此识别操作人。
- Widget 面板宽度配置：`data-panel-width`（悬浮面板初始宽度）和 `data-dock-width`（固定面板宽度，`panel-layout` 事件的预留宽度随之变化），像素整数，最小 360。见[设计](docs/design/2026-11-12-widget-panel-width-design.md)。

### Changed

- 远程 MCP 的 `ask` 和 `get_run` 在服务端最多等 25 秒（原来 `ask` 等 900 秒），低于常见客户端 30 秒的单次调用超时；未完成时返回 `status: "in_progress"`、`run_id` 和 `retry_after_ms`，调用方再调 `get_run` 继续等待（[#221](https://github.com/opendata-lab/opendataagent/issues/221)，[#223](https://github.com/opendata-lab/opendataagent/pull/223)）。
- HTTP MCP 调用不再发送 `X-Agent-User-Id`（[#222](https://github.com/opendata-lab/opendataagent/pull/222)）。OpenDataWorks 2.1.0 之后的版本按 `X-Agent-User-Name` 识别用户，并以该用户的空间角色执行查询；MCP 记录里管理员自己配置的 `X-Agent-User-Id` 头不再被删掉。
- 智能体配置页的 MCP 工具选择（[#219](https://github.com/opendata-lab/opendataagent/pull/219)）：「全部」模式收起为一行摘要；工具超过 8 个时出现搜索框；全选、清空、只选只读作用于当前筛选结果；工具按破坏性、只读、写入分组并显示数量；说明只显示一行，悬停或点击看全文。
- MCP 改由 Pi 1.10 自带的 MCP 扩展运行（[#213](https://github.com/opendata-lab/opendataagent/pull/213)）：连接、工具发现与分页、命名（`mcp__<服务>__<工具>`）、列表变更、重连和工具搜索都交给 Pi，DataAgent 只保留一个扩展处理审批、续执行、超时（读 300 秒 / 写 60 秒，且不超过剩余运行时间）和大结果落盘；运行时代码减少约 165 行。HTTP MCP 只发送配置的请求头（关闭 Pi 的 OAuth）；每个 Pi 进程使用独立临时目录，结束即删除。工具重名时的后缀可能与之前不同（审批按原始工具名匹配，不受影响）。
- 对话组件（[#211](https://github.com/opendata-lab/opendataagent/pull/211)）：回答还没有内容时，状态行依次显示「正在准备环境…」「正在连接工具…」「正在思考…」；失败的工具步骤自动展开；折叠行显示步数，如「已工作 2 分 10 秒 · 6 步」。主站与 Widget 一致。
- 图表技能规则精简（[#210](https://github.com/opendata-lab/opendataagent/pull/210)）：去掉会诱导模型把 `chart_spec` JSON 贴进回答的说明，几条「不要自己画图」合并为一条；折叠视图只把成功的图表提到结论下方，失败后重试成功时不再并排显示错误卡片。
- 会话文件面板只显示产物（[#205](https://github.com/opendata-lab/opendataagent/pull/205)）：主聊天页右侧「文件」只列出 `output/`、`uploads/` 和助手回答里链接到的文件，临时脚本和中间文件不再显示。CSV、Excel（`.xlsx`，按 sheet 分页）以表格预览，Markdown 渲染显示并可切换源码，最多显示前 200 行；主聊天页与消息文件卡片（含 Widget）共用同一个预览组件。SQL 导出卡片可链接工作区内任意路径的文件。
- 运行时 Pi 由 1.4.0 升级到 1.10.0（[#203](https://github.com/opendata-lab/opendataagent/pull/203)），带上上游修复：`tool_search` 支持中文等非 ASCII 检索、stdio MCP 子进程退出清理等；工具参数校验改用 pi-schema，会自动纠正数字字符串、单值数组等常见格式问题。
- 失败、超时、输出截断或手动停止的一轮也保存会话记录，下一轮助手能看到上一轮做到哪里；运行超时时先通知运行时停止并收集记录，再按原错误码结束（[#167](https://github.com/opendata-lab/opendataagent/issues/167)，[#197](https://github.com/opendata-lab/opendataagent/pull/197)）。
- Skill 包导入、导出都忽略 `__MACOSX`、`.DS_Store`、`__pycache__`、`.git`、`*.pyc` 等文件，导入改到后台线程执行，不再阻塞其他会话（[#152](https://github.com/opendata-lab/opendataagent/issues/152)，[#196](https://github.com/opendata-lab/opendataagent/pull/196)）。
- 评测：去掉标准答案 SQL（`reference_query`），改为评判查询方法与结果一致性；评测集新增固定数字题。含 `reference_query` 的数据集会被拒绝并提示迁移；评测时间按 `DATAAGENT_TIMEZONE` 计算（[#160](https://github.com/opendata-lab/opendataagent/issues/160)，[#198](https://github.com/opendata-lab/opendataagent/pull/198)，[#192](https://github.com/opendata-lab/opendataagent/pull/192)）。
- 智能体预览对话支持切换权限模式，与正式对话共用同一组选项（[#186](https://github.com/opendata-lab/opendataagent/pull/186)）。
- MCP 工具命名与展示：Pi 运行时按 Pi 1.4.0 规则（`createMcpToolName`）将 MCP 工具以 `mcp__<服务名称>__<工具名>` 注册给模型，避免跨服务及与内置工具重名，调用服务端与审批/续执行仍按服务标识与原始工具名匹配，续执行参数同样先脱敏再发出；对话中的 MCP 工具行标题显示为「MCP · 服务 / 工具（或标题）」，审批卡片同时显示服务名与工具名；通用工具（含 MCP）展开面板在输出前显示已脱敏的格式化 JSON 参数（12 行预览可展开、支持复制完整 JSON）。**一次性升级影响**：升级前会话里「本会话内不再询问」的 MCP 批准记录会失效一次；升级时正在等待批准的 MCP 调用批准后无法续执行，需要重新发送。
- 模型配置页：新增模型及编辑未配置上下文窗口的模型时，默认上下文窗口由 1,000,000 调整为 128000，输入框下限设为 65536（64k）并附压缩点说明（见[设计](docs/design/2026-12-09-context-compaction-small-window-design.md)）。
- 发版：npm 包 `@opendataagent/agent-conversation` 与应用使用同一版本号，自 0.5.1 起由同一个 `v<版本>` tag 发布，不再使用 `sdk-v*` tag；版本不一致时 npm 发布失败。
- 对话组件：回答正常完成后，执行过程（思考、工具调用、中间输出）折叠为一行「已工作 X 分 Y 秒」，只显示结论；点开显示原来的完整过程。运行中、失败或停止的回答不折叠；工具生成的图表在折叠时仍显示在结论下方（结论里已有图时不重复）。主站与 Widget 一致。
- 对话组件输入框改版：左侧为上传（+）和权限模式，右侧为模型、上下文容量环和发送；权限模式与模型改用同一种自定义弹出列表（不再使用浏览器原生下拉），收起时显示图标加文字，展开时每项附说明。主站与 Widget 一致。
- 新增上下文容量环：显示当前会话最近一次模型调用的上下文大小占模型上下文窗口的比例，悬停或点击展开卡片，显示已用、剩余及自动压缩点（窗口减 16k）。后端 `usage` 新增 `context_tokens`（最近一次调用的输入加缓存，不累加），`/runtime-config` 每个 provider 新增 `context_windows`，并新增 `default_context_window`（未配置窗口时 Pi 使用的值，即 `DATAAGENT_CONTEXT_MAX_CONTEXT_TOKENS`）。
- 图表技能：系列上限由固定 3 个改为 12 个，超出时报错而不是静默丢弃第 4 个及以后的数值列；新增 `--value-fields`（选择系列）和 `--series-field`（长表按维度拆分系列）。前端图表调色板扩到 12 色，系列超过 3 个时图例移到底部并可滚动，缺失值显示为断点而不是 0。见[设计](docs/design/2026-12-07-chart-series-limit-design.md)。
- 对话组件：批准计划卡片后，权限模式选择器切换到 `acceptEdits`（与 DataAgent 批准计划后的会话模式一致），宿主未提供该选项时保持不变；刷新会话配置对象不再把已采用的模式冲回旧值。
- 对话组件：失败或中断后的“重试”改为发送“继续”且不带附件，由 Agent 接着原运行继续，不再重复发送原请求。
- Widget 对话区统一复用 `@opendataagent/agent-conversation`（Widget 内以私有标签 `<dataagent-widget-conversation>` 注册，避免与宿主页面预注册的 `<dataagent-conversation>` 冲突）与主站 `createNl2SqlTransport`，保持既有脚本地址、`data-*` 属性、`window.DataAgentWidget` API、事件与 `style.css` 接入契约不变；Widget 同步获得附件上传、运行中消息排队与「立即」发送、编辑排队消息还原附件、思考区/Markdown/附件/工具导出统一带鉴权下载以及全量分页历史恢复能力。见[设计](docs/design/2026-12-08-widget-conversation-unification-design.md)。

### Fixed

- 定时任务后端（[#209](https://github.com/opendata-lab/opendataagent/pull/209)）：两个列表接口始终返回空列表；运行停在卡片或续执行后运行记录一直显示运行中；更新时权限检查顺序错误；空名称或空消息在创建时未拒绝；持续失败的定时任务可能每次扫描都重复触发（现在先推进下次运行时间）。
- 非交互运行（远程 MCP、知识总结）不再继承会话已记住的「本会话不再询问」工具批准，知识总结任务改为以非交互模式提交；每日知识总结防重改为 `da_agent_topic.daily_digest_key` 按 `(agent_id, day)` 的唯一索引，助手改名或并发调度不会重复发起，提交失败时自动清理空会话以便同日重试（[#142](https://github.com/opendata-lab/opendataagent/issues/142)）。新增迁移 `20261215_000055`（仅新增一可空列及唯一索引）。
- 图表：工具输出带 stderr 警告时仍正常渲染图表；切换会话后迟到的计划批准不再改动当前权限模式（[#191](https://github.com/opendata-lab/opendataagent/pull/191)）。
- 计划模式说明不再写「只读」；已完成的空深度思考块不再显示（[#190](https://github.com/opendata-lab/opendataagent/pull/190)）。
- 沙箱结果文件写入失败时不再报告已保存；`grep` 工具按 `limit` 截断总行数（[#192](https://github.com/opendata-lab/opendataagent/pull/192)，[#193](https://github.com/opendata-lab/opendataagent/pull/193)）。
- 智能体预览提交不再携带已删除的调试参数（[#184](https://github.com/opendata-lab/opendataagent/pull/184)）。
- Widget 窄容器内联模式下历史侧栏可以收起（[#182](https://github.com/opendata-lab/opendataagent/pull/182)）。
- 知识总结：整批候选被丢弃的三种情况也会记日志——模型没写候选文件（`experience.digest.no_candidates_file`）、文件既不是数组也不是带 `candidates` 的对象（`experience.digest.unexpected_shape`，附顶层字段名）、候选超过 10 条只保留前 10 条（`experience.digest.over_limit`）。
- 知识目录：业务域和业务对象为可选字段，未填写的知识（包括 0.6.0 之前的全部存量知识）直接列在目录开头，不再归到「未分类」分组；知识全文中也不再写「业务域：未分类」。（[#126](https://github.com/opendata-lab/opendataagent/pull/126)）
- 知识总结：模型没填业务域、业务对象或 `claim_key` 的候选不再被丢弃，照常进入待审核（这三项都缺时不参与去重）；候选因任何原因被跳过时都会记日志并写明原因。（[#128](https://github.com/opendata-lab/opendataagent/pull/128)）
- 窄宽度下输入框底栏保持一行：左右两组不再折行，选择器先省略文字；底栏宽度不足 320px 时权限模式只显示盾牌图标（颜色区分模式，悬停看全称）。权限模式收起时显示短名（Accept / Plan / Bypass），列表里仍是全称和说明。修复 0.5.0 中 Widget 选择「Bypass permissions」后「+」与权限模式折成两行的问题。对话组件包与应用同版本发布（0.5.1）。
- 会话附件上传保留文件名中的中文等 Unicode 字符、空格与括号，不再将中文文件名清洗丢失为扩展名（如 `上传 样例.csv` 变成 `csv`），同时保持路径穿越、禁用后缀与字节长度上限校验。
- OAuth 登录因登录名（如含中文的 `preferred_username`）不符合规则被拒绝时记录错误日志，不再静默跳转。
- 含图表的历史会话改为按视口懒初始化并释放远离视口的 ECharts 画布（重新进入时关闭动画并恢复图例与柱折切换状态），去除多余的 resize，柱状图超过 40 个类目改由 ECharts 自动抽稀标签；Widget 去掉消息列表深度监听并复用带缓存的 `MarkdownText`，缓解长会话卡顿与内存增长。见[设计](docs/design/2026-12-07-chart-render-performance-design.md)。
- 图表技能：`--input` 传裸行数组时报“输入中缺少 rows”，现按 SKILL.md 约定接受。
- 前端 nginx 对入口页 `index.html` 返回 `Cache-Control: no-cache`，升级后浏览器不再继续使用缓存的旧页面（带 hash 的静态资源仍长期缓存）。
- 智能体配置页的折叠分组（可见范围、预设问题、沙箱工具、高级设置）展开后箭头转为朝下。
- 宽屏（≥1280px）下打开或关闭会话文件面板时，左侧会话栏宽度保持 300px 不再跳变。
- Widget 在 SSE 流或工作区文件 `fetch` 请求返回 401 时同步切入登录提示并去重触发 `login:required`，与 Axios 请求行为一致。

### Removed

- 删除不再使用的上下文治理环境变量及运行时协议字段：`DATAAGENT_CONTEXT_PROTECT_TAIL_TURNS`、`DATAAGENT_CONTEXT_PRUNE_HIGH_WATERMARK_RATIO`、`DATAAGENT_CONTEXT_PRUNE_TARGET_RATIO`（对应 `governance_settings` 中的 `protect_tail_turns`、`prune_high_watermark_ratio`、`prune_target_ratio`）。设置文件忽略未知字段，已有配置不影响启动。
- 对话组件：移除独立的“计划”开关（`composerConfig.planMode`），计划模式改由权限模式选择器中的 `plan` 选项提供。

## [0.1.1] - 2026-11-11

补丁发布，支持沙箱网络模式配置。

### Added

- 沙箱网络模式配置 `DATAAGENT_SANDBOX_NETWORK_MODE`（支持 `bridge` 默认与 `host`）：当沙箱网络开启（`DATAAGENT_SANDBOX_NETWORK_ENABLED=true`）且处于特定内网/VPN/NAT 环境时，可配置为 `host` 直接共享宿主机网络栈，解决数据库连接与 `pip install` 无法触达外部网络的问题；断网模式（`false`）下严格保持 `--network=none` 隔离。
- `deploy/docker-compose.yml` 显式声明 `DATAAGENT_SANDBOX_NETWORK_ENABLED` 与 `DATAAGENT_SANDBOX_NETWORK_MODE`。

## [0.1.0] - 2026-11-10

首个独立发布版本，配合 OpenDataWorks 1.6.0 使用。

### Added

- 从 OpenDataWorks 迁入 DataAgent，作为独立仓库维护：后端、前端、Pi 运行时、契约、通用 Skill 与评测器。
- 独立 Docker Compose 部署（项目名 `opendataagent`）、启停与日志脚本、离线部署包 `oda-deployment-*.tar.xz`。
- 镜像统一为 `oda-frontend`、`oda-backend`、`oda-sandbox`、`oda-evals-*`。
- Pi 运行时：每个执行段独立 Pi 进程，工具在按需启动的一次性沙箱容器中执行，只挂当前会话工作区、不含凭据。
- 沙箱网络开关 `DATAAGENT_SANDBOX_NETWORK_ENABLED`（默认关闭）与会话级 `pip install`；启动日志与每次启动沙箱时记录实际生效的网络模式。
- 从 OpenDataWorks 内置部署迁移的脚本 `scripts/migrate-from-opendataworks.sh`（随发布包提供），见[部署指南](deploy/README.md)。
- Widget 后台任务提醒：其他会话完成或需要处理时显示提示、历史列表标签；面板最小化时启动按钮显示红点与提示气泡，点击直达该会话。
- CI：后端、Pi 运行时与前端测试；main 推送刷新 `latest` 离线包，`v*` tag 创建正式 Release。

### Changed

- 不再内置任何数据平台；外部系统只通过智能体显式绑定的 MCP 访问。每次 MCP 调用附加 `X-Agent-User-Id`／`X-Agent-Id` 标识，是否据此授权由 MCP 决定（OpenDataWorks 只按服务账号 Token 授权，这两个头仅记审计）。
- 只保留 Pi 运行时（`pi_agent_core`），Claude Agent SDK 路径与 `DATAAGENT_SANDBOX_MODE` 已删除；所有任务使用同一执行预算（`agent_timeout_seconds`），删除 `execution_mode`。
- 数据库连接只来自环境变量：`da_agent_settings` 不再保存或覆盖 MySQL 连接，并删除无用列（迁移 `20261106_000033`）。
- 智能体设置中的「数据与权限」改为「可见范围」。
- 运行时失败码规范化：只保留已知错误码，其余为 `PI_EXECUTION_ERROR`；`CELL_LOSS` 区分内存不足、被系统强制终止与异常中断，并给出可读提示。

### Removed

- 未被调用的孤儿工作区清理函数（会误删运行时目录下的非话题目录）。

### Fixed

- 沙箱单命令超时从容器就绪后开始计时。
- 达到轮次上限时任务正确失败；nginx 动态重新解析后端地址。
- Pi 发布包内包含 MCP 探测入口。
- Skill 导出按钮恢复；前端图标统一为 DataAgent 品牌图标。
