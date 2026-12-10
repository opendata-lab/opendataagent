# conversation/permission-mode Specification

## Purpose

规定对话界面提供的权限模式选项在主对话、Widget 和智能体调试预览三处一致，以及所选模式如何作用于随后的任务，使管理员能在调试预览中验证助手在不同权限模式下的行为。

## Requirements

### Requirement: 三处对话界面提供相同的权限模式选项
主对话、Widget 和智能体调试预览的输入框 MUST 显示权限模式选择器，选项 MUST 为同一份列表：`default`、`acceptEdits`、`plan`、`bypassPermissions`，名称、说明和顺序一致。

#### Scenario: 新调试会话显示权限模式选择器并默认 Default
- **WHEN** 管理员打开一个尚无调试会话的智能体配置页并切到「对话调试」
- **THEN** 输入框渲染出权限模式选择器，展开后依次为 Default、Accept edits、Plan mode、Bypass permissions，当前选中 Default

#### Scenario: 三处渲染出的选项一致
- **WHEN** 分别挂载主对话、Widget 和调试预览，并展开各自的权限模式选择器
- **THEN** 三处渲染出的选项名称、说明和顺序完全相同

#### Scenario: 重新打开调试会话时恢复已保存的模式
- **WHEN** 某智能体已有一个 `permission_mode` 为 `bypassPermissions` 的调试会话，管理员重新打开该智能体的配置页
- **THEN** 调试预览的选择器显示 Bypass permissions；此时直接发送消息，`preview-tasks` 请求携带 `permission_mode: "bypassPermissions"`

### Requirement: 调试预览的首条消息按所选模式执行
`POST /api/v1/dataagent/agents/{agent_id}/preview-tasks` MUST 接受可选字段 `permission_mode`。提供时，系统 MUST 在会话归属检查和调试预留都成功之后、提交任务之前，把该预览会话的权限模式更新为该值，任务按此模式执行；未提供时保持会话当前的模式。请求因任何原因被拒绝时，系统 MUST NOT 修改会话的权限模式。不在 `default`、`acceptEdits`、`plan`、`bypassPermissions` 之内的值按会话权限模式的现有规范化规则处理。

#### Scenario: 选择计划模式后发送首条消息
- **WHEN** 管理员在新的调试会话中选中 Plan mode 并发送第一条消息，请求 `preview-tasks` 携带 `permission_mode: "plan"`
- **THEN** 接口返回 200 和 `task_id`，该预览会话的 `permission_mode` 为 `plan`

#### Scenario: 不传模式时保持会话原有模式
- **WHEN** 调用 `preview-tasks` 时不带 `permission_mode`
- **THEN** 接口返回 200，预览会话的 `permission_mode` 保持不变

#### Scenario: 上一个调试任务未结束时被拒绝且不改模式
- **WHEN** 预览会话中有一个以 `plan` 模式排队、状态为 `waiting` 的任务，管理员再次调用 `preview-tasks` 并携带 `permission_mode: "bypassPermissions"`
- **THEN** 接口返回 409，预览会话的 `permission_mode` 仍为 `plan`

#### Scenario: 预览会话不属于该智能体时仍被拒绝
- **WHEN** 调用 `preview-tasks` 携带 `permission_mode: "bypassPermissions"`，但 `topic_id` 指向一个正式会话或其他智能体的预览会话
- **THEN** 接口返回 404，且该会话的 `permission_mode` 不被修改

### Requirement: 调试会话中途切换模式对后续任务生效
在已有的调试会话中切换权限模式后，下一次提交的任务 MUST 按新模式执行。

#### Scenario: 切换模式即保存到会话
- **WHEN** 管理员在已有的调试会话中把选择器从 Default 切到 Plan mode（尚未发送消息）
- **THEN** 前端调用会话更新接口，预览会话的 `permission_mode` 已为 `plan`

#### Scenario: 计划模式在调试中先出计划卡片（端到端冒烟）
- **WHEN** 管理员在调试会话中选 Plan mode，发送一条需要写操作的问题
- **THEN** 对话中出现计划卡片，批准前没有执行写操作；批准后同一任务继续执行（需真实模型，运行前单独申请许可）

### Requirement: 调试预览的容量环使用部署默认窗口
调试预览 MUST 像主对话一样向组件传入部署默认上下文窗口，未配置窗口的模型在调试中按该窗口显示容量环。

#### Scenario: 未配置窗口的模型显示容量环
- **WHEN** `/runtime-config` 返回 `default_context_window: 64000`，管理员在调试预览中选用一个没有配置 `context_window` 的模型，最近一次调用的上下文为 16000 token
- **THEN** 调试预览的输入框旁显示容量环，占比为 25%
