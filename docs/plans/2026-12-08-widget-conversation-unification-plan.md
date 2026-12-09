# Widget 对话组件统一实施计划

日期：2026-12-08。配套[设计](../design/2026-12-08-widget-conversation-unification-design.md)。实施由 Gemini 4 Neon 在其周额度 12-13 重置后进行（用户 2026-12-08 决定）。



## 0. 验证双层 Shadow DOM

- 从当前 Widget 产物采集悬浮、内嵌和程序化安装的浏览器基线。用临时验证页或最小测试夹具，在实际 `installWidget` 外层 Shadow DOM 中放一个 SDK 元素。以可控 transport 提供一条历史、一段增量流、一个文件链接以及一次 endpoint 切换。验证使用 `build:widget` 的实际 IIFE，覆盖单独加载及主站已注册 SDK 的同页加载。
- 逐项记录加载顺序和实际效果。检查两层 `shadowRoot`、元素注册前后 `.prop` 的传入、`empty` 与一个 Composer 插槽的分配和更新、`--dac-*` 和 `::part`、嵌套滚动、焦点链、IME、菜单外点、文件链接、`dataagent-*` 穿过两层后的 `detail` 和 retargeting。切换及关闭重开时检查实例、SSE 和草稿，销毁后检查清理。
- 涉及 `vite.widget.config.js`、`src/widget/entry.js`、临时验证夹具；若定位到组件问题，再改 `SDK/element.js` 或对应组件。记录浏览器版本、网络请求和截图。已有 `elementIntegration.spec.js:27–37,245–308` 从 `document.body` 挂载，真实双层验证是进入下一步的门槛。

## 1. 补共享组件的行为缺口

- 改 `packages/agent-conversation/src/ui/{ConversationRoot,Composer,MessageList,MessageItem,MessageActions,MessageAttachments,AttachmentPreview,MarkdownText,ThinkingBlock,LimitedText,ToolOutput}.vue` 和 `core/useConversation.js` 中实际需要的路径。补逻辑发送、复制、反馈的观察事件，统一带鉴权文件动作。保留普通外链和无 `readFile` 的文件访问。新增宿主观察接口同步改 SDK `README.md`、`types/index.d.ts`。
- 补队列编辑还原附件，并覆盖切换时旧的上传、权限保存及终态快照写回。检查旧运行的刷新与下一条队列发送相撞时，下一条的消息仍保留。改 `src/api/nl2sql.js` 的必要 `fetch` 401 路径，验证同一轮拒绝只切换一次登录门。改 `src/views/intelligence/nl2sqlTransport.js` 中实测需要调和的快照状态或错误映射，确保真实 busy 响应保留 SDK 读取的 HTTP 状态；当前 SDK 的 409 测试使用合成 `ConversationError`。
- 保持主站、管理审计和无 `readFile` 的 SDK 消费者回归。实现中用失败用例确定最小改动范围。

## 2. 接上 Widget 外壳

- 改 `src/widget/WidgetChat.vue` 和 `src/widget/styles.js`。使用 `useTopicList.js`、当前 Widget API 客户端、惰性 resolver 与共享 transport。接回登录、历史与通知、全屏当前话题、预填、对外待发、取消、公开事件和统计。保留后台提醒及首次打开才加载的生命周期。
- 把既有 `demo` 脚本回复改为 Widget 本地内存 transport，覆盖虚拟话题、流式记录、停止与 `message` 事件。用同一个元素显示真实和 demo 对话。只有既有 `agentId === 'demo'` 的配置加载失败路径会启用模拟 transport，登录拒绝优先进入登录门。
- 在回归通过后移除 `WidgetChat.vue` 的旧消息 DOM、composer、滚动监听和对应 CSS。搜索生产调用点后清理仅为旧路径服务的 `useNl2SqlChat.js` 和关联测试，保留覆盖的用户行为。涉及 `src/widget/entry.js` 的改动限于注册、构建与经测试确认的桥接问题。

## 3. 保留与增加自动化覆盖

