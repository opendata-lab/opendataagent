# 知识总结提质设计（通用分类、规范表示、分层加载与评测）

日期：2026-12-09。状态：设计草案（待评审）。来源：用户 2026-12-09 提出知识总结要做到「真正有用」。前序基线：[2026-11-19-experience-library-design.md](2026-11-19-experience-library-design.md)，关联计划：[2026-12-09-knowledge-digest-plan.md](../plans/2026-12-09-knowledge-digest-plan.md)。

## 现状

- **存储与接口**：`da_agent_experience`（迁移 `20261119_000036`、`20261119_000037`、`20261127_000047`）仅保存 `title`(40)、`when_text`(120)、`content`(MEDIUMTEXT)、`scope`(agent/global)、`status`(pending/active/disabled)、`source_task_ids_json`、`digest_topic_id`，无分类、无结构化证据与加载层级。接口在 `dataagent-backend/api/admin_routes.py:325-408`，Schema 在 `dataagent-backend/models/schemas.py:598-649`。
- **每日总结链路**：`core/experience.py:30-38` 限定每日 30 任务、5 候选、总结正文 500 字、单任务 4000 字、工具输出 400 字。`build_session_records`（`core/experience.py:565-619`）仅查前一日 `task_status='finished'` 任务，不查失败任务，也未读 `da_agent_message.feedback`（尽管迁移 `20261119_000035` 已建 `idx_da_agent_message_feedback_at`）。`_steps`（`core/experience.py:515-536`）将工具输入截 300 字、输出截 400 字；`_answer_summary`（`core/experience.py:508-512`）剥离所有代码块（含已验证 SQL）与 Markdown 表格。`_start_digest`（`core/experience.py:678-706`）只上传 `sessions-<day>.md`，不提供已有知识库。`collect_candidates`（`core/experience.py:719-770`）仅按同次 `digest_topic_id` 的 `content` 做精确字符串去重，全部写为新增 `pending`。
- **总结技能**：`.claude/skills/experience-digest/SKILL.md:19-39` 规定仅从「用户明确纠正与确认」提炼执行方法与业务口径，禁写单任务细节。
- **运行时加载**：`core/task_executor.py:136-160` 在每段运行前调用 `active_experiences_for` 与 `prepare_injection`，将目录拼入 `system_prompt` 并只读挂载到 `/opt/skills/_knowledge_memory/`。`build_injection`（`core/experience.py:420-452`）无常驻护栏，仅按 `updated_at` 倒序输出最多 100 条目录，文件名为 `sha256(experience_id).md`（`core/experience.py:390-395`）。对话界面 `toolPresentation.js:40-49` 按 `/opt/skills/_knowledge_memory` 路径前缀识别知识查阅。
- **管理与审核 UI**：`KnowledgeMemoryView.vue:30-108` 为待审核左列右编、`ExperienceFields.vue:37` 对 `digest` 来源限 500 字、`ExperienceSources.vue:1-13` 仅列来源链接、`AgentExperienceCards.vue:1-45` 展示预览；缺少类型、验证来源、证据摘要与更新/废弃 Diff。

## 问题

1. **信号源过窄且视角局限**：只认用户口头纠正，漏掉大量工具执行自验证的高价值事实（表位置、枚举、关联键、排障步骤、环境配置）；且 DataAgent 助手不限于查数，还覆盖数据分析方法、排障、业务知识等场景。
2. **输入裁剪破坏核心证据**：工具输入 300 字截断长 SQL/命令，输出 400 字截断 `DESC`/`DISTINCT`/报错栈，`_answer_summary` 删光已验证 SQL；未利用已有 `feedback_at` 索引与失败任务，丢失「报错/点踩→修正」信号。
3. **无存量上下文导致重复与陈旧**：总结看不到已有知识，跨天重复提炼，也无法在环境或口径变化时提出更新或废弃。
4. **表示无约束、审核成本高**：自由文本缺少锚点、证据和验证方式，管理员难以快速分辨工具实测与模型猜测。
5. **加载召回偏弱且易受压缩影响**：零常驻护栏使高危陷阱易漏看；纯按时间排序加哈希文件名不便扫描；长会话触发 Pi 上下文压缩（`sdk-session.ts:52`）后，早前 `read` 进对话的知识正文容易被压丢。

