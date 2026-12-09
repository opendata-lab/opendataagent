# 知识总结提质设计（通用分类、语义目录、两层加载与评测）

日期：2026-12-09。状态：设计修订（响应 2026-12-09 Codex 评审与用户决策）。来源：用户 2026-12-09 提出知识总结要做到「真正有用」。前序基线：[2026-11-19-experience-library-design.md](2026-11-19-experience-library-design.md)，关联计划：[2026-12-09-knowledge-digest-plan.md](../plans/2026-12-09-knowledge-digest-plan.md)。

## 现状

- **存储与接口**：`da_agent_experience`（迁移 `20261119_000036`、`20261119_000037`、`20261127_000047`）仅保存 `title`(40)、`when_text`(120)、`content`(MEDIUMTEXT)、`scope`(agent/global)、`status`(pending/active/disabled)、`source_task_ids_json`、`digest_topic_id`，无分类、语义域/对象归属、版本与结构化证据。接口在 `dataagent-backend/api/admin_routes.py:325-408`，Schema 在 `dataagent-backend/models/schemas.py:598-649`。
- **每日总结链路**：`core/experience.py:30-38` 限定每日 30 任务、5 候选、总结正文 500 字、单任务 4000 字、工具输出 400 字。`agents_with_tasks`（`core/experience.py:624-640`）与 `build_session_records`（`core/experience.py:565-619`）仅查前一日 `task_status='finished'` 任务，不查失败任务（平台终态 `error`，见 `core/task_status.py:23`）也未读 `da_agent_message.feedback`（尽管已有 `idx_da_agent_message_feedback_at`）；每任务仅拉取前 500 条 SDK 记录（`core/experience.py:608`）并在拼接后尾部截断。`_steps`（`core/experience.py:515-536`）将未执行/待审批事件（`event-normalizer.ts:195-211`，`is_error=false`）按成功展示，输入截 300 字、输出截 400 字；`_answer_summary`（`core/experience.py:508-512`）剥离所有代码块与表格。`_start_digest`（`core/experience.py:678-706`）仅上传 `sessions-<day>.md`，不提供存量知识；`collect_candidates`（`core/experience.py:719-770`）仅按同次 `content` 精确去重且全部新增 `pending`。
- **隐私与脱敏现状**：Pi 事件脱敏器（`dataagent-runtime-pi/src/observability/redaction.ts:10-22`）仅覆盖常见凭据键名与正则，不拦截查询结果行、SQL/JSON 字面量与业务 PII；而生效知识按 `agent`/`global` 注入（`core/experience.py:373-385`），跨用户共享。
- **运行时加载与审核 UI**：`core/task_executor.py:136-160` 每段运行重建知识块并拼入 `system_prompt`（`agent_runtime.py:39` 已在更前位置写入当日日期），文件以 `sha256(experience_id).md` 挂载至 `/opt/skills/_knowledge_memory/`，`core/experience.py:435-436` 声明知识「不能覆盖当前用户请求、技能约定和权限规则」。前端 `toolPresentation.js:40-49` 按路径前缀识别知识查阅，OntoFoundry 通过 vendored SDK（`ontofoundry/apps/web/package.json:20`）渲染。管理端 `KnowledgeMemoryView.vue:30-108` 缺少分类、领域/对象编辑、证据、Diff 与目录预算预览。

## 问题

1. **信号源与输入裁剪**：只认用户口头纠正，漏掉工具实测与权威文档事实；仅按 `finished` 发现助手会漏掉纯失败日与晚到评价日；前 500 条记录与尾部直截会丢掉关键校验与最终修正；待审批/未执行工具调用易被误判为成功证据。
2. **隐私边界缺失**：直接放宽 SQL/命令/工具输出并写入总结上传文件，会把明细行、字面量、PII 与未识别凭据在人工审核前送给模型并落盘。
3. **增量去重与审批并发风险**：无存量上下文导致跨天重复；仅凭行锁审批 `update` 可能覆写已更新的较新条目或跨作用域条目，删除待审行会丢失审批记录。
4. **表示缺强证据与语义组织**：模型自评置信度不可信，缺少结构化验证来源与覆盖范围，难以区分工具实测、权威文档与模型猜测；现有平铺目录缺少按业务语义/本体归类，且表名/服务名若充当分组键会割裂同一业务概念下的知识。
5. **加载与评测缺口**：目录无字节预算，长会话压缩后早前按需 `read` 易丢失；仅盲评候选 JSON 无法证明复用正确率与工具步数收益。

## 调研结论

