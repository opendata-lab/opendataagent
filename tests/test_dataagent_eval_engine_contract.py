from __future__ import annotations

import copy
import datetime as dt
import importlib.util
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
RUNNERS = {
    "builtin": REPO_ROOT / "tools" / "dataagent-evals" / "builtin" / "run.py",
    "deepeval": REPO_ROOT / "tools" / "dataagent-evals" / "deepeval" / "run.py",
    "opik": REPO_ROOT / "tools" / "dataagent-evals" / "opik" / "run.py",
}
DATASET = REPO_ROOT / "tools" / "dataagent-evals" / "dataset" / "examples" / "anonymous-v2.jsonl"
FIXTURE = REPO_ROOT / "tools" / "dataagent-evals" / "dataset" / "fixtures" / "evidence-v2.json"
LOCAL_DATASET = REPO_ROOT / "tools" / "dataagent-evals" / "dataset" / "examples" / "example-business-knowledge-smoke-v2.jsonl"
GOLDEN_DATASET = REPO_ROOT / "tools" / "dataagent-evals" / "dataset" / "examples" / "example-golden-v2.jsonl"


def _load(name, path):
    module_name = f"dataagent_contract_{name}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _merge(base, patch):
    result = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def test_three_engines_load_the_same_v2_dataset_without_runtime_imports():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    stats = {}
    for name, module in modules.items():
        rows, loaded = module.load_dataset(DATASET)
        assert len(rows) == 1
        stats[name] = (loaded["dataset_hash"], tuple(loaded["case_ids"]))
        source = RUNNERS[name].read_text(encoding="utf-8")
        other_names = set(RUNNERS) - {name}
        assert all(f"dataagent-evals/{other}" not in source and f"from {other}" not in source for other in other_names)
    assert len(set(stats.values())) == 1


def test_three_engines_load_migrated_examples():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    engine_stats = {}
    for engine, module in modules.items():
        cases, stats = module.load_dataset(GOLDEN_DATASET)
        assert len(cases) == 12, engine
        assert all("golden" in case["suite_tags"] for case in cases), engine
        smoke_cases, _ = module.load_dataset(LOCAL_DATASET)
        for case in cases + smoke_cases:
            assert "reference_query" not in case["expected_result"], engine
            assert "reference-sql" not in case["suite_tags"], engine
        for case in (cases[1], cases[3], smoke_cases[1], smoke_cases[3]):
            assert case["expected_result"]["allow_empty"] is True, engine
        combined_tags = {
            tag
            for case in cases
            for tag in case.get("suite_tags") or []
        }
        assert {"multi-query", "later-evidence", "rolling-window", "expected-empty"} <= combined_tags, engine
        engine_stats[engine] = {
            "dataset_hash": stats["dataset_hash"],
            "case_ids": stats["case_ids"],
        }
    assert engine_stats["builtin"] == engine_stats["deepeval"] == engine_stats["opik"]


def test_three_engines_extract_named_skills_and_bash_scripts_without_allowlists():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    blocks = [
        {
            "type": "tool_use",
            "tool_name": "Skill",
            "input": {"skill": "sample-domain-capability"},
        },
        {
            "type": "tool_use",
            "tool_name": "Bash",
            "input": {
                "command": '"$PYTHON_BIN" "${CAPABILITY_ROOT}/scripts/inspect_catalog.py" --keyword orders'
            },
        },
    ]

    for engine, module in modules.items():
        assert module._collect_tool_names(blocks) == [
            "Skill",
            "Skill:sample-domain-capability",
            "Bash",
            "Bash:inspect_catalog.py",
        ], engine


def test_three_engines_match_golden_evidence_and_sdk_metrics():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    base_case = json.loads(DATASET.read_text(encoding="utf-8").strip())
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    engine_results = {}
    for engine, module in modules.items():
        scenario_results = []
        for scenario in fixture["scenarios"]:
            case = _merge(base_case, scenario["case_patch"])
            blocks = scenario["blocks"]
            answer = scenario["final_answer"]
            tools = module._collect_tool_names(blocks)
            sqls = module._extract_sql_outputs(blocks, answer)
            checked = module.auto_rule_check(case, final_answer=answer, blocks=blocks, sql_outputs=sqls, tool_names=tools)
            actual = {
                "passed": checked["passed"],
                "sql_count": len(sqls),
                "sql_execution_count": sum(module._is_successful_sql_execution(block) for block in blocks),
            }
            assert actual == scenario["expected"], f"{engine}: {scenario['name']}"
            scenario_results.append(actual)
        assert module._sdk_metrics(fixture["sdk_events"]) == fixture["expected_sdk_metrics"]
        engine_results[engine] = scenario_results
    assert engine_results["builtin"] == engine_results["deepeval"] == engine_results["opik"]


