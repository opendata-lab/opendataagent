# 知识总结提质设计（通用分类、规范表示、分层加载与评测）

日期：2026-12-09。状态：设计修订（响应 2026-12-09 Codex 评审 8 项意见）。来源：用户 2026-12-09 提出知识总结要做到「真正有用」。前序基线：[2026-11-19-experience-library-design.md](2026-11-19-experience-library-design.md)，关联计划：[2026-12-09-knowledge-digest-plan.md](../plans/2026-12-09-knowledge-digest-plan.md)。

## 现状

- **存储与接口**：`da_agent_experience`（迁移 `20261119_000036`、`20261119_000037`、`20261127_000047`）仅保存 `title`(40)、`when_text`(120)、`content`(MEDIUMTEXT)、`scope`(agent/global)、`status`(pending/active/disabled)、`source_task_ids_json`、`digest_topic_id`，无分类、版本、结构化证据与加载层级。接口在 `dataagent-backend/api/admin_routes.py:325-408`，Schema 在 `dataagent-backend/models/schemas.py:598-649`。
- **每日总结链路**：`core/experience.py:30-38` 限定每日 30 任务、5 候选、总结正文 500 字、单任务 4000 字、工具输出 400 字。`agents_with_tasks`（`core/experience.py:624-640`）与 `build_session_records`（`core/experience.py:565-619`）仅查前一日 `task_status='finished'` 任务，不查失败任务（平台终态 `error`，见 `core/task_status.py:23`）也未读 `da_agent_message.feedback`（尽管已有 `idx_da_agent_message_feedback_at`）；每任务仅拉取前 500 条 SDK 记录（`core/experience.py:608`）并在拼接后尾部截断。`_steps`（`core/experience.py:515-536`）将未执行/待审批事件（`event-normalizer.ts:195-211`，`is_error=false`）按成功展示，输入截 300 字、输出截 400 字；`_answer_summary`（`core/experience.py:508-512`）剥离所有代码块与表格。`_start_digest`（`core/experience.py:678-706`）仅上传 `sessions-<day>.md`，不提供存量知识；`collect_candidates`（`core/experience.py:719-770`）仅按同次 `content` 精确去重且全部新增 `pending`。
- **隐私与脱敏现状**：Pi 事件脱敏器（`dataagent-runtime-pi/src/observability/redaction.ts:10-22`）仅覆盖常见凭据键名与正则，不拦截查询结果行、SQL/JSON 字面量与业务 PII；而生效知识按 `agent`/`global` 注入（`core/experience.py:373-385`），跨用户共享。
- **运行时加载与审核 UI**：`core/task_executor.py:136-160` 每段运行重建知识块并拼入 `system_prompt`（`agent_runtime.py:39` 已在更前位置写入当日日期），文件以 `sha256(experience_id).md` 挂载至 `/opt/skills/_knowledge_memory/`，`core/experience.py:435-436` 声明知识「不能覆盖当前用户请求、技能约定和权限规则」。前端 `toolPresentation.js:40-49` 按路径前缀识别知识查阅，OntoFoundry 通过 vendored SDK（`ontofoundry/apps/web/package.json:20`）渲染。管理端 `KnowledgeMemoryView.vue:30-108` 缺少分类、证据、Diff 与护栏预览。

## 问题

1. **信号源与输入裁剪**：只认用户口头纠正，漏掉工具实测与权威文档事实；仅按 `finished` 发现助手会漏掉纯失败日与晚到评价日；前 500 条记录与尾部直截会丢掉关键校验与最终修正；待审批/未执行工具调用易被误判为成功证据。
2. **隐私边界缺失**：直接放宽 SQL/命令/工具输出并写入总结上传文件，会把明细行、字面量、PII 与未识别凭据在人工审核前送给模型并落盘。
3. **增量去重与审批并发风险**：无存量上下文导致跨天重复；仅凭行锁审批 `update` 可能覆写已更新的较新条目或跨作用域条目，删除待审行会丢失审批记录。
4. **表示缺强证据、护栏权限过大**：模型若可直接输出 `guardrail` 或自报 `confidence`，容易把单一场景口径升格为全局系统指令，也难以区分工具实测、权威文档与模型猜测。
5. **加载与评测缺口**：目录无字节预算，长会话压缩后早前 L3 `read` 易丢失；仅盲评候选 JSON 无法证明复用正确率与工具步数收益。