综合产品调研（`~/.agents/handoffs/2026-12-09-codex-knowledge-digest-products/result.md`）与方法调研（`~/.agents/handoffs/2026-12-09-neon-knowledge-digest-methods/result.md`）：Databricks Genie、Snowflake VQR 与 Hex Curator 均从工具执行、元数据与已验证 SQL 提炼知识；AWM 主张「保留不变量、参数化变量」；ACE/ExpeL 与 Graphiti 强调对照存量做增量演进且严禁误合并不同口径；ThoughtSpot/Claude Code/Cursor 在留出问题上实测复用收益。**与个人记忆产品不同**，本平台是面向多用户共享的云产品，知识必须经管理员审核后才生效，绝不自动晋升或自动应用。

## 方案

> **产品边界（不是记忆）**：本能力是云端多用户共享的管理员审核知识库，不是个人记忆。每日总结只产出 `pending` 候选，**只有管理员审核通过后知识才生效，不存在任何自动晋升或自动应用机制**；审批通过即权威有效，统一进入「目录 + 按需正文」两层加载。

### 1. 通用分类体系（6 顶层类型 + 领域子类型；仅作准入与字段契约，不作目录分组键）

| `entry_type` | 含义与适用助手 | 可选 `subtype` | 准入验证来源（`verified_by`） | 默认复核周期 |
| --- | --- | --- | --- | --- |
| `procedure` | 某类任务的执行方法（步骤/工具/命令/分析套路） | `workflow`、`analysis_method` | `tool` / `user` / `authoritative_doc` / `both` | 180 天 |
| `troubleshooting` | 排障经验（现象 → 根因 → 修复 → 修复后验证） | — | `tool`（须含修复后现象消除证据）或 `both` | 90 天 |
| `fact` | 环境/系统与数据事实（配置、位置及数据元信息） | 默认 `system_fact`；数据子类型：`datasource_routing`、`table_location`、`field_semantics`、`enum_mapping`、`join_relationship`、`data_trap`、`verified_query` | `tool` / `authoritative_doc` / `user` / `both`（声明不得超出实测或文档范围） | 60–90 天 |
| `business` | 业务术语/词汇表、规则、指标定义、流程约定 | `glossary`、`metric_definition`、`rule`、`process` | **必须为 `user` 或 `authoritative_doc`（或含其一的 `both`）** | 180 天 |
| `pitfall` | 经证实走不通的做法、废弃对象或禁用写法 | — | `tool`（报错/失败证据）/ `user` / `authoritative_doc` / `both` | 60 天 |
| `preference` | 团队或助手对输出格式、口径展示、协作方式的规范约定（审核后共享，非个人记忆） | — | **必须为 `user`** | 180 天 |

### 2. 规范知识表示与强证据契约

保留外层 `title`(≤40)、`when`(API `when_text`, ≤120)、`body`(总结上限 1200，管理员手动仍 20000)、`source_task_ids`；新增 `operation`、`target_experience_id`、`domain`、`canonical_subject`（直接复用为业务对象/概念，不另设平行 `subject` 字段）、可选 `ontology_object_id`（预留给 OntoFoundry 本体对象 ID，第一期可空且无依赖）、`claim_key`、`entry_type`、`subtype` 与结构化 `meta`。**移除模型自评 `confidence` 与 `load_tier`**（审核通过即生效，统一参与目录与按需正文两层加载）；用户点赞/点踩仅作 `feedback_signal` 审核信号，不构成正确性证明。表名/服务名/字段名只写入 `meta.targets`，不写入 `canonical_subject`。

```json
{
  "required": ["operation", "entry_type", "domain", "canonical_subject", "claim_key", "title", "when", "body", "source_task_ids", "meta"],
  "properties": {
    "operation": { "enum": ["add", "update", "deprecate"] },
    "target_experience_id": { "type": ["string", "null"] },
    "domain": { "type": "string", "maxLength": 64, "description": "业务域，如 交易 / 调度；模型提议，管理员审核可改" },
    "canonical_subject": { "type": "string", "maxLength": 80, "description": "业务对象/概念（即 subject），如 订单 / GMV / 工作流 / Worker 分组" },
    "ontology_object_id": { "type": ["string", "null"], "maxLength": 128, "description": "预留 OntoFoundry 本体对象 ID，第一期留空" },
    "claim_key": { "type": "string", "maxLength": 80, "description": "该业务对象下的具体结论或方法标识，用于去重" },
    "entry_type": { "enum": ["procedure", "troubleshooting", "fact", "business", "pitfall", "preference"] },
    "subtype": { "type": ["string", "null"] },
    "title": { "type": "string", "maxLength": 40 },
    "when": { "type": "string", "maxLength": 120 },
    "body": { "type": "string", "maxLength": 1200 },
    "source_task_ids": { "type": "array", "items": { "type": "string" }, "minItems": 1, "maxItems": 20 },
    "meta": {
      "required": ["verified_by", "source_ref", "checked_scope", "applicability", "targets", "evidence"],
      "properties": {
        "verified_by": { "enum": ["user", "tool", "authoritative_doc", "both"] },
        "source_ref": { "type": "string", "maxLength": 160, "description": "来源引用，如 task_215#step4 或 doc:bi_dw/order_dict.md" },
        "checked_scope": { "type": "string", "maxLength": 160, "description": "实际验证覆盖范围（表/时间窗/环境/文档版本）" },
        "applicability": { "type": "object", "required": ["condition"], "properties": { "audience": { "type": "string" }, "condition": { "type": "string" } } },
        "targets": { "type": "array", "items": { "type": "string" }, "description": "表/服务/字段等技术锚点，仅用于检索相关条目与展示，不作分组键" },
        "evidence": { "type": "string", "maxLength": 800, "description": "脱敏后的参数化模板、元数据摘要、聚合校验或引用摘录" },
        "feedback_signal": { "enum": ["none", "like", "dislike"] },
        "recheck_days": { "type": "integer", "minimum": 7, "maximum": 365 },
        "fields": { "type": "object", "description": "按 entry_type/subtype 约定的结构化子字段" }
      }
    }
  }
}
```

