# Spec Delta

## MODIFIED Requirements

### Requirement: 到点执行、执行模式与状态沉淀
协调器 MUST 按时区与 `next_run_at` 扫描已启用的到期任务，以源会话所有者身份投递。`current_topic` 续接原会话及配置。`new_topic` MUST 用现有新建路径读取最新发布配置并校验所有者权限。默认助手可委派，子任务沿用定时执行已有的卡片和超时规则。执行日志 MUST 保留本次执行的任务与话题 ID，并记录运行、卡片等待和终态。委派时日志 ID 指向父任务和父话题，当前子卡片的等待也反映在该日志中。

#### Scenario: 两种模式到点端到端执行（HTTP 冒烟锚点 U3）
- **WHEN** 分别创建一条 `current_topic` 模式与一条 `new_topic` 模式的定时任务，在创建源会话后重新发布该智能体的新版本配置，协调器到点在 mock provider 环境下自动触发执行
- **THEN** 两条任务均生成对应执行日志且状态落为 `completed`、记录 `task_id` 与 `topic_id`，目标会话均持久化助手回复；其中 `current_topic` 落在原会话并保留原会话快照，`new_topic` 落在同智能体、同所有者的新建独立会话且使用最新已发布配置

#### Scenario: 定时任务命中审批卡或提问卡时日志记录等待处理状态
- **WHEN** 定时任务触发的执行在运行中因提问卡（`waiting_input`）或审批卡（`waiting_permission`）挂起，之后用户处理恢复并完成
- **THEN** 挂起期间对应执行日志的状态为 `waiting_input` / `waiting_permission`（前端展示为「等待处理」），恢复后回到 `running`，任务结束后更新为终态（`completed` / `failed` / `suspended`）

#### Scenario: 执行前智能体不可用、权限失效或投递异常时记录失败并推进下次执行时间
- **WHEN** 到期定时任务在触发时目标智能体已删除、未发布、源会话所有者已失去访问权限，或投递任务抛出异常
- **THEN** 协调器 MUST 将本次执行日志标记为 `failed` 并写入明确的 `error_message`，在 `new_topic` 模式下不创建新会话，同时更新计划的 `last_error_message` 与 `next_run_at`（避免高频重复触发）

#### Scenario: P4 子任务的待处理卡片映射到原定时执行记录
- **WHEN** 默认助手的定时轮次委派专家，子任务发起普通写入审批或提问，所有者从 `/schedules` 的执行记录打开主会话处理卡片
- **THEN** 原记录显示「等待处理」，`task_id` 与 `topic_id` 分别指向父任务和父话题。普通写入审批在用户决定前保持等待。子任务恢复后日志回到「运行中」，仅在父任务结束时记录该轮终态
