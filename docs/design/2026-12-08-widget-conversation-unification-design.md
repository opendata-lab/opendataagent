# Widget 对话组件统一设计

日期：2026-12-08。状态：已实施。来源：用户 2026-12-08 决定统一 Widget 与主站对话组件。初稿由 Codex 只读核对代码后起草，Claude 抽查依据。关联计划：[2026-12-08-widget-conversation-unification-plan.md](../plans/2026-12-08-widget-conversation-unification-plan.md)。


## 现状

- 主站在启动时注册 `<dataagent-conversation>`，对话页通过 `endpoint` 传入当前话题，通过 camelCase 的 `.prop` 绑定传入 `transportFactory`、`endpointResolver` 和 `composerConfig`，通过 `empty` 插槽提供欢迎文案，并监听 `dataagent-*` 事件。`fileUrl` 由 transport 提供，`agentConversationTransport` 由元素内部 `provide` 给 Composer 和工具面板。`src/main.js:6–13`、`src/views/intelligence/NL2SqlChatV2.vue:216–246,1025–1097`、`packages/agent-conversation/src/ui/ConversationRoot.vue:191–207`
- Widget 由 `entry.js` 在外层开放 Shadow DOM 中挂载 Vue 应用。`DataAgentWidget.vue` 管理启动器、面板和几何，`WidgetChat.vue` 共 1442 行，自己渲染消息区和输入区，自己连接 `useNl2SqlChat`，单独复用包内的 Markdown、工具输出和交互卡片。面板初次打开后保持挂载，关闭面板仍可接收运行结果。`src/widget/entry.js:602–666`、`src/widget/DataAgentWidget.vue:54,102–117,201–203`、`src/widget/WidgetChat.vue:98–394,398–415,515–544`
- OpenDataWorks 的原计划 T5 已交付 transport，记录了外壳迁移的功能对等和浏览器回归成本，T11-C 专门列出 Widget 的迁移和三形态验收。当前 DataAgent 主站已完成接入，Widget 仍是独立链路。`opendataworks/docs/plans/2026-09-21-agent-conversation-sdk-plan.md:206–236,497–513`

## 问题

两处分别维护单会话生命周期、消息渲染、输入和交互。主站已在 `ConversationRoot.vue` 中接入队列，Widget 运行中只提供取消，新的输入无法排队。后续「回答完成后折叠过程区，显示已工作 X 分 Y 秒」需要同时覆盖主站和 Widget，统一后可在包内实现一次。`src/widget/WidgetChat.vue:311–335,938–958`、`packages/agent-conversation/src/ui/ConversationRoot.vue:251–353`、`docs/TODO.md:203–214`

## 范围

Widget 的会话区改用同一个元素、同一个 DataAgent transport。宿主继续负责登录、历史与通知、浮动和内嵌布局、站点身份、公开 API、宿主事件和埋点。欢迎文案使用 `empty` 插槽，推荐问题使用 `composerConfig.suggestions`。范围限于前端和相关文档，过程区折叠、历史按需分页和服务端协议改动另行跟踪。

下表前端路径以 `dataagent-frontend/` 为根。`W` 指 `src/widget/WidgetChat.vue`，`SDK` 指 `packages/agent-conversation/src/`，`Transport` 指 `src/views/intelligence/nl2sqlTransport.js`。

## 功能差距