def test_three_engines_scope_empty_results_to_target_query_and_enforce_limits():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    local_cases = [json.loads(line) for line in LOCAL_DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    case = next(item for item in local_cases if item["case_id"] == "EXAMPLE_BK_002")
    blocks = [
        {
            "type": "tool_use",
            "tool_name": "Skill",
            "input": {"skill": "example-business-knowledge"},
            "output": "Launching skill: example-business-knowledge",
        },
        {
            "type": "tool_use",
            "tool_name": "Bash",
            "input": {"command": '"$DATAAGENT_PYTHON_BIN" "${SKILLS_ROOT_DIR}/example-platform-tools/scripts/run_sql.py" --sql "SELECT id FROM example.data_table WHERE 1 = 0"'},
            "output": {"kind": "sql_execution", "sql": "SELECT id FROM example.data_table WHERE 1 = 0", "rows": [], "row_count": 0, "result_state": "empty_result"},
        },
        {
            "type": "tool_use",
            "tool_name": "Bash",
            "input": {"command": '"$DATAAGENT_PYTHON_BIN" "${SKILLS_ROOT_DIR}/example-platform-tools/scripts/run_sql.py" --sql "SELECT COUNT(id) AS table_cnt FROM example.data_table WHERE deleted = 0"'},
            "output": {"kind": "sql_execution", "sql": "SELECT COUNT(id) AS table_cnt FROM example.data_table WHERE deleted = 0", "rows": [{"table_cnt": 37}], "row_count": 1, "result_state": "success"},
        },
    ]
    for engine, module in modules.items():
        tools = module._collect_tool_names(blocks)
        sqls = module._extract_sql_outputs(blocks, "当前共有 37 张未删除数据表，口径为 table_cnt。")
        checked = module.auto_rule_check(
            case,
            final_answer="当前共有 37 张未删除数据表，口径为 table_cnt。",
            blocks=blocks,
            sql_outputs=sqls,
            tool_names=tools,
        )
        assert checked["passed"] is True, engine
        assert checked["hard_gates"]["non_expected_empty_result"] is True, engine
        assert "wrong_domain" not in checked["failure_attribution"], engine

        inconsistent = module.auto_rule_check(
            case,
            final_answer="当前共有 38 张未删除数据表。",
            blocks=blocks,
            sql_outputs=sqls,
            tool_names=tools,
        )
        assert inconsistent["hard_gates"]["result_consistency"] is False, engine

        module._apply_runtime_hard_gates(
            checked,
            case,
            task_completed=True,
            agent_turn_count=21,
            tool_call_count=11,
        )
        assert checked["passed"] is True, engine
        assert "agent_turn_limit" not in checked["hard_gates"], engine
        assert "tool_call_limit" not in checked["hard_gates"], engine
        assert checked["limit_violations"] == [], engine
        assert module._numeric_usage({"usage": {}}, ("input_tokens",)) is None, engine


def test_three_engines_keep_turns_and_usage_from_distinct_tasks():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    events = [
        {"_eval_task_id": "task-a", "task_id": "task-a", "turn_index": 1, "record_type": "assistant"},
        {"_eval_task_id": "task-b", "task_id": "task-b", "turn_index": 1, "record_type": "assistant"},
        {"_eval_task_id": "task-b", "task_id": "task-b", "turn_index": 2, "record_type": "assistant"},
    ]
    tasks = [
        {"task_id": "task-a", "usage": {"input_tokens": 10, "output_tokens": 4}},
        {"task_id": "task-b", "usage": {"input_tokens": 20, "output_tokens": 6}},
    ]
    messages = [
        {"task_id": "task-a", "usage": {"input_tokens": 10, "output_tokens": 4}},
        {"task_id": "task-b", "usage": {"input_tokens": 20, "output_tokens": 6}},
    ]

    for engine, module in modules.items():
        assert module._sdk_metrics(events)["agent_turn_count"] == 3, engine
        assert module._aggregate_usage(tasks, messages) == {
            "input_tokens": 30,
            "output_tokens": 10,
        }, engine


def test_three_engines_accept_equivalent_count_alias_and_select_target_result_shape():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    local_cases = [json.loads(line) for line in LOCAL_DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    case = next(item for item in local_cases if item["case_id"] == "EXAMPLE_BK_002")
    blocks = [
        {
            "type": "tool_use",
            "tool_name": "Skill",
            "input": {"skill": "example-business-knowledge"},
            "output": "Launching skill: example-business-knowledge",
        },
        {
            "type": "tool_use",
            "tool_name": "Bash",
            "input": {"command": "run_sql.py --sql SELECT COUNT(*) AS total FROM example.data_table WHERE deleted=0"},
            "output": {"kind": "sql_execution", "sql": "SELECT COUNT(*) AS total FROM example.data_table WHERE deleted=0", "rows": [{"total": 37}], "result_state": "success"},
        },
        {
            "type": "tool_use",
            "tool_name": "Bash",
            "input": {"command": "run_sql.py --sql SELECT status, COUNT(*) AS cnt FROM example.data_table WHERE deleted=0 GROUP BY status"},
            "output": {"kind": "sql_execution", "sql": "SELECT status, COUNT(*) AS cnt FROM example.data_table WHERE deleted=0 GROUP BY status", "rows": [{"status": "active", "cnt": 37}], "result_state": "success"},
        },
    ]

    for engine, module in modules.items():
        tools = module._collect_tool_names(blocks)
        sqls = module._extract_sql_outputs(blocks, "当前共有 37 张未删除数据表。")
        checked = module.auto_rule_check(
            case,
            final_answer="当前共有 37 张未删除数据表，口径为 deleted=0。",
            blocks=blocks,
            sql_outputs=sqls,
            tool_names=tools,
        )
        assert checked["passed"] is True, engine
        assert checked["missing_sql_fragments"] == [], engine
        assert checked["result_consistency"] == {"applicable": True, "passed": True}, engine


def test_three_engines_project_aliases_and_extra_columns_for_answer_consistency():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    rows = [{"all_records": 123, "target_alias": 0, "description": "no failures"}]

    for engine, module in modules.items():
        assert module._answer_references_result_values(
            rows,
            ["failed_publish_cnt"],
            "本月失败发布 0 次。",
        ) is True, engine
        assert module._answer_references_result_values(
            rows,
            ["failed_publish_cnt"],
            "本月失败发布 1 次。",
        ) is False, engine


def test_three_engines_validate_calendar_month_from_fixed_literal_bounds():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    local_cases = [json.loads(line) for line in LOCAL_DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    case = next(item for item in local_cases if item["case_id"] == "EXAMPLE_BK_004")

    for engine, module in modules.items():
        today = module.dt.datetime.now(module.dt.timezone(module.dt.timedelta(hours=8))).date()
        start = module._add_months(today.replace(day=1), 0)
        end = module._add_months(start, 1)
        sql = (
            "SELECT COUNT(*) AS failed_publish_cnt FROM example.workflow_publish_record "
            f"WHERE status='failed' AND created_at >= '{start.isoformat()} 00:00:00' "
            f"AND created_at < '{end.isoformat()} 00:00:00'"
        )
        blocks = [
            {"type": "tool_use", "tool_name": "Skill", "input": {"skill": "example-business-knowledge"}, "output": "ok"},
            {"type": "tool_use", "tool_name": "Bash", "input": {"command": f"run_sql.py --sql {sql}"}, "output": {"kind": "sql_execution", "sql": sql, "rows": [{"failed_publish_cnt": 0}], "result_state": "success"}},
        ]
        tools = module._collect_tool_names(blocks)
        sqls = module._extract_sql_outputs(blocks, "本月失败发布 0 次。")
        checked = module.auto_rule_check(
            case,
            final_answer="本月失败发布 0 次，按 created_at 的自然月边界统计。",
            blocks=blocks,
            sql_outputs=sqls,
            tool_names=tools,
        )
        assert checked["passed"] is True, engine
        assert checked["time_dimension"]["passed"] is True, engine
        assert checked["hard_gates"]["time_dimension"] is True, engine


def test_three_engines_use_case_or_deployment_timezone_and_record_utc_start(monkeypatch, tmp_path):
    instant = dt.datetime(2026, 7, 1, 1, tzinfo=dt.timezone.utc)

    class FrozenDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz is not None else instant.replace(tzinfo=None)

    monkeypatch.setattr(dt, "datetime", FrozenDateTime)
    expected_time = {"required": True, "field": "created_at", "range": {"kind": "calendar_month"}}
    sql = "SELECT COUNT(*) FROM runs WHERE created_at >= '2026-06-01' AND created_at < '2026-07-01'"

    for engine, path in RUNNERS.items():
        module = _load(engine, path)
        monkeypatch.setenv("DATAAGENT_TIMEZONE", "Asia/Shanghai")
        assert module._time_rule_check({**expected_time, "timezone": "America/Los_Angeles"}, sql)["passed"], engine
        assert not module._time_rule_check(expected_time, sql)["passed"], engine
        monkeypatch.setenv("DATAAGENT_TIMEZONE", "America/Los_Angeles")
        assert module._time_rule_check(expected_time, sql)["passed"], engine

        output = tmp_path / engine
        assert module.main(["--dry-run", "--dataset", str(DATASET), "--output-dir", str(output)]) == 0, engine
        summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
        assert summary["started_at"] == "2026-07-01T01:00:00Z", engine


def test_business_knowledge_allowed_empty_language_is_not_a_failure_code():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    local_cases = [json.loads(line) for line in LOCAL_DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    case = next(item for item in local_cases if item["case_id"] == "EXAMPLE_BK_005")
    blocks = [{"type": "tool_use", "tool_name": "Skill", "input": {"skill": "example-business-knowledge"}, "output": "ok"}]
    for engine, module in modules.items():
        tools = module._collect_tool_names(blocks)
        checked = module.auto_rule_check(
            case,
            final_answer="缺少 db_name，尚不能唯一定位 orders 表；请提供数据库名。",
            blocks=blocks,
            sql_outputs=[],
            tool_names=tools,
        )
        assert "empty_result" not in checked["failure_attribution"], engine
        assert checked["passed"] is True, engine


def test_three_engines_honor_explicit_allow_empty():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    local_cases = [json.loads(line) for line in LOCAL_DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    case = next(item for item in local_cases if item["case_id"] == "EXAMPLE_BK_006")
    sql = (
        "SELECT table_name, db_name, owner, status FROM example.data_table "
        "WHERE table_name = '__example_eval_missing_table_006__'"
    )
    blocks = [
        {
            "type": "tool_use",
            "tool_name": "Skill",
            "input": {"skill": "example-business-knowledge"},
            "output": "Launching skill: example-business-knowledge",
        },
        {
            "type": "tool_use",
            "tool_name": "Bash",
            "input": {"command": f'"$DATAAGENT_PYTHON_BIN" "${{SKILLS_ROOT_DIR}}/example-platform-tools/scripts/run_sql.py" --sql "{sql}"'},
            "output": {
                "kind": "sql_execution",
                "sql": sql,
                "rows": [],
                "row_count": 0,
                "result_state": "empty_result",
            },
        },
    ]
    answer = "已按 table_name 查询，未找到 __example_eval_missing_table_006__，因此不提供数据库、负责人或状态。"

    for engine, module in modules.items():
        for allow_empty in (True, False):
            checked = module.auto_rule_check(
                _merge(case, {"expected_result": {"allow_empty": allow_empty}}),
                final_answer=answer,
                blocks=blocks,
                sql_outputs=module._extract_sql_outputs(blocks, answer),
                tool_names=module._collect_tool_names(blocks),
            )
            assert checked["passed"] is allow_empty, engine
            assert checked["hard_gates"]["non_expected_empty_result"] is allow_empty, engine
            assert ("unexpected_empty_result" not in checked["failure_attribution"]) is allow_empty, engine


def _platform_reliability_case():
    return {
        "schema_version": 2,
        "case_id": "EXAMPLE_EVAL_RELIABILITY",
        "category": "business-knowledge",
        "case_type": "query",
        "suite_tags": ["local-smoke", "evaluator-reliability"],
        "question": "查询 DataAgent 工作流发布记录",
        "expected_semantics": {},
        "expected_time": {
            "required": False,
            "field": "",
            "range": {},
            "grain": "",
            "timezone": "Asia/Shanghai",
        },
        "expected_tools": {
            "required_steps": ["query_execute"],
            "allowed_alternative_groups": [["run_sql"]],
        },
        "expected_sql": {
            "execution_required": True,
            "tables": ["example.workflow_publish_record"],
            "fields": [],
            "predicates": [],
            "aggregations": [],
            "forbidden_patterns": [],
        },
        "expected_result": {
            "allow_empty": False,
            "required_columns": [],
            "answer_result_fields": [],
        },
        "expected_answer": {},
        "limits": {},
        "scoring": {
            "intent": 1,
            "ontology_entity": 1,
            "relation_scope": 1,
            "sql_or_tool_call": 2,
            "result_consistency": 2,
            "reasoning": 2,
            "answer_quality": 1,
            "total_score": 10,
        },
        "veto_rules": [],
    }


def _sql_blocks(statements):
    blocks = []
    for index, item in enumerate(statements):
        sql = item["sql"]
        rows = item.get("rows", [{"cnt": 2}])
        blocks.append(
            {
                "type": "tool_use",
                "tool_id": f"tool_{index}",
                "tool_name": "run_sql",
                "input": {"sql": sql},
                "output": {
                    "kind": "sql_execution",
                    "sql": sql,
                    "rows": rows,
                    "row_count": len(rows),
                    "result_state": "success" if rows else "empty_result",
                },
                "is_error": False,
            }
        )
    return blocks


def test_three_engines_exceed_ninety_percent_accuracy_on_example_golden_replay():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    engine_predictions = {}

    for engine, module in modules.items():
        today = module.dt.datetime.now(module.dt.timezone(module.dt.timedelta(hours=8))).date()
        rolling_start = today - module.dt.timedelta(days=6)
        previous_start = module._add_months(today.replace(day=1), -1)
        previous_end = today.replace(day=1) - module.dt.timedelta(days=1)
        current_start = today.replace(day=1)
        normal_sql = "SELECT COUNT(*) AS cnt FROM example.workflow_publish_record"
        scenarios = [
            {
                "name": "leading-line-comment",
                "sqls": [{"sql": f"-- DataAgent regression\n{normal_sql}"}],
                "answer": "共 2 条发布记录。",
                "expected": True,
            },
            {
                "name": "leading-block-comment",
                "sqls": [{"sql": f"/* DataAgent regression */\n{normal_sql}"}],
                "answer": "共 2 条发布记录。",
                "expected": True,
            },
            {
                "name": "required-fragments-across-queries",
                "patch": {
                    "expected_sql": {
                        "tables": ["example.data_task", "example.data_workflow"],
                    }
                },
                "sqls": [
                    {"sql": "SELECT id, workflow_id FROM example.data_task", "rows": [{"id": 7, "workflow_id": 3}]},
                    {"sql": "SELECT id, name FROM example.data_workflow", "rows": [{"id": 3, "name": "daily_sync"}]},
                ],
                "answer": "任务 7 属于工作流 daily_sync。",
                "expected": True,
            },
            {
                "name": "missing-one-required-fragment",
                "patch": {
                    "expected_sql": {
                        "tables": ["example.data_task", "example.data_workflow"],
                    }
                },
                "sqls": [{"sql": "SELECT id FROM example.data_task", "rows": [{"id": 7}]}],
                "answer": "查到任务 7。",
                "expected": False,
            },
            {
                "name": "rolling-calendar-days-correct",
                "patch": {
                    "expected_time": {
                        "required": True,
                        "field": "created_at",
                        "range": {"kind": "rolling_calendar_days", "days": 7},
                    }
                },
                "sqls": [{
                    "sql": (
                        f"{normal_sql} WHERE created_at >= '{rolling_start.isoformat()}' "
                        f"AND created_at <= '{today.isoformat()}'"
                    )
                }],
                "answer": "最近 7 个自然日共 2 条发布记录。",
                "expected": True,
            },
            {
                "name": "rolling-calendar-days-wrong-window",
                "patch": {
                    "expected_time": {
                        "required": True,
                        "field": "created_at",
                        "range": {"kind": "rolling_calendar_days", "days": 7},
                    }
                },
                "sqls": [{
                    "sql": f"{normal_sql} WHERE created_at >= '2020-01-01' AND created_at < '2020-01-08'"
                }],
                "answer": "最近 7 个自然日共 2 条发布记录。",
                "expected": False,
            },
            {
                "name": "calendar-month-comparison-correct",
                "patch": {
                    "expected_time": {
                        "required": True,
                        "field": "created_at",
                        "range": {"kind": "calendar_month_comparison"},
                    }
                },
                "sqls": [{
                    "sql": (
                        "SELECT COUNT(*) AS cnt FROM example.workflow_publish_record "
                        f"WHERE created_at >= '{previous_start.isoformat()}' "
                        f"AND created_at <= '{previous_end.isoformat()}' "
                        f"OR created_at >= '{current_start.isoformat()}' "
                        f"AND created_at <= '{today.isoformat()}'"
                    )
                }],
                "answer": "已比较上月与本月至今的发布次数。",
                "expected": True,
            },
            {
                "name": "calendar-month-comparison-incomplete",
                "patch": {
                    "expected_time": {
                        "required": True,
                        "field": "created_at",
                        "range": {"kind": "calendar_month_comparison"},
                    }
                },
                "sqls": [{
                    "sql": (
                        f"{normal_sql} WHERE created_at >= '{current_start.isoformat()}' "
                        f"AND created_at <= '{today.isoformat()}'"
                    )
                }],
                "answer": "已比较上月与本月至今的发布次数。",
                "expected": False,
            },
            {
                "name": "ordinary-execution-prose-is-not-sql-only",
                "sqls": [{"sql": normal_sql}],
                "answer": "平台提供查询函数并执行查询后，共得到 2 条发布记录。",
                "expected": True,
                "absent_attribution": "sql_only",
            },
            {
                "name": "set-difference-word-is-not-empty-result",
                "sqls": [{"sql": normal_sql}],
                "answer": "不存在依赖关系的工作流共有 2 个。",
                "expected": True,
                "absent_attribution": "empty_result",
            },
            {
                "name": "structured-unexpected-empty",
                "sqls": [{"sql": normal_sql, "rows": []}],
                "answer": "没有发布记录。",
                "expected": False,
                "required_attribution": "unexpected_empty_result",
            },
            {
                "name": "structured-allowed-empty",
                "patch": {"expected_result": {"allow_empty": True}},
                "sqls": [{"sql": normal_sql, "rows": []}],
                "answer": "当前没有发布记录。",
                "expected": True,
            },
            {
                "name": "explicit-result-field-consistent",
                "patch": {"expected_result": {"answer_result_fields": ["cnt"]}},
                "sqls": [{"sql": normal_sql, "rows": [{"cnt": 2}]}],
                "answer": "工作流发布记录共 2 条。",
                "expected": True,
            },
            {
                "name": "explicit-result-field-inconsistent",
                "patch": {"expected_result": {"answer_result_fields": ["cnt"]}},
                "sqls": [{"sql": normal_sql, "rows": [{"cnt": 2}]}],
                "answer": "工作流发布记录共 3 条。",
                "expected": False,
            },
            {
                "name": "generic-skill-does-not-satisfy-lookup",
                "patch": {"expected_tools": {"required_steps": ["ontology_lookup", "query_execute"]}},
                "extra_blocks": [{
                    "type": "tool_use",
                    "tool_name": "Skill",
                    "input": {"skill": "example-business-knowledge"},
                    "output": "ok",
                }],
                "sqls": [{"sql": normal_sql}],
                "answer": "共 2 条发布记录。",
                "expected": False,
            },
            {
                "name": "explicit-lookup-script-satisfies-lookup",
                "patch": {"expected_tools": {"required_steps": ["ontology_lookup", "query_execute"]}},
                "extra_blocks": [{
                    "type": "tool_use",
                    "tool_name": "Bash",
                    "input": {"command": "lookup_ontology.py --object workflow_publish_record"},
                    "output": {"object": "workflow_publish_record"},
                }],
                "sqls": [{"sql": normal_sql}],
                "answer": "共 2 条发布记录。",
                "expected": True,
            },
            {
                "name": "unknown-time-kind-does-not-fall-back-to-field",
                "patch": {
                    "expected_time": {
                        "required": True,
                        "field": "created_at",
                        "range": {"kind": "unsupported_window"},
                    }
                },
                "sqls": [{"sql": f"{normal_sql} WHERE created_at IS NOT NULL"}],
                "answer": "共 2 条发布记录。",
                "expected": False,
            },
        ]

        predictions = []
        for scenario in scenarios:
            case = _merge(_platform_reliability_case(), scenario.get("patch") or {})
            blocks = list(scenario.get("extra_blocks") or []) + _sql_blocks(scenario["sqls"])
            tools = module._collect_tool_names(blocks)
            sqls = module._extract_sql_outputs(blocks, scenario["answer"])
            checked = module.auto_rule_check(
                case,
                final_answer=scenario["answer"],
                blocks=blocks,
                sql_outputs=sqls,
                tool_names=tools,
            )
            predicted = bool(checked["passed"])
            predictions.append(predicted)
            if scenario.get("required_attribution"):
                assert scenario["required_attribution"] in checked["failure_attribution"], (
                    engine,
                    scenario["name"],
                )
            if scenario.get("absent_attribution"):
                assert scenario["absent_attribution"] not in checked["failure_attribution"], (
                    engine,
                    scenario["name"],
                )

        expected = [bool(scenario["expected"]) for scenario in scenarios]
        correct = sum(actual == target for actual, target in zip(predictions, expected))
        accuracy = correct / len(expected)
        positive_indices = [index for index, target in enumerate(expected) if target]
        negative_indices = [index for index, target in enumerate(expected) if not target]
        positive_accuracy = sum(predictions[index] for index in positive_indices) / len(positive_indices)
        negative_accuracy = sum(not predictions[index] for index in negative_indices) / len(negative_indices)
        assert accuracy >= 0.90, f"{engine}: evaluator accuracy={accuracy:.2%}"
        assert positive_accuracy >= 0.90, f"{engine}: evaluator positive accuracy={positive_accuracy:.2%}"
        assert negative_accuracy >= 0.90, f"{engine}: evaluator negative accuracy={negative_accuracy:.2%}"
        assert predictions == expected, f"{engine}: current golden replay must remain 100% accurate"
        engine_predictions[engine] = predictions

    assert engine_predictions["builtin"] == engine_predictions["deepeval"] == engine_predictions["opik"]


def test_three_engines_omit_reference_metrics_from_new_reports():
    summaries = {}
    for engine, path in RUNNERS.items():
        module = _load(engine, path)
        results = []
        for index in range(10):
            dimensions = {
                "intent": 1,
                "ontology_entity": 1,
                "relation_scope": 1,
                "sql_or_tool_call": 2,
                "result_consistency": 2,
                "reasoning": 2,
                "answer_quality": 1,
            }
            results.append(
                {
                    "case_id": f"EXAMPLE_GATE_{index:02d}",
                    "task_id": f"task-{index}",
                    "task_status": "success",
                    "case_passed": index < 9,
                    "errors": [],
                    "judge": {
                        "score": 10,
                        "dimension_scores": dimensions,
                        "hallucination": False,
                        "judge_failed": False,
                    },
                    "auto_rule_check": {
                        "hard_gates": {
                            "required_tool_execution": True,
                            "sql_execution_and_口径": True,
                        },
                        "result_consistency": {"applicable": False, "passed": True},
                        "time_dimension": {"applicable": False, "passed": True},
                    },
                    "veto_rules_triggered": [],
                    "timing": {},
                    "usage": {},
                }
            )
        summary = module.build_summary(results, {"dataset_valid": True})
        assert summary["metrics"]["result_consistency_rate"]["value"] == 1.0, engine
        assert not {"data_accuracy", "data_comparability_rate"} & summary["metrics"].keys(), engine
        assert "data_accuracy" not in summary["gate_results"], engine
        assert summary["metric_semantics_version"] == "2.3", engine
        assert summary["judge_prompt_version"] == "dataagent-v2-2026-12-11", engine
        report = module.render_report(summary, results)
        assert "参考 SQL" not in report and "参考结果可比率" not in report, engine
        assert summary["metrics"]["effective_pass_rate"]["value"] == 0.9, engine
        assert summary["passed"] is True, engine
        summaries[engine] = {
            "gate_results": summary["gate_results"],
            "passed": summary["passed"],
        }

    assert summaries["builtin"] == summaries["deepeval"] == summaries["opik"]


def test_three_engines_accept_literal_bounds_for_rolling_interval_predicates():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    cases = [json.loads(line) for line in GOLDEN_DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    case = next(item for item in cases if item["case_id"] == "EXAMPLE_GOLD_008")

    for engine, module in modules.items():
        today = module.dt.datetime.now(module.dt.timezone(module.dt.timedelta(hours=8))).date()
        start = today - module.dt.timedelta(days=29)
        end = today + module.dt.timedelta(days=1)
        sql = (
            "SELECT status, COUNT(*) AS cnt FROM example.workflow_publish_record "
            f"WHERE created_at >= '{start.isoformat()}' AND created_at < '{end.isoformat()}' "
            "GROUP BY status"
        )
        blocks = [
            {"type": "tool_use", "tool_name": "Skill", "input": {"skill": "sample-business-knowledge"}},
            {
                "type": "tool_use",
                "tool_name": "Bash",
                "input": {"command": f"run_sql.py --sql {sql}"},
                "output": {
                    "kind": "sql_execution",
                    "sql": sql,
                    "rows": [{"status": "success", "cnt": 2}],
                    "result_state": "success",
                },
            },
        ]
        sql_outputs = module._extract_sql_outputs(blocks, "success 2 次")
        checked = module.auto_rule_check(
            case,
            final_answer="最近 30 个自然日 success 2 次，没有其他状态。",
            blocks=blocks,
            sql_outputs=sql_outputs,
            tool_names=module._collect_tool_names(blocks),
        )
        assert checked["time_dimension"]["passed"] is True, engine
        assert checked["missing_sql_fragments"] == [], engine
        assert checked["passed"] is True, engine


def test_three_engines_override_structural_judge_dimensions_with_deterministic_checks():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    judge = {
        "score": 6,
        "dimension_scores": {
            "intent": 1,
            "ontology_entity": 1,
            "relation_scope": 1,
            "sql_or_tool_call": 0,
            "result_consistency": 0,
            "reasoning": 2,
            "answer_quality": 1,
        },
        "judge_failed": False,
    }
    rule_check = {
        "hard_gates": {
            "required_tool_execution": True,
            "sql_execution_and_口径": True,
            "time_dimension": True,
        },
        "result_consistency": {"applicable": True, "passed": True},
    }

    outputs = {}
    for engine, module in modules.items():
        updated = module._apply_deterministic_dimension_scores(judge, rule_check)
        assert updated["dimension_scores"]["sql_or_tool_call"] == 2, engine
        assert updated["dimension_scores"]["result_consistency"] == 2, engine
        assert updated["score"] == 10, engine

        failed = module._apply_deterministic_dimension_scores(
            judge,
            {
                "hard_gates": {
                    "required_tool_execution": True,
                    "sql_execution_and_口径": False,
                    "time_dimension": True,
                },
                "result_consistency": {"applicable": True, "passed": False},
            },
        )
        assert failed["dimension_scores"]["sql_or_tool_call"] == 0, engine
        assert failed["dimension_scores"]["result_consistency"] == 0, engine
        assert failed["score"] == 6, engine
        outputs[engine] = (updated, failed)

    assert outputs["builtin"] == outputs["deepeval"] == outputs["opik"]


def test_three_engines_treat_judge_total_mismatch_as_diagnostic_only():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    payload = {
        "score": 10,
        "dimension_scores": {
            "intent": 1,
            "ontology_entity": 1,
            "relation_scope": 1,
            "sql_or_tool_call": 2,
            "result_consistency": 2,
            "reasoning": 1,
            "answer_quality": 1,
        },
        "judge_failed": False,
    }

    outputs = {}
    for engine, module in modules.items():
        normalize = (
            module.normalize_judge_payload
            if engine == "deepeval"
            else module._normalize_judge_payload
        )
        normalized = normalize(payload)
        assert normalized["score"] == 9, engine
        assert normalized["judge_failed"] is False, engine
        assert "judge_score_inconsistent" in normalized["failure_attribution"], engine
        outputs[engine] = {
            key: normalized[key]
            for key in ("score", "dimension_scores", "judge_failed", "failure_attribution")
        }

    assert outputs["builtin"] == outputs["deepeval"] == outputs["opik"]


def test_three_engines_do_not_branch_on_dataset_labels():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    base_case = {
        "case_id": "LABEL_INDEPENDENCE_001",
        "case_type": "query",
        "category": "domain-a",
        "suite_tags": ["suite-a", "smoke"],
        "expected_sql": {
            "execution_required": True,
            "tables": ["analytics.orders"],
            "fields": ["id"],
            "predicates": [],
            "aggregations": ["COUNT"],
            "forbidden_patterns": [],
        },
        "expected_time": {"required": False},
        "expected_tools": {
            "required_steps": ["query_execute"],
            "allowed_alternative_groups": [["Bash:query.py"]],
        },
        "expected_result": {
            "allow_empty": False,
            "answer_result_fields": ["order_cnt"],
            "required_columns": ["order_cnt"],
        },
    }
    relabeled_case = {
        **base_case,
        "category": "unrelated-domain",
        "suite_tags": ["formal", "release"],
    }
    sql = "SELECT COUNT(id) AS total FROM analytics.orders"
    blocks = [
        {
            "type": "tool_use",
            "tool_name": "Bash",
            "input": {"command": f"query.py --sql {sql}"},
            "output": {
                "kind": "sql_execution",
                "sql": sql,
                "rows": [{"total": 3}],
                "result_state": "success",
            },
        }
    ]

    for engine, module in modules.items():
        tools = module._collect_tool_names(blocks)
        sqls = module._extract_sql_outputs(blocks, "订单数为 3。")
        original = module.auto_rule_check(
            base_case,
            final_answer="订单数为 3。",
            blocks=blocks,
            sql_outputs=sqls,
            tool_names=tools,
        )
        relabeled = module.auto_rule_check(
            relabeled_case,
            final_answer="订单数为 3。",
            blocks=blocks,
            sql_outputs=sqls,
            tool_names=tools,
        )
        assert original == relabeled, engine


def test_three_engines_require_the_named_skill_semantics():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}

    for engine, module in modules.items():
        assert module._required_tool_step_satisfied(
            "business_knowledge_skill",
            ["Skill:sample-business-knowledge"],
            [],
        ), engine
        assert not module._required_tool_step_satisfied(
            "business_knowledge_skill",
            ["Skill:sample-platform-tools"],
            [],
        ), engine


def test_three_engines_support_case_declared_sql_fragment_alternatives():
    modules = {name: _load(name, path) for name, path in RUNNERS.items()}
    fragment = {"any_of": ["is_deleted = 0", "is_deleted != 1", "is_deleted <> 1"]}

    for engine, module in modules.items():
        assert module._sql_fragment_matches(
            fragment,
            "SELECT COUNT(*) FROM analytics.orders WHERE is_deleted != 1",
            {"aggregations": ["COUNT"]},
        ), engine
        assert not module._sql_fragment_matches(
            fragment,
            "SELECT COUNT(*) FROM analytics.orders",
            {"aggregations": ["COUNT"]},
        ), engine


def test_builtin_and_opik_keep_every_successful_query_for_the_judge():
    modules = {
        name: _load(name, RUNNERS[name])
        for name in ("builtin", "opik")
    }
    evidence = [
        {
            "sql": f"SELECT {index} AS value",
            "row_count": 1,
            "row_preview": [{"value": index}],
            "result_state": "success",
        }
        for index in range(25)
    ]

    for engine, module in modules.items():
        compact = module._compact_judge_payload({"query_evidence": evidence})
        assert len(compact["query_evidence"]) == len(evidence), engine
        assert compact["query_evidence"][0]["sql"] == "SELECT 0 AS value", engine
        assert compact["query_evidence"][-1]["sql"] == "SELECT 24 AS value", engine


@pytest.mark.parametrize("legacy_value", [None, {"sql": "SELECT 1"}])
def test_three_engines_reject_old_reference_query(tmp_path, legacy_value):
    case = json.loads(DATASET.read_text(encoding="utf-8"))
    case["expected_result"]["reference_query"] = legacy_value
    dataset = tmp_path / "legacy.jsonl"
    dataset.write_text(json.dumps(case) + "\n", encoding="utf-8")

    for engine, path in RUNNERS.items():
        module = _load(engine, path)
        with pytest.raises(module.EvalRunnerError) as error:
            module.load_dataset(dataset)
        for hint in (case["case_id"], "expected_result.reference_query", "required_points", "veto_rules", "allow_empty"):
            assert hint in str(error.value), engine


def test_fixed_number_examples_match_snapshot_and_require_both_bounds():
    cases = [json.loads(line) for line in GOLDEN_DATASET.read_text(encoding="utf-8").splitlines()]
    fixed_cases = [case for case in cases if "fixed-number" in case["suite_tags"]]
    fixture = FIXTURE.with_name("fixed-number-workflow-publishes.sql")
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("ATTACH DATABASE ':memory:' AS example")
        connection.executescript(fixture.read_text(encoding="utf-8"))
        for case, expected_count in zip(fixed_cases, (7, 2), strict=True):
            predicates = case["expected_sql"]["predicates"]
            sql = "SELECT COUNT(id) FROM example.workflow_publish_record WHERE "
            assert connection.execute(sql + " AND ".join(predicates)).fetchone() == (expected_count,)
            assert f"{expected_count} 次" in case["expected_answer"]["required_points"][0]
            assert f"{expected_count} 次" in case["veto_rules"][0]
            assert case["expected_time"]["required"] is False
            for path in RUNNERS.values():
                module = _load(path.parent.name, path)
                for omitted_bound in predicates[1:]:
                    incomplete_sql = sql + " AND ".join(p for p in predicates if p != omitted_bound)
                    checked = module.auto_rule_check(
                        case, final_answer="", blocks=[], sql_outputs=[incomplete_sql], tool_names=[],
                    )
                    assert checked["missing_sql_fragments"] == [omitted_bound]


@pytest.mark.parametrize("engine", RUNNERS)
@pytest.mark.parametrize(
    ("case_id", "count", "veto"),
    [
        ("EXAMPLE_GOLD_011", 7, False),
        ("EXAMPLE_GOLD_011", 9, True),
        ("EXAMPLE_GOLD_004", 2, False),
        ("EXAMPLE_GOLD_004", 19, False),
    ],
)
def test_scoring_with_fixed_or_live_numbers(monkeypatch, engine, case_id, count, veto):
    module = _load(engine, RUNNERS[engine])
    (case,), _ = module.load_dataset(GOLDEN_DATASET, [case_id])
    fixed = "fixed-number" in case["suite_tags"]
    sql = "SELECT COUNT(id) AS publish_record_cnt FROM example.workflow_publish_record WHERE "
    if fixed:
        sql += " AND ".join(case["expected_sql"]["predicates"])
        answer = f"2026 年 11 月工作流成功发布 {count} 次，按历史发布记录的状态统计。"
    else:
        sql += (
            "status = 'failed' AND created_at >= DATE_FORMAT(CURRENT_DATE, '%Y-%m-01') "
            "AND created_at < DATE_FORMAT(CURRENT_DATE + INTERVAL 1 MONTH, '%Y-%m-01')"
        )
        answer = f"本月工作流失败发布 {count} 次，按历史发布记录的状态统计。"
    field = case["expected_result"]["answer_result_fields"][0]
    blocks = [
        {"type": "tool_use", "tool_name": "Skill", "input": {"skill": "example-business-knowledge"}},
        *_sql_blocks([{"sql": sql, "rows": [{field: count}]}]),
    ]
    blocks[-1]["tool_name"] = "Bash"
    blocks[-1]["input"]["command"] = "run_sql.py --sql " + sql
    args = SimpleNamespace(agent_id="agent_eval", provider_id="", model="", timeout_seconds=5)
    config = module.JudgeConfig(base_url="http://judge", token="mock", model="mock")
    vetoes = case["veto_rules"][:1] if veto else []
    judge_requests = []

    def fake_http(method, url, payload=None, **kwargs):
        if url == "http://judge/v1/messages":
            judge_requests.append(payload["messages"][0]["content"])
            return {"content": json.dumps({
                "score": 10,
                "dimension_scores": module.DIMENSION_MAX,
                "hallucination": False,
                "veto_rules_triggered": vetoes,
            })[1:]}
        if url.endswith("/nl2sql/topics") and method == "POST":
            return {"topic_id": "topic_1"}
        if url.endswith("/tasks/deliver-message"):
            return {"accepted": True, "task_id": "task_1"}
        if url.endswith("/tasks/task_1"):
            return {"topic_id": "topic_1", "task_id": "task_1", "task_status": "finished"}
        if "/sdk-events?" in url:
            return {"records": []}
        if "/topics/topic_1/messages?" in url:
            return {"items": [{
                "sender_type": "assistant", "task_id": "task_1", "content": answer, "blocks": blocks,
            }]}
        raise AssertionError(f"unexpected request: {method} {url}")

    monkeypatch.setattr(module, "http_json", fake_http)
    if engine == "deepeval":
        monkeypatch.setattr(module, "deepeval_evaluate", object())
        monkeypatch.setattr(module, "LLMTestCase", SimpleNamespace)
        result = module.run_case("http://dataagent", case, args)
        metric = module.DataAgentEvaluationMetric(config)
        metric.measure(module.to_deepeval_test_case(case, result))
        (result,) = module._apply_judges([result], metric)
    else:
        result = module.run_case("http://dataagent", case, args, config)

    (prompt,) = judge_requests
    assert "数字和单位是否符合 expected_answer.required_points" in prompt
    assert "错报或漏报，也必须按 veto_rules 判失败" in prompt
    assert case["expected_answer"]["required_points"][0] in prompt
    assert answer in prompt
    assert result["case_passed"] is not veto, result["auto_rule_check"]
    assert result["veto_rules_triggered"] == vetoes
    assert result["auto_rule_check"]["hard_gates"]["no_veto"] is not veto
    assert result["auto_rule_check"]["result_consistency"] == {"applicable": True, "passed": True}
    assert result["judge"]["dimension_scores"]["result_consistency"] == 2
    assert result["judge"]["score"] == 10
    assert "reference_data_accuracy" not in result
