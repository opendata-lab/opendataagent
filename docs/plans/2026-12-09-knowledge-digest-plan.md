# 知识总结提质实施计划

日期：2026-12-09。配套设计：[2026-12-09-knowledge-digest-design.md](../design/2026-12-09-knowledge-digest-design.md)。单步交付，但以双阶段离线 A/B 评测作为正式开启前门禁。

## 0. 离线 A/B 评测（前置双阶段门禁）

- **交付物**：独立评测脚本 `tools/digest-ab/`（不写线上库），包含盲评提取打分与隔离端到端回放两部分；在运行前锁定预设通过门槛（见设计 §7）。
- **阶段一（盲评提取）**：用脱敏内网真实会话与基线知识跑 A（旧输入+旧技能）与 B（新输入+新技能），分别报告 **matched-budget**（同任务/候选上限）与 **shipped-budget**（40 任务 / 10 候选）的召回率、无证据/越界率、重复率与隐私泄漏率（须为 0%）。
- **阶段二（成对端到端回放）**：按完整源会话留出测试题并加入邻近负样本（知识必须保持不用）；将 A/B 经管理员审核通过的知识分别装入隔离运行环境（B 组按语义目录 + 按需正文两层加载，同模型、同工具、同初始状态），对比正确率、探索性工具调用数、邻近题误复用率与 provider 缓存读取量。未达标先调优提示词与预算再进入上线。

## 1. 数据库迁移、审核留痕与接口扩展

- **改动文件**：
  - 迁移 `dataagent-backend/alembic/versions/<date>_000050_knowledge_digest_schema.py`（`down_revision = "20261203_000049"`）：增量可空/带默认值新增 `version`、`domain`、`canonical_subject`、`ontology_object_id`、`claim_key`、`entry_type`、`subtype`、`operation`、`target_experience_id`、`target_version`、`dedup_key`、`content_fingerprint`、`meta_json`、`recheck_after`、`review_decision`、`reviewed_at` 及索引（`(status, domain, canonical_subject)`、`(ontology_object_id)`、`(target_experience_id)`、`(scope, agent_id, dedup_key)`；不加 `load_tier` 与 `superseded_by`），并新建只追加表 `da_agent_experience_review`。
  - `dataagent-backend/core/experience.py`：实现统一脱敏/发布校验 `sanitize_for_knowledge`、`(scope_key, canonical_subject, claim_key)` 去重与指纹幂等（修改 `canonical_subject` 时同步重算 `dedup_key`）、审批事务（同作用域活跃目标 + `expected_target_version` 校验，冲突返回 `409`，保留已审提案并写审核表）、14 天总结工件过期清理与删除传播；不引入任何自动晋升或自动应用逻辑。
  - `dataagent-backend/models/schemas.py`、`dataagent-backend/api/admin_routes.py`：扩展 `domain`/`canonical_subject`/`ontology_object_id`/`entry_type`/`verified_by`/`operation` 筛选与编辑、版本字段及目录预览载荷，保持旧字段向后兼容。
- **测试**：`dataagent-backend/tests/test_experience.py` 覆盖发布脱敏拦截（候选与管理员编辑）、`dedup_key` 区分同业务对象不同方法及修改 `canonical_subject` 重算、指纹重试幂等、过期版本 `409`、跨作用域/已停用目标拒绝、已审提案保留与审核表落库、工件清理与删除传播。

## 2. 隐私白名单上传、统一入选与新 `SKILL.md`

- **改动文件**：
  - `dataagent-backend/core/experience.py`：抽出统一入选查询 `eligible_digest_tasks(day)` 供 `agents_with_tasks` 与 `build_session_records` 共用（覆盖 `finished`、`error` 报错任务与当日 `feedback_at`）；分页读取完整 SDK 记录；`_steps` 识别 `awaiting_approval`/`not_executed` 并排除出成功证据；上传 `sessions-<day>.md` 与 `existing_knowledge.json`（含存量 `domain`、`canonical_subject`、`targets`）前执行白名单参数化与脱敏；截断前为问题、决定性校验/最后修复与最终纠正预留预算；`collect_candidates` 接收模型提议的 `domain` + `canonical_subject`（`ontology_object_id` 留空，无 `confidence` 与 `load_tier`），全部落为 `pending`。
  - `.claude/skills/experience-digest/SKILL.md`：按设计重写为 6 类 + 数据子类型、强证据（含 `authoritative_doc`）、语义归类（业务域 + 业务对象，表/服务/字段仅放 `targets`）、`analysis_method` 四要素、`troubleshooting` 修复后验证与增量三操作规范。
- **测试**：`dataagent-backend/tests/test_experience.py` 覆盖**纯失败日**与**纯晚到评价日**的助手发现与提取、未执行/待审批调用排除、>500 条 SDK 记录分页、长任务尾部纠正不被截丢、上传前明细行/PII/凭据拦截及 `domain`/`canonical_subject` 与 `targets` 分离入库。

## 3. 语义目录与两层加载（会话启动目录 + 按需正文）

