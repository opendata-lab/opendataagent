# Proposal

## Why

对应 Issue #143（`opendata-lab/opendataagent#143`）。当前 `WidgetChat.vue` 中 `historyVisible = isInline || Boolean(props.state.historyOpen)` 使内联模式（`displayMode="inline"`）的历史侧栏始终渲染；当宿主容器宽度 `<= 600px`（例如 440px 嵌入栏）时，`styles.js` 的 `@container (max-width: 600px)` 会将侧栏切换为覆盖在对话区之上的浮层并显示遮罩，但点击遮罩调用的 `closeHistory()` 仅置空 `state.historyOpen`，无法关闭侧栏，选中会话后也无法收起，且内联模式隐藏了 `.odw-panel__header` 没有历史开关按钮，导致对话区一直被遮挡无法使用。

## What Changes

- 将内联模式在窄容器（容器宽度 `<= 600px`）下的历史侧栏改为可收起抽屉：初始默认收起，对话区完整可见，并提供显式的历史会话按钮用于按需展开/收起。
- 在窄容器内联模式下，展开历史侧栏浮层后，选中历史会话、点击新建会话或点击遮罩时立即收起侧栏与遮罩。
- 保持宽容器（容器宽度 `> 600px`）内联模式的历史侧栏常驻显示，且在容器宽度跨 600px 断点变化时自动同步状态，不产生回归。
- 保持悬浮面板（`displayMode="floating"` 及其停靠形态）的标题栏历史按钮与抽屉行为不变。
- 补充 `WidgetChat.spec.js` 单元测试与 440px 窄容器内联浏览器回归验证。

## 使用场景

1. **窄容器内联嵌入问答**：内网业务系统（如数据管理详情页侧栏、知识总结卡片）的 10–30 名管理员和分析师，每天多次在 `displayMode="inline"`、容器宽度 `<= 600px`（典型 440px）的嵌入容器内直接提问；单用户历史会话规模约 5–50 条。进入页面时历史侧栏默认收起、对话区可直接阅读和输入，界面提供历史按钮供按需展开。
2. **窄容器内联下切换或取消浏览历史会话**：上述分析师在窄容器内联 Widget 中每天数次点击历史按钮打开侧栏浮层（展示最多 50 条最近会话），点击某条会话切换对话，或点击遮罩返回当前对话。选中会话或点击遮罩后，侧栏浮层和遮罩立即收起，不继续遮挡对话区。
3. **宽容器内联嵌入工作台**：内网宽栏页面（容器宽度 `> 600px`，如 800px–1200px）的分析师和管理员，每天多次在同一视图中同时查看左侧历史会话列表与右侧对话区（最多 50 条会话）。侧栏保持常驻可见，无遮罩、无多余的窄容器历史按钮。
4. **悬浮面板模式正常使用**：内网宿主页面通过悬浮球呼出默认 `displayMode="floating"`（含左/右停靠）面板的分析师，每天多次通过顶部标题栏的历史按钮展开或收起历史抽屉，行为与改动前完全一致。

## 非目标

- 不改动悬浮/停靠面板（`displayMode="floating"`）的标题栏、几何缩放、停靠或抽屉交互逻辑。
- 不改动后端接口、会话分页拉取规则（保持 `page_size: 50`）或历史侧栏列表功能（不新增删除会话、批量操作或自定义宽度断点配置）。
- 不为窄容器内联模式引入完整的面板标题栏（标题、拖拽、布局切换、全屏、关闭按钮），仅提供打开/关闭历史侧栏的轻量按钮入口。
- 不做侧栏展开状态的本地持久化或跨实例同步。

## 规模估算

- 前端实现：约 +100 行（涉及 `dataagent-frontend/src/widget/WidgetChat.vue`、`dataagent-frontend/src/widget/styles.js`、`dataagent-frontend/src/widget/entry.js`）。
- 测试与回归验证：约 +120 行（`dataagent-frontend/src/widget/__tests__/WidgetChat.spec.js` 单元测试 + 440px 内联容器 Playwright 浏览器回归用例）。

## Capabilities

### New Capabilities

- `widget/history-sidebar`: 定义嵌入式 DataAgent Widget 在内联宽容器、内联窄容器（`<= 600px`）与悬浮面板模式下的历史会话侧栏可见性、触发入口及收起行为。

### Modified Capabilities

（无；当前 `openspec/specs/` 尚无已有规格。）

## Impact

- 前端组件：`dataagent-frontend/src/widget/WidgetChat.vue`（容器宽度监听、窄容器内联侧栏显隐状态与历史触发按钮）、`dataagent-frontend/src/widget/styles.js`（窄容器内联历史按钮与浮层样式）、`dataagent-frontend/src/widget/entry.js`（内联模式初始 `historyOpen` 与 600px 断点对齐）。
- 测试：`dataagent-frontend/src/widget/__tests__/WidgetChat.spec.js` 及本地 440px 内联模式浏览器回归检查。
- 无后端接口、数据库表结构或外部公共配置项破坏性变更。