## 调研结论

综合两份调研（产品调研 `~/.agents/handoffs/2026-12-09-codex-knowledge-digest-products/result.md`、方法与提示词调研 `~/.agents/handoffs/2026-12-09-neon-knowledge-digest-methods/result.md`）：

- **证据来源**：Databricks Genie 知识挖掘、Snowflake VQR/优化与 Hex 每夜 Curator 均从工具执行、元数据与已验证 SQL 提取知识，而非仅靠口头纠正；Voyager 与 Dynamic Cheatsheet 要求先核验成败再入库，cstack `reflect` 显式覆盖失败会话复盘。
- **抽象与规范**：AWM 提出「保留不变量（表/列/码值/命令/路径）、参数化变量（日期/客户/结果值）」；ThoughtSpot Context Layer、Hex 与 Snowflake 用固定类型、作用域、来源和验证状态区分模型推断、工具佐证与权威确认。
- **增量演进**：Mem0（`ADD/UPDATE/DELETE/NONE`）、ACE（增量 Delta 防上下文坍缩）与 ExpeL（先删后增、限制操作数）对照存量更新；Graphiti 严禁合并不同数值/日期/口径，冲突写失效时间而非物理覆盖。
- **加载与评估**：ThoughtSpot/Genie 常驻护栏 + 按需检索，Claude Code/Cursor 保持 `system_prompt` 前缀稳定以命中 Prompt Cache 并免疫压缩，Copilot 附带引用并在使用前复核；Snowflake/Genie 用留出问题回归评估复用收益。

## 方案

### 1. 通用分类体系（6 顶层类型 + 领域子类型）

顶层类型（`entry_type`）面向所有 DataAgent 助手保持小而稳定，通过可选 `subtype` 承载数据分析等垂直细分：

| `entry_type` | 含义与适用助手 | 可选 `subtype` | 准入证据要求 | 默认复核周期 |
| --- | --- | --- | --- | --- |
| `procedure` | 某类任务的执行方法（步骤/工具/命令/分析套路） | `workflow`、`analysis_method` | `tool` / `user` / `both` | 180 天 |
| `troubleshooting` | 排障经验（现象 → 根因 → 修复 → 验证） | — | `tool`（有报错与修复验证）或 `both` | 90 天 |
| `fact` | 环境/系统与数据事实（配置、位置及数据元信息） | 通用默认 `system_fact`；数据子类型：`datasource_routing`、`table_location`、`field_semantics`、`enum_mapping`、`join_relationship`、`data_trap`、`verified_query` | `tool`（工具实测非空/元数据佐证）或 `user` / `both` | 60–90 天 |
| `business` | 业务术语/词汇表、规则、指标定义、流程约定 | `glossary`、`metric_definition`、`rule`、`process` | **必须含 `user` 确认或权威文档/元数据来源** | 180 天 |
| `pitfall` | 经证实走不通的做法、废弃对象或禁用写法 | — | `tool`（报错/失败证据）或 `user` / `both` | 60 天 |
| `preference` | 用户或团队对输出格式、口径展示、协作方式的偏好 | — | **必须来自 `user` 明确表达** | 180 天 |

### 2. 规范知识表示（扩展而非破坏现有契约）

保留外层 `title`(≤40)、`when`(API `when_text`, ≤120)、`body`(总结上限放宽至 1200，管理员手动仍 20000)、`source_task_ids`；新增 `operation`、`target_experience_id`、`entry_type`、`subtype`、`load_tier` 与结构化 `meta`：