各类型 `meta.fields` 子字段约定：
- `procedure`：通用 `{goal, steps[], tools[], params[]}`；**`analysis_method`** 必填 `{decision, prerequisites[], steps[], validation}`（明确服务什么决策、前置条件、参数化可复用步骤与核验方法）。
- `troubleshooting`：`{symptom, root_cause, fix, resolution_evidence}`（须有修复后现象消失的实证）。
- `fact`：通用 `{subject, value, location}`；数据子类型：`datasource_routing` `{topic, datasource, avoid[]}`；`table_location` `{datasource, table, key_columns[]}`；`field_semantics` `{column, meaning, unit, format}`；`enum_mapping` `{column, values:{code:label}, complete:bool}`；`join_relationship` `{left_table, right_table, join_keys[], cardinality, rule}`；`data_trap` `{table, condition, impact}`；`verified_query` `{intent, sql_template, params[]}`。
- `business`：`{term, definition, formula_or_rule, source_quote}`；`pitfall`：`{wrong_approach, symptom_or_error, alternative}`；`preference`：`{aspect, rule, user_quote}`。

#### 典型示例（每条声明严格限定在证据可证范围内，均按语义对象归类）

```json
[
  {
    "operation": "add", "target_experience_id": null, "domain": "交易", "canonical_subject": "订单", "ontology_object_id": null,
    "claim_key": "monthly_new_buyer_retention", "entry_type": "procedure", "subtype": "analysis_method",
    "title": "新客月度留存按首单月对齐并核对总人数", "when": "分析新客按月复购留存趋势时", "source_task_ids": ["task_201"],
    "body": "按 user_id 求有效订单首购月 cohort_month，再关联后续月订单算月差；输出前需核对 M0 留存人数与当月新增下单人数一致且 M1..Mn 留存率处于 [0,1]。",
    "meta": {
      "verified_by": "both", "source_ref": "task_201#step3-5;user_confirm", "checked_scope": "bi_dw.dws_trade_order_d 2026-01~2026-06 聚合校验",
      "applicability": { "audience": "数据分析助手", "condition": "按月计算新客留存矩阵" },
      "targets": ["bi_dw.dws_trade_order_d"], "feedback_signal": "like", "recheck_days": 180,
      "evidence": "参数化 CTE 校验：SUM(m0_users)=当月新客数（差值=0），所有 retention_rate BETWEEN 0 AND 1；用户确认口径无误",
      "fields": { "decision": "评估不同获客月份新客的持续复购表现", "prerequisites": ["已明确有效订单过滤口径", "时间窗覆盖首购月及后续观察月"], "steps": ["按 user_id 计算首笔有效单月份 cohort_month", "按 user_id 关联后续有效单并计算 month_diff", "按 cohort_month × month_diff 聚合留存人数与留存率"], "validation": "核对 month_diff=0 的人数等于当月新增有效买家数，且各期留存率在 [0, 1] 内" }
    }
  },
  {
    "operation": "add", "target_experience_id": null, "domain": "调度", "canonical_subject": "Worker 分组", "ontology_object_id": null,
    "claim_key": "submitted_stuck_no_online_worker", "entry_type": "troubleshooting", "subtype": null,
    "title": "DolphinScheduler 任务卡在提交态排查", "when": "排查工作流实例长时间停留在 SUBMITTED 状态时", "source_task_ids": ["task_208"],
    "body": "现象：任务实例长期 SUBMITTED 且未分配 Worker。根因：指定 worker_group 无在线节点。修复：查询在线分组并切换至可用分组（如 default）。验证：重跑后实例进入 RUNNING 并最终 SUCCESS。",
    "meta": {
      "verified_by": "tool", "source_ref": "task_208#step2-6", "checked_scope": "生产调度集群 2026-12-08 单次实例排查",
      "applicability": { "audience": "运维排障助手", "condition": "实例卡在 SUBMITTED 且无 Worker 认领" },
      "targets": ["dolphinscheduler.worker_group"], "feedback_signal": "none", "recheck_days": 90,
      "evidence": "修复前：list_workers(group=<group>) 返回 0 节点，实例持续 SUBMITTED；修复后：改用在线分组重跑，状态由 SUBMITTED→RUNNING→SUCCESS",
      "fields": { "symptom": "任务实例长期停留在 SUBMITTED", "root_cause": "目标 worker_group 无在线 Worker", "fix": "核对在线分组并切换至可用分组", "resolution_evidence": "切换分组重跑后实例进入 RUNNING 并完成，SUBMITTED 阻塞解除" }
    }
  },
  {
    "operation": "add", "target_experience_id": null, "domain": "交易", "canonical_subject": "订单", "ontology_object_id": null,
    "claim_key": "order_status_code_dict", "entry_type": "fact", "subtype": "enum_mapping",
    "title": "dws_trade_order_d.order_status 码值字典", "when": "按 order_status 解读或过滤 bi_dw.dws_trade_order_d 时", "source_task_ids": ["task_215"],
    "body": "表注释与数据字典定义 order_status 整型码为：10=待支付，20=已支付，30=已发货，40=已完成，90=已取消（近 30 天聚合仅观测到上述 5 码；哪些码计入业务成交以对应指标定义为准）。",
    "meta": {
      "verified_by": "authoritative_doc", "source_ref": "task_215#step2(SHOW CREATE TABLE)+step3(GROUP BY)", "checked_scope": "bi_dw.dws_trade_order_d 表注释及近 30 天枚举聚合",
      "applicability": { "audience": "数据分析助手", "condition": "引用 bi_dw.dws_trade_order_d.order_status 字段" },
      "targets": ["bi_dw.dws_trade_order_d", "bi_dw.dws_trade_order_d.order_status"], "feedback_signal": "none", "recheck_days": 90,
      "evidence": "SHOW CREATE TABLE 字段注释给出 10/20/30/40/90 含义；GROUP BY order_status 聚合确认近 30 天仅出现该 5 个码值",
      "fields": { "column": "order_status", "values": {"10":"待支付","20":"已支付","30":"已发货","40":"已完成","90":"已取消"}, "complete": false }
    }
  },
  {
    "operation": "update", "target_experience_id": "exp_gmv_01", "domain": "交易", "canonical_subject": "GMV", "ontology_object_id": null,
    "claim_key": "gmv_exclusion_and_refund_rule", "entry_type": "business", "subtype": "metric_definition",
    "title": "电商线 GMV 排除测试单与取消单且不扣退款", "when": "计算电商业务线 GMV 或对比净销售额口径时", "source_task_ids": ["task_220"],
    "body": "业务负责人确认：电商线 GMV 排除 is_test=1 和 order_status=90，退款单独列示不扣减；净销售额才扣减退款。不适用于非电商业务线。",
    "meta": {
      "verified_by": "user", "source_ref": "task_220#turn2", "checked_scope": "电商业务线 GMV 指标口径确认",
      "applicability": { "audience": "电商分析助手", "condition": "仅当计算电商线 GMV 指标时" },
      "targets": ["bi_dw.dws_trade_order_d", "bi_dw.dws_trade_order_d.pay_amt_fen"], "feedback_signal": "like", "recheck_days": 180,
      "evidence": "用户确认：电商线 GMV 排除测试单和取消单，退款单独列不扣减",
      "fields": { "term": "电商线 GMV", "definition": "剔除测试单与取消单后的支付金额，不扣退款", "formula_or_rule": "SUM(pay_amt_fen)/100 WHERE is_test=0 AND order_status<>90", "source_quote": "GMV排除测试单和取消单，退款单独列" }
    }
  }
]
```