| Widget 功能 | 迁移归属与差距 | 代码依据 |
| --- | --- | --- |
| 脚本安装、程序化安装、多实例、启动器、拖拽缩放、左／右停靠、内嵌、全屏 URL／回调 | **外壳**。沿用现有控制器、尺寸持久化、布局占位事件和全屏上下文。换布局时同一个元素继续运行。 | `src/widget/entry.js:568–670,673–831`、`src/widget/DataAgentWidget.vue:146–253` |
| 登录提示、跳转或刷新、站点身份、运行接口鉴权 | **外壳和应用 API 客户端**。沿用 `apiBaseUrl`、`onUnauthorized` 和现有上下文头。Axios 已回调 401，SSE、文件 Blob 的 `fetch` 分支目前直接抛错，需显式接到同一个 401 入口。 | `W:88–94,430–444`、`src/widget/config.js:46–90`、`src/api/nl2sql.js:94–133,192–203,234–247` |
| 历史列表、筛选、时间、状态点、新建、选择、程序化删除 | **外壳**。直接用 `useTopicList`，继续按当前智能体取列表。新建先回空白，删除当前话题后选剩余第一条或回空白。列表仍通过宿主操作。 | `W:10–55,517–540,808–821,1229–1270`、`src/views/intelligence/useTopicList.js:17–85`、`src/views/intelligence/useNl2SqlChat.js:490–518` |
| 后台任务轮询、提醒胶囊、启动器未读与工作计数 | **外壳**。沿用 3 秒刷新及已读规则，使用 SDK 的运行状态更新当前条目。面板关闭后继续收流，切换话题后靠列表刷新发现旧话题状态。 | `W:57–86,747–806,1110–1219,1237–1255`、`src/widget/DataAgentWidget.vue:54,201–203,267–275` |
| 欢迎语、助手名、前三条预设问题、默认问题、无可用模型提示 | **外壳提供内容，元素渲染**。名称和配置提示投影到 `empty`，使用 SDK 的推荐按钮。推荐来源需进入埋点。 | `W:278–300,446–456,1273–1289`、`SDK/ui/ConversationRoot.vue:18,28–39,104–112` |
| 历史正文、实时流、恢复、滚动与取消 | **元素和共享 transport**。Widget 旧路径只取首批 500 条，transport 按页取全并以 `resumeAfterSeq` 续流。切换中止本地订阅，显式停止才调用取消接口。需验证消息快照与任务状态短暂不同步的恢复场景。 | `W:98–109,1036–1076`、`src/views/intelligence/useNl2SqlChat.js:130–153,334–385,469–518`、`Transport:5–38,72–87,112–114,141–183`、`SDK/core/useConversation.js:198–234,250–323` |
| 用户气泡、思考、工具输出、Markdown、行内／工具图表、等待提示和失败卡 | **元素**。复用 `MessageItem`、`ThinkingBlock`、`ToolOutput`、`MarkdownText`、`ChartSpecView` 和共享重试。SQL 卡片从元素注入的 transport 取能力，当前直连适配器没有 `executeSql`。Widget 的配置及历史加载等非消息错误仍需可见提示。 | `W:109–217,541–544,663–684`、`SDK/ui/MessageItem.vue:8–113`、`SDK/ui/components/SqlCodePanel.vue:87–96`、`Transport:67–229` |
| 问答、权限允许／拒绝、备注、会话内记住、Plan 审批 | **元素和共享 transport**。元素处理提交、失败提示和审批后模式更新。验收当前等待卡仍可操作、已处理历史卡不可重复提交，以及卡片和工具行没有重复。 | `W:164–176,687–723`、`SDK/ui/ConversationRoot.vue:164–189`、`SDK/core/useConversation.js:430–459`、`Transport:116–124` |
| 消息时间、复制、点赞／点踩及撤销 | **元素渲染，补观察事件**。共享时间、复制反馈和持久化已具备。Widget 现有 `message:copied`、`message:feedback` 及错误回调需桥接。悬停和键盘聚焦可操作性纳入回归。 | `W:113–127,234–270,725–742,1362–1377`、`SDK/core/useMessageActions.js:51–85`、`SDK/ui/MessageActions.vue:1–62,83–105`、`SDK/core/useConversation.js:471–490` |
| 工作区文件链接、生成附件、工具导出 | **元素补齐带鉴权的下载**。Widget 旧链路经 Blob 下载，SDK 附件预览已调用 `readFile`，Markdown、工具导出和附件快捷下载仍可能走裸 `href`。思考区原来会解析工作区链接，共享 `ThinkingBlock` 中的 `LimitedText` 目前只有 Markdown 解析。 | `W:153–155,218–232,612–648`、`SDK/ui/MarkdownText.vue:18–30`、`SDK/ui/ThinkingBlock.vue:27–29`、`SDK/ui/LimitedText.vue:31–37`、`SDK/ui/ToolOutput.vue:114–121`、`SDK/ui/MessageAttachments.vue:29–55`、`SDK/ui/AttachmentPreview.vue:60–95` |
| 输入、自动增高、Enter／Shift+Enter／IME、`/` 命令、模型和权限模式 | **元素**。外壳加载运行配置和命令列表并在运行结束后更新命令。Composer 持有唯一的 provider、model 和当前选择，既有话题模式通过配置恢复。旧的下拉外观改用共享控件，保留运行中可切权限、不可切模型的行为。 | `W:302–389,453–503,555–564,582–601,978–1034`、`SDK/ui/Composer.vue:42–75,107–137,233–304,358–435` |
| 上传附件、上传后首次发送、预览 | **元素和共享 transport**。Widget 旧输入区没有上传控件。启用 SDK 已有上传入口，首个上传按需建话题，文件引用绑定该 endpoint。已有预览能力可复用，HTML 继续使用空 `sandbox`。需覆盖异步上传完成时用户已换话题的情况。 | `W:302–389`、`SDK/ui/Composer.vue:306–348`、`SDK/ui/AttachmentPreview.vue:12–28`、`Transport:198–223` |
| 队列、停止、立即发送及编辑／删除 | **元素**。复用内存队列，成功后依次发送，失败或手动取消后暂停。「立即」等上个运行到终态后发送选中项。当前 `editQueued` 只放回文本，需补回附件引用，避免附件随编辑丢失。 | `SDK/ui/ConversationRoot.vue:251–353`、`SDK/ui/QueuePanel.vue:2–20` |
| `open({ draft })`、公开 `sendMessage(text)`、`cancel()`、发送事件和埋点 | **外壳适配，元素补发送观察点**。保留预填并聚焦，以及未就绪或忙碌时的一条待发消息。UI 排队使用共享 Composer。`run-change` 也可由历史恢复触发，不能单凭它判断某条消息刚发送。 | `src/widget/entry.js:97–107,673–709,732–735`、`W:548–564,938–975,1078–1108,1221–1227`、`SDK/core/useConversation.js:165–180,206–233,351–385` |
| Backend 不可达时的 `demo` 对话、独立 Ask 弹窗 | **Widget 适配和外壳**。内建 `demo` 的模拟消息通过内存 transport 进入元素，脚本样例仍可演示。`ask()`／`openAskModal()` 指向 `entry.js` 的独立静态演示路径，继续由入口处理。 | `W:823–935`、`src/widget/entry.js:422–555,710–730`、`examples/widget/README.md:462–477` |