| 测试位置 | 验收内容 |
| --- | --- |
| `src/widget/__tests__/WidgetChat.spec.js` | 保留登录、历史过滤、胶囊和未读、失败历史、创建时机、权限默认值与持久化、话题切换与续接、时间、复制反馈、带头下载、图表和等待卡。通过共享元素断言结果，保留必要的真实元素挂载集成测试。补延迟配置、重复信号、迟到创建／上传、终态去重、队列与宿主待发同场。 |
| `src/widget/__tests__/entry.spec.js` | 保留自动／程序化安装、尺寸、全屏、Ask、销毁、首次打开预填及发送。补两个实例的草稿、事件与身份隔离，检查收起重开／切换停靠复用元素。以接受事件、transport 调用或内层实际消息确认发送，避免把只写进 textarea 当成已发送。 |
| `src/widget/__tests__/{DataAgentWidget,useWidgetGeometry,config,tracking}.spec.js` | 保留布局、拖拽缩放、登录控制、属性、身份头与批量埋点断言。补 typed／suggestion／outbound 的发送次数、长度、provider/model 和话题归属。 |
| SDK 的 `elementIntegration`、`useEndpoint`、`useConversation`、`messageQueue`、`fileLinks`、`attachments`、`attachmentPreview`、`messageActions` | 保留已有协议断言；补逻辑发送观察事件、文件三入口、老消费者回退、附件编辑、快速终态及旧 endpoint 异步回调。用 `messageQueue.spec.js` 验证立即发送确实先取消并等待终态。 |
| `src/views/intelligence/__tests__/{nl2sqlTransport,NL2SqlChatV2}.spec.js` | 验证分页及恢复数据、EOF 与终态、相应的鉴权和错误形状，并保留主站直连、审计只读、深链和原有端点切换行为。 |

## 4. 验证成品与真实运行

先按 `.nvmrc` 执行 `nvm use`。跑 Widget 和 transport 定向用例、`npm run test:sdk`、`npm run test:sdk-types`，再跑 `npm test` 和 `npm run build`、`npm run build:widget`、`npm run build:sdk`。浏览器回归脚本放入版本控制，直接测试 `dist/widget` 产物。三种接入形态采用仓库的 `floating.html`、`inline.html`、`api-demo.html`，另在悬浮实例验证左停靠、右停靠和切回悬浮。程序化接入含同页多实例。`examples/widget/README.md:462–477`、`docs/handbook/widget.md:234–260`

| 浏览器场景 | 验收 |
| --- | --- |
| 宿主和登录 | 三种入口使用既有 URL、属性和控制器。覆盖先预填、关闭时 API 发消息、全屏上下文、布局占位、缺用户和服务端 401、收起重开、销毁重装。用已授权站点和测试用户检查实际请求头。 |
| 历史、实时流、切换 | 从空话题首次发送，核对 `task_id`、流式记录、最终保存及再次打开恢复。跨页旧记录、正在运行时离开／返回、快速 A→B→A、删除和新建。切换只断开旧订阅，回到旧话题按游标续接，显式取消另查请求。 |
| 等待卡和错误 | 回答问题，允许或拒绝并带备注，验证可记住的权限、Plan 同意后的模式与历史禁用；模拟提交失败后可重试。检查会话外等待／完成提醒、状态点及未读清除。 |
| 附件、图表和链接 | 空会话首次上传、快切期间上传、附件随消息或队列发送。用有空格和中文的文件名检查生成附件、Markdown、思考区及工具导出下载的内容和请求头，验证外链和 HTML 沙箱预览。检查工具图表与结论图表、缩放和滚动、长历史画布释放及还原。 |
| 共享队列 | 运行和等待卡期间排队，核对正常 FIFO、失败后暂停、编辑带附件和删除。对非队首点「立即」，核对取消请求、终态及选中项发出顺序，其他项继续保留。检查面板收起与话题切换时的归属，以及宿主发消息不会造成双提交。 |
| 兼容性 | 主站同页注册、多实例、窄悬浮及停靠面板的键盘焦点、提示与菜单。运行无后端 `demo` 和独立 Ask 演示。用主站对照同一条历史和运行，确认共享行为一致。 |

实际联调按仓库冒烟方法启动本地 MySQL、Redis、Backend、编译后的 Pi 和前端，使用测试站点、真实 provider 和有效智能体，从实际 Widget 提交「最近 30 天工作流发布次数趋势」或同等可复现的数据问题。记录 `deliver-message` 接受、任务接单、SSE、持久化回答、历史恢复及取消。等待卡、上传和排队至少由可重复的浏览器夹具覆盖，并用本地运行环境核验对应真实接口。记录实际 MySQL/schema、Redis、Python、provider 使用情况和场景结果；若环境阻断，明确列出未验证的真实链路，并在 `docs/TODO.md` 登记。

## 5. 文档、部署与回退

- 同一 PR 更新 `docs/design/2026-11-19-message-queue-design.md:9` 一行，把历史现状改为「当时 DataAgent 主站和 OntoFoundry 建模页使用该组件，Widget 仍有自己的输入区，本设计将 Widget 列入目标范围」。
- 在 `docs/TODO.md` 的「对话界面改造」下链接本设计和计划，完成后记录 Widget 统一的验收结果，保留「已工作 X 分 Y 秒」待办。Widget 手册同步补实际交互变化，包括上传、队列和「立即」。
- 发布前核对产物体积、`style.css` 和 `/widget/` 反代。通过单个前端版本部署，bundle 和样式一起替换，以原 URL 验证宿主可加载。回退时恢复上一前端版本的配套 bundle 和样式并按现有缓存机制刷新，服务端和数据库无需回退。组件内存中的草稿与队列随页面刷新丢失。