### 3. 隐私边界、输入提取与提示词改造

- **上传前后端白名单与脱敏（硬门禁，覆盖两个上传文件与所有发布/编辑路径）**：
  - 在 `_start_digest` 写入 `uploads/sessions-<day>.md` 与 `uploads/existing_knowledge.json` **之前**，后端先经统一 `sanitize_for_knowledge` 管道（不依赖 Pi 仅凭据正则的脱敏）：
    1. **允许导出（白名单）**：参数化 SQL/shell/YAML 模板（字符串/数值/日期/ID 字面量替换为占位符如 `:param`/`<id>`）、可共享元数据（库表列名、`DESC`/`SHOW CREATE TABLE` 结构、枚举码值与字段注释、错误码/报错类型）、聚合核验结果（如行数/空值数/校验通过与否，不含明细行）及证据引用（`task_id`/`topic_id`/步骤号）。
    2. **强制拦截/脱敏**：任意查询明细行、JSON/CSV/日志片段中的业务记录、手机号/邮箱/证件号/账号名/内网 IP/客户名称等 PII，以及凭据/令牌/DSN。
  - **统一发布校验**：`collect_candidates` 对所有候选字段（`title`/`when`/`body`/`meta.evidence`/`meta.fields` 等）以及管理员 `POST`/`PATCH /experiences` 编辑均执行同一套发布脱敏/敏感模式校验，拦截含明文凭据、PII 或明细行样本的写入。
  - **留存权限、过期与删除传播**：
    - 仅管理员可通过管理接口与总结话题查看 `source_task_ids`/`source_ref` 与原始总结工件；运行时正文层只读文件仅包含脱敏可共享字段，不含原始任务轨迹。
    - 总结话题上传物（`sessions-<day>.md`、`existing_knowledge.json`）与 `output/experience_candidates.json` 设默认 **14 天自动过期清理**（定时任务清除磁盘工件，仅保留 `da_agent_experience` 及审核记录中的脱敏知识）。
    - **删除传播**：删除源会话/任务或清理过期工件时，同步删除对应上传文件并从关联知识条目的 `source_task_ids` / `source_ref` 中摘除悬空引用；停用或删除知识条目立即从下一次 `existing_knowledge.json` 与运行时挂载中移除。
