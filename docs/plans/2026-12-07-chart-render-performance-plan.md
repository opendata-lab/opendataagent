# 历史图表渲染性能实施计划

[设计](../design/2026-12-07-chart-render-performance-design.md)

## 任务

1. `packages/agent-conversation/src/ui/ChartSpecView.vue`
   - 增加 IntersectionObserver：rootMargin 约为上下各 1 屏时初始化，超出约 3 屏时释放。可以用两个 observer 实现，也可以用一个 observer 加距离判断。
   - 增加一个 `inView` 状态，`refreshChart` 只在 `inView` 为真时创建实例。
   - 释放实例时保留 `legendSelection`、`viewMode` 和 `typeOverride`。
   - 重新初始化时关闭动画。
   - 去掉 `setOption` 之后的 `resize()`，ResizeObserver 改为宽高真正变化时才调用 `resize()`。
   - 没有 IntersectionObserver 时退回到挂载即初始化。
2. `src/widget/WidgetChat.vue`：滚动监听改为浅层依赖，结论文本复用 `MarkdownText` 或缓存切分结果（见设计第 3 条）。
3. `packages/agent-conversation/src/core/chartSpec.js`：柱状图的 40 类目阈值，已提交。
4. 测试：
   - 扩展 `src/views/intelligence/__tests__/ChartSpecViewStability.spec.js`。用 mock 的 IntersectionObserver 覆盖三种情况：不可见时不初始化，进入视口后初始化，离开视口后释放并且再次进入时恢复图例选择。
   - 覆盖 resize 只在尺寸变化时触发。
   - 在 `chartSpec.spec.js` 中覆盖柱状图的 40 类目阈值。
5. `CHANGELOG.md` 写一条 Fixed。`docs/TODO.md` 中的对应条目移到「已完成」，低优先级的三项保留。

## 验证

- `nvm use`，然后运行 `npx vitest run --cache=false` 跑以上测试文件，再运行 `npm run build`。
- 浏览器验证：构造一个包含约 60 张图的长会话（eval 环境 :8902，或用 mock），对比改动前后 DOM 中的 canvas 数量、JS 堆内存，以及打开会话时的长任务耗时。

## 回退

单个 PR，直接 revert 即可。
