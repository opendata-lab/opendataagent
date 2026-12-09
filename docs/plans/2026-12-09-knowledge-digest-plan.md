# 知识总结提质实施计划

日期：2026-12-09。配套设计：[2026-12-09-knowledge-digest-design.md](../design/2026-12-09-knowledge-digest-design.md)。单步交付，但以双阶段离线 A/B 评测作为正式开启前门禁。

## 0. 离线 A/B 评测（前置双阶段门禁）

- **交付物**：独立评测脚本 `tools/digest-ab/`（不写线上库），包含盲评提取打分与隔离端到端回放两部分；在运行前锁定预设通过门槛（见设计 §7）。
- **阶段一（盲评提取）**：用脱敏内网真实会话与基线知识跑 A（旧输入+旧技能）与 B（新输入+新技能），分别报告 **matched-budget**（同任务/候选上限）与 **shipped-budget**（40 任务 / 10 候选）的召回率、无证据/越界率、重复率与隐私泄漏率（须为 0%）。
- **阶段二（成对端到端回放）**：按完整源会话留出测试题并加入邻近负样本（知识必须保持不用）；将 A/B 经人工审核的知识分别装入隔离运行环境（同模型、同工具、同初始状态），对比正确率、探索性工具调用数、邻近题误复用率与 provider 缓存读取量。未达标先调优提示词与预算再进入上线。

## 1. 数据库迁移、审核留痕与接口扩展

- **改动文件**：
  - 迁移 `dataagent-backend/alembic/versions/<date>_000050_knowledge_digest_schema.py`（`down_revision = "20261203_000049"`）：增量可空/带默认值新增 `version`、`entry_type`、`subtype`、`load_tier`、`operation`、`target_experience_id`、`target_version`、`canonical_subject`、`claim_key`、`dedup_key`、`content_fingerprint`、`meta_json`、`recheck_after`、`review_decision`、`reviewed_at` 及索引（不加 `superseded_by`），并新建只追加表 `da_agent_experience_review`。
  - `dataagent-backend/core/experience.py`：实现统一脱敏/发布校验 `sanitize_for_knowledge`、`(scope_key, canonical_subject, claim_key)` 去重与指纹幂等、审批事务（同作用域活跃目标 + `expected_target_version` 校验，冲突返回 `409`，保留已审提案并写审核表）、L1 护栏专属审批与 `global + agent` 有效预算校验（编辑或扩域须重新确认）、14 天总结工件过期清理与删除传播。
  - `dataagent-backend/models/schemas.py`、`dataagent-backend/api/admin_routes.py`：扩展筛选、版本字段、护栏确认接口与预览载荷，保持旧字段向后兼容。
- **测试**：`dataagent-backend/tests/test_experience.py` 覆盖发布脱敏拦截（候选与管理员编辑）、`dedup_key` 区分同表不同方法、指纹重试幂等、过期版本 `409`、跨作用域/已停用目标拒绝、已审提案保留与审核表落库、`global + agent` 护栏有效预算超限与扩域复核、工件清理与删除传播。

## 2. 隐私白名单上传、统一入选与新 `SKILL.md`

- **改动文件**：
  - `dataagent-backend/core/experience.py`：抽出统一入选查询 `eligible_digest_tasks(day)` 供 `agents_with_tasks` 与 `build_session_records` 共用（覆盖 `finished`、`error` 报错任务与当日 `feedback_at`）；分页读取完整 SDK 记录；`_steps` 识别 `awaiting_approval`/`not_executed` 并排除出成功证据；上传 `sessions-<day>.md` 与 `existing_knowledge.json` 前执行白名单参数化与脱敏；截断前为问题、决定性校验/最后修复与最终纠正预留预算；`collect_candidates` 禁止模型直接设 `guardrail`（仅存 `suggest_guardrail`）并移除 `confidence`。
  - `.claude/skills/experience-digest/SKILL.md`：按设计重写为 6 类 + 数据子类型、强证据（含 `authoritative_doc`）、`analysis_method` 四要素、`troubleshooting` 修复后验证与增量三操作规范。
- **测试**：`dataagent-backend/tests/test_experience.py` 覆盖**纯失败日**与**纯晚到评价日**的助手发现与提取、未执行/待审批调用排除、>500 条 SDK 记录分页、长任务尾部纠正不被截丢、上传前明细行/PII/凭据拦截及模型 `guardrail` 降级。

## 3. 分层加载（L1 护栏 + L2 预算目录 + 压缩后重读）