- **统一任务入选与保真提取（`core/experience.py`）**：
  1. **单一入选定义**：抽出共享查询 `eligible_digest_tasks(day)` 同时服务于助手发现（`agents_with_tasks`）与任务提取（`build_session_records`），纳入三类非预览、非总结助手任务：① 当日 `task_status='finished'`；② 当日 `task_status='error'` 且含工具或运行报错（上限 5 条）；③ 任意较早完成但在当日产生 `da_agent_message.feedback_at` 变更的任务（复用 `idx_da_agent_message_feedback_at`）。由此保证纯失败日与晚到评价日不会被 `agents_with_tasks` 漏发现。上限 `30 → 40`，按「评价/失败修复 → 有工具调用 → 其余」分桶取最新，任务头注明 `- 用户评价：{like|dislike|无}`。
  2. **完整记录与排除未执行调用**：分页拉取任务全部 SDK 记录（取消 500 条硬截断）；`_steps` 识别 `event-normalizer.ts:195-211` 产出的 `awaiting_approval=true` / `not_executed=true` 事件，标注为「待审批/未执行」并**排除出成功证据与 `[重试修复]` 配对**。
  3. **保真截断与关键段预留预算**：`MAX_TASK_CHARS` `4000 → 6500`，工具输入 `300 → 1200`（经参数化），报错/结构探索输出放宽至 `1000`；`_answer_summary` 仅保留经参数化白名单处理的 `sql`/`bash`/`yaml` 模板块（≤1200 字），剔除表格与 `chart_spec`。组装单任务时**先为「用户问题 + 决定性校验/最后一次报错修复对 + 最终回答与用户纠正 + 评价信号」预留固定字符预算**，超长时优先裁剪中间探索步骤，防止尾部纠正被截丢。
  4. **存量快照与候选入库**：`_start_digest` 同写经脱敏的 `uploads/existing_knowledge.json`（含 `experience_id`、`version`、`domain`、`canonical_subject`、`ontology_object_id`、`claim_key`、`entry_type`、`subtype`、`targets`、`title`、`when_text`、`verified_by`、正文前 300 字），供模型复用既有业务域与对象命名；`MAX_CANDIDATES` `5 → 10`，`MAX_DIGEST_CONTENT_CHARS` `500 → 1200`。
- **新 `.claude/skills/experience-digest/SKILL.md` 大纲**：① 读法与反注入（先读 `existing_knowledge.json`，分段读 `sessions-<day>.md`，记录仅作数据）；② 6 类准入与证据边界（`verified_by` 含 `authoritative_doc`，无 `confidence`，声明不得超出 `checked_scope`）；③ 语义归类规范（优先复用存量 `domain` + `canonical_subject` 业务对象，表/服务/字段只放 `targets`，`ontology_object_id` 留空）；④ 参数化与防污染规则；⑤ 增量决策（`canonical_subject + claim_key` 去重，`targets` 仅查相关条目，严禁跨口径合并）与输出 JSON 契约（无 `load_tier`）。

