# widget/history-sidebar Specification

## Purpose

定义嵌入式 DataAgent Widget 在内联模式（宽容器与 `<= 600px` 窄容器）以及悬浮面板模式下，历史会话侧栏的初始显隐、触发入口、遮罩交互与断点自适应行为，确保窄容器内联嵌入时对话区不被遮挡且历史会话仍可按需访问。

## Requirements

### Requirement: 窄容器内联模式默认收起历史侧栏并提供历史按钮
在 `displayMode="inline"` 且 Widget 容器宽度 `<= 600px`（且已登录）时，系统 MUST 默认收起历史会话侧栏以保证对话区完整可见，并 MUST 在对话区可见位置提供历史会话触发按钮。未登录（`loginRequired`）时，系统 MUST 隐藏历史按钮与历史侧栏。

#### Scenario: 窄容器内联初始默认收起并显示历史按钮
- **WHEN** 宿主以 `displayMode="inline"` 在宽度为 `440px` 的容器中挂载已登录的 Widget（`WidgetChat` / `DataAgentWidget`）
- **THEN** 历史侧栏（`.query-sidebar`）与遮罩（`.query-sidebar-backdrop`）均不渲染，对话区（`dataagent-widget-conversation`）完整可见，且页面显示可点击的历史会话按钮

#### Scenario: 600px 边界宽度内联按窄容器处理
- **WHEN** 宿主以 `displayMode="inline"` 在宽度恰好为 `600px` 的容器中挂载已登录的 Widget
- **THEN** 历史侧栏默认收起，且显示历史会话按钮，与 `@container (max-width: 600px)` 的浮层断点保持一致

#### Scenario: 点击历史按钮展开侧栏浮层与遮罩
- **WHEN** 用户在 `440px` 窄容器内联模式下点击历史会话按钮
- **THEN** 历史侧栏以覆盖在对话区之上的浮层形式渲染并展示历史会话列表，同时渲染遮罩层

#### Scenario: 未登录时不显示窄容器历史按钮与侧栏
- **WHEN** 宿主以 `displayMode="inline"` 在 `440px` 窄容器中挂载未登录状态的 Widget（无有效用户身份或触发 `401` 进入登录引导）
- **THEN** 页面显示登录引导态（`[data-testid="widget-login-required"]`），不渲染历史会话按钮、历史侧栏与遮罩

### Requirement: 窄容器内联模式交互后自动收起历史侧栏
在 `displayMode="inline"` 且容器宽度 `<= 600px` 下历史侧栏处于展开状态时，用户完成会话选择、发起新建会话或点击遮罩层后，系统 MUST 立即收起历史侧栏与遮罩层，恢复对话区操作。

#### Scenario: 选中历史会话后收起侧栏
- **WHEN** 用户在 `440px` 窄容器内联模式下打开历史侧栏，并点击任意历史会话项（如 `[data-testid="history-topic-topic-2"]`）
- **THEN** Widget 切换到该会话并加载其消息，同时历史侧栏与遮罩立即收起，对话区恢复可见

#### Scenario: 点击遮罩后收起侧栏
- **WHEN** 用户在 `440px` 窄容器内联模式下打开历史侧栏，并点击遮罩层（`.query-sidebar-backdrop`）
- **THEN** 历史侧栏与遮罩立即收起，当前会话保持不变，对话区恢复可见

#### Scenario: 在侧栏中点击新建会话后收起侧栏
- **WHEN** 用户在 `440px` 窄容器内联模式下打开历史侧栏，并点击侧栏中的"新建会话"按钮（`[data-testid="new-conversation"]`）
- **THEN** Widget 切回空白新会话欢迎页，同时历史侧栏与遮罩立即收起

### Requirement: 宽容器内联模式保持历史侧栏常驻显示
在 `displayMode="inline"` 且容器宽度 `> 600px`（或容器尚未产生有效非零布局宽度时）且已登录时，系统 MUST 保持历史侧栏与对话区并排常驻显示，且 MUST NOT 显示窄容器历史触发按钮或全屏遮罩。当容器宽度跨越 `600px` 断点动态变化时，系统 MUST 自动在常驻双栏与可收起浮层之间切换。

#### Scenario: 宽容器内联保持侧栏常驻无回归
- **WHEN** 宿主以 `displayMode="inline"` 在宽度 `> 600px`（如 `800px`）的容器中挂载已登录的 Widget，并在侧栏中点击某条历史会话
- **THEN** 历史侧栏始终保持渲染并与对话区并排显示，不渲染窄容器历史按钮，点击历史会话后侧栏不会收起

#### Scenario: 内联容器宽度跨越 600px 断点动态切换
- **WHEN** 已登录的内联 Widget 容器宽度从 `800px` 缩小至 `440px`，随后再放大回 `800px`
- **THEN** 缩小至 `440px` 时历史侧栏自动收起并显示历史按钮；放大回 `800px` 时历史侧栏自动恢复常驻显示并隐藏历史按钮

### Requirement: 悬浮面板模式历史抽屉行为保持不变
在 `displayMode="floating"`（包括悬浮窗及左右停靠面板）模式下，系统 MUST 维持现有的历史抽屉交互：初始默认收起、通过顶部标题栏（`.odw-panel__header`）中的历史按钮展开或收起、选中会话或点击遮罩后收起，且 MUST NOT 在对话区内重复渲染窄容器内联历史按钮。

#### Scenario: 悬浮面板通过标题栏历史按钮开关抽屉且不出现重复按钮
- **WHEN** 用户打开 `displayMode="floating"` 的 Widget 面板，先后点击标题栏历史按钮（`.odw-history-toggle`）展开抽屉并点击遮罩或历史会话项
- **THEN** 初始侧栏收起，点击标题栏按钮后侧栏以浮层+遮罩展开，选中会话或点击遮罩后侧栏收起，且 `.query-main` 内不渲染窄容器内联历史按钮

### Requirement: Widget 支持分组打开专家子会话并引用回复

默认助手 Widget 的历史 MUST 在可见主会话下缩进展示可见的专家子会话，保留专家标签和「子会话」标记。用户 MUST 能打开子会话查看过程并处理卡片，点击「回复」在原主会话带引用续聊。Widget 话题创建的子会话沿用父话题的所有者和站点范围。

#### Scenario: P7 Widget 历史按父子显示原查询与回链
- **WHEN** 用户在站点 A 的默认助手 Widget 完成委派并刷新，打开历史侧栏和其中一个子项
- **THEN** 该子项只在原父项下显示一次。用户可查看 SQL 和结果，点击回链返回原主会话。站点 B 下同一用户看不到站点 A 的 Widget 父项或子项，直接访问其话题 ID 被拒绝

#### Scenario: P5 Widget 引用回复继续同一个专家子话题
- **WHEN** 用户打开 Widget 子会话点击「回复」，发送「按品类拆」并刷新
- **THEN** 发送前回到原主会话并带可移除引用。发送后主会话显示持久化引用和汇总，原专家在原子话题新增一轮，历史不会重复新增子项