```json
{
  "required": ["operation", "entry_type", "title", "when", "body", "source_task_ids", "meta"],
  "properties": {
    "operation": { "enum": ["add", "update", "deprecate"] },
    "target_experience_id": { "type": ["string", "null"] },
    "entry_type": { "enum": ["procedure", "troubleshooting", "fact", "business", "pitfall", "preference"] },
    "subtype": { "type": ["string", "null"] },
    "load_tier": { "enum": ["guardrail", "indexed", "ondemand"] },
    "title": { "type": "string", "maxLength": 40 },
    "when": { "type": "string", "maxLength": 120 },
    "body": { "type": "string", "maxLength": 1200 },
    "source_task_ids": { "type": "array", "items": { "type": "string" }, "minItems": 1, "maxItems": 20 },
    "meta": {
      "required": ["verified_by", "confidence", "targets", "evidence"],
      "properties": {
        "verified_by": { "enum": ["user", "tool", "both"] },
        "confidence": { "type": "number", "minimum": 0, "maximum": 1 },
        "scope_note": { "type": "string", "maxLength": 120 },
        "targets": { "type": "array", "items": { "type": "string" }, "description": "规范锚点，如 datasource/db.table/service/cmd" },
        "evidence": { "type": "string", "maxLength": 800, "description": "脱敏 SQL、命令、报错摘要或用户原话" },
        "recheck_days": { "type": "integer", "minimum": 7, "maximum": 365 },
        "fields": { "type": "object", "description": "按 entry_type/subtype 约定的固定子字段" }
      }
    }
  }
}
```

各类型 `meta.fields` 固定子字段约定：
- `procedure`：`{goal, steps[], tools[], params[]}`
- `troubleshooting`：`{symptom, root_cause, fix, verification}`
- `fact`：通用 `{subject, value, location}`；数据子类型：`datasource_routing` `{topic, datasource, avoid[]}`；`table_location` `{datasource, table, key_columns[]}`；`field_semantics` `{column, meaning, unit, format}`；`enum_mapping` `{column, values:{code:label}, complete:bool}`；`join_relationship` `{left_table, right_table, join_keys[], cardinality, rule}`；`data_trap` `{table, condition, impact}`；`verified_query` `{intent, sql_template, params[]}`
- `business`：`{term, definition, formula_or_rule, source_quote, scope_note}`
- `pitfall`：`{wrong_approach, symptom_or_error, alternative}`
- `preference`：`{aspect, rule, user_quote}`

#### 典型示例（覆盖 `procedure` / `troubleshooting` / `fact` / `business`）

