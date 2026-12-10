# Design

## Context

动机与问题背景见 `proposal.md`，外部可观测行为约束见 `specs/widget/history-sidebar/spec.md`。当前相关代码分布在 3 处：

- `dataagent-frontend/src/widget/WidgetChat.vue`：`historyVisible = computed(() => isInline.value || Boolean(props.state.historyOpen))`，导致内联模式无视 `state.historyOpen` 始终渲染侧栏和遮罩节点；组件本身不感知容器宽度，也没有内联历史触发按钮。
- `dataagent-frontend/src/widget/styles.js`：`:host([data-odw-widget-mode="inline"])` 声明了 `container-type: inline-size;`，并通过 `@container (max-width: 600px)` 将 `.query-sidebar` 变为绝对定位浮层并显示 `.query-sidebar-backdrop`。
- `dataagent-frontend/src/widget/entry.js`：挂载时按 `parentWidth >= 600` 初始化 `state.historyOpen`（与 CSS `max-width: 600px` 存在 `600px` 边界不一致），且仅在挂载瞬间读取一次。
- `dataagent-frontend/src/widget/DataAgentWidget.vue`：内联模式下不渲染 `.odw-panel__header`（`v-if="!isInline"`），因此内联模式没有标题栏里的 `.odw-history-toggle` 按钮。

## Goals / Non-Goals

**Goals:**
- 以最小改动让窄容器（`<= 600px`）内联模式复用与悬浮面板一致的 `state.historyOpen` 开关模型，同时保持宽容器内联与悬浮面板行为零回归。
- 保证 JS 窄容器状态与 CSS 浮层/遮罩样式在 `600px` 边界及动态缩放时严格同步。
- 保持 `jsdom` 单测环境（无真实布局宽度）与真实浏览器（Shadow DOM + 容器尺寸变化）均可确定性测试。

**Non-Goals:**
- 不改造 `DataAgentWidget.vue` 的悬浮标题栏或面板几何系统。
- 不引入新的全局配置项（如自定义断点阈值）或持久化存储。

## Decisions

### 1. 容器宽度检测：在 `WidgetChat.vue` 使用 `ResizeObserver` 观测 `.query-workbench` 根元素
- **方案**：为 `.query-workbench` 绑定模板引用 `workbenchRef`，在内联模式下挂载时读取一次 `getBoundingClientRect().width` 并通过 `ResizeObserver` 持续监听（优先读取 `entry.borderBoxSize[0]?.inlineSize`，回退到 `el.getBoundingClientRect().width`）；定义常量 `INLINE_NARROW_BREAKPOINT = 600`，判定 `isNarrowInline = width > 0 && width <= INLINE_NARROW_BREAKPOINT`。卸载时断开 `ResizeObserver`。
- **备选方案与取舍**：
  - *仅靠 CSS `@container (max-width: 600px)`*：CSS 无法响应选中会话/点击遮罩后修改组件显隐状态，也不能单独控制按钮挂载与埋点事件。
  - *读取 `window.innerWidth`*：内联 Widget 常嵌在宽屏页面的窄侧栏（如 1440px 页面中的 440px 卡片），视口宽度无法代表容器宽度。
- **零宽度保护**：在 `jsdom` 或隐藏标签页中 `width === 0`。仅在 `width > 0 && width <= 600` 时判定为窄容器，使未显式设置容器宽度的既有 `WidgetChat.spec.js` 内联测试默认保持宽容器行为不受破坏，同时新测试可通过 mock `getBoundingClientRect` 与 `ResizeObserver` 精确覆盖 `440px`、`600px`、`800px` 及动态缩放。

### 2. 侧栏显隐状态模型与断点对齐
- **方案**：
  - `WidgetChat.vue` 中将 `historyVisible` 改为：
    `computed(() => (isInline.value && !isNarrowInline.value) || Boolean(props.state.historyOpen))`
  - 当 `isNarrowInline` 从 `false` 变为 `true`（容器缩窄跨越 600px 断点）时，显式将 `props.state.historyOpen = false`，确保侧栏不会在缩窄瞬间遮住对话区。
  - `entry.js` 中将初始 `state.historyOpen` 统一设为 `false`：宽容器内联已由 `isInline && !isNarrowInline` 保证侧栏常驻，不再需要用 `parentWidth >= 600` 预设 `historyOpen: true`，从而一并消除 `600px` 边界偏差。
- **收益**：既有的 `closeHistory()`、`selectTopic()`、`newConversation()`、`handleViewCapsule()` 和 `requireLogin()` 都已将 `props.state.historyOpen` 设为 `false`，窄容器内联自动复用全部收起路径，不增加分支复杂度。

### 3. 窄容器内联历史按钮位置与交互
- **方案**：在 `WidgetChat.vue` 的 `.query-main` 顶部增加轻量工具栏（`v-if="showInlineHistoryBar"`，条件为 `isInline && isNarrowInline && !loginRequired`），内含历史会话按钮（`data-testid="inline-history-toggle"`、`aria-label="历史会话"`、`:aria-expanded="historyVisible"`），复用与 `DataAgentWidget.vue` 一致的历史图标 SVG 及未读/运行中角标（`props.state.unreadNoticeCount` / `props.state.workingCount`）。点击时切换 `props.state.historyOpen`，并触发与悬浮面板一致的 `history:open` / `history:close` 事件与埋点（`props.state.track`）。
- **备选方案与取舍**：
  - *在窄容器内联下重新显示 `.odw-panel__header`*：标题栏包含拖拽、布局切换、全屏、关闭等仅属于悬浮面板的控件，在嵌入卡片里过重且违背非目标。
  - *绝对定位悬浮按钮覆盖在消息区左上角*：容易遮挡首条消息、欢迎语或 `.query-notice-capsule` 通知胶囊。采用文档流内紧凑顶栏（约 36px–40px 高度，浅底细边框），保证布局稳定且不遮挡对话内容。

### 4. CSS 断点与类状态双保险
- **方案**：在 `.query-workbench` 上同步绑定 `'is-narrow-inline': isInline && isNarrowInline`。在 `styles.js` 中将浮层抽屉和遮罩规则同时作用于 `@container (max-width: 600px)` 与 `.query-workbench.is-inline.is-narrow-inline`，并补充窄容器内联顶栏与历史按钮样式。
- **理由**：防止在 `600px` 边界处因宿主盒模型、滚动条或子像素舍入造成 JS 状态与 CSS `@container` 判断相差 1px 而错位。

## Risks / Trade-offs

- **[Risk] 宿主在 `display: none` 状态下挂载内联 Widget，初始宽度为 `0`，首次显示时才变为 `440px`** → **Mitigation**：`ResizeObserver` 在元素变为可见并产生真实宽度 `440px` 时立即回调，`isNarrowInline` 切为 `true` 并收起侧栏，不依赖挂载瞬间的一次性测量。
- **[Risk] 极旧浏览器或测试环境不存在 `window.ResizeObserver`** → **Mitigation**：在访问 `ResizeObserver` 前做 `typeof ResizeObserver === 'function'` 守卫，不可用时回退到挂载时 `getBoundingClientRect().width` 读取，不抛异常。
- **[Risk] 窄容器内联顶栏与 `.query-notice-capsule` 定位重叠** → **Mitigation**：通知胶囊位于 `.query-main` 顶部（`top: 8px`），在存在窄容器顶栏时调整胶囊相对位置或让顶栏位于对话容器之上并确保胶囊可见、可关闭。
