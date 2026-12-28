# conversation/scheduled-tasks Specification

## Purpose

规范对话定时任务（`conversation/scheduled-tasks`）的创建、编辑、启停、删除、两种执行模式（回到当前会话与每次新开会话）、到点执行状态落库，以及个人「定时任务」收件箱与未读/已读流转的可观察行为。

## Requirements

### Requirement: 从对话页创建定时任务
用户 MUST 能够在主对话页针对当前可写会话打开定时任务创建表单，配置名称、发送消息、执行周期（预设或自定义 cron）、时区（默认系统时区）和执行模式（`current_topic` 回到当前会话 / `new_topic` 每次新开会话）。系统 MUST 校验必填项、cron 表达式、时区与执行模式，拒绝非法输入，并在保存后按配置计算 `next_run_at`。

#### Scenario: 预设周期转 cron 并预填当前会话（前端组件锚点 U1）
- **WHEN** 用户在主对话页打开当前会话的「定时」弹窗，保留预填的当前会话，选择「每周」预设（如每周一 09:30）与执行模式「每次新开会话」，填写任务名称和消息后提交
- **THEN** 表单将预设转换为标准 5 段 cron 表达式（`30 9 * * 1`），默认带入系统时区，并以 `run_mode: "new_topic"` 和当前会话 `topic_id` 调用创建接口

#### Scenario: 后端创建两种执行模式的定时任务（后端测试锚点 U1）
- **WHEN** 已登录用户分别以 `run_mode="current_topic"` 与 `run_mode="new_topic"` 调用 `POST /api/v1/nl2sql/message-schedule`
- **THEN** 接口均返回 `200`，持久化对应的 `run_mode`、非空 `next_run_at` 和默认系统时区，且通过 `POST /api/v1/nl2sql/message-schedule/queries` 可查询到这两条记录的完整列表

#### Scenario: 非法 cron、空白消息或无权会话被拒绝
- **WHEN** 用户提交非法 cron 表达式、空白名称/消息、非法 `run_mode`，或指定他人只读会话调用创建/更新接口
- **THEN** 后端 MUST 返回 `400` / `403` / `404` 并拒绝写入，不产生无效调度记录

### Requirement: 个人定时任务菜单与收件箱
系统 MUST 向所有已登录用户提供「定时任务」侧边栏菜单与页面（`/schedules`），仅列出**当前用户自己**的定时任务及近期执行记录。定时任务列表 MUST 展示名称、执行模式、所属会话/智能体、下次执行时间与上次执行状态，并支持启停、编辑与删除；近期执行记录 MUST 对未打开过的执行显示未读标记，点击打开后标为已读并跳转到该次执行对应的会话。

#### Scenario: 列表管理、启停与未读执行跳转标为已读（前端组件锚点 U2）
- **WHEN** 用户打开 `/schedules` 页面，切换某条任务的启停状态、删除任务，并点击一条带有未读标记的「每次新开会话」执行记录
- **THEN** 启停与删除分别调用更新和删除接口刷新列表；点击未读记录后调用标为已读接口、清除未读标记，并导航到 `/chat` 且携带该次执行记录自身的 `topic_id`（及对应 `agent_id`）

#### Scenario: 后端查询个人近期执行记录并标为已读（后端测试锚点 U2）
- **WHEN** 用户调用 `POST /api/v1/nl2sql/message-schedule/logs/recent` 获取自己名下任务的近期执行记录，并对其中一条未读记录调用 `POST /api/v1/nl2sql/message-schedule/logs/{schedule_log_id}/read`
- **THEN** 近期记录仅包含当前用户的任务执行且返回 `unread_count`；标为已读后该记录返回 `is_read: true` 与非空 `read_at`，再次查询 `unread_count` 减 1；访问他人执行记录返回 `404`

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