## 方案

1. **挂载和构建。** Widget 入口在 `createApp` 前以 Widget 私有标签 `<dataagent-widget-conversation>`（`defineAgentConversation('dataagent-widget-conversation')`）注册内置元素，避免复用或冲突于宿主页面预注册的旧版 `<dataagent-conversation>`；Widget Vite 配置按主站方式把 SDK SFC 编为 custom-element 样式，并通过 `tag.startsWith('dataagent-')` 将该标签作为原生自定义元素处理。`WidgetChat.vue` 在登录门内只挂一个 `<dataagent-widget-conversation>`，绑定 `:endpoint="topicId"` 和 `:transportFactory.prop`、`:endpointResolver.prop`、`:composerConfig.prop`。工厂在实例生命周期内保持稳定。欢迎语使用 `slot="empty"`，对话控件使用包内实现。首个 spike 验证脚本和主站同页时的全局标签注册，以及独立 IIFE 获得完整样式。`vite.widget.config.js:5–29`、`vite.config.js:50–64`、`SDK/element.js:19–38,72–87`
2. **话题和恢复。** 外壳持有 `topicId` 与列表，把原始 `topic_id` 作为唯一切换信号。工厂用原有带 Widget 头的客户端调用 `createNl2SqlTransport(api, topicId, { getAgentId })`。空 endpoint 在第一次真实发送或上传时建话题，沿用 60 字标题规则与选中的权限模式。上传触发创建时也传当前 Composer 权限设置。创建中若用户已切换、点新建、退出登录或销毁实例，迟到响应不得重选旧话题，也不得把待发送内容发到新话题。端点切换沿用 SDK 的 generation，并保护在途上传及模式保存，归属按请求发出时的 endpoint 判断。`SDK/core/useEndpoint.js:23–61,77–115`、`SDK/ui/ConversationRoot.vue:135–154`、`SDK/ui/Composer.vue:291–348`
3. **真实 transport。** 历史和运行续接使用共享适配器的分页和 SSE，只有经任务状态确认的 EOF 才形成终态。用混合快照覆盖旧 Widget 的两条恢复规则：消息有活跃任务但话题状态滞后，以及话题仍显示活跃但对应消息已终结。若复现差异，在共享适配器调和同一 `task_id` 的状态及游标。普通完成路径中，后端协调器先写回答和附件，再 `finish_task`，据此先验收共享终态刷新能取到文件。SSE 仍请求 `/tasks/{task_id}/sdk-events/stream`。`src/views/intelligence/useNl2SqlChat.js:221–237,334–369`、`Transport:72–87,141–183`、`dataagent-backend/core/task_coordinator.py:281–295`、`dataagent-backend/api/routes.py:343–365,471–477`
4. **宿主事件和发送。** 监听元素本身的 `dataagent-ready`、`dataagent-run-change`、`dataagent-complete`、`dataagent-error`。外壳根据 `taskId` 和话题归属更新忙碌及列表，在真正观测到的运行结束时刷新列表和命令。恢复一个早已完成的话题不能制造新发送或完成通知。同一终态只处理一次。区分 SDK 的 `queued/running/waiting_input/waiting_permission` 和 Widget 列表现有的徽标口径，确保待处理、待授权提醒继续可达。
   - 在共享发送路径补最小观察事件，提供逻辑发送的开始、接受和提交结束，以及提交实际使用的 `content`、`settings`、来源和接受后的 `taskId`。保留现有 `beforeSend` 的准备／拒绝职责。按钮、推荐、重试、API 调用和队列消费由同一发送路径报告。开始用于 `message_send`，接受用于 `message:sent`，队列加入和 409 重试不重复计数。Widget 的 `input_source` 继续使用 `typed`、`suggestion`、`outbound`。
   - `open({ draft })` 在元素连接后用 `value` 与 `focus()` 消费一次，空 endpoint 无须等待历史加载的 `ready`。公开发送保留外壳的一条 pending，等待配置、元素和运行空闲后使用 `sendMessage()`；现有 UI 队列先取得自动发送机会，宿主 pending 等待，避免两边在同一终态并发提交。`cancel()` 转给当前运行。`message:done`、字符串 `error`、复制和反馈事件按现有触发条件适配，另外保留 `demo` 专有的 `message` 回调。`useNl2SqlChat.js` 的明确取消路径没有发 `message:done`，验收时断言这一区别。`W:938–975,1078–1108`、`src/views/intelligence/useNl2SqlChat.js:263–298,420–440,469–486`