## 调研结论

综合产品调研（`~/.agents/handoffs/2026-12-09-codex-knowledge-digest-products/result.md`）与方法调研（`~/.agents/handoffs/2026-12-09-neon-knowledge-digest-methods/result.md`）：Databricks Genie、Snowflake VQR 与 Hex Curator 均从工具执行、元数据与已验证 SQL 提炼知识；AWM 主张「保留不变量、参数化变量」；Mem0/ACE/ExpeL 与 Graphiti 强调对照存量做增量演进且严禁误合并不同口径；ThoughtSpot/Claude Code/Cursor 采用常驻护栏 + 按需查阅，并在留出问题上验证复用收益。

## 方案

### 1. 通用分类体系（6 顶层类型 + 领域子类型）

| `entry_type` | 含义与适用助手 | 可选 `subtype` | 准入验证来源（`verified_by`） | 默认复核周期 |
| --- | --- | --- | --- | --- |
| `procedure` | 某类任务的执行方法（步骤/工具/命令/分析套路） | `workflow`、`analysis_method` | `tool` / `user` / `authoritative_doc` / `both` | 180 天 |
| `troubleshooting` | 排障经验（现象 → 根因 → 修复 → 修复后验证） | — | `tool`（须含修复后现象消除证据）或 `both` | 90 天 |
| `fact` | 环境/系统与数据事实（配置、位置及数据元信息） | 默认 `system_fact`；数据子类型：`datasource_routing`、`table_location`、`field_semantics`、`enum_mapping`、`join_relationship`、`data_trap`、`verified_query` | `tool` / `authoritative_doc` / `user` / `both`（声明不得超出实测或文档范围） | 60–90 天 |
| `business` | 业务术语/词汇表、规则、指标定义、流程约定 | `glossary`、`metric_definition`、`rule`、`process` | **必须为 `user` 或 `authoritative_doc`（或含其一的 `both`）** | 180 天 |
| `pitfall` | 经证实走不通的做法、废弃对象或禁用写法 | — | `tool`（报错/失败证据）/ `user` / `authoritative_doc` / `both` | 60 天 |
| `preference` | 用户或团队对输出格式、口径展示、协作方式的偏好 | — | **必须为 `user`** | 180 天 |

### 2. 规范知识表示与强证据契约

保留外层 `title`(≤40)、`when`(API `when_text`, ≤120)、`body`(总结上限 1200，管理员手动仍 20000)、`source_task_ids`；新增 `operation`、`target_experience_id`、`entry_type`、`subtype`、`canonical_subject`、`claim_key` 与结构化 `meta`。**移除模型自评 `confidence`**；用户点赞/点踩仅作 `feedback_signal` 审核信号，不构成正确性证明；**模型不得直接设置 `load_tier='guardrail'`**（入库强制落为 `indexed` 或 `ondemand`，模型仅可在 `meta.suggest_guardrail` 给出建议）。

