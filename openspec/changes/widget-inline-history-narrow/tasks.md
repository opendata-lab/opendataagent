# Tasks

## 1. 窄容器内联侧栏状态与历史入口

- [ ] 1.1 在 `dataagent-frontend/src/widget/WidgetChat.vue` 中监听 `.query-workbench` 宽度（`ResizeObserver` + 挂载同步测量，判定 `width > 0 && width <= 600` 为 `isNarrowInline`），将 `historyVisible` 改为 `(isInline && !isNarrowInline) || Boolean(props.state.historyOpen)` 并在进入窄容器时重置 `state.historyOpen = false`，同时将 `dataagent-frontend/src/widget/entry.js` 初始 `state.historyOpen` 统一设为 `false`；在 `dataagent-frontend/src/widget/__tests__/WidgetChat.spec.js` 中补充 `440px`/`600px` 窄容器默认收起、`800px` 宽容器常驻及跨 `600px` 断点动态切换单测，在 `dataagent-frontend/` 下运行 `. "$HOME/.nvm/nvm.sh" && nvm use && npx vitest run src/widget/__tests__/WidgetChat.spec.js src/widget/__tests__/entry.spec.js` 验证通过。
- [ ] 1.2 在 `dataagent-frontend/src/widget/WidgetChat.vue` 的 `.query-main` 顶部增加仅在 `isInline && isNarrowInline && !loginRequired` 显示的轻量历史按钮（`data-testid="inline-history-toggle"`，复用历史图标 SVG 与未读/运行中角标点，点击切换 `state.historyOpen` 并触发 `history:open` / `history:close` 事件与埋点），并在 `dataagent-frontend/src/widget/styles.js` 中将浮层与遮罩样式同步应用到 `.query-workbench.is-inline.is-narrow-inline` 及补充窄容器顶栏样式；在 `dataagent-frontend/src/widget/__tests__/WidgetChat.spec.js` 中补充点击历史按钮展开、选中历史会话收起、点击遮罩收起、点击新建会话收起、未登录隐藏历史按钮以及 `floating` 模式不变的单测，在 `dataagent-frontend/` 下运行 `. "$HOME/.nvm/nvm.sh" && nvm use && npx vitest run src/widget/__tests__/WidgetChat.spec.js src/widget/__tests__/DataAgentWidget.spec.js` 验证通过。

## 2. 浏览器回归与全量构建验证

- [ ] 2.1 使用 Playwright（Chromium）运行本地浏览器回归，验证 `440px` 宽内联容器（默认收起 + 历史按钮、展开侧栏、选中会话收起、点击遮罩收起）、`800px` 宽内联容器（侧栏常驻）与悬浮面板模式（标题栏历史按钮不受影响），并在 PR 中附上各场景通过记录与截图（截图不提交入库）。
- [ ] 2.2 在 `dataagent-frontend/` 下执行全量相关前端测试与构建 `. "$HOME/.nvm/nvm.sh" && nvm use && npm test && npm run build:widget && npm run build`，并在仓库根目录执行 `openspec validate widget-inline-history-narrow`，确认全部通过。

## Workflow follow-up

- PR 合并后执行 `openspec archive widget-inline-history-narrow` 与 `openspec validate --all`，在后续 PR 中提交归档后的 `openspec/specs/`。
