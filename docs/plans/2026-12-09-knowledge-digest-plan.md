# 知识总结提质实施计划

日期：2026-12-09。配套设计：[2026-12-09-knowledge-digest-design.md](../design/2026-12-09-knowledge-digest-design.md)。采用单步交付，但将离线 A/B 评测作为正式开启前门禁。

## 0. 离线 A/B 评测（前置门禁）

- **交付物**：独立评测脚本 `tools/digest-ab/`（不写线上库），复用新版输入构建函数与新旧两版 `.claude/skills/experience-digest/SKILL.md`。
- **执行**：使用用户提供的脱敏内网真实会话样本（覆盖数据分析、排障、业务咨询等助手）及基线知识，人工整理「应捕获发现清单」与留出测试问题；用同一模型跑 A（旧输入+旧技能）与 B（新输入+新技能）两组，输出 Markdown 对比报告与盲评打分表。
- **门槛**：对比四项指标（关键发现召回率、错误/无证据率、重复率、留出题正确率与工具步数）；若错误率或截断漏抓不达标，先调优提示词与截断预算再进入全量落库。

## 1. 数据库迁移与存储/接口扩展

- **改动文件**：
  - 新增迁移 `dataagent-backend/alembic/versions/<date>_000050_knowledge_digest_schema.py`（`down_revision = "20261203_000049"`），幂等新增 `entry_type`、`subtype`、`load_tier`、`operation`、`target_experience_id`、`superseded_by`、`meta_json`、`recheck_after` 及两项索引；`downgrade` 沿用 `scripts/restore-db.sh` 提示。
  - `dataagent-backend/core/experience.py`：扩展 `_row_to_item`、`list_experiences`、`create_experience`、`update_experience`（含护栏 15 条/1500 字上限校验、`update` 原位合并事务与 `deprecate` 停用原条目、`target_item` 附带）。
  - `dataagent-backend/models/schemas.py`、`dataagent-backend/api/admin_routes.py`：扩展请求/响应与筛选参数，保持旧字段向后兼容。
- **测试**：`dataagent-backend/tests/test_experience.py` 补全新增字段 CRUD、旧数据空 `entry_type` 兼容、护栏超限拒绝、`update`/`deprecate` 审批事务与并发锁回归。

## 2. 总结输入保真、存量快照与新 `SKILL.md`

- **改动文件**：
  - `dataagent-backend/core/experience.py`：升级 `build_session_records`（40 任务、纳入 `failed` 与 `feedback_at`、信号优先分桶、任务头带评价）、`_steps`（输入 1200、探索/报错输出 1000、`[重试修复]` 标注）、`_answer_summary`（保留受控 SQL/命令代码块、去表格与图表）、`_start_digest`（额外上传 `uploads/existing_knowledge.json`）、`collect_candidates`（上限 10 条 × 1200 字、Schema 校验、锚点跨日去重、兼容旧格式）。
  - `.claude/skills/experience-digest/SKILL.md`：按设计重写为通用 6 类 + 数据子类型 + 增量三操作规范。
- **测试**：`dataagent-backend/tests/test_experience.py` 覆盖 SQL 代码块保留、数据表剥离、`feedback_at` 与失败任务入选、`existing_knowledge.json` 导出、Schema 校验及锚点幂等去重。

## 3. 分层加载（L1 护栏 + L2 分组目录 + 语义文件名）

- **改动文件**：
  - `dataagent-backend/core/experience.py`：改造 `experience_filename`（安全可读短名 `<type>__<slug>__<id8>.md`）、`entry_text`（统一元信息头+证据+超期复核提示）、`build_injection`（L1 护栏内联 + L2 按类型/目标分组目录 + L3 全量落盘）、`injection_preview`。
  - 核对 `dataagent-backend/core/task_executor.py` 与 `dataagent-frontend/packages/agent-conversation/src/core/toolPresentation.js`（确认 `/opt/skills/_knowledge_memory` 前缀识别无回归）。
- **测试**：`dataagent-backend/tests/test_experience_injection.py` 覆盖 L1/L2 渲染、缓存前缀稳定性、语义文件名字符集安全、超期复核提示与前后端路径常量一致性。

## 4. 管理与审核 UI

- **改动文件**：`dataagent-frontend/src/views/settings/KnowledgeMemoryView.vue`、`src/components/experience/{ExperienceFields,ExperienceDrawer,ExperienceSources,AgentExperienceCards}.vue`、`src/components/experience/entryForm.js`、`src/api/dataagent.js`、`src/demo/mockServer.js`。
- **要点**：新增类型/验证方式/加载层级/操作徽章与筛选；待审区展示锚点与证据摘要；`update`/`deprecate` 候选并排显示与旧条目的 Diff；放宽 `digest` 正文编辑上限至 1200 字；编辑/审核可切换常驻护栏并展示预算。
- **测试**：`. "$HOME/.nvm/nvm.sh" && nvm use` 后跑定向与全量 `npm test`（重点 `KnowledgeMemoryView.spec.js`、`AgentExperienceCards.spec.js`）及 `npm run build`。

## 5. 本地全链路冒烟（按 `AGENTS.md`）

- 启动本地 Docker MySQL（`127.0.0.1:3326` / `dataagent`）、Redis（`127.0.0.1:6379`）、编译后 `dataagent-runtime-pi`、`oda-sandbox:latest`、执行 `alembic upgrade head`，启动 `uvicorn main:app` 与前端。
- 走真实 HTTP 与浏览器闭环：① 登录建话题并执行含工具报错与修正的真实问答（含点踩/点赞）；② 触发每日总结，确认工作区含 `sessions-*.md` 与 `existing_knowledge.json` 且产出带 `meta` 的 `add`/`update`/`deprecate` 候选；③ 后台审核勾选 L1 护栏、应用一次 `update` Diff；④ 检查智能体预览与新对话中 L1/L2 注入及查阅知识展示。
- 清理冒烟会话，如实记录实际环境、provider 与通过/跳过项；未跑通处记入 `docs/TODO.md`。

## 6. 发布与回退

- **发布**：离线 A/B 达标且 CI 全绿后合入；生产升级前先执行 `scripts/backup-db.sh`，依次应用 Alembic 迁移、重启后端与前端静态资源；确认 `DATAAGENT_EXPERIENCE_DIGEST_ENABLED` / `DATAAGENT_EXPERIENCE_INJECTION_ENABLED` 开关状态。
- **回退**：紧急止血可先关闭上述两个环境变量并重启后端；完整代码与库回退通过恢复上一镜像版本并执行 `scripts/restore-db.sh` 完成。