- **改动文件**：
  - `dataagent-backend/core/experience.py`：保持稳定文件名（基于不可变 `experience_id` 的 `sha256(experience_id).md`）；`entry_text` 仅输出脱敏可共享字段、`targets` 锚点与超期复核提示；`build_injection` 保持既有优先级文案（`experience.py:435-436`），将全部活跃条目按 `domain → canonical_subject` 语义分组渲染目录（未填写归入 `未分类`，条数 ≤ 100 且总长 ≤ 4000 字 / 12 KB 双上限，溢出走正文层 `grep`），并加入「确认业务对象或锚点后主动检索」与「压缩后复用前先重读正文」指引；`injection_preview` 返回分组目录文本、条数、字节占用与溢出数。
  - 核对 `core/task_executor.py`、主站 `toolPresentation.js`、Widget 与 OntoFoundry（vendored SDK）对 `/opt/skills/_knowledge_memory` 路径的实时与重载渲染兼容性。
- **测试**：`dataagent-backend/tests/test_experience_injection.py` 覆盖优先级文案保留、`domain → canonical_subject` 语义分组（不按 `entry_type` 或表名分组）、`未分类` 兜底、目录条数/字节预算溢出、稳定文件名、超期提示与脱敏字段边界。

## 4. 管理与审核 UI

- **改动文件**：`dataagent-frontend/src/views/settings/KnowledgeMemoryView.vue`、`src/components/experience/{ExperienceFields,ExperienceDrawer,ExperienceSources,AgentExperienceCards}.vue`、`src/components/experience/entryForm.js`、`src/api/dataagent.js`、`src/demo/mockServer.js`。
- **要点**：新增业务域/业务对象/类型/验证来源（含权威文档）/操作筛选；审核时支持直接编辑 `domain` 与 `canonical_subject`（可复用存量项）；展示 `source_ref`、`checked_scope`、`applicability`、`feedback_signal`、`targets` 与证据卡片（无 `confidence` 与 `load_tier`，`ontology_object_id` 有值时只读展示）；`update` 展示并排 Diff 与版本冲突提示，`deprecate` 复用现有「停用」动作；`AgentExperienceCards.vue` 实时预览按语义分组后的目录文本与字节占用；总结正文上限放宽至 1200 字。
- **测试**：`. "$HOME/.nvm/nvm.sh" && nvm use` 后运行定向与全量 `npm test`（重点 `KnowledgeMemoryView.spec.js`、`AgentExperienceCards.spec.js`）与 `npm run build`。

## 5. 本地全链路冒烟与多端兼容验收（按 `AGENTS.md`）

- 启动本地 Docker MySQL（`127.0.0.1:3326`）、Redis（`127.0.0.1:6379`）、编译后 `dataagent-runtime-pi`、`oda-sandbox:latest`，执行 `alembic upgrade head`，启动 `uvicorn main:app` 与前端。
- 闭环验证：① 制造含工具报错修复、晚到点踩/点赞与敏感字面量的真实会话；② 触发总结，核对工作区上传文件已参数化脱敏、产出含 `domain`/`canonical_subject` 且表/服务仅在 `targets` 的 `pending` 提案（无 `confidence` 与 `load_tier`）；③ 管理员审核时编辑域/对象、应用 `update`（含一次 `409` 版本冲突验证）、用现有停用动作处理 `deprecate`，核对目录预览按业务域 → 业务对象分组；④ 在主站、**Widget** 与 **OntoFoundry（vendored SDK）** 入口分别验证知识 `read`/`grep` 的实时流式与刷新重载展示，并记录 provider 缓存读取量。
- **演练增量 Schema 回退**：在本地库执行一次「旧版 `oda-backend` 运行在已迁移增量 Schema 上」的回退演练（含排空总结、隔离不兼容 `pending` 与按审核表撤销已应用变更），记录结果并清理冒烟数据。

## 6. 发布与回退

- **发布**：双阶段离线 A/B 达标、回退演练通过且 CI 全绿后合入；升级前执行 `scripts/backup-db.sh`，再应用 Alembic 迁移、滚动更新后端与前端静态资源。
- **常规回退（不删表，保留升级后其他业务写入）**：
  1. 关闭 `DATAAGENT_EXPERIENCE_DIGEST_ENABLED`（停定时调度）并**等待/排空所有运行中的总结任务完成**（避免 `task_coordinator.py:295` 在任务结束时继续 `collect_candidates`）。
  2. 执行隔离脚本将所有 `status='pending'` 且 `operation IN ('update', 'deprecate')` 的提案置为 `status='disabled'`、`review_decision='quarantined'`，防止旧版后端把它们当普通新增候选展示或批准。
  3. 如需撤销已审批生效的变更，按 `da_agent_experience_review` 审核记录的 `before_json` 逆序还原对应 `da_agent_experience` 行。
  4. 切回上一版本镜像并在增量 Schema 上启动（可暂关 `DATAAGENT_EXPERIENCE_INJECTION_ENABLED` 复核后开启）。
- **灾难恢复（仅限库级损坏/无法逆转故障）**：`scripts/restore-db.sh` 会删除库内全部表并覆盖导入，导致备份点之后的全部会话、用户与配置写入丢失；仅在明确故障审批与停写窗口下启用，并在恢复前按需导出备份后增量表或在故障通告中确认 RPO 数据损失范围。