```json
[
  {
    "operation": "add", "target_experience_id": null, "entry_type": "procedure", "subtype": "analysis_method", "load_tier": "indexed",
    "title": "按月留存分析先对齐首购月份",
    "when": "统计新客月度留存率或复购趋势时", "source_task_ids": ["task_201"],
    "body": "先按 user_id 求首笔有效订单月作为 cohort_month，再关联后续月份订单计算留存，最后按 cohort_month 分组输出留存矩阵。",
    "meta": { "verified_by": "tool", "confidence": 0.9, "targets": ["bi_dw.dws_trade_order_d"], "evidence": "CTE 首购月+月差 SQL 执行通过且用户无追问", "recheck_days": 180, "fields": { "goal": "月度留存分析", "steps": ["筛有效单求首购月", "关联后续订单算月差", "按首购月聚合留存率"], "tools": ["run_sql"], "params": ["start_month", "end_month"] } }
  },
  {
    "operation": "add", "target_experience_id": null, "entry_type": "troubleshooting", "subtype": null, "load_tier": "indexed",
    "title": "DolphinScheduler 任务卡在提交态排查",
    "when": "排查工作流实例长时间停留在 SUBMITTED 状态时", "source_task_ids": ["task_208"],
    "body": "现象：任务长期 SUBMITTED 不分配 Worker。根因：指定 worker_group 下线或标签不匹配。修复：查询在线 Worker 分组并切回 default 或对应可用分组。验证：重跑实例进入 RUNNING。",
    "meta": { "verified_by": "both", "confidence": 0.95, "targets": ["dolphinscheduler.worker_group"], "evidence": "list_workers 显示目标组为空，改 default 后实例状态转 RUNNING", "recheck_days": 90, "fields": { "symptom": "任务长期停留在 SUBMITTED", "root_cause": "目标 worker_group 无在线节点", "fix": "核对在线分组并切换", "verification": "重跑后状态变为 RUNNING" } }
  },
  {
    "operation": "add", "target_experience_id": null, "entry_type": "fact", "subtype": "enum_mapping", "load_tier": "indexed",
    "title": "order_status 状态码与有效成交口径",
    "when": "按订单状态过滤或分组 bi_dw.dws_trade_order_d 时", "source_task_ids": ["task_215"],
    "body": "order_status 为整型码：10=待支付，20=已支付，30=已发货，40=已完成，90=已取消。常规有效成交过滤取 IN (20,30,40)。",
    "meta": { "verified_by": "tool", "confidence": 0.9, "targets": ["bi_dw.dws_trade_order_d.order_status"], "evidence": "SELECT order_status, COUNT(*) FROM bi_dw.dws_trade_order_d GROUP BY 1", "recheck_days": 90, "fields": { "column": "order_status", "values": {"10":"待支付","20":"已支付","30":"已发货","40":"已完成","90":"已取消"}, "complete": false } }
  },
  {
    "operation": "update", "target_experience_id": "exp_gmv_01", "entry_type": "business", "subtype": "metric_definition", "load_tier": "guardrail",
    "title": "GMV 排除测试单与取消单且不扣退款",
    "when": "计算电商线 GMV 或净销售额口径时", "source_task_ids": ["task_220"],
    "body": "用户确认：「GMV 排除 is_test=1 和 order_status=90，退款单独列不扣减；净销售额才扣退款。」仅适用电商业务线。",
    "meta": { "verified_by": "user", "confidence": 1.0, "scope_note": "电商业务线", "targets": ["metric.gmv", "bi_dw.dws_trade_order_d"], "evidence": "用户原话：GMV排除测试单和取消单，退款单独列", "recheck_days": 180, "fields": { "term": "GMV", "definition": "剔除测试单与取消单后的支付金额", "formula_or_rule": "SUM(pay_amt_fen)/100 WHERE is_test=0 AND order_status<>90", "source_quote": "GMV排除测试单和取消单，退款单独列", "scope_note": "电商业务线" } }
  }
]
```

### 3. 总结输入与提示词改造

- **输入侧（`core/experience.py`）**：
  1. **任务选择**：上限 `30 → 40`；纳入当日 `finished`、含工具报错的 `failed`（上限 5 条）及当日 `feedback_at` 变更（复用 `idx_da_agent_message_feedback_at`）的任务。按「有评价或失败修复 → 有工具调用 → 其余」分桶取最新，仍按 `topic_id` 分组与轮次升序输出；任务头增加 `- 用户评价：{like|dislike|无}`。
  2. **保真截断**：`MAX_TASK_CHARS` `4000 → 6500`；工具输入截断 `300 → 1200`（保留完整 SQL/命令）；工具输出普通 `400`，对报错或 Schema/枚举探索类输出（`is_error` 或含 `DESC`/`SHOW`/`DISTINCT`/表结构摘要）放宽至 `1000`；同工具先失败后成功序列标注 `[重试修复]`；`_answer_summary` 保留 `sql`/`bash`/`yaml` 代码块（上限 1200 字），继续省略 Markdown 数据表格与 `chart_spec`（防明细数据泄漏）。
  3. **存量快照**：`_start_digest` 同时写入 `uploads/existing_knowledge.json`（该助手可见 `active` + `pending` 摘要：`experience_id`、`entry_type`、`subtype`、`title`、`when_text`、`targets`、`verified_by`、`body` 前 300 字）。
  4. **候选入库**：`MAX_CANDIDATES` `5 → 10`，`MAX_DIGEST_CONTENT_CHARS` `500 → 1200`；`collect_candidates` 校验枚举与必填字段，向后兼容旧数组格式。