- **改动文件**：
  - `dataagent-backend/core/experience.py`：保持稳定文件名（基于不可变 `experience_id` 的 `sha256(experience_id).md`）；`entry_text` 仅输出脱敏可共享字段与复核提示；`build_injection` 保持既有优先级文案（`experience.py:435`）、渲染 L1 护栏与按类型/主体分组的 L2 目录（条数 ≤ 100 且字节 ≤ 12 KB 双上限，溢出走 L3），并加入「确认对象后主动检索」与「压缩后复用前先重读 L3」指引；`injection_preview` 返回精确渲染的 L1 文本与有效预算。
  - 核对 `core/task_executor.py`、主站 `toolPresentation.js`、Widget 与 OntoFoundry（vendored SDK）对 `/opt/skills/_knowledge_memory` 路径的实时与重载渲染兼容性。
- **测试**：`dataagent-backend/tests/test_experience_injection.py` 覆盖优先级文案保留、L1 有效预算渲染、L2 字节预算溢出、稳定文件名、超期提示与脱敏字段边界。

## 4. 管理与审核 UI

- **改动文件**：`dataagent-frontend/src/views/settings/KnowledgeMemoryView.vue`、`src/components/experience/{ExperienceFields,ExperienceDrawer,ExperienceSources,AgentExperienceCards}.vue`、`src/components/experience/entryForm.js`、`src/api/dataagent.js`、`src/demo/mockServer.js`。
- **要点**：新增类型/验证来源（含权威文档）/层级/操作筛选；展示 `source_ref`、`checked_scope`、`applicability`、`feedback_signal`、`targets` 与证据卡片（无 `confidence`）；`update` 展示并排 Diff 与版本冲突提示，`deprecate` 复用现有「停用」动作；提供独立的 L1 护栏授予/复核区，实时预览精确渲染文本与有效预算；总结正文编辑上限放宽至 1200 字。
- **测试**：`. "$HOME/.nvm/nvm.sh" && nvm use` 后运行定向与全量 `npm test`（重点 `KnowledgeMemoryView.spec.js`、`AgentExperienceCards.spec.js`）与 `npm run build`。

## 5. 本地全链路冒烟与多端兼容验收（按 `AGENTS.md`）

- 启动本地 Docker MySQL（`127.0.0.1:3326`）、Redis（`127.0.0.1:6379`）、编译后 `dataagent-runtime-pi`、`oda-sandbox:latest`，执行 `alembic upgrade head`，启动 `uvicorn main:app` 与前端。
- 闭环验证：① 制造含工具报错修复、晚到点踩/点赞与敏感字面量的真实会话；② 触发总结，核对工作区上传文件已参数化脱敏、产出不含 `confidence` 且未直设 L1 的提案；③ 审核应用 `update`（含一次 `409` 版本冲突验证）、用现有停用动作处理 `deprecate`、显式授予 L1 护栏；④ 在主站、**Widget** 与 **OntoFoundry（vendored SDK）** 入口分别验证知识 `read`/`grep` 的实时流式与刷新重载展示，并记录 provider 缓存读取量。
- **演练增量 Schema 回退**：在本地库执行一次「旧版 `oda-backend` 运行在已迁移增量 Schema 上」的回退演练（含排空总结、隔离不兼容 `pending` 与按审核表撤销已应用变更），记录结果并清理冒烟数据。

## 6. 发布与回退

- **发布**：双阶段离线 A/B 达标、回退演练通过且 CI 全绿后合入；升级前执行 `scripts/backup-db.sh`，再应用 Alembic 迁移、滚动更新后端与前端静态资源。
- **常规回退（不删表，保留升级后其他业务写入）**：
  1. 关闭 `DATAAGENT_EXPERIENCE_DIGEST_ENABLED`（停定时调度）并**等待/排空所有运行中的总结任务完成**（避免 `task_coordinator.py:295` 在任务结束时继续 `collect_candidates`）。
  2. 执行隔离脚本将所有 `status='pending'` 且 `operation IN ('update', 'deprecate')` 的提案置为 `status='disabled'`、`review_decision='quarantined'`，防止旧版后端把它们当普通新增候选展示或批准。
  3. 如需撤销已审批生效的变更，按 `da_agent_experience_review` 审核记录的 `before_json` 逆序还原对应 `da_agent_experience` 行。
  4. 切回上一版本镜像并在增量 Schema 上启动（可暂关 `DATAAGENT_EXPERIENCE_INJECTION_ENABLED` 复核后开启）。
- **灾难恢复（仅限库级损坏/无法逆转故障）**：`scripts/restore-db.sh` 会删除库内全部表并覆盖导入，导致备份点之后的全部会话、用户与配置写入丢失；仅在明确故障审批与停写窗口下启用，并在恢复前按需导出备份后增量表或在故障通告中确认 RPO 数据损失范围。
