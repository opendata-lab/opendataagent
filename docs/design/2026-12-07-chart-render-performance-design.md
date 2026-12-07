# 历史图表渲染性能设计

## 现状

- 打开会话时，主站一次加载全部历史分页（`packages/agent-conversation/src/core/nl2sqlTransport.js` `loadAllMessages`），Widget 一次加载 500 条（`src/widget/WidgetChat.vue` `messagePageSize`）。
- `packages/agent-conversation/src/ui/ChartSpecView.vue` 在挂载时就初始化 ECharts 画布，卸载前不会释放。同一张图通常出现两次：工具输出里一次，结论里一次。图表多的会话因此一次性占用几十到上百个 canvas，内存随图表数线性增长，这是标签页崩溃最可能的原因（来自 Codex 排查，Claude 已核对代码；尚未在浏览器中复现崩溃）。
- `refreshChart` 在 `setOption` 之后无条件调用 `resize()`。ResizeObserver 的每次回调也都会调用 `resize()`，包括挂载后的第一次回调。
- Widget 为了自动滚到底部，对 `messages` 做了深度监听：每来一个流式片段，就要遍历所有消息里的全部图表数据。模板里的 `answerSegments()` 每次渲染都会重新切分结论文本。
- 柱状图的类目轴总是强制显示全部标签（`interval: 0`）。

## 范围

只改前端。接口不变，图表契约不变。主站和 Widget 共用 `ChartSpecView`，改动对两边同时生效。

## 方案

1. **按视口初始化和释放**：`ChartSpecView` 用 IntersectionObserver 观察画布容器。
   - 画布进入视口上下各约 1 屏的范围内时初始化并 `setOption`。
   - 离开约 3 屏后 `dispose`。两个阈值不同，避免在边界附近来回创建和释放。
   - 画布容器高度固定为 360px，释放后页面高度不变，滚动位置不会跳动。
   - 图例选择、柱状/折线切换和表格视图状态都保存在实例之外，重新初始化后会恢复。
   - 环境没有 IntersectionObserver 时（如测试环境、旧浏览器），挂载后直接初始化，与现在的行为一致。
2. **只在尺寸真正变化时 resize**：去掉 `setOption` 之后的 `resize()`。ResizeObserver 回调先比较 contentRect 的宽高和上次的值，不同才调用 `resize()`。
3. **Widget 浅层滚动依赖**：去掉深度监听。只监听消息条数，以及最后一条消息的内容长度、块数和最后一块的内容长度，保证流式输出时仍能跟随滚动。结论文本中的图表切分改为复用 `MarkdownText`，它已经缓存了切分结果。这样做的前提是 Widget 的 Markdown 渲染和链接处理效果保持不变；如果效果会变，就改为在组件内按内容缓存 `answerSegments` 的结果。
4. **柱状图标签**：类目不超过 40 个时才强制显示全部标签，超过 40 个交给 ECharts 自动抽稀。

## 取舍

- 被释放的图表重新进入视口时会再播放一次入场动画。为此改为重新初始化时关闭动画，只有首次初始化保留动画。
- 不做历史分页，也不精简接口里的 `records`/`blocks`，这两项都已记入 `docs/TODO.md`。按视口释放画布已经能控制内存占用，与会话长度无关。