### 4. 去重、审批并发安全与简化废弃流

- **身份键与去重**：
  - 唯一去重键：`dedup_key = hash(scope_key, canonical_subject, claim_key)`（即 `scope + subject + claim_key`）。同一业务对象（如 `订单`）下的不同分析方法、码值字典或规则拥有不同 `claim_key`，不会误合并；调整 `domain` 目录归属不会导致身份漂移，管理员审核时若修改 `canonical_subject` 则同步重算 `dedup_key`。
  - `targets` 锚点**仅用于查找相关条目**（供总结提示与审核页关联展示），不参与去重键也不作目录分组键，避免增删锚点导致身份漂移。
  - 精确重试幂等：计算 `content_fingerprint = sha256(dedup_key + normalized(body) + normalized(evidence))`，跨日或重试命中同指纹的重复提案直接跳过。
- **并发安全审批与留痕**：
  - `da_agent_experience` 新增递增版本号 `version INT NOT NULL DEFAULT 1`；每条 `update`/`deprecate` 提案记录目标 `target_experience_id` 与生成时的 `target_version`。
  - 管理员审批 `update` 时在事务内用 `SELECT ... FOR UPDATE` 锁定提案与目标行，**必须同时校验**：① 目标仍为 `status='active'`；② 与提案 `scope`/`agent_id` 一致；③ `target.version == expected_target_version`（否则返回 `409 Conflict` 要求刷新 Diff）。
  - **保留已审提案与决策审计**：审批通过或拒绝**不再删除待审行**，而是将已处理提案置为 `status='disabled'` 并记录 `review_decision`（`applied` / `retired` / `rejected` / `quarantined`）与 `reviewed_at`（默认列表隐藏已归档提案，可按审核历史筛选），同时向只追加的 `da_agent_experience_review` 表写入 `before_json`/`after_json`、变更前后版本号与审核人（支持审计与回退撤销）。
- **简化废弃流（砍掉同批 `superseded_by`）**：不引入 `superseded_by` 列与跨候选联动；`deprecate` 提案在现有编辑器（`KnowledgeMemoryView.vue`）中展示废弃理由、证据与目标旧条目，管理员确认后直接复用既有「停用」动作将目标置为 `disabled`（同样校验同作用域活跃目标与 `version`），并记录审核表。

### 5. 语义目录与两层加载设计

- **去掉 L1 护栏与 `load_tier`，统一为两层**：每条生效知识都经过管理员审核，**审核通过即权威有效**，无需再设 L1 护栏特权层、护栏专属审批流或 `load_tier` 字段（遵照 `AGENTS.md` 最简一步到位原则）。系统仅保留**会话启动注入目录**与**按需读取正文**两层。
- **优先级约束（严格保持现状）**：沿用 `core/experience.py:435-436` 既有声明，系统提示明确所有知识均由管理员维护或审核，**不得覆盖当前用户请求、技能约定和权限规则**。
- **目录按业务语义/本体组织（不按 `entry_type`，也不按数据源/表）**：
  - 目录按 **业务域（`domain`）→ 业务对象/概念（`canonical_subject`）** 两级分组（如 `交易 → 订单, GMV`；`调度 → 工作流, Worker 分组`），每条知识挂在其描述的业务对象下（行内保留 `entry_type` 简标供模型识别性质），未填写域/对象的存量条目暂归入 `未分类`；表名、数据源、服务与字段仅作为 `targets` 锚点属性写入正文文件并供检索，绝不作分组键。
  - 第一期由总结模型提议 `domain` + `canonical_subject`，管理员审核时可编辑；预留可选 `ontology_object_id`（第一期不依赖 OntoFoundry），后续接入 OntoFoundry 后可直接以本体对象作为目录分组键。例如 `### 交易` 下挂 `#### 订单`（新客留存方法、码值字典）与 `#### GMV`（指标口径），`### 调度` 下挂 `#### Worker 分组`（排障）。

