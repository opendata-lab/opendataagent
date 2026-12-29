"""Real MySQL integration tests for PR A Tasks 1.1, 1.4, 1.5, and 1.6.

Opt in with DATAAGENT_TEST_MYSQL=1 against a throwaway schema upgraded to head.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymysql
import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from core import main_assistant as ma  # noqa: E402
from core.accounts import get_account_store, hash_password  # noqa: E402
from core.agent_profile_service import (  # noqa: E402
    DEFAULT_AGENT_ID,
    build_agent_snapshot,
    ensure_builtin_agent_profiles,
    get_agent_profile_store,
)
from core.task_coordinator import TaskCoordinator  # noqa: E402
from core.task_executor import TaskExecutionResult  # noqa: E402
from core.task_submission_service import submit_message_task  # noqa: E402
from core.topic_task_store import TopicTaskStore  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("DATAAGENT_TEST_MYSQL") != "1",
    reason="local MySQL integration opt-in",
)


def _suffix() -> str:
    return uuid.uuid4().hex[:8]


@pytest.fixture
def env_setup():
    """Create isolated users and specialist profiles in the test MySQL schema."""
    ensure_builtin_agent_profiles()
    store = TopicTaskStore()
    acc = get_account_store()
    prof = get_agent_profile_store()
    tag = _suffix()
    alice = acc.create_user(
        username=f"ma_alice_{tag}",
        display_name="Alice",
        password_hash=hash_password("Password!123"),
        role_keys=["user"],
    )
    sales_id = f"agent_sales_{tag}"
    finance_id = f"agent_finance_{tag}"
    odw_id = f"agent_odw_{tag}"
    sales = prof.save_profile({
        "agent_id": sales_id, "name": f"销售问数_{tag}", "description": "销售与退货率",
        "visibility": {"mode": "selected"}, "max_turns": 10,
    })
    finance = prof.save_profile({
        "agent_id": finance_id, "name": f"财务问数_{tag}", "description": "成本与利润",
        "visibility": {"mode": "selected"}, "max_turns": 10,
    })
    odw = prof.save_profile({
        "agent_id": odw_id, "name": f"ODW开发_{tag}", "description": "工作流与任务",
        "visibility": {"mode": "selected"}, "max_turns": 10,
    })
    acc.set_agent_grants(sales_id, user_ids=[alice.id])
    acc.set_agent_grants(odw_id, user_ids=[alice.id])
    # finance is intentionally NOT granted to alice by default.
    created_topics: list[str] = []
    try:
        yield {
            "store": store, "acc": acc, "prof": prof, "alice": alice,
            "sales": sales, "finance": finance, "odw": odw,
            "created_topics": created_topics,
        }
    finally:
        for tid in reversed(created_topics):
            try:
                store.delete_topic(tid)
            except Exception:
                pass
        for aid in (sales_id, finance_id, odw_id):
            try:
                prof.delete_profile(aid)
            except Exception:
                pass


def _create_parent_running(env, *, source="web", website_id="", permission_mode="default", interactive=True, routing=None, timeout_seconds=1800, schedule_log_id=None):
    store = env["store"]
    alice = env["alice"]
    default_profile = env["prof"].get_profile(DEFAULT_AGENT_ID)
    topic = store.create_topic(
        title="主会话",
        agent_snapshot=build_agent_snapshot(default_profile),
        permission_mode=permission_mode,
        context={"source": source, "website_id": website_id, "user_id": alice.id},
    )
    env["created_topics"].append(topic["topic_id"])
    task = store.create_task(
        topic_id=topic["topic_id"],
        prompt="上月华东退货率",
        provider_id="local-test",
        model="stub",
        timeout_seconds=timeout_seconds,
        sql_read_timeout_seconds=300,
        sql_write_timeout_seconds=60,
        interactive=interactive,
        routing=routing or ma.build_initial_routing(mode="auto"),
        source_schedule_log_id=schedule_log_id,
    )
    store.append_user_message(topic_id=topic["topic_id"], task_id=task["task_id"], content="上月华东退货率")
    store.ensure_assistant_message(topic_id=topic["topic_id"], task_id=task["task_id"], status="running")
    store.mark_task_running(task["task_id"])
    return topic, task


# ---------------------------------------------------------------------------
# Task 1.1: Schema, legacy preservation, unique delegation_no & rollback
# ---------------------------------------------------------------------------

def test_schema_preserves_legacy_topics_and_enforces_unique_delegation_no(env_setup):
    store = env_setup["store"]
    alice = env_setup["alice"]
    sales = env_setup["sales"]
    default_profile = env_setup["prof"].get_profile(DEFAULT_AGENT_ID)

    # Legacy default topic and specialist direct topic keep IDs, bindings, snapshots, messages, and NULL delegation cols.
    t_def = store.create_topic(
        title="旧默认会话", agent_snapshot=build_agent_snapshot(default_profile),
        context={"source": "web", "user_id": alice.id},
    )
    t_dir = store.create_topic(
        title="旧销售直聊", agent_snapshot=build_agent_snapshot(sales),
        context={"source": "web", "user_id": alice.id},
    )
    env_setup["created_topics"].extend([t_def["topic_id"], t_dir["topic_id"]])

    task_def = store.create_task(
        topic_id=t_def["topic_id"], prompt="你好", provider_id="p", model="m",
        timeout_seconds=600, sql_read_timeout_seconds=60, sql_write_timeout_seconds=60,
    )
    msg = store.append_user_message(topic_id=t_def["topic_id"], task_id=task_def["task_id"], content="你好")

    assert t_def["parent_topic_id"] is None and t_def["agent_id"] == DEFAULT_AGENT_ID
    assert t_dir["parent_topic_id"] is None and t_dir["agent_id"] == sales["agent_id"]
    assert task_def["parent_task_id"] is None and task_def["delegation_no"] is None and task_def["routing"] is None
    assert msg["quoted_topic_id"] is None

    # Unique (parent_task_id, delegation_no) rejects duplicate delegation_no and rolls back cleanly.
    conn = store._connect(database=store._schema_name())
    try:
        with conn.cursor() as cur:
            snap = build_agent_snapshot(sales)
            store._insert_task_cur(
                cur, topic_id=t_dir["topic_id"], prompt="sub1", provider_id="p", model="m",
                timeout_seconds=300, sql_read_timeout_seconds=60, sql_write_timeout_seconds=60,
                snapshot=snap, parent_task_id=task_def["task_id"], delegation_no=1,
            )
            conn.commit()
            with pytest.raises(pymysql.err.IntegrityError):
                store._insert_task_cur(
                    cur, topic_id=t_dir["topic_id"], prompt="sub1-dup", provider_id="p", model="m",
                    timeout_seconds=300, sql_read_timeout_seconds=60, sql_write_timeout_seconds=60,
                    snapshot=snap, parent_task_id=task_def["task_id"], delegation_no=1,
                )
            conn.rollback()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Task 1.4: Shared delegation transaction, isolation, and direct child block
# ---------------------------------------------------------------------------

def test_delegate_transaction_auto_directed_rollback_isolation_and_direct_delivery_block(env_setup):
    store = env_setup["store"]
    sales = env_setup["sales"]
    finance = env_setup["finance"]
    alice = env_setup["alice"]

    # 1) Auto delegation with checkpoint, widget context, interactive=False, and approved_tools isolation.
    topic, task = _create_parent_running(
        env_setup, source="widget", website_id="site_a", permission_mode="acceptEdits", interactive=False,
    )
    store.add_topic_approved_tool(topic["topic_id"], "srv1:write_tool")

    # Failure rollback: unauthorized target creates ZERO child topic/task/records and leaves parent running.
    with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
        store.accept_delegation(
            parent_task_id=task["task_id"], target_agent_id=finance["agent_id"], sub_prompt="查财务",
            checkpoint={"header": {"type": "session"}, "entries": [], "leaf_id": None}, expected_version=0,
            state={"usage": {"elapsed_seconds": 1.0, "turns": 1, "tool_calls": 1}},
        )
    assert store.get_task(task["task_id"])["task_status"] == "running"
    assert store.get_session_checkpoint(topic["topic_id"]) is None

    # Name-based denials (unknown, ungranted, raw agent_id, duplicate) create ZERO child topics/tasks/records.
    dup_name = f"重名专家_{_suffix()}"
    dup_ids = [f"agent_dup_a_{_suffix()}", f"agent_dup_b_{_suffix()}"]
    try:
        for aid in dup_ids:
            env_setup["prof"].save_profile({
                "agent_id": aid, "name": dup_name, "description": "dup",
                "visibility": {"mode": "selected"}, "max_turns": 10,
            })
            env_setup["acc"].set_agent_grants(aid, user_ids=[alice.id])
        for bad_name in ("不存在助手", finance["name"], sales["agent_id"], dup_name):
            with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
                store.accept_delegation(
                    parent_task_id=task["task_id"], target_agent_name=bad_name, sub_prompt="查财务",
                    checkpoint={"header": {"type": "session"}, "entries": [], "leaf_id": None}, expected_version=0,
                    state={"usage": {"elapsed_seconds": 1.0, "turns": 1, "tool_calls": 1}},
                )
        assert store.get_task(task["task_id"])["task_status"] == "running"
        assert store.get_session_checkpoint(topic["topic_id"]) is None
        assert store.list_sdk_records(task_id=task["task_id"]) == []
    finally:
        for aid in dup_ids:
            try:
                env_setup["prof"].delete_profile(aid)
            except Exception:
                pass

    # Success auto delegation by display name resolves to sales["agent_id"].
    handoff = store.accept_delegation(
        parent_task_id=task["task_id"], target_agent_name=sales["name"], sub_prompt="上月华东退货率",
        tool_call_id="tc-1", request_id="run1:tc-1",
        checkpoint={"header": {"type": "session"}, "entries": [{"id": "e1"}], "leaf_id": "e1"},
        expected_version=0,
        state={"usage": {"elapsed_seconds": 1.5, "turns": 1, "tool_calls": 1}},
    )
    assert handoff["agent_id"] == sales["agent_id"]
    assert handoff["agent_name"] == sales["name"]
    env_setup["created_topics"].append(handoff["child_topic_id"])

    parent_after = store.get_task(task["task_id"])
    child_topic = store.get_topic(handoff["child_topic_id"])
    child_task = store.get_task(handoff["child_task_id"])

    assert parent_after["task_status"] == "waiting_child"
    assert store.get_topic(topic["topic_id"])["current_task_status"] == "waiting_child"
    assert child_topic["parent_topic_id"] == topic["topic_id"]
    assert child_topic["source"] == "widget" and child_topic["website_id"] == "site_a" and child_topic["user_id"] == alice.id
    assert child_topic["permission_mode"] == "default"  # non-interactive forced to default
    assert store.get_topic_approved_tools(child_topic["topic_id"]) == []  # no approval memory leaked
    assert child_task["interactive"] is False
    assert child_task["parent_task_id"] == task["task_id"] and child_task["delegation_no"] == 1
    assert store.list_sdk_records(task_id=task["task_id"])[0]["record_type"] == "delegation"

    # Duplicate delegation attempt while parent is waiting_child is rejected.
    with pytest.raises(ValueError, match="no longer running"):
        store.accept_delegation(
            parent_task_id=task["task_id"], target_agent_id=sales["agent_id"], sub_prompt="dup",
        )

    # Direct delivery to child topic MUST be rejected.
    with pytest.raises(ma.DelegationError, match="子会话不能直接发送消息"):
        asyncio.run(submit_message_task(
            topic_id=child_topic["topic_id"], message_type="text", message_content="直接绕过",
            store=store, coordinator=object(),
        ))

    # 2) Directed delegation preserves existing parent checkpoint and enforces max 1 delegation.
    d_topic, d_task = _create_parent_running(
        env_setup,
        routing=ma.build_initial_routing(
            mode="directed", target_agent_id=sales["agent_id"], target_agent_name=sales["name"], sub_prompt="查退货",
        ),
    )
    # Seed a prior-turn checkpoint on parent topic to verify directed delegation leaves it intact.
    prior_cp = {"header": {"type": "session"}, "entries": [{"id": "old"}], "leaf_id": "old"}
    store.commit_session_segment(task_id=d_task["task_id"], checkpoint=prior_cp, expected_version=0, state={"usage": {}})
    d_handoff = store.accept_delegation(
        parent_task_id=d_task["task_id"], target_agent_id=sales["agent_id"], sub_prompt="查退货", checkpoint=None,
    )
    env_setup["created_topics"].append(d_handoff["child_topic_id"])
    assert store.get_session_checkpoint(d_topic["topic_id"])["leaf_id"] == "old"
    # After child finishes, parent resumes with delegation_count=1 == max_delegations=1 -> 2nd delegation refused!
    store.finish_task(task_id=d_handoff["child_task_id"], task_status="finished")
    store.mark_task_running(d_task["task_id"])
    with pytest.raises(ma.DelegationError, match="上限"):
        store.accept_delegation(
            parent_task_id=d_task["task_id"], target_agent_id=sales["agent_id"], sub_prompt="second",
        )


# ---------------------------------------------------------------------------
# Task 1.5: Single-slot dual-specialist wake, restart recovery, truncation & budget
# ---------------------------------------------------------------------------

def test_wake_dual_specialist_late_finish_truncation_and_budget_exhaustion(env_setup, monkeypatch):
    store = env_setup["store"]
    sales = env_setup["sales"]
    finance = env_setup["finance"]
    env_setup["acc"].set_agent_grants(finance["agent_id"], user_ids=[env_setup["alice"].id])

    # 1) Two-specialist sequential wake, last-turn extraction (excluding thinking & retried turns), 4KiB UTF-8 truncation, and single billing.
    p_topic, p_task = _create_parent_running(env_setup, timeout_seconds=100)
    h1 = store.accept_delegation(
        parent_task_id=p_task["task_id"], target_agent_id=sales["agent_id"], sub_prompt="查华东退货率",
        tool_call_id="tc-1",
        checkpoint={"header": {"type": "session"}, "entries": [{"id": "p1"}], "leaf_id": "p1"},
        expected_version=0,
        state={"usage": {"elapsed_seconds": 5.0, "turns": 1, "tool_calls": 1}},
    )
    env_setup["created_topics"].append(h1["child_topic_id"])
    # Waiting child must NOT appear in waiting/running/parked recovery scans.
    assert p_task["task_id"] not in {t["task_id"] for t in store.list_waiting_tasks(limit=100)}
    assert p_task["task_id"] not in {t["task_id"] for t in store.list_running_tasks(limit=100)}
    assert p_task["task_id"] not in {t["task_id"] for t in store.list_parked_tasks(limit=100)}

    # Child 1 runs: turn-1 discarded by retry, turn-2 has thinking + tool + huge multi-byte CJK answer (> 4 KiB).
    store.mark_task_running(h1["child_task_id"])
    store.append_sdk_record(task_id=h1["child_task_id"], topic_id=h1["child_topic_id"], turn_index=1, record_type="agent_event", event_type="turn.started", data={"turn_id": "turn-1"})
    store.append_sdk_record(task_id=h1["child_task_id"], topic_id=h1["child_topic_id"], turn_index=1, record_type="agent_event", event_type="content.completed", data={"turn_id": "turn-1", "content_id": "c-0", "kind": "answer", "text": "应被丢弃的旧重试文本"})
    store.append_sdk_record(task_id=h1["child_task_id"], topic_id=h1["child_topic_id"], turn_index=1, record_type="agent_event", event_type="run.retrying", data={"discard_turn_id": "turn-1"})
    store.append_sdk_record(task_id=h1["child_task_id"], topic_id=h1["child_topic_id"], turn_index=2, record_type="agent_event", event_type="turn.started", data={"turn_id": "turn-2"})
    store.append_sdk_record(task_id=h1["child_task_id"], topic_id=h1["child_topic_id"], turn_index=2, record_type="agent_event", event_type="content.completed", data={"turn_id": "turn-2", "content_id": "c-0", "kind": "reasoning", "text": "内部思考不可泄露"})
    huge_answer = "华东退货率最终结论：" + ("数据明细" * 600)
    store.append_sdk_record(task_id=h1["child_task_id"], topic_id=h1["child_topic_id"], turn_index=2, record_type="agent_event", event_type="content.completed", data={"turn_id": "turn-2", "content_id": "c-1", "kind": "answer", "text": huge_answer})
    store.commit_session_segment(
        task_id=h1["child_task_id"],
        checkpoint={"header": {"type": "session"}, "entries": [{"id": "c1"}], "leaf_id": "c1"},
        expected_version=0,
        state={"usage": {"elapsed_seconds": 10.0, "turns": 2, "tool_calls": 1, "tokens": {"input_tokens": 50}}},
    )
    fin1 = store.finish_task(task_id=h1["child_task_id"], task_status="finished")
    assert fin1["wake_parent_task_id"] == p_task["task_id"]

    # Duplicate/late finish_task on child 1 must NOT double-bill or re-wake parent!
    fin1_dup = store.finish_task(task_id=h1["child_task_id"], task_status="finished")
    assert "wake_parent_task_id" not in fin1_dup

    p_woken = store.get_task(p_task["task_id"])
    assert p_woken["task_status"] == "waiting"
    pending1 = p_woken["routing"]["pending_result"]
    assert pending1["delegation_no"] == 1 and pending1["truncated"] is True
    assert len(pending1["summary"].encode("utf-8")) <= 4096
    assert "应被丢弃" not in pending1["summary"] and "内部思考" not in pending1["summary"]
    assert h1["child_topic_id"] in pending1["summary"]
    assert p_woken["routing"]["child_usage"]["elapsed_seconds"] == 10.0

    # Parent resumes, consumes delegation_no=1 while delegating to specialist 2 (finance).
    store.mark_task_running(p_task["task_id"])
    h2 = store.accept_delegation(
        parent_task_id=p_task["task_id"], target_agent_id=finance["agent_id"], sub_prompt="查11月成本",
        tool_call_id="tc-2",
        checkpoint={"header": {"type": "session"}, "entries": [{"id": "p1"}, {"id": "p2"}], "leaf_id": "p2"},
        expected_version=1,
        state={"usage": {"elapsed_seconds": 8.0, "turns": 2, "tool_calls": 2}},
        consume_delegation_no=1,
    )
    env_setup["created_topics"].append(h2["child_topic_id"])
    assert store.get_task(p_task["task_id"])["routing"]["pending_result"] is None

    # Child 2 exhausts remaining budget (parent 8s + child1 10s + child2 85s >= 100s) -> parent terminates directly with PI_RUN_TIMEOUT!
    store.mark_task_running(h2["child_task_id"])
    store.commit_session_segment(
        task_id=h2["child_task_id"],
        checkpoint={"header": {"type": "session"}, "entries": [], "leaf_id": None},
        expected_version=0,
        state={"usage": {"elapsed_seconds": 85.0, "turns": 1, "tool_calls": 1}},
    )
    fin2 = store.finish_task(task_id=h2["child_task_id"], task_status="finished")
    assert "wake_parent_task_id" not in fin2
    p_timeout = store.get_task(p_task["task_id"])
    assert p_timeout["task_status"] == "error"
    assert p_timeout["error"]["code"] == "PI_RUN_TIMEOUT"

    # 2) Single-slot coordinator (task_max_concurrency=1) runs parent -> child1 -> parent -> child2 -> parent cleanly without deadlock!
    p2_topic, p2_task = _create_parent_running(env_setup, timeout_seconds=300)
    store.set_task_status(p2_task["task_id"], "waiting")
    order_log: list[str] = []

    async def fake_execute(params, *, is_cancel_requested=None):
        order_log.append(f"{params.agent_snapshot['agent_id']}:{params.task_id}")
        if params.task_id == p2_task["task_id"]:
            cnt = int((params.routing or {}).get("delegation_count") or 0)
            if cnt == 0:
                h = store.accept_delegation(
                    parent_task_id=params.task_id, target_agent_id=sales["agent_id"], sub_prompt="s1",
                    checkpoint={"header": {"type": "session"}, "entries": [], "leaf_id": None}, expected_version=0,
                    state={"usage": {"elapsed_seconds": 1.0, "turns": 1, "tool_calls": 1}},
                )
                env_setup["created_topics"].append(h["child_topic_id"])
                return TaskExecutionResult(task_status="parked", content="", delegated_child_task_id=h["child_task_id"])
            if cnt == 1:
                h = store.accept_delegation(
                    parent_task_id=params.task_id, target_agent_id=finance["agent_id"], sub_prompt="s2",
                    checkpoint={"header": {"type": "session"}, "entries": [], "leaf_id": None}, expected_version=1,
                    state={"usage": {"elapsed_seconds": 2.0, "turns": 2, "tool_calls": 2}},
                    consume_delegation_no=1,
                )
                env_setup["created_topics"].append(h["child_topic_id"])
                return TaskExecutionResult(task_status="parked", content="", delegated_child_task_id=h["child_task_id"])
            return TaskExecutionResult(task_status="finished", content="综合汇总：销售问数 + 财务问数")
        return TaskExecutionResult(task_status="finished", content="专家结果")

    import core.task_coordinator as tc_mod
    monkeypatch.setattr(tc_mod, "execute_task_stream", fake_execute)

    async def run_single_slot():
        coord = TaskCoordinator(store=store)
        coord._semaphore = asyncio.Semaphore(1)
        await coord.start()
        try:
            await coord.submit_task(p2_task["task_id"])
            for _ in range(100):
                cur = store.get_task(p2_task["task_id"])
                if cur["task_status"] == "finished":
                    break
                await asyncio.sleep(0.05)
        finally:
            await coord.stop()

    asyncio.run(run_single_slot())
    final_p2 = store.get_task(p2_task["task_id"])
    assert final_p2["task_status"] == "finished"
    assert len(order_log) == 5  # parent -> sales -> parent -> finance -> parent
    assert order_log[1].startswith(sales["agent_id"])
    assert order_log[3].startswith(finance["agent_id"])
    assert "综合汇总" in store.get_assistant_message(p2_task["task_id"])["content"]


# ---------------------------------------------------------------------------
# Task 1.6: Projected cards, concurrent approval, revoke, cancel & unknown write
# ---------------------------------------------------------------------------

def test_card_projection_concurrent_answer_revoke_cancel_and_unknown_operation(env_setup):
    store = env_setup["store"]
    odw = env_setup["odw"]
    sales = env_setup["sales"]

    # 1) Projected permission card + schedule log sync + concurrent approval from parent & child.
    p_topic, p_task = _create_parent_running(env_setup)
    sched = store.create_message_schedule(
        topic_id=p_topic["topic_id"], name="test-sched", message_type="text",
        message_content="创建任务", cron_expr="0 9 * * *", enabled=False, timezone="UTC", next_run_at=None,
    )
    slog = store.create_message_schedule_log(schedule_id=sched["schedule_id"], topic_id=p_topic["topic_id"], status="running")
    conn = store._connect(database=store._schema_name())
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE da_agent_task SET source_schedule_id=%s, source_schedule_log_id=%s WHERE task_id=%s",
                        (sched["schedule_id"], slog["schedule_log_id"], p_task["task_id"]))
            cur.execute("UPDATE da_agent_message_schedule_log SET task_id=%s WHERE schedule_log_id=%s",
                        (p_task["task_id"], slog["schedule_log_id"]))
        conn.commit()
    finally:
        conn.close()

    h = store.accept_delegation(parent_task_id=p_task["task_id"], target_agent_id=odw["agent_id"], sub_prompt="创建 ODW 任务")
    env_setup["created_topics"].append(h["child_topic_id"])
    store.mark_task_running(h["child_task_id"])
    req_id = "seg1:call-create"
    store.commit_session_segment(
        task_id=h["child_task_id"], expected_version=0,
        checkpoint={"header": {"type": "session"}, "entries": [], "leaf_id": None},
        state={"interaction": {"request_id": req_id, "kind": "permission", "payload": {"tool_name": "create_task"}}, "usage": {"elapsed_seconds": 1.0, "turns": 1}},
        card={"record_type": "permission_request", "data": {
            "request_id": req_id, "tool_name": "create_task", "risk_level": "high",
            "title": "创建任务 需要你确认", "summary": "create_task",
            "payload_preview": {"tool_name": "create_task", "secret": "hidden"},
        }},
    )
    assert store.get_task(h["child_task_id"])["task_status"] == "waiting_permission"
    assert store.get_task(p_task["task_id"])["task_status"] == "waiting_child"
    assert store.get_message_schedule_log(slog["schedule_log_id"])["status"] == "waiting_permission"
    parent_cards = [r for r in store.list_sdk_records(task_id=p_task["task_id"]) if r["record_type"] == "permission_request"]
    assert len(parent_cards) == 1
    assert parent_cards[0]["data"]["request_id"] == req_id
    assert parent_cards[0]["data"]["child_task_id"] == h["child_task_id"]
    assert "secret" not in (parent_cards[0]["data"].get("payload_preview") or {})

    # Concurrent approval from both pages: exactly one appended, one already_resolved.
    def _approve(_):
        return store.append_permission_decision_if_waiting(task_id=h["child_task_id"], request_id=req_id, decision="allow")

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(_approve, range(2)))
    assert outcomes == ["already_resolved", "appended"]
    assert store.get_task(h["child_task_id"])["task_status"] == "waiting"
    assert store.get_task(p_task["task_id"])["task_status"] == "waiting_child"
    assert store.get_message_schedule_log(slog["schedule_log_id"])["status"] == "running"
    parent_decisions = [r for r in store.list_sdk_records(task_id=p_task["task_id"]) if r["record_type"] == "permission_decision"]
    assert len(parent_decisions) == 1 and parent_decisions[0]["data"]["decision"] == "allow"

    # Confirmed operation unknown write terminates parent without replay!
    claimed = store.claim_confirmed_operation(topic_id=h["child_topic_id"], task_id=h["child_task_id"], request_id=req_id)
    assert claimed["operation_status"] == "executing"
    with pytest.raises(ValueError, match="OPERATION_RESULT_UNKNOWN"):
        store.claim_confirmed_operation(topic_id=h["child_topic_id"], task_id=h["child_task_id"], request_id=req_id)
    fin_unknown = store.finish_task(
        task_id=h["child_task_id"], task_status="suspended",
        error={"code": "OPERATION_RESULT_UNKNOWN", "message": "外部写入结果未知"},
    )
    assert "wake_parent_task_id" not in fin_unknown
    assert store.get_task(p_task["task_id"])["task_status"] == "suspended"
    assert store.get_message_schedule_log(slog["schedule_log_id"])["status"] == "suspended"

    # 2) Revoke mid-card closes child & waiting parent with 没有可用的助手 and rejects late card answer.
    p2_topic, p2_task = _create_parent_running(env_setup)
    h2 = store.accept_delegation(parent_task_id=p2_task["task_id"], target_agent_id=odw["agent_id"], sub_prompt="建任务2")
    env_setup["created_topics"].append(h2["child_topic_id"])
    store.mark_task_running(h2["child_task_id"])
    store.commit_session_segment(
        task_id=h2["child_task_id"], expected_version=0,
        checkpoint={"header": {"type": "session"}, "entries": [], "leaf_id": None},
        state={"interaction": {"request_id": "req-rev", "kind": "permission", "payload": {}}, "usage": {}},
        card={"record_type": "permission_request", "data": {"request_id": "req-rev", "tool_name": "create_task"}},
    )
    store.terminate_delegation_on_revoke(h2["child_task_id"])
    assert store.get_task(h2["child_task_id"])["task_status"] == "error"
    assert store.get_task(p2_task["task_id"])["task_status"] == "error"
    assert store.get_task(p2_task["task_id"])["error"]["message"] == ma.NO_AVAILABLE_AGENT_MESSAGE
    assert store.append_permission_decision_if_waiting(task_id=h2["child_task_id"], request_id="req-rev", decision="allow") == "status_mismatch"

    # 3) Bidirectional cancel from child while parked suspends pair, preserves completed sibling, and blocks late finish/card.
    p3_topic, p3_task = _create_parent_running(env_setup)
    h3a = store.accept_delegation(parent_task_id=p3_task["task_id"], target_agent_id=sales["agent_id"], sub_prompt="先查销售")
    env_setup["created_topics"].append(h3a["child_topic_id"])
    store.finish_task(task_id=h3a["child_task_id"], task_status="finished")
    store.mark_task_running(p3_task["task_id"])
    h3b = store.accept_delegation(parent_task_id=p3_task["task_id"], target_agent_id=odw["agent_id"], sub_prompt="再建任务")
    env_setup["created_topics"].append(h3b["child_topic_id"])
    store.mark_task_running(h3b["child_task_id"])
    store.commit_session_segment(
        task_id=h3b["child_task_id"], expected_version=0,
        checkpoint={"header": {"type": "session"}, "entries": [], "leaf_id": None},
        state={"interaction": {"request_id": "req-c", "kind": "question", "payload": {"questions": []}}, "usage": {}},
        card={"record_type": "question_request", "data": {"request_id": "req-c", "questions": []}},
    )
    cancelled = store.request_task_cancel(h3b["child_task_id"])
    assert cancelled["task_status"] == "suspended"
    assert store.get_task(p3_task["task_id"])["task_status"] == "suspended"
    assert store.get_task(h3a["child_task_id"])["task_status"] == "finished"  # completed sibling untouched!
    assert store.append_question_answer_if_waiting(task_id=h3b["child_task_id"], request_id="req-c", answers=[]) == "status_mismatch"
    # Repeated cancel is idempotent and does not wake parent.
    assert store.request_task_cancel(p3_task["task_id"])["task_status"] == "suspended"


# ---------------------------------------------------------------------------
# Task 2.1 (PR B): Quoted reply continuation, snapshot/checkpoint reuse & guards
# ---------------------------------------------------------------------------

def test_quote_continuation_snapshot_reuse_guards_busy_revoke_and_widget_isolation(env_setup, monkeypatch):
    import core.task_submission_service as tss
    monkeypatch.setattr(tss, "resolve_runtime_provider_selection", lambda p, m: {"provider_id": p or "local-test", "model": m or "stub"})
    store = env_setup["store"]
    acc = env_setup["acc"]
    prof = env_setup["prof"]
    alice = env_setup["alice"]
    sales = env_setup["sales"]
    default_profile = prof.get_profile(DEFAULT_AGENT_ID)

    bob = acc.create_user(
        username=f"ma_bob_{_suffix()}",
        display_name="Bob",
        password_hash=hash_password("Password!123"),
        role_keys=["user"],
    )
    acc.set_agent_grants(sales["agent_id"], user_ids=[alice.id, bob.id])

    web_alice = {"source": "web", "website_id": "", "user_id": alice.id, "is_admin": False}
    web_bob = {"source": "web", "website_id": "", "user_id": bob.id, "is_admin": False}

    # 1) Create P1 parent + sales child topic with frozen v1 snapshot and saved Pi checkpoint.
    p1_topic, p1_task = _create_parent_running(env_setup, permission_mode="acceptEdits")
    h1 = store.accept_delegation(
        parent_task_id=p1_task["task_id"], target_agent_id=sales["agent_id"], sub_prompt="上月华东退货率",
    )
    child_id = h1["child_topic_id"]
    env_setup["created_topics"].append(child_id)
    store.mark_task_running(h1["child_task_id"])
    store.commit_session_segment(
        task_id=h1["child_task_id"], expected_version=0,
        checkpoint={"header": {"type": "session"}, "entries": [{"id": "sales-turn-1", "text": "华东退货率3.2%"}], "leaf_id": "sales-turn-1"},
        state={"interaction": {"request_id": "old-req"}, "usage": {"elapsed_seconds": 3.0, "turns": 1}},
    )
    store.finish_task(task_id=h1["child_task_id"], task_status="finished")
    store.mark_task_running(p1_task["task_id"])
    store.finish_task(task_id=p1_task["task_id"], task_status="finished")

    # Republish sales specialist with new name & description (v2) — quote MUST keep original v1 snapshot!
    orig_sales_name = sales["name"]
    prof.save_profile({
        **sales, "name": orig_sales_name + "_v2", "description": "新版描述", "max_turns": 25,
    })

    # 2) Submit quoted reply "按品类拆" via submit_message_task (no coordinator execution yet).
    class _StubCoord:
        def __init__(self):
            self.submitted: list[str] = []

        async def submit_task(self, tid: str):
            self.submitted.append(tid)
            return store.get_task(tid)

    coord = _StubCoord()
    # Lower parent permission_mode to default to verify quote re-applies parent mode cap to reused child.
    store.update_topic(p1_topic["topic_id"], permission_mode="default", context=web_alice)
    sub = asyncio.run(submit_message_task(
        topic_id=p1_topic["topic_id"], message_type="text", message_content="按品类拆",
        provider_id="local-test", model="stub", quoted_topic_id=child_id,
        allow_directed=True, context=web_alice, store=store, coordinator=coord,
    ))
    q_parent_task_id = sub["task_id"]
    assert coord.submitted == [q_parent_task_id]

    # Message pagination returns quoted_topic_id on the parent user message.
    page = store.list_topic_messages_page(topic_id=p1_topic["topic_id"], page=1, page_size=50, order="asc", context=web_alice)
    user_msgs = [m for m in page["items"] if m["sender_type"] == "user"]
    assert user_msgs[-1]["content"] == "按品类拆"
    assert user_msgs[-1]["quoted_topic_id"] == child_id

    # While parent is active (waiting), another quote on the same parent returns 409 conflict without adding messages.
    before_msg_total = page["total"]
    with pytest.raises(ma.DelegationConflictError):
        asyncio.run(submit_message_task(
            topic_id=p1_topic["topic_id"], message_type="text", message_content="重复并发引用",
            provider_id="local-test", model="stub", quoted_topic_id=child_id,
            allow_directed=True, context=web_alice, store=store, coordinator=coord,
        ))
    assert store.list_topic_messages_page(topic_id=p1_topic["topic_id"], context=web_alice)["total"] == before_msg_total

    # Handoff via accept_delegation in quote mode: reuses child_id, v1 snapshot, checkpoint, and caps permission_mode.
    store.mark_task_running(q_parent_task_id)
    h_quote = store.accept_delegation(
        parent_task_id=q_parent_task_id, target_agent_id=sales["agent_id"],
        sub_prompt="按品类拆", quoted_topic_id=child_id, checkpoint=None,
    )
    assert h_quote["child_topic_id"] == child_id
    assert h_quote["child_task_id"] != h1["child_task_id"]
    children = [t for t in store.list_topics(context=web_alice, include_children=True) if t.get("parent_topic_id") == p1_topic["topic_id"]]
    assert [c["topic_id"] for c in children] == [child_id]  # child count unchanged!

    q_child_task = store.get_task(h_quote["child_task_id"])
    assert q_child_task["agent_snapshot"]["name"] == orig_sales_name  # original v1 snapshot preserved!
    assert store.get_topic(child_id)["permission_mode"] == "default"  # re-applied parent mode cap
    cp_after = store.get_session_checkpoint(child_id)
    assert cp_after and cp_after["leaf_id"] == "sales-turn-1"  # existing checkpoint intact!

    # Direct delivery to child topic is still blocked.
    with pytest.raises(ma.DelegationError, match="子会话不能直接发送消息"):
        asyncio.run(submit_message_task(
            topic_id=child_id, message_type="text", message_content="绕过主会话",
            allow_directed=True, context=web_alice, store=store, coordinator=coord,
        ))

    # Finish child and parent so topic is idle for guard checks.
    store.mark_task_running(h_quote["child_task_id"])
    store.update_assistant_message(topic_id=child_id, task_id=h_quote["child_task_id"], status="finished", content="按品类拆解：家电 2.8%，服饰 3.6%")
    fin_q = store.finish_task(task_id=h_quote["child_task_id"], task_status="finished")
    assert fin_q["wake_parent_task_id"] == q_parent_task_id
    store.mark_task_running(q_parent_task_id)
    store.update_assistant_message(topic_id=p1_topic["topic_id"], task_id=q_parent_task_id, status="finished", content="销售问数按品类汇总完成")
    store.finish_task(task_id=q_parent_task_id, task_status="finished")

    # 3) Child busy while parent is idle -> 409 conflict.
    busy_child_task = store.create_task(
        topic_id=child_id, prompt="busy", provider_id="local-test", model="stub",
        timeout_seconds=60, sql_read_timeout_seconds=30, sql_write_timeout_seconds=30,
    )
    with pytest.raises(ma.DelegationConflictError):
        asyncio.run(submit_message_task(
            topic_id=p1_topic["topic_id"], message_type="text", message_content="子会话忙时引用",
            provider_id="local-test", model="stub", quoted_topic_id=child_id,
            allow_directed=True, context=web_alice, store=store, coordinator=coord,
        ))
    store.finish_task(task_id=busy_child_task["task_id"], task_status="finished")

    # 4) Cross-parent, cross-user, and mutual exclusion with target_agent_id / @mention all rejected.
    p2_alice = store.create_topic(title="另一主会话", agent_snapshot=build_agent_snapshot(default_profile), context=web_alice)
    p_bob = store.create_topic(title="Bob主会话", agent_snapshot=build_agent_snapshot(default_profile), context=web_bob)
    env_setup["created_topics"].extend([p2_alice["topic_id"], p_bob["topic_id"]])

    with pytest.raises(ma.DelegationError, match="引用的子会话无效"):
        asyncio.run(submit_message_task(
            topic_id=p2_alice["topic_id"], message_type="text", message_content="跨父引用",
            provider_id="local-test", model="stub", quoted_topic_id=child_id,
            allow_directed=True, context=web_alice, store=store, coordinator=coord,
        ))
    with pytest.raises(ma.DelegationError, match="引用的子会话无效"):
        asyncio.run(submit_message_task(
            topic_id=p_bob["topic_id"], message_type="text", message_content="跨用户引用",
            provider_id="local-test", model="stub", quoted_topic_id=child_id,
            allow_directed=True, context=web_bob, store=store, coordinator=coord,
        ))
    with pytest.raises(ma.DelegationError, match="不能同时指定专家和引用子会话"):
        asyncio.run(submit_message_task(
            topic_id=p1_topic["topic_id"], message_type="text", message_content="互斥",
            provider_id="local-test", model="stub", target_agent_id=sales["agent_id"], quoted_topic_id=child_id,
            allow_directed=True, context=web_alice, store=store, coordinator=coord,
        ))

    # 5) Cross-site Widget quote rejected without creating messages/tasks.
    w_a_topic, w_a_task = _create_parent_running(env_setup, source="widget", website_id="site_a")
    h_wa = store.accept_delegation(parent_task_id=w_a_task["task_id"], target_agent_id=sales["agent_id"], sub_prompt="站点A查询")
    env_setup["created_topics"].append(h_wa["child_topic_id"])
    store.finish_task(task_id=h_wa["child_task_id"], task_status="finished")
    store.mark_task_running(w_a_task["task_id"])
    store.finish_task(task_id=w_a_task["task_id"], task_status="finished")

    ctx_site_b = {"source": "widget", "website_id": "site_b", "user_id": alice.id, "is_admin": False}
    w_b_topic = store.create_topic(title="站点B主会话", agent_snapshot=build_agent_snapshot(default_profile), context=ctx_site_b)
    env_setup["created_topics"].append(w_b_topic["topic_id"])
    with pytest.raises(ma.DelegationError, match="引用的子会话无效"):
        asyncio.run(submit_message_task(
            topic_id=w_b_topic["topic_id"], message_type="text", message_content="跨站点引用",
            provider_id="local-test", model="stub", quoted_topic_id=h_wa["child_topic_id"],
            allow_directed=True, context=ctx_site_b, store=store, coordinator=coord,
        ))
    assert store.list_topic_messages_page(topic_id=w_b_topic["topic_id"], context=ctx_site_b)["total"] == 0

    # 6) Revoking specialist permission rejects quote submission with 没有可用的助手.
    acc.set_agent_grants(sales["agent_id"], user_ids=[])
    with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
        asyncio.run(submit_message_task(
            topic_id=p1_topic["topic_id"], message_type="text", message_content="撤权后引用",
            provider_id="local-test", model="stub", quoted_topic_id=child_id,
            allow_directed=True, context=web_alice, store=store, coordinator=coord,
        ))
