# 小上下文窗口下的自动压缩

## 使用场景（用户 2026-12-09 确认）

| # | 场景 | 测试锚点 |
|---|---|---|
| 1 | 内网部署，模型实际窗口 256k。管理员把模型配置里的「上下文窗口」调到 64k，让长任务早一点压缩，减少单次调用的输入量和耗时。每天几十个智能问数任务；长任务 40–60 轮，本地记录里单次上下文可达 60–100k。 | 不改压缩逻辑，已由 2026-12-09 离线测试覆盖（窗口 64000：30 次工具调用压缩 4 次，单次最大输入 46.5k）。实现后的端到端冒烟（需批准）用 65536 窗口复核。 |
| 2 | 管理员新增模型或把窗口填得过小。 | 配置页单测：新增模型的默认窗口为 128000，输入框最小值为 65536。 |
| 3 | 用户在长会话中遇到压缩，压缩要多花几秒到十几秒。 | 运行时单测：假模型触发压缩，依次发出 `context.compaction_started` 和 `context.compaction_completed`；Pi 发出的、没有对应开始的结束事件不转发。契约测试 `test_agent_event_contract.py` 通过。前端 reducer 单测：收到 started 后运行中那一行显示「正在压缩较早的对话…」，收到 completed、任何新进展或终态事件后恢复原文案。 |

**不做**：
- 不改 Pi 的压缩参数（`reserveTokens` 16384、`keepRecentTokens` 20000）。现在的模型窗口都很大，用户 2026-12-09 决定不做按窗口比例的参数；改为在配置页把窗口下限定为 65536，避开参数在小窗口下反复压缩的问题（见「问题」）。真实窗口小于 64k 的模型不在支持范围内。
- 不加防止反复压缩的保护。
- 不做后端和环境变量的窗口下限校验：只有一位管理员，配置页最小值已能拦住误填。
- 不改容量环（百分比含义和压缩点公式都不变）。
- 消息流里不留永久的「已压缩」记录，只在压缩进行中显示提示。
- 不加按助手单独设置的压缩参数，不支持自定义压缩提示词，不显示压缩调用的用量和费用。
- 真实模型冒烟按仓库规则保留，但每次运行都要单独获得用户的 DeepSeek 调用许可；没有许可时，在 PR 里写明未运行。

**规模估计**：业务代码约 +40 / −55 行（−55 为删除失效配置）；测试约 +60 行，并删除失效配置的旧测试。

## 现状

- 压缩由 Pi SDK（`pi-coding-agent` 1.4.0）负责。`dataagent-runtime-pi/src/kernel/sdk-session.ts` 只设置了 `compaction: { enabled: true }`，其余用 SDK 默认值：
  - 触发：上下文超过「窗口 − `reserveTokens`」就压缩，`reserveTokens` 固定 16384（`compaction.js` `shouldCompact`）。
  - 保留：最近约 `keepRecentTokens` = 20000 token 原样保留，更早的内容由模型总结成摘要（`findProjectedCutPoint`）。
  - 时机：每次调模型前检查（`agent-session.js` `_compactBeforeNextAssistantResponse`），一次提问结束和下一条消息开始前也检查。
  - `reserveTokens` 只用来算压缩点，不限制摘要调用的输出长度。
- 窗口取模型配置的 `context_window`，没配置时用 `DATAAGENT_CONTEXT_MAX_CONTEXT_TOKENS`（默认 64k，`cell.ts`）。配置页新增模型时默认填 1,000,000，最小值为 1（`DataAgentConfig.vue`）。
- 后端下发的 `protect_tail_turns`、`prune_high_watermark_ratio`、`prune_target_ratio` 在 Pi 侧没有读取，是失效配置（`docs/TODO.md` 两条记录）。
- Cell 没有转发 SDK 的 `compaction_start` / `compaction_end`。压缩时界面只显示通用的运行中状态，用户看到的是一段没有原因的停顿。
- 容量环卡片显示「约 X 时自动压缩」，公式写死为「窗口 − 16384」（`contextUsage.js` `compactionPoint`）。
- 本地记录的真实上下文：首次调用约 4k；读过技能后约 11k；长任务单次调用最高 60–100k。

## 问题

压缩点和保留量都是固定 token 数，不随窗口变化。窗口较小时，压缩后剩下的「固定开销 + 摘要 + 20k 原样保留」本身就超过压缩点，每次调模型前都要再压缩一次，多调一次模型，上下文却降不下来。

离线测试（假模型，生产同一套会话设置，固定开销 11k，一个问题里 30 次工具调用，每次结果约 3k token）：

| 窗口 | 压缩次数 | 模型调用（含摘要） | 单次最大输入 |
|---|---|---|---|
| 32k | 24 | 55 | 30.4k |
| 48k | 24 | 55 | 30.4k |
| 64k | 4 | 35 | 46.5k |
| 128k | 0 | 31 | — |

## 方案

### 1. 配置页默认值与下限（前端）

- 新增模型、以及编辑一个没填窗口的模型时，默认窗口从 1,000,000 改为 128000（`DataAgentConfig.vue` 中初始化该默认值的三处和输入框占位符）。
- 输入框 `:min="65536"`，旁边加一行说明：「同时决定自动压缩点（窗口减 16k），不能小于 64k」。
- 下限为什么是 65536：Pi 压缩后保留「固定开销约 11k + 原样保留 20k + 摘要」，约 33k；压缩点是窗口减 16384，窗口要高于约 50k 才不会压缩后仍在压缩点之上。离线测试 48k 反复压缩 24 次，64k 正常，取 64k 并对齐输入框的 8192 步长。
- 已有数据里低于 65536 的窗口不做迁移，管理员下次编辑时修正。

