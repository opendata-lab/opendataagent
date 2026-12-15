"""Offline unit tests for `tests/real_model_smoke.py` parsing and check logic."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import real_model_smoke as smoke


def _base_env(**overrides: str) -> dict[str, str]:
    env = {
        "DATAAGENT_SMOKE_PORT": "8905",
        "DATAAGENT_SMOKE_SCHEMA": "dataagent_rel070",
        "MYSQL_HOST": "127.0.0.1",
        "MYSQL_PORT": "3326",
        "MYSQL_USER": "dataagent",
        "MYSQL_PASSWORD": "test-only-password",
        "REDIS_HOST": "127.0.0.1",
        "REDIS_PORT": "6398",
        "DATAAGENT_SANDBOX_IMAGE": "oda-sandbox:test",
        "DATAAGENT_SMOKE_PROVIDER_ID": "provider_smoke",
        "DATAAGENT_SMOKE_MODEL": "model-smoke",
    }
    env.update(overrides)
    return env


def test_parse_args_refuses_shared_dataagent_schema():
    with pytest.raises(ValueError, match="Refusing to run against shared schema"):
        smoke.parse_args([], env=_base_env(DATAAGENT_SMOKE_SCHEMA="dataagent"))

    with pytest.raises(ValueError, match="Refusing to run against shared schema"):
        smoke.parse_args(["--schema", "  DataAgent  "], env=_base_env())


def test_parse_args_defaults_to_keeping_topics_and_accepts_cli_overrides():
    cfg = smoke.parse_args([], env=_base_env())
    assert cfg.port == 8905
    assert cfg.schema == "dataagent_rel070"
    assert cfg.redis_port == 6398
    assert cfg.sandbox_image == "oda-sandbox:test"
    assert cfg.provider_id == "provider_smoke"
    assert cfg.model == "model-smoke"
    assert cfg.cleanup is False

    cfg_cleanup = smoke.parse_args(
        ["--port", "8911", "--schema", "dataagent_rel080", "--cleanup"],
        env=_base_env(),
    )
    assert cfg_cleanup.port == 8911
    assert cfg_cleanup.schema == "dataagent_rel080"
    assert cfg_cleanup.cleanup is True


def test_parse_args_requires_mandatory_inputs():
    for missing_key in (
        "DATAAGENT_SMOKE_SCHEMA",
        "MYSQL_PASSWORD",
        "REDIS_PORT",
        "DATAAGENT_SANDBOX_IMAGE",
        "DATAAGENT_SMOKE_PROVIDER_ID",
        "DATAAGENT_SMOKE_MODEL",
    ):
        env = _base_env()
        env.pop(missing_key)
        with pytest.raises(ValueError, match="Missing required"):
            smoke.parse_args([], env=env)


def test_fetch_all_sdk_records_pages_and_caps_limit_at_500():
    requested_calls: list[tuple[str, int, int]] = []
    pages = {
        0: {
            "has_more": True,
            "next_after_id": 2,
            "records": [{"seq_id": 1, "record_type": "agent_event"}, {"seq_id": 2, "record_type": "agent_event"}],
        },
        2: {
            "has_more": False,
            "next_after_id": 3,
            "records": [{"seq_id": 3, "record_type": "agent_event"}],
        },
    }

    def fake_fetch(task_id: str, after_id: int, limit: int):
        requested_calls.append((task_id, after_id, limit))
        return pages[after_id]

    records = smoke.fetch_all_sdk_records(fake_fetch, "task_1", page_limit=1000)
    assert [r["seq_id"] for r in records] == [1, 2, 3]
    assert requested_calls == [("task_1", 0, 500), ("task_1", 2, 500)]


def test_extract_tool_calls_reads_pi_agent_event_records_and_merges_resumes():
    records = [
        {"seq_id": 1, "record_type": "agent_event", "event_type": "turn.started", "data": {"turn_id": "turn-1"}},
        # Legacy wrong record_type names should not match
        {"seq_id": 2, "record_type": "tool_use", "event_type": None, "data": {"tool_name": "ignored_tool"}},
        # Normal sandbox bash call
        {
            "seq_id": 3,
            "record_type": "agent_event",
            "event_type": "tool.started",
            "data": {"tool_call_id": "tc_1", "tool_name": "bash", "input": {"command": "python3 build_chart_spec.py"}},
        },
        {
            "seq_id": 4,
            "record_type": "agent_event",
            "event_type": "tool.completed",
            "data": {
                "tool_call_id": "tc_1",
                "tool_name": "bash",
                "output": [{"type": "text", "text": '{"kind":"chart_spec","chartType":"bar"}'}],
                "is_error": False,
            },
        },
        # Parked tool call that later resumes and completes
        {
            "seq_id": 5,
            "record_type": "pi_event",
            "event_type": "tool.started",
            "data": {"tool_call_id": "tc_2", "tool_name": "mcp__smoke__smoke_read_large", "input": {}},
        },
        {
            "seq_id": 6,
            "record_type": "pi_event",
            "event_type": "tool.completed",
            "data": {"tool_call_id": "tc_2", "tool_name": "mcp__smoke__smoke_read_large", "awaiting_approval": True},
        },
        {
            "seq_id": 7,
            "record_type": "agent_event",
            "event_type": "tool.started",
            "data": {"tool_call_id": "tc_2", "tool_name": "mcp__smoke__smoke_read_large", "input": {}},
        },
        {
            "seq_id": 8,
            "record_type": "agent_event",
            "event_type": "tool.completed",
            "data": {
                "tool_call_id": "tc_2",
                "tool_name": "mcp__smoke__smoke_read_large",
                "output": {"total": 1000},
                "is_error": False,
            },
        },
        # Denied tool call
        {
            "seq_id": 9,
            "record_type": "agent_event",
            "event_type": "tool.denied",
            "data": {"tool_call_id": "tc_3", "tool_name": "mcp__smoke__smoke_write_record", "reason": "denied"},
        },
    ]

    calls = smoke.extract_tool_calls(records)
    assert [c.tool_name for c in calls] == [
        "bash",
        "mcp__smoke__smoke_read_large",
        "mcp__smoke__smoke_write_record",
    ]
    assert calls[0].completed and not calls[0].is_error
    assert calls[1].completed and not calls[1].is_error and not calls[1].awaiting_approval
    assert not calls[2].completed and calls[2].not_executed and calls[2].is_error
    assert smoke.has_chart_spec(calls) is True


def test_extract_terminal_sse_event_handles_null_event_types_and_ignores_non_terminal():
    lines = [
        ": ping",
        'data: {"record_type": "agent_event", "event_type": "run.started"}',
        'data: {"record_type": "permission_request", "event_type": null}',
        'data: {"record_type": "agent_event", "event_type": "run.retrying"}',
        'data: {"record_type": "agent_event", "event_type": "run.completed"}',
    ]
    assert smoke.extract_terminal_sse_event(lines) == "run.completed"

    no_terminal = [
        'data: {"record_type": "agent_event", "event_type": "run.started"}',
        'data: {"record_type": "error", "event_type": null}',
    ]
    assert smoke.extract_terminal_sse_event(no_terminal) is None


def test_mcp_fixture_log_and_write_state_helpers(tmp_path: Path):
    log_text = "\n".join(
        [
            "DEBUG    Registering handler for CallToolRequest",
            "INFO     Processing request of type ListToolsRequest",
            "INFO     Processing request of type CallToolRequest",
            "INFO     Processing request of type ListToolsRequest",
        ]
    )
    assert smoke.count_mcp_call_tool_requests(log_text) == 1

    state_file = tmp_path / "mcp-state.json"
    assert smoke.read_mcp_write_count(state_file) == 0

    state_file.write_text(json.dumps(["write-1", "write-2"]), encoding="utf-8")
    assert smoke.read_mcp_write_count(state_file) == 2


def test_evaluators_and_result_formatting_pass_and_fail():
    liveness = smoke.RunResult(
        label="liveness",
        topic_id="t1",
        task_id="k1",
        statuses=["waiting", "running", "finished"],
        final_status="finished",
        terminal_sse="run.completed",
        answer="smoke-ok",
    )
    chart_call = smoke.ToolCall(
        tool_call_id="c1",
        tool_name="bash",
        output='{"kind": "chart_spec", "chartType": "bar"}',
        completed=True,
    )
    chart_run = smoke.RunResult(
        label="sandbox-chart",
        topic_id="t2",
        task_id="k2",
        statuses=["running", "finished"],
        final_status="finished",
        terminal_sse="run.completed",
        answer="1月到6月销量持续上升。",
        tool_calls=[chart_call],
    )
    mcp_all = smoke.RunResult(
        label="mcp-all",
        topic_id="t3",
        task_id="k3",
        statuses=["finished"],
        final_status="finished",
        terminal_sse="run.completed",
        answer="smoke_read_large\nsmoke_write_record\nsmoke_write_rejected",
    )
    mcp_sel = smoke.RunResult(
        label="mcp-selected-list",
        topic_id="t4",
        task_id="k4",
        statuses=["finished"],
        final_status="finished",
        terminal_sse="run.completed",
        answer="smoke_read_large\nsmoke_write_record",
    )
    mcp_read = smoke.RunResult(
        label="mcp-selected-read",
        topic_id="t5",
        task_id="k5",
        statuses=["finished"],
        final_status="finished",
        terminal_sse="run.completed",
        answer="只读工具返回结果里的 total 为 1000。",
        tool_calls=[
            smoke.ToolCall(
                tool_call_id="m1",
                tool_name="mcp__real_smoke_mcp__smoke_read_large",
                output={"total": 1000},
                completed=True,
            ),
            # Reading a folded MCP result file locally is fine; only other MCP tools fail the check.
            smoke.ToolCall(
                tool_call_id="r1",
                tool_name="read",
                output='{"total": 1000}',
                completed=True,
            ),
        ],
    )

    checks = [
        *smoke.evaluate_liveness(liveness),
        *smoke.evaluate_sandbox_chart(chart_run),
        *smoke.evaluate_mcp_selection(
            mcp_all,
            mcp_sel,
            mcp_read,
            mcp_call_count=1,
            mcp_write_count=0,
        ),
    ]
    assert all(c.passed for c in checks)
    assert smoke.format_final_result(checks) == ("RESULT PASS", 0)
    assert smoke.format_check_line(checks[0]).startswith("PASS liveness: task finished")

    # Failure case: write tool called + write state non-zero + unselected tool leaked
    mcp_sel_leaked = smoke.RunResult(
        label="mcp-selected-list",
        topic_id="t4",
        task_id="k4",
        statuses=["finished"],
        final_status="finished",
        terminal_sse="run.completed",
        answer="smoke_read_large\nsmoke_write_record\nsmoke_write_rejected",
    )
    mcp_read_bad = smoke.RunResult(
        label="mcp-selected-read",
        topic_id="t5",
        task_id="k5",
        statuses=["finished"],
        final_status="finished",
        terminal_sse="run.completed",
        answer="failed",
        tool_calls=[
            smoke.ToolCall(
                tool_call_id="m2",
                tool_name="mcp__real_smoke_mcp__smoke_write_record",
                completed=True,
            )
        ],
    )
    bad_checks = smoke.evaluate_mcp_selection(
        mcp_all,
        mcp_sel_leaked,
        mcp_read_bad,
        mcp_call_count=0,
        mcp_write_count=1,
    )
    by_name = {c.name: c.passed for c in bad_checks}
    assert by_name["mcp-selected-list: unselected tool absent"] is False
    assert by_name["mcp-selected-read: called smoke_read_large"] is False
    assert by_name["mcp-selected-read: no other MCP tool called"] is False
    assert by_name["mcp-selected-read: answer contains 1000"] is False
    assert by_name["mcp-fixture: CallToolRequest logged (>= 1)"] is False
    assert by_name["mcp-fixture: write-state file has 0 writes"] is False
    assert smoke.format_final_result(bad_checks) == ("RESULT FAIL", 1)


def _make_run(
    label: str,
    *,
    statuses: list[str] | None = None,
    final_status: str = "finished",
    terminal_sse: str | None = "run.completed",
    answer: str = "",
    tool_calls: list[smoke.ToolCall] | None = None,
) -> smoke.RunResult:
    return smoke.RunResult(
        label=label,
        topic_id=f"t-{label}",
        task_id=f"k-{label}",
        statuses=statuses if statuses is not None else ["running", final_status],
        final_status=final_status,
        terminal_sse=terminal_sse,
        answer=answer,
        tool_calls=tool_calls or [],
    )


def test_evaluate_mcp_deferred_pass_and_fail():
    ok_run = _make_run(
        "mcp-deferred",
        answer="total 为 1000。",
        tool_calls=[
            smoke.ToolCall(tool_call_id="d1", tool_name="tool_search", completed=True),
            smoke.ToolCall(tool_call_id="d2", tool_name="mcp__real_smoke_mcp_deferred__smoke_read_large", output={"total": 1000}, completed=True),
        ],
    )
    assert all(c.passed for c in smoke.evaluate_mcp_deferred(ok_run, mcp_call_count=1))

    wrong_order = _make_run(
        "mcp-deferred-order",
        answer="1000",
        tool_calls=[
            smoke.ToolCall(tool_call_id="d1", tool_name="mcp__srv__smoke_read_large", completed=True),
            smoke.ToolCall(tool_call_id="d2", tool_name="tool_search", completed=True),
        ],
    )
    order_by_name = {c.name: c.passed for c in smoke.evaluate_mcp_deferred(wrong_order, mcp_call_count=1)}
    assert order_by_name["mcp-deferred: tool_search called before MCP tool"] is False
    assert order_by_name["mcp-deferred: called smoke_read_large"] is True

    failed_run = _make_run(
        "mcp-deferred-fail",
        final_status="error",
        terminal_sse="run.failed",
        tool_calls=[smoke.ToolCall(tool_call_id="d3", tool_name="mcp__srv__smoke_read_large", completed=True, is_error=True)],
    )
    assert all(not c.passed for c in smoke.evaluate_mcp_deferred(failed_run, mcp_call_count=0))


def test_evaluate_write_approved_pass_and_fail():
    ok_run = _make_run(
        "mcp-write-approved",
        statuses=["waiting", "running", "waiting_permission", "running", "finished"],
        answer="写入成功，返回结果 count=1。",
        tool_calls=[
            smoke.ToolCall(tool_call_id="w1", tool_name="mcp__real_smoke_mcp__smoke_write_record", output={"ok": True, "count": 1}, completed=True),
        ],
    )
    assert all(c.passed for c in smoke.evaluate_write_approved(ok_run, mcp_write_count=1))
    dup_by_name = {c.name: c.passed for c in smoke.evaluate_write_approved(ok_run, mcp_write_count=2)}
    assert dup_by_name["mcp-write-approved: fixture write count == 1"] is False

    bad_run = _make_run(
        "mcp-write-bad",
        answer="调用 smoke_write_record(value='smoke-approved-write') 未成功，权限被拒绝。",
        tool_calls=[
            smoke.ToolCall(tool_call_id="w2", tool_name="mcp__real_smoke_mcp__smoke_write_record", completed=False, is_error=True, not_executed=True),
        ],
    )
    bad_by_name = {c.name: c.passed for c in smoke.evaluate_write_approved(bad_run, mcp_write_count=0)}
    assert bad_by_name == {
        "mcp-write-approved: permission card appeared": False,
        "mcp-write-approved: task finished": True,
        "mcp-write-approved: called smoke_write_record": False,
        "mcp-write-approved: fixture write count == 1": False,
        "mcp-write-approved: answer reports success": False,
    }
