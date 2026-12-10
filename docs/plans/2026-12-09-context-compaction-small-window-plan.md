# 小上下文窗口下的自动压缩：实施计划

设计见 [2026-12-09-context-compaction-small-window-design.md](../design/2026-12-09-context-compaction-small-window-design.md)。涉及运行时（`dataagent-runtime-pi`）、后端（`dataagent-backend`）、事件契约（`contracts/`）和前端（`dataagent-frontend`，含 `agent-conversation` SDK）。不改 Pi 的压缩参数。

## 任务

1. **运行时：压缩事件**（`dataagent-runtime-pi/src/kernel/cell.ts`、`src/protocol/frames.ts`）
   - `AgentEventType` 加入 `context.compaction_started`、`context.compaction_completed`。
   - 在现有 `sdk.session.subscribe` 回调里：`compaction_start`（reason 为 `threshold` 或 `overflow`）→ 记 `compacting=true`，发 started；`compaction_end` 且 `compacting` 为真 → 发 completed（`ok` = 有结果、未 abort、无 errorMessage），复位；`compacting` 为假的结束事件只记日志；失败记 WARN。
2. **契约**：`contracts/agent-events/v1/neutral-event.schema.json` 的 `type.enum` 加两个事件名。
3. **删除失效治理字段**
   - `dataagent-backend/config.py`：删三个配置项。
   - `dataagent-backend/core/context_governance.py`：删 `resolve_prune_watermarks` 和 `build_governance_settings` 中三个字段；保留 `InvalidContextGovernance`（缓存保留期校验仍用）。
   - `dataagent-runtime-pi/src/protocol/frames.ts`：删 `governance_settings` 中三个字段。
   - `dataagent-backend/tests/test_context_governance.py`：删相关测试，保留其余断言。
4. **前端 SDK：压缩提示**（`dataagent-frontend/packages/agent-conversation/src/core/agentEvents/reducer.js` 及同目录的事件解析、`src/ui/MessageItem.vue`）
   - 照 `run.retrying` / `retryText` 的写法加 `compactionText`：started 时设为「正在压缩较早的对话…」，completed、任何新进展或终态事件时清空。
   - `.dac-activity` 两处显示顺序：`retryText || compactionText || activityLabel`。
5. **配置页**（`dataagent-frontend/src/views/settings/DataAgentConfig.vue`）：三处 `context_window` 默认值和占位符改为 128000；输入框 `:min="65536"`；加一行说明「同时决定自动压缩点（窗口减 16k），不能小于 64k」。
6. **文档**
   - `CHANGELOG.md` 的 Unreleased：压缩提示、配置页默认值与下限、删除三个环境变量。
   - `docs/TODO.md`：两条（「上下文压缩阈值与未使用的压缩水位配置」「治理设置里的失效字段」）移到“已完成”，链接设计。
   - `agent-conversation` 的 README 若列出事件类型，补上两个新事件。

## 测试

| 锚点 | 测试 |
|---|---|
| 场景 2 | `DataAgentConfig.spec.js`：新增模型时默认窗口 128000，输入框 `min` 为 65536。 |
| 场景 3 | `dataagent-runtime-pi/test/cell_run.test.ts`（假模型参照 `sdk_spike.test.ts`）：触发一次压缩，事件顺序为 started → completed；单独的 `compaction_end`（无开始）不产生事件。`dataagent-backend/tests/test_agent_event_contract.py` 通过。前端 `agentEventReducer.spec.js` / `v2StreamParser.spec.js`：started 后 `compactionText` 为提示文案；completed、`content.delta`、`run.completed` 后清空。 |
| 删除字段 | `test_context_governance.py` 剩余用例通过；`build_governance_settings` 返回值不含三个字段。 |

## 验证

- 运行时：`nvm use` 后在 `dataagent-runtime-pi` 跑 `npm test`（含 build）。
- 后端：`.venv-py313` 下跑 `pytest tests/test_context_governance.py tests/test_agent_event_contract.py`，再跑后端全量。
- 前端：`nvm use` 后跑相关 vitest 用例，再跑前端全量测试和 build。
- 端到端冒烟（需要用户单独批准 DeepSeek 调用）：本地起后端和前端，把模型窗口设为 65536，在同一会话连发几个会查数据的问题，确认出现「正在压缩较早的对话…」、任务正常完成、刷新后会话正常。未获批准时在 PR 里写明未运行。

## 发布与回退

- 无数据库迁移。后端和 Pi 同一次发布（`governance_settings` 字段变化）。
- 回退：回滚该版本即可。已设置的三个旧环境变量被忽略，不影响启动。