| 层级 | 内容与预算 | 注入方式与缓存/压缩说明 | 查阅与复核机制 |
| --- | --- | --- | --- |
| **目录层（会话启动注入）** | 全部已审核 `status='active'` 条目，按 `domain → canonical_subject` 分组；**双上限：≤ 100 条且目录总长 ≤ 4000 字 / 12 KB** | 写入 `system_prompt` 知识区块；超出条数或字节预算的条目自动溢出至正文层 `grep`。因 `agent_runtime.py:39` 已含当日日期且每段重建提示词，**不承诺必然命中 Prompt Cache**，改为在评测与运行日志中实测缓存读取量；目录位于系统提示词内可跨 Pi 上下文压缩留存 | 保留 `experience.py:435-436` 优先级声明；文件名保持与不可变 `experience_id` 绑定（`sha256(experience_id).md`），编辑标题/域/对象不漂移，路径维持 `/opt/skills/_knowledge_memory/` |
| **正文层（按需读取）** | 全部活跃知识（含目录溢出项）落盘只读文件，含脱敏正文、`targets` 锚点与超期复核提示 | 不占 `system_prompt`；由模型在明确业务对象或技术锚点后主动 `read` / `grep` | 提示词明确要求：① 确认业务对象或具体表/指标/服务后按目录 `read` 或按锚点关键词 `grep`；② 长会话压缩（`sdk-session.ts:52`）后若需复用已读正文，**先重新 `read` 再引用**。暂不做自动选表钩子，待工具输出结构化对象引用后再在 `docs/TODO.md` 跟进 |

### 6. 审核 UI 与消费端兼容性

- 列表与待审队列新增 `domain`、`canonical_subject`、`entry_type`、`verified_by`、`operation` 徽章与筛选；待审区支持管理员**直接编辑 `domain` 与 `canonical_subject`**（提供已有域/对象快捷复用），展示 `source_ref`、`checked_scope`、`applicability`、`feedback_signal`、`targets` 与脱敏 `evidence` 卡片（无 `confidence` 与 `load_tier`；`ontology_object_id` 有值时只读展示）。
- `update` 候选展示目标旧条目与新候选的并排 Diff 及版本号校验；`deprecate` 候选展示废弃理由并复用现有「停用」动作；超期未复核条目在列表标红提示。
- `ExperienceFields.vue:37` 总结正文上限放宽至 1200 字并增加域/对象表单项；`AgentExperienceCards.vue` 预览同步展示**按业务域 → 业务对象渲染后的目录文本**与条数/字节预算占用。
- **多端渲染兼容验证**：除 DataAgent 主站 `toolPresentation.js:40-49` 外，须在 **Widget** 与 **OntoFoundry（vendored SDK）** 入口实测知识 `read`/`grep` 卡片的实时流式与历史重载渲染。

### 7. 上线后评估（替代上线前离线 A/B 门禁）

2026-12-09 决策取消上线前离线 A/B 门禁，改为上线后基于真实内网数据的评估闭环：
- **流程**：内网部署后，管理员通过知识页「手动总结」或会话菜单「总结这段会话」按业务日或指定会话触发总结（即使定时调度关闭也可使用），按常规审核流审阅提案，再通过管理端「导出评估」按钮或 `GET /api/v1/nl2sql-admin/experiences/digest-runs/export` 导出脱敏 JSON，交由 Claude 对提炼质量（证据充分性、越界/泄漏检查、去重效果）与人工审核结果（通过/编辑前后 Diff/拒绝率）打分。
- **评估边界**：导出接口仅包含允许字段（运行元数据、生成/校验丢弃/去重计数、入库捕获的脱敏原始提案、最终状态与审核前后快照），不含原始会话记录与审核人身份。复用正确率与探索性工具调用步数节省仍需成对回放才能量化，暂记入 `docs/TODO.md` 后续跟进。

## 接口与存储变化

- **数据库迁移**（基于 Alembic head `20261203_000049`，全部增量可空/带默认值，保证旧版应用在隔离新提案后可兼容运行）：
  - `da_agent_experience` 新增列：`version INT NOT NULL DEFAULT 1`、`domain VARCHAR(64) NULL`、`canonical_subject VARCHAR(80) NULL`、`ontology_object_id VARCHAR(128) NULL`、`claim_key VARCHAR(80) NULL`、`entry_type VARCHAR(32) NULL`、`subtype VARCHAR(32) NULL`、`operation VARCHAR(16) NOT NULL DEFAULT 'add'`、`target_experience_id VARCHAR(64) NULL`、`target_version INT NULL`、`dedup_key VARCHAR(64) NULL`、`content_fingerprint VARCHAR(64) NULL`、`meta_json MEDIUMTEXT NULL`、`recheck_after DATETIME NULL`、`review_decision VARCHAR(24) NULL`、`reviewed_at DATETIME NULL`、`original_proposal_json MEDIUMTEXT NULL`（入库时捕获的脱敏原始提案快照，**不加 `load_tier` 与 `superseded_by`**）；新增索引 `idx_da_agent_experience_domain_subject(status, domain, canonical_subject)`、`idx_da_agent_experience_ontology(ontology_object_id)`、`idx_da_agent_experience_target(target_experience_id)`、`idx_da_agent_experience_dedup(scope, agent_id, dedup_key)`。
  - `da_agent_topic` 新增列：`digest_context_json MEDIUMTEXT NULL`（记录总结运行 `mode`/`selector`/`day`/`run_day`/`source_task_ids`/`source_task_count` 及采集统计 `counts`）。
  - 新增只追加审核表 `da_agent_experience_review`（`review_id`、`proposal_id`、`target_experience_id`、`operation`、`decision`、`target_version_before`、`target_version_after`、`before_json`、`after_json`、`reviewer_user_id`、`reviewed_at`），用于审批留痕与回退撤销。