5. **文件。** 在元素内复用 `readFile` 和 Blob 下载逻辑。带 `readFile` 的 transport 通过同一条路径处理 Markdown 工作区链接、思考区工作区链接、附件下载和工具导出。生成明确的工作区链接标记，在内层消息区拦截，保留 `fileUrl` 对无 `readFile` 的消费者提供地址的行为，也保留外部链接正常导航。读取捕获点击时的 transport，保留文件名及路径编码，通过现有客户端发送站点头，下载后释放 Blob URL。预览保持同一鉴权入口；切换后丢弃旧回调。`SDK/core/message.js:27–36,79–95`、`SDK/ui/AttachmentPreview.vue:60–102`、`Transport:126–128,214–223`
6. **样式和边界。** `styles.js` 留外层安装、面板、历史抽屉、提醒、登录和欢迎插槽样式。元素内部保留包的消息、Markdown、卡片、队列、输入及滚动样式。Widget 在元素宿主设置 `--dac-*` 变量，把项目色映射到共享主题设置，通过外层 Shadow DOM 中的 `.widget-conversation::part(...)`（挂载在 `<dataagent-widget-conversation>` 上）做必要的尺寸与间距调整。共享样式需在内层生效。给面板和元素设正确的 flex 收缩及 `min-height: 0`，让消息列表负责自己的滚动。文件拦截留在内层，SDK 事件使用现有 `bubbles/composed`，需要外点判断时用 `composedPath()`。宿主业务代码通过元素公开方法操作。`src/widget/styles.js:14–38,325–428,603–665`、`src/views/intelligence/conversationPresentation.css:1–16`、`SDK/ui/ConversationRoot.vue:122–133,420–438`、`SDK/ui/ModelPicker.vue:64–67`

## 接口变化

- 嵌入保持原有 `data-*`、程序化安装配置、`window.DataAgentWidget`、实例控制器和 `on()` 事件契约，包括 `panel-layout`、`fullscreen` 的载荷。`/widget/dataagent-widget.bundle.js` 及同目录 `style.css` 继续按原方式交付。Widget 内部使用私有自定义元素标签 `<dataagent-widget-conversation>`（`defineAgentConversation('dataagent-widget-conversation')`）挂载内置 SDK 副本，与宿主页面自行注册的 `<dataagent-conversation>` 互不干扰。`src/widget/config.js:46–83`、`src/widget/entry.js:20–41,666–876`、`vite.widget.config.js:15–29`、`docs/handbook/widget.md:234–304,345`
- SDK 中供宿主使用的新增观察事件同步更新 README 与类型声明。事件由 Widget 转成现有公开回调。指南示例列出 `ready` 和 `message`，当前入口未找到 `ready` 的发射，实际 `message` 发射位于内建 `demo` 路径。以现有可观察行为写回归，SDK 的 `dataagent-ready` 不自动改写这两个公开事件的语义。`docs/handbook/widget.md:284–304`、`W:927–929`、`src/widget/entry.js:652–663,834–876`

## 取舍

- 采用共享的消息与 Composer 外观。Widget 的品牌色、面板尺寸和欢迎内容仍由嵌入配置决定。
- 采用共享 transport 的全量分页。超过 500 条历史会加载更多数据，需用多图长会话测实际请求数、打开速度和滚动表现；最近页按需加载仍由 `docs/TODO.md` 跟踪。
- 队列跟随会话存于内存，普通收起保留，切换或刷新清空。保留原本的公开单条待发语义，站点无需改接入代码。
- 双层 Shadow DOM 的真实布局、焦点、投影和浏览器事件传播尚待验证。先通过成品 IIFE 验证这条路径，失败时定位到具体构建或元素缺口，再决定修复范围。