### 2. 删除失效的治理字段（后端 + 运行时协议）

删除 `protect_tail_turns`、`prune_high_watermark_ratio`、`prune_target_ratio`：
- `dataagent-backend/config.py` 中的三个配置项；
- `core/context_governance.py` 中的 `resolve_prune_watermarks` 及 `build_governance_settings` 里的对应字段；`InvalidContextGovernance` 仍被缓存保留期校验使用，保留；
- `dataagent-runtime-pi/src/protocol/frames.ts` 中的类型字段；
- `tests/test_context_governance.py` 中针对它们的测试。
- 全仓除 `docs/TODO.md` 外没有其他引用（2026-12-09 搜索确认）。

`docs/TODO.md` 中「上下文压缩阈值与未使用的压缩水位配置」和「治理设置里的失效字段」两条移到“已完成”，链接本设计。

### 3. 压缩进行中提示（运行时 + 契约 + 前端 SDK）

压缩要多调一次模型生成摘要，会停顿几秒到十几秒，这段时间必须显示正在压缩。

- **运行时**：Cell 在现有的 `sdk.session.subscribe` 回调里处理 `compaction_start` / `compaction_end`，发出：
  - `context.compaction_started { reason }`，`reason` 取 `threshold` 或 `overflow`；
  - `context.compaction_completed { reason, ok }`，失败时 `ok=false` 并记 WARN 日志。
  - 配对：Cell 用一个布尔值记住“有压缩在进行”。只有它为真时才把 `compaction_end` 转成 completed；Pi 在超长重试失败时会发一个没有对应开始的 `compaction_end`（`agent-session.js` `_checkCompaction` overflow 分支），这种只记日志。任务取消时由 `run.cancelled` 结束。
- **契约**：在 `frames.ts` 的 `AgentEventType` 和 `contracts/agent-events/v1/neutral-event.schema.json` 的 `type.enum` 中同时加入两个事件名。后端写入与历史接口对事件类型不做区分，不需要改动。
- **前端 SDK**：照模型重试提示的做法（`reducer.js` 的 `retryText`、`MessageItem.vue` 的 `.dac-activity` 行），在状态里加一个临时字段 `compactionText`：
  - 收到 started 时设为「正在压缩较早的对话…」，运行中那一行优先显示它；
  - 收到 completed、任何新进展事件或终态事件时清空。
  - 不在消息流里加永久块。所以已完成回答的折叠逻辑（`processCollapse.js` `conclusionStart`）不受影响；重新打开进行中的会话时，事件回放和续流照常驱动这一行；已结束的会话不显示运行中那一行，也就不会一直转圈。
- 对照 Claude Code：Agent SDK 0.3.337 的类型定义（`sdk.d.ts`）里有状态消息，`status` 可取 `'compacting'`，并有压缩结果字段，另有 `compact_boundary` 消息。说明它也提供“正在压缩”的状态；发出顺序类型里没有写，这里不作断言。压缩不提示，在它的 issue 里被当作 bug 报告（anthropics/claude-code#31828）。

## 接口变化

- 运行时新增事件 `context.compaction_started` 和 `context.compaction_completed`，契约枚举同步；`agent-conversation` SDK 随应用发新版本。
- `cell.init` 的 `governance_settings` 去掉三个字段。后端和 Pi 同时发布，不需要兼容旧版本。
- 删除三个环境变量：`DATAAGENT_CONTEXT_PROTECT_TAIL_TURNS`、`DATAAGENT_CONTEXT_PRUNE_HIGH_WATERMARK_RATIO`、`DATAAGENT_CONTEXT_PRUNE_TARGET_RATIO`。设置文件使用 `extra = "ignore"`（`config.py`），之前设置过它们的部署启动不受影响。写进 CHANGELOG。

## 取舍

- **用窗口下限代替按比例的压缩参数**：现在的模型窗口都很大，按比例的参数只为小于 64k 的窗口服务；用配置页下限挡住这类窗口，Pi 的压缩逻辑不用改。代价是真实窗口小于 64k 的模型不能用。
- **临时提示而不是永久记录**：永久记录会破坏已完成回答的折叠，还要改造历史恢复逻辑；用户真正需要的是知道停顿的原因，临时提示就够了。
- **不加防止反复压缩的保护**：窗口不小于 64k 时，常见负载下压缩后能回到压缩点以下；单个工具结果超过 16KB 会落盘只留摘要（`max_inline_result_bytes`）；每个任务有 40 轮上限。
- **不新增独立的“上下文预算”字段**：模型配置的「上下文窗口」就是这个预算，同时决定容量环和压缩点。

## 关联

- `docs/TODO.md`：「上下文压缩阈值与未使用的压缩水位配置」「治理设置里的失效字段」。
- 评审：Codex 2026-12-09 设计评审（8 条，核实后采纳）；Neon 2026-12-09 范围裁剪（核实后采纳，删除失效字段按用户要求保留在本次）。之后用户决定不做按窗口比例的压缩参数，改为窗口下限 65536，Codex 第 1、2、7 条与 Neon 关于参数和容量环的条目随之不再适用。记录在 `~/.agents/handoffs/2026-12-09-codex-compaction-design-review/` 与 `2026-12-09-neon-compaction-scope-cut/`。
- 计划：[docs/plans/2026-12-09-context-compaction-small-window-plan.md](../plans/2026-12-09-context-compaction-small-window-plan.md)。