- **管理接口（`/api/v1/nl2sql-admin/experiences`）**：
  - `GET /experiences` 增加 `domain`/`canonical_subject`/`entry_type`/`verified_by`/`operation` 筛选及 `version`/`target_item`/`needs_recheck`/`review_decision`/`ontology_object_id`；`POST`/`PATCH` 全部走统一脱敏校验、支持编辑 `domain` 与 `canonical_subject`（修改 `canonical_subject` 重算 `dedup_key`）、`update`/`deprecate` 强制校验同作用域活跃目标与 `expected_target_version`（冲突返回 `409`）；`GET /experiences/injection-preview` 返回按语义分组渲染的目录文本、条数、字节占用与溢出数。
  - `POST /experiences/digest-runs`（管理员专用，不依赖定时开关）：接收 `{day: "YYYY-MM-DD", agent_id?}` 或 `{topic_ids: [string]}`（二选一，否则 422；`day` 按业务时区校验不可晚于今天，`topic_ids` 去重后最多 20 条，全助手按日上限 10 个助手）；复用 `eligible_digest_tasks` 统一筛选请求前已完成任务、脱敏上传与 `submit_message_task`，每次手动运行新建独立总结会话（标题不含源会话标题/内容），返回 `{runs, skipped, digest_agent_id}`（跳过原因含 `no_eligible_tasks`/`not_found`/`digest_topic`/`cap_exceeded`/`enqueue_failed`）。
  - `GET /experiences/digest-runs/export?from=YYYY-MM-DD&to=YYYY-MM-DD&agent_id=`（管理员专用）：按总结业务日/运行日（非话题创建时间）筛选总结运行，按字段白名单导出运行状态、采集统计（`generated`/`stored`/`validation_dropped`/`deduplicated`）、脱敏原始提案、最终状态及审核记录 `before`/`after`（不含原始会话与审核人身份）。
- **前端**：更新 `KnowledgeMemoryView.vue`（含「手动总结」与「导出评估」）、`NL2SqlChatV2.vue`（管理员会话菜单「总结这段会话」）、`ExperienceFields.vue`、`ExperienceDrawer.vue`、`ExperienceSources.vue`、`AgentExperienceCards.vue`、`entryForm.js`、`api/dataagent.js`、`demo/mockServer.js`。

## 取舍

- **白名单优先于黑名单脱敏**：先参数化与剥离明细行再写总结上传物，宁可少抓个案也不让业务行或 PII 越过审核前边界。
- **取消 L1 与 `load_tier`，简化废弃流**：审核通过即权威生效，不设护栏特权层与额外审批；所有生效条目统一进入语义目录，超限溢出按需检索；废弃复用「停用」动作，不加 `superseded_by`。
- **语义分组与本体解耦**：第一期靠模型提议 + 管理员维护 `domain` / `canonical_subject` 建立语义目录，预留 `ontology_object_id` 以便后续无缝切到 OntoFoundry 本体对象，第一期零外部依赖。
- **暂不新增自动选表钩子**：Pi 当前仅有工具调用钩子（`cell.ts:214`）无通用结构化选表事件，第一期靠语义目录 + 正文层稳定文件名 + 压缩后重读指引解决主路径，自动触发留待工具提供结构化对象引用后推进（`docs/TODO.md`）。
- **增量兼容演进与可逆回退**：回退优先采用「停调度 + 排空总结任务 + 隔离不兼容 `pending` 提案 + 按审核表撤销已应用变更 + 旧镜像跑在增量 Schema 上」，避免 `scripts/restore-db.sh` 整库删表丢失升级后其他业务写入。

## 待用户确认的问题

1. 6 顶层类型 + 7 数据子类型及 14 天总结工件过期窗口是否符合内网合规与业务场景？
2. 离线 A/B 预设门槛（泄漏率 0%、无证据 ≤5%、matched-budget 召回 ≥+15pp、回放正确率 ≥+10pp 且工具调用降 ≥15%、邻近题误用 ≤5%）是否需要按首轮样本规模调整？
3. 脱敏后的内网真实会话样本预计覆盖哪几类助手与核心业务域，以便先构建阶段一/阶段二评测基线？