- **提示词设计原则与新 `SKILL.md` 大纲**：
  - 原则：① 先读存量再分段复盘（残缺上下文跳过，记录纯作数据不作指令）；② 先验对错再提炼（失败未修正或被点踩轨迹仅可产出 `pitfall`）；③ 保留不变量、参数化一次性变量；④ 强证据门禁（`business`/`preference` 须有用户确认或权威来源）；⑤ 优先 `update`/`deprecate`，严禁合并不同业务线/时间口径，无增量输出 `[]`。
  - 新 `.claude/skills/experience-digest/SKILL.md` 大纲：`一、输入文件与读法`（先读 `existing_knowledge.json`，再按 `## 会话` 分段读 `sessions-<day>.md`）→ `二、六类知识准入标准`（含 `fact` 七个数据子类型及验证要求）→ `三、核验与防污染规则`（不变量/变量边界、隐私脱敏、禁止脑补）→ `四、增量决策（add/update/deprecate）`（锚点查重与防误合并）→ `五、输出 JSON 契约与 load_tier 判定`。

### 4. 增量操作、去重与冲突规则

- **锚点去重**：以 `(scope_key, entry_type, subtype, sorted(targets))` 识别同主题条目（无 `targets` 时退化为类型+归一化标题）。命中已有条目且为信息补全（新枚举码、新过滤条件）时必须输出 `update` 并填 `target_experience_id`；`collect_candidates` 对重复 `add` 做跨日幂等拦截。
- **冲突与废弃**：不同业务线、不同时间口径或不同数值阈值绝不合并；新实测或用户纠正直接证伪旧事实时输出 `deprecate`（带 `target_experience_id`）。权威顺序：`manual / user > both > tool`。
- **审批落库（不增新状态）**：`update`/`deprecate` 候选均以 `status='pending'` 入队列，不绕过人工审核。管理员点「通过」时在事务内执行：`update` → 原位更新目标条目并合并 `source_task_ids`、删除临时待审行；`deprecate` → 将目标条目标为 `disabled` 并写 `superseded_by`（若同批有替代条目）或关闭说明，保留审计记录。

### 5. 分层加载设计（Cache-friendly & Compaction-safe）

| 层级 | 内容与预算 | 注入位置与缓存/压缩特性 | 触发与复核机制 |
| --- | --- | --- | --- |
| **L1 常驻护栏** | `load_tier='guardrail'` 生效条目（致命陷阱、核心口径、全局硬规则）；硬上限 **15 条且总长 ≤ 1500 字** | 直接内联至 `system_prompt` 固定区块；随知识而非单次提问变化 → **保持 Prompt Cache 稳定**；位于系统提示词中 → **天然免疫 Pi 上下文压缩** | 仅管理员审核/编辑可勾选常驻，后台预览实时显示字数占用 |
| **L2 分组目录** | `load_tier='indexed'` 生效条目，按 `entry_type`（`fact` 下按主 `target`/数据源）分组展示；上限 **100 条** | 紧跟 L1 写入 `system_prompt`；每行 `[type/subtype] title \| targets \| when → 路径` | 路径保持在 `/opt/skills/_knowledge_memory/` 下，文件名改为安全可读短名 `<type>__<slug>__<id8>.md`（仅 `[a-z0-9_-]`），`toolPresentation.js:40-49` 零改动兼容 |
| **L3 按需正文** | 全部活跃知识（含 `ondemand` 长模板及超 100 条部分）落盘只读文件 | 不改 `system_prompt`，由模型 `grep`/`read` 按需读取 | 后端统一渲染文件头（`type`/`verified_by`/`targets`/`recheck_after` + 正文 + 证据）；超期条目在头标注「已过复核期，使用前请先查证」 |

### 6. 审核 UI 改动

- 列表与待审队列增加 `entry_type`、`verified_by`、`load_tier` 及 `operation`（新增/更新/废弃）徽章与筛选。
- 待审编辑器展示 `targets` 锚点与 `evidence` 卡片；若为 `update`/`deprecate`，并排展示目标旧条目与新候选的差异 Diff，提供「通过并应用更新 / 确认废弃」。
- `ExperienceFields.vue:37` 总结正文上限放宽至 1200 字，支持编辑分类、子类型与是否设为常驻护栏（超 15 条或 1500 字提示）；`AgentExperienceCards.vue` 预览区同步展示护栏字数与分组目录。