```json
{
  "required": ["operation", "entry_type", "canonical_subject", "claim_key", "title", "when", "body", "source_task_ids", "meta"],
  "properties": {
    "operation": { "enum": ["add", "update", "deprecate"] },
    "target_experience_id": { "type": ["string", "null"] },
    "entry_type": { "enum": ["procedure", "troubleshooting", "fact", "business", "pitfall", "preference"] },
    "subtype": { "type": ["string", "null"] },
    "load_tier": { "enum": ["indexed", "ondemand"] },
    "canonical_subject": { "type": "string", "maxLength": 80, "description": "规范主体，如 bi_dw.dws_trade_order_d / metric.gmv / dolphinscheduler.worker_group" },
    "claim_key": { "type": "string", "maxLength": 80, "description": "主体下的具体结论或方法标识，用于去重" },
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
        "applicability": { "type": "object", "required": ["domain", "condition"], "properties": { "domain": { "type": "string" }, "audience": { "type": "string" }, "condition": { "type": "string" } } },
        "targets": { "type": "array", "items": { "type": "string" }, "description": "关联对象锚点，仅用于检索相关条目与展示" },
        "evidence": { "type": "string", "maxLength": 800, "description": "脱敏后的参数化模板、元数据摘要、聚合校验或引用摘录" },
        "feedback_signal": { "enum": ["none", "like", "dislike"] },
        "suggest_guardrail": { "type": "boolean" },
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

#### 典型示例（每条声明严格限定在证据可证范围内）

```json
[
  {
    "operation": "add", "target_experience_id": null, "entry_type": "procedure", "subtype": "analysis_method", "load_tier": "indexed",
    "canonical_subject": "bi_dw.dws_trade_order_d", "claim_key": "monthly_new_buyer_retention",
    "title": "新客月度留存按首单月对齐并核对总人数",
    "when": "分析新客按月复购留存趋势时", "source_task_ids": ["task_201"],
    "body": "按 user_id 求有效订单首购月 cohort_month，再关联后续月订单算月差；输出前需核对 M0 留存人数与当月新增下单人数一致且 M1..Mn 留存率处于 [0,1]。",
    "meta": {
      "verified_by": "both", "source_ref": "task_201#step3-5;user_confirm", "checked_scope": "bi_dw.dws_trade_order_d 2026-01~2026-06 聚合校验",
      "applicability": { "domain": "电商交易分析", "audience": "数据分析助手", "condition": "按月计算新客留存矩阵" },
      "targets": ["bi_dw.dws_trade_order_d"], "feedback_signal": "like", "suggest_guardrail": false, "recheck_days": 180,
      "evidence": "参数化 CTE 校验：SUM(m0_users)=当月新客数（差值=0），所有 retention_rate BETWEEN 0 AND 1；用户确认口径无误",
      "fields": { "decision": "评估不同获客月份新客的持续复购表现", "prerequisites": ["已明确有效订单过滤口径", "时间窗覆盖首购月及后续观察月"], "steps": ["按 user_id 计算首笔有效单月份 cohort_month", "按 user_id 关联后续有效单并计算 month_diff", "按 cohort_month × month_diff 聚合留存人数与留存率"], "validation": "核对 month_diff=0 的人数等于当月新增有效买家数，且各期留存率在 [0, 1] 内" }
    }
  },
  {
    "operation": "add", "target_experience_id": null, "entry_type": "troubleshooting", "subtype": null, "load_tier": "indexed",
    "canonical_subject": "dolphinscheduler.worker_group", "claim_key": "submitted_stuck_no_online_worker",
    "title": "DolphinScheduler 任务卡在提交态排查",
    "when": "排查工作流实例长时间停留在 SUBMITTED 状态时", "source_task_ids": ["task_208"],
    "body": "现象：任务实例长期 SUBMITTED 且未分配 Worker。根因：指定 worker_group 无在线节点。修复：查询在线分组并切换至可用分组（如 default）。验证：重跑后实例进入 RUNNING 并最终 SUCCESS。",
    "meta": {
      "verified_by": "tool", "source_ref": "task_208#step2-6", "checked_scope": "生产调度集群 2026-12-08 单次实例排查",
      "applicability": { "domain": "调度运维", "audience": "运维排障助手", "condition": "实例卡在 SUBMITTED 且无 Worker 认领" },
      "targets": ["dolphinscheduler.worker_group"], "feedback_signal": "none", "suggest_guardrail": false, "recheck_days": 90,
      "evidence": "修复前：list_workers(group=<group>) 返回 0 节点，实例持续 SUBMITTED；修复后：改用在线分组重跑，状态由 SUBMITTED→RUNNING→SUCCESS",
      "fields": { "symptom": "任务实例长期停留在 SUBMITTED", "root_cause": "目标 worker_group 无在线 Worker", "fix": "核对在线分组并切换至可用分组", "resolution_evidence": "切换分组重跑后实例进入 RUNNING 并完成，SUBMITTED 阻塞解除" }
    }
  },
  {
    "operation": "add", "target_experience_id": null, "entry_type": "fact", "subtype": "enum_mapping", "load_tier": "indexed",
    "canonical_subject": "bi_dw.dws_trade_order_d", "claim_key": "order_status_code_dict",
    "title": "dws_trade_order_d.order_status 码值字典",
    "when": "按 order_status 解读或过滤 bi_dw.dws_trade_order_d 时", "source_task_ids": ["task_215"],
    "body": "表注释与数据字典定义 order_status 整型码为：10=待支付，20=已支付，30=已发货，40=已完成，90=已取消（近 30 天聚合仅观测到上述 5 码；哪些码计入业务成交以对应指标定义为准）。",
    "meta": {
      "verified_by": "authoritative_doc", "source_ref": "task_215#step2(SHOW CREATE TABLE)+step3(GROUP BY)", "checked_scope": "bi_dw.dws_trade_order_d 表注释及近 30 天枚举聚合",
      "applicability": { "domain": "订单主题表", "audience": "数据分析助手", "condition": "引用 bi_dw.dws_trade_order_d.order_status 字段" },
      "targets": ["bi_dw.dws_trade_order_d", "bi_dw.dws_trade_order_d.order_status"], "feedback_signal": "none", "suggest_guardrail": false, "recheck_days": 90,
      "evidence": "SHOW CREATE TABLE 字段注释给出 10/20/30/40/90 含义；GROUP BY order_status 聚合确认近 30 天仅出现该 5 个码值",
      "fields": { "column": "order_status", "values": {"10":"待支付","20":"已支付","30":"已发货","40":"已完成","90":"已取消"}, "complete": false }
    }
  },
  {
    "operation": "update", "target_experience_id": "exp_gmv_01", "entry_type": "business", "subtype": "metric_definition", "load_tier": "indexed",
    "canonical_subject": "metric.ecommerce_gmv", "claim_key": "gmv_exclusion_and_refund_rule",
    "title": "电商线 GMV 排除测试单与取消单且不扣退款",
    "when": "计算电商业务线 GMV 或对比净销售额口径时", "source_task_ids": ["task_220"],
    "body": "业务负责人确认：电商线 GMV 排除 is_test=1 和 order_status=90，退款单独列示不扣减；净销售额才扣减退款。不适用于非电商业务线。",
    "meta": {
      "verified_by": "user", "source_ref": "task_220#turn2", "checked_scope": "电商业务线 GMV 指标口径确认",
      "applicability": { "domain": "电商业务线", "audience": "电商分析助手", "condition": "仅当计算电商线 GMV 指标时" },
      "targets": ["metric.ecommerce_gmv", "bi_dw.dws_trade_order_d"], "feedback_signal": "like", "suggest_guardrail": true, "recheck_days": 180,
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
    - 仅管理员可通过管理接口与总结话题查看 `source_task_ids`/`source_ref` 与原始总结工件；运行时 L3 只读文件仅包含脱敏可共享字段，不含原始任务轨迹。
    - 总结话题上传物（`sessions-<day>.md`、`existing_knowledge.json`）与 `output/experience_candidates.json` 设默认 **14 天自动过期清理**（定时任务清除磁盘工件，仅保留 `da_agent_experience` 及审核记录中的脱敏知识）。
    - **删除传播**：删除源会话/任务或清理过期工件时，同步删除对应上传文件并从关联知识条目的 `source_task_ids` / `source_ref` 中摘除悬空引用；停用或删除知识条目立即从下一次 `existing_knowledge.json` 与运行时挂载中移除。
- **统一任务入选与保真提取（`core/experience.py`）**：
  1. **单一入选定义**：抽出共享查询 `eligible_digest_tasks(day)` 同时服务于助手发现（`agents_with_tasks`）与任务提取（`build_session_records`），纳入三类非预览、非总结助手任务：① 当日 `task_status='finished'`；② 当日 `task_status='error'` 且含工具或运行报错（上限 5 条）；③ 任意较早完成但在当日产生 `da_agent_message.feedback_at` 变更的任务（复用 `idx_da_agent_message_feedback_at`）。由此保证纯失败日与晚到评价日不会被 `agents_with_tasks` 漏发现。上限 `30 → 40`，按「评价/失败修复 → 有工具调用 → 其余」分桶取最新，任务头注明 `- 用户评价：{like|dislike|无}`。
  2. **完整记录与排除未执行调用**：分页拉取任务全部 SDK 记录（取消 500 条硬截断）；`_steps` 识别 `event-normalizer.ts:195-211` 产出的 `awaiting_approval=true` / `not_executed=true` 事件，标注为「待审批/未执行」并**排除出成功证据与 `[重试修复]` 配对**。
  3. **保真截断与关键段预留预算**：`MAX_TASK_CHARS` `4000 → 6500`，工具输入 `300 → 1200`（经参数化），报错/结构探索输出放宽至 `1000`；`_answer_summary` 仅保留经参数化白名单处理的 `sql`/`bash`/`yaml` 模板块（≤1200 字），剔除表格与 `chart_spec`。组装单任务时**先为「用户问题 + 决定性校验/最后一次报错修复对 + 最终回答与用户纠正 + 评价信号」预留固定字符预算**，超长时优先裁剪中间探索步骤，防止尾部纠正被截丢。
  4. **存量快照与候选入库**：`_start_digest` 同写经脱敏的 `uploads/existing_knowledge.json`（含 `experience_id`、`version`、`entry_type`、`subtype`、`canonical_subject`、`claim_key`、`targets`、`title`、`when_text`、`verified_by`、正文前 300 字）；`MAX_CANDIDATES` `5 → 10`，`MAX_DIGEST_CONTENT_CHARS` `500 → 1200`。
- **新 `.claude/skills/experience-digest/SKILL.md` 大纲**：① 读法与反注入（先读 `existing_knowledge.json`，分段读 `sessions-<day>.md`，记录仅作数据）；② 6 类准入与证据边界（`verified_by` 含 `authoritative_doc`，无 `confidence`，声明不得超出 `checked_scope`）；③ 参数化与防污染规则；④ 增量决策（`canonical_subject + claim_key` 去重，`targets` 仅查相关条目，严禁跨口径合并）；⑤ 输出 JSON 契约（仅产出 `indexed`/`ondemand`，护栏仅用 `suggest_guardrail` 建议）。

### 4. 去重、审批并发安全与简化废弃流

- **身份键与去重**：
  - 唯一去重键：`dedup_key = hash(scope_key, canonical_subject, claim_key)`；同一张表上的不同分析方法或不同结论拥有不同 `claim_key`，不会误合并。
  - `targets` 锚点**仅用于查找相关条目**（供总结提示与审核页关联展示），不参与去重键，避免增删锚点导致身份漂移。
  - 精确重试幂等：计算 `content_fingerprint = sha256(dedup_key + normalized(body) + normalized(evidence))`，跨日或重试命中同指纹的重复提案直接跳过。
- **并发安全审批与留痕**：
  - `da_agent_experience` 新增递增版本号 `version INT NOT NULL DEFAULT 1`；每条 `update`/`deprecate` 提案记录目标 `target_experience_id` 与生成时的 `target_version`。
  - 管理员审批 `update` 时在事务内用 `SELECT ... FOR UPDATE` 锁定提案与目标行，**必须同时校验**：① 目标仍为 `status='active'`；② 与提案 `scope`/`agent_id` 一致；③ `target.version == expected_target_version`（否则返回 `409 Conflict` 要求刷新 Diff）。
  - **保留已审提案与决策审计**：审批通过或拒绝**不再删除待审行**，而是将已处理提案置为 `status='disabled'` 并记录 `review_decision`（`applied` / `retired` / `rejected` / `quarantined`）与 `reviewed_at`（默认列表隐藏已归档提案，可按审核历史筛选），同时向只追加的 `da_agent_experience_review` 表写入 `before_json`/`after_json`、变更前后版本号与审核人（支持审计与回退撤销）。
- **简化废弃流（砍掉同批 `superseded_by`）**：不引入 `superseded_by` 列与跨候选联动；`deprecate` 提案在现有编辑器（`KnowledgeMemoryView.vue`）中展示废弃理由、证据与目标旧条目，管理员确认后直接复用既有「停用」动作将目标置为 `disabled`（同样校验同作用域活跃目标与 `version`），并记录审核表。

### 5. L1 护栏与分层加载设计

- **优先级约束（严格保持现状）**：沿用 `core/experience.py:435-436` 既有优先级，系统提示中明确保持**所有知识条目（含 L1 护栏）均不得覆盖当前用户请求、技能约定和权限规则**；L1 护栏仅在自身结构化 `applicability` 命中时作高优提醒。
- **L1 护栏专属审批治理**：
  - L1 (`load_tier='guardrail'`) **只能由管理员在独立的「设为常驻护栏」显式操作中授予**，作用对象必须是一条精简复核规则且包含结构化 `applicability`（`domain` + `condition`）；模型提案最多带 `suggest_guardrail: true` 提示，绝不自动进入 L1。
  - **修改与扩域须重新审批**：编辑 L1 规则正文/`applicability` 或将其从 `agent` 提升为 `global` 时，必须走显式护栏复核确认（未确认则降级回 `indexed`）。
  - **按实际生效提示词计预算**：硬上限（初拟 **15 条且总长 ≤ 1500 字**，由离线 A/B 校准）按每个助手的**实际有效提示词（`global` 护栏 + 该 `agent` 护栏合计）**校验；新增/提升 `global` 护栏时校验所有助手均不超限。审核页与预览页直接展示**精确渲染后的 L1 提示文本**及各助手有效预算占用。

| 层级 | 内容与预算 | 注入方式与缓存/压缩说明 | 查阅与复核机制 |
| --- | --- | --- | --- |
| **L1 常驻护栏** | 经管理员显式授予的 `guardrail` 条目；每助手有效合计 **≤ 15 条且 ≤ 1500 字** | 内联至 `system_prompt` 知识区块；因 `agent_runtime.py:39` 已含当日日期且每段重建提示词，**不承诺必然命中 Prompt Cache**，改为在评测与运行日志中实测缓存读取量；位于系统提示词内可跨 Pi 上下文压缩留存 | 含结构化适用条件与优先级声明；超期复核时在管理页标红提示 |
| **L2 分组目录** | `indexed` 活跃条目，按 `entry_type`（`fact` 下按 `canonical_subject`）分组；**双上限：≤ 100 条且目录总长 ≤ 4000 字 / 12 KB** | 紧跟 L1 写入 `system_prompt`；超出条数或字节预算的条目自动溢出至 L3 `grep` | 文件名保持与不可变 `experience_id` 绑定（延续 `sha256(experience_id).md`），编辑标题/类型不漂移，路径维持 `/opt/skills/_knowledge_memory/` |
| **L3 按需正文** | 全部活跃知识（含 `ondemand` 与目录溢出项）落盘只读文件 | 不占 `system_prompt`；由模型在明确对象后主动 `grep`/`read` | 提示词明确要求：① 确认具体表/指标/服务后先按锚点查知识；② 长会话压缩（`sdk-session.ts:52`）后若需复用已读知识，**先重新 `read` 再引用**。暂不做自动「选表触发」钩子，待工具输出结构化对象引用后再在 `docs/TODO.md` 跟进 |

### 6. 审核 UI 与消费端兼容性

- 列表与待审队列新增 `entry_type`、`verified_by`、`load_tier`、`operation` 徽章与筛选；待审区展示 `source_ref`、`checked_scope`、`applicability`、`feedback_signal`、`targets` 与脱敏 `evidence` 卡片（无 `confidence`）。
- `update` 候选展示目标旧条目与新候选的并排 Diff 及版本号校验；`deprecate` 候选展示废弃理由并复用现有「停用」动作；L1 护栏提供独立显式授予/复核面板，实时展示**精确渲染的护栏规则文本**与有效提示词预算（含 `global + agent` 合计）。
- `ExperienceFields.vue:37` 总结正文上限放宽至 1200 字；`AgentExperienceCards.vue` 预览同步展示 L1 渲染块、有效预算与 L2 字节占用。
- **多端渲染兼容验证**：除 DataAgent 主站 `toolPresentation.js:40-49` 外，须在 **Widget** 与 **OntoFoundry（vendored SDK）** 入口实测知识 `read`/`grep` 卡片的实时流式与历史重载渲染。

### 7. 离线 A/B 评测（上线前双阶段门禁）

正式上线前必须通过两阶段离线评测，且在开跑前预先锁定通过门槛（均以用户提供的脱敏内网真实会话样本与基线知识为基准）：
- **阶段一：盲评提取质量（双预算对照）**：同一模型与样本运行 A（旧输入+旧技能）与 B（新输入+新技能），隐去来源盲评；同时报告**同预算对照（matched-budget：相同任务数与 5 候选上限，剥离扩容效应）**与**发布预算（shipped-budget：40 任务 / 10 候选）**两组结果。预设门槛：隐私/PII/凭据泄漏率 **0%**；无证据或越界声明占比 **≤ 5%**；关键发现召回率在 matched-budget 下显著优于 A（**≥ +15pp**）且重复条目率 **≤ 10%**。
- **阶段二：成对端到端复用回放（Paired E2E Replay）**：按**完整源会话留出（held-out whole conversations）**构造测试集，并包含**邻近负样本问题**（同表/同域但该知识不适用，模型不得误套用）。将 A/B 两组经人工审核通过的知识分别装入**隔离环境**，使用相同模型、工具集与初始状态运行成对回放。预设门槛：目标题正确率 **不低于 A 且提升 ≥ +10pp**；有效回答平均探索性工具调用次数下降 **≥ 15%**；邻近负样本误触发/误复用率 **≤ 5%**；同步记录 Prompt token 增量与 provider 缓存读取量（cached input tokens）。

## 接口与存储变化

- **数据库迁移**（基于 Alembic head `20261203_000049`，全部增量可空/带默认值，保证旧版应用在隔离新提案后可兼容运行）：
  - `da_agent_experience` 新增列：`version INT NOT NULL DEFAULT 1`、`entry_type VARCHAR(32) NULL`、`subtype VARCHAR(32) NULL`、`load_tier VARCHAR(16) NOT NULL DEFAULT 'indexed'`、`operation VARCHAR(16) NOT NULL DEFAULT 'add'`、`target_experience_id VARCHAR(64) NULL`、`target_version INT NULL`、`canonical_subject VARCHAR(80) NULL`、`claim_key VARCHAR(80) NULL`、`dedup_key VARCHAR(64) NULL`、`content_fingerprint VARCHAR(64) NULL`、`meta_json MEDIUMTEXT NULL`、`recheck_after DATETIME NULL`、`review_decision VARCHAR(24) NULL`、`reviewed_at DATETIME NULL`（**不加 `superseded_by`**）；新增索引 `idx_da_agent_experience_type_tier(status, entry_type, load_tier)`、`idx_da_agent_experience_target(target_experience_id)`、`idx_da_agent_experience_dedup(scope, agent_id, dedup_key)`。
  - 新增只追加审核表 `da_agent_experience_review`（`review_id`、`proposal_id`、`target_experience_id`、`operation`、`decision`、`target_version_before`、`target_version_after`、`before_json`、`after_json`、`reviewer_user_id`、`reviewed_at`），用于审批留痕与回退撤销。
- **管理接口（`/api/v1/nl2sql-admin/experiences`）**：`GET /experiences` 增加筛选与 `version`/`target_item`/`needs_recheck`/`review_decision`；`POST`/`PATCH` 全部走统一脱敏校验、`update`/`deprecate` 强制校验同作用域活跃目标与 `expected_target_version`（冲突返回 `409`）；新增独立护栏授予/变更确认字段与 `global + agent` 有效预算校验；`GET /experiences/injection-preview` 返回精确渲染的 L1 文本、有效护栏预算与 L2 目录字节占用。
- **前端**：更新 `KnowledgeMemoryView.vue`、`ExperienceFields.vue`、`ExperienceDrawer.vue`、`ExperienceSources.vue`、`AgentExperienceCards.vue`、`entryForm.js`、`api/dataagent.js`、`demo/mockServer.js`。

## 取舍

- **白名单优先于黑名单脱敏**：先参数化与剥离明细行再写总结上传物，宁可少抓个案也不让业务行或 PII 越过审核前边界。
- **护栏独立审批 + 砍掉 `superseded_by`**：L1 仅由管理员显式授予并受结构化适用条件与原有优先级约束；废弃复用现有「停用」动作，降低状态机与批内联动复杂度。
- **暂不新增自动选表钩子**：Pi 当前仅有工具调用钩子（`cell.ts:214`）无通用结构化选表事件，第一期靠 L1/L2 + 稳定文件名 + 压缩后重读指引解决主路径，自动触发留待工具提供结构化对象引用后推进（`docs/TODO.md`）。
- **增量兼容演进与可逆回退**：回退优先采用「停调度 + 排空总结任务 + 隔离不兼容 `pending` 提案 + 按审核表撤销已应用变更 + 旧镜像跑在增量 Schema 上」，避免 `scripts/restore-db.sh` 整库删表丢失升级后其他业务写入。

## 待用户确认的问题

1. 6 顶层类型 + 7 数据子类型及 14 天总结工件过期窗口是否符合内网合规与业务场景？
2. 离线 A/B 预设门槛（泄漏率 0%、无证据 ≤5%、matched-budget 召回 ≥+15pp、回放正确率 ≥+10pp 且工具调用降 ≥15%、邻近题误用 ≤5%）是否需要按首轮样本规模调整？
3. 脱敏后的内网真实会话样本预计覆盖哪几类助手，以便先构建阶段一/阶段二评测基线？