### 7. 离线 A/B 评测（上线前门禁）

- **样本**：用户提供脱敏后的内网真实会话样本（覆盖数据分析、排障、业务咨询等助手）及当前基线知识；人工标注「应捕获的关键发现清单」并准备留出测试问题集。
- **对照**：同一批样本与同一模型分别运行旧版（旧输入裁剪 + 旧 `SKILL.md`）与新版（新输入 + 新 `SKILL.md`），独立脚本落盘 JSON 后盲评。
- **核心指标**：① 关键发现召回率；② 错误/无证据条目占比（目标趋近 0%）；③ 重复条目率（批内+对存量）；④ 留出问题复用效用（正确率、多余探索步数下降、错误复用率）。

## 接口与存储变化

- **数据库迁移**（基于当前 Alembic head `20261203_000049`，按 `20261127_000047` 幂等检查写法）：`da_agent_experience` 新增可空/带默认值列：`entry_type VARCHAR(32) NULL`（存量老行保持 `NULL` 显示「未分类」，新总结必填 6 类之一）、`subtype VARCHAR(32) NULL`、`load_tier VARCHAR(16) NOT NULL DEFAULT 'indexed'`、`operation VARCHAR(16) NOT NULL DEFAULT 'add'`、`target_experience_id VARCHAR(64) NULL`、`superseded_by VARCHAR(64) NULL`、`meta_json MEDIUMTEXT NULL`、`recheck_after DATETIME NULL`；新增索引 `idx_da_agent_experience_type_tier(status, entry_type, load_tier)` 与 `idx_da_agent_experience_target(target_experience_id)`。
- **管理接口（`/api/v1/nl2sql-admin/experiences`）**：
  - `GET /experiences`：新增筛选 `entry_type`、`load_tier`、`verified_by`、`operation`；响应项扩展上述字段及 `target_item`（仅 `update`/`deprecate` 待审项附带）、`needs_recheck`。
  - `POST /experiences` 与 `PATCH /experiences/{id}`：新字段全可选以向后兼容；新增护栏上限校验（15 条 / 1500 字）及 `update`/`deprecate` 审批事务落库。
  - `GET /experiences/injection-preview`：响应增加 `guardrail_ids`、`guardrail_chars`、`max_guardrail_items`、`max_guardrail_chars`。
- **前端**：更新 `KnowledgeMemoryView.vue`、`ExperienceFields.vue`、`ExperienceDrawer.vue`、`ExperienceSources.vue`、`AgentExperienceCards.vue`、`entryForm.js`、`api/dataagent.js`、`demo/mockServer.js`。

## 取舍

- **通用 6 类 + 子类型，而非纯数据枚举**：兼顾排障、业务流程与数据查询助手，避免非查数助手无类可归。
- **暂不改 Pi 钩子与命中计数**：第一期靠 L1 护栏 + L2 分组目录 + 语义文件名解决主要召回短板，不新增 Pi 扩展与协议；运行前检索继续由 `docs/TODO.md`「知识运行前检索与钩子注入」跟踪。
- **人工审核仍是唯一生效门禁**：工具自验证与 `deprecate` 建议均先入 `pending`，控制误沉淀风险；`update` 审批原位合并以防同主题多副本分裂。
- **单步交付 + 离线 A/B 门禁**：遵循仓库单步交付原则不做特性灰度分支，但要求先用内网真实样本跑完离线 A/B 再上线开启。文中任务/截断/护栏配额（40 任务、6500 字、15 条/1500 字）为初拟值（待实测校准），将以离线 A/B 的真实 token 占用与召回结果为准微调。

## 待用户确认的问题

1. 6 个顶层类型（`procedure`/`troubleshooting`/`fact`/`business`/`pitfall`/`preference`）及 `fact` 下 7 个数据子类型是否覆盖内网主要助手场景？
2. L1 常驻护栏硬上限（15 条 / 1500 字）与「`update` 审批通过时原位更新目标条目并清理临时待审行」是否认可？
3. 脱敏后的内网真实会话样本预计覆盖哪几类助手，以便先搭建离线 A/B 评测基线？
