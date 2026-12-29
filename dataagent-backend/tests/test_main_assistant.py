"""Unit tests for PR A Task 1.2: main-assistant authorization, catalog filtering, and @ routing."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from core import main_assistant as ma  # noqa: E402
from core.accounts import reset_auth_for_tests, set_account_store_for_tests  # noqa: E402
from core.agent_profile_service import DEFAULT_AGENT_ID  # noqa: E402
from tests.account_test_helpers import install_fake_accounts  # noqa: E402


@pytest.fixture(autouse=True)
def _reset():
    reset_auth_for_tests()
    set_account_store_for_tests(None)
    yield
    reset_auth_for_tests()
    set_account_store_for_tests(None)


def _setup_catalog(monkeypatch):
    store, admin, alice = install_fake_accounts(
        valid_agent_ids={
            DEFAULT_AGENT_ID,
            ma.DIGEST_AGENT_ID,
            "agent_sales",
            "agent_finance",
            "agent_odw",
            "agent_dup_1",
            "agent_dup_2",
        }
    )
    role = store.create_role(role_key="odw_dev", name="数开")
    store.set_role_users(role["id"], [alice.id])
    store.set_agent_grants("agent_sales", user_ids=[alice.id])
    store.set_agent_grants("agent_odw", role_ids=[role["id"]])
    # agent_finance is NOT granted to alice.

    profiles = {
        DEFAULT_AGENT_ID: {"agent_id": DEFAULT_AGENT_ID, "name": "默认助手", "description": "主入口", "visibility": {"mode": "all"}},
        ma.DIGEST_AGENT_ID: {"agent_id": ma.DIGEST_AGENT_ID, "name": "经验总结", "description": "系统总结", "visibility": {"mode": "all"}},
        "agent_sales": {"agent_id": "agent_sales", "name": "销售问数", "description": "销售与退货率", "visibility": {"mode": "selected"}},
        "agent_finance": {"agent_id": "agent_finance", "name": "财务问数", "description": "成本与利润", "visibility": {"mode": "selected"}},
        "agent_odw": {"agent_id": "agent_odw", "name": "ODW开发", "description": "工作流与任务", "visibility": {"mode": "selected"}},
    }
    monkeypatch.setattr(ma, "list_agent_profiles", lambda: list(profiles.values()))
    import core.agent_profile_service as aps
    monkeypatch.setattr(aps, "get_agent_profile", lambda aid: profiles.get(str(aid or "").strip()))
    return store, admin, alice, profiles


def test_accessible_specialists_excludes_default_and_digest_and_honors_user_and_role_grants(monkeypatch):
    store, admin, alice, _ = _setup_catalog(monkeypatch)
    alice_specs = ma.list_accessible_specialists(alice.id)
    assert {p["agent_id"] for p in alice_specs} == {"agent_sales", "agent_odw"}
    candidates = ma.specialist_candidates_for_model(alice_specs)
    assert all(set(item.keys()) == {"name", "description"} for item in candidates)
    assert all("agent_id" not in item for item in candidates)

    admin_specs = ma.list_accessible_specialists(admin.id)
    assert {p["agent_id"] for p in admin_specs} == {"agent_sales", "agent_finance", "agent_odw"}
    assert DEFAULT_AGENT_ID not in {p["agent_id"] for p in admin_specs}
    assert ma.DIGEST_AGENT_ID not in {p["agent_id"] for p in admin_specs}

    # Disabled user sees no specialists.
    store.update_user(alice.id, is_active=False)
    assert ma.list_accessible_specialists(alice.id) == []


def test_require_specialist_access_rejects_blank_builtin_forged_and_revoked(monkeypatch):
    store, _, alice, _ = _setup_catalog(monkeypatch)
    assert ma.require_specialist_access(alice.id, "agent_sales")["name"] == "销售问数"
    assert ma.require_specialist_access(alice.id, "agent_odw")["name"] == "ODW开发"

    for bad_target in ("", "   ", None, DEFAULT_AGENT_ID, ma.DIGEST_AGENT_ID, "agent_finance", "agent_nonexistent"):
        with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
            ma.require_specialist_access(alice.id, bad_target)

    # Revoke grant dynamically -> immediately denied.
    store.set_agent_grants("agent_sales", user_ids=[])
    with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
        ma.require_specialist_access(alice.id, "agent_sales")


@pytest.mark.parametrize("source", ["web", "widget", "remote"])
def test_main_assistant_topic_detection_across_channels_and_rejects_preview_child_specialist(source):
    # Formal agent_default topics (including legacy web/widget/remote) are main topics.
    assert ma.is_main_assistant_topic({"agent_id": DEFAULT_AGENT_ID, "source": source, "parent_topic_id": None, "is_agent_preview": False}) is True
    # Preview, child, and specialist topics are NOT main topics.
    assert ma.is_main_assistant_topic({"agent_id": DEFAULT_AGENT_ID, "source": source, "parent_topic_id": None, "is_agent_preview": True}) is False
    assert ma.is_main_assistant_topic({"agent_id": DEFAULT_AGENT_ID, "source": source, "parent_topic_id": "topic_p", "is_agent_preview": False}) is False
    assert ma.is_main_assistant_topic({"agent_id": "agent_sales", "source": source, "parent_topic_id": None, "is_agent_preview": False}) is False


def test_resolve_delivery_routing_directed_mentions_and_conflicts(monkeypatch):
    _, admin, alice, profiles = _setup_catalog(monkeypatch)
    main_topic = {"topic_id": "t1", "agent_id": DEFAULT_AGENT_ID, "source": "web", "user_id": alice.id, "parent_topic_id": None, "is_agent_preview": False}

    # Plain message -> auto routing (max 3).
    auto = ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="上月华东退货率", allow_directed=True)
    assert auto["mode"] == "auto" and auto["max_delegations"] == 3

    # Manual leading @mention -> directed (max 1) with stripped sub_prompt.
    directed_at = ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="@销售问数 上月华东退货率", allow_directed=True)
    assert directed_at["mode"] == "directed"
    assert directed_at["target_agent_id"] == "agent_sales"
    assert directed_at["sub_prompt"] == "上月华东退货率"
    assert directed_at["max_delegations"] == 1

    # Structured target_agent_id without @ -> directed.
    directed_id = ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="上月华东退货率", target_agent_id="agent_sales", allow_directed=True)
    assert directed_id["mode"] == "directed" and directed_id["target_agent_id"] == "agent_sales"

    # Consistent target_agent_id + leading @name -> accepted.
    consistent = ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="@销售问数 查退货", target_agent_id="agent_sales", allow_directed=True)
    assert consistent["target_agent_id"] == "agent_sales" and consistent["sub_prompt"] == "查退货"

    # Conflict between target_agent_id and leading @name -> rejected.
    with pytest.raises(ma.DelegationError, match="不一致"):
        ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="@ODW开发 查退货", target_agent_id="agent_sales", allow_directed=True)

    # Unauthorized @财务问数 and unauthorized target_agent_id -> 没有可用的助手.
    with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
        ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="@财务问数 11月成本", allow_directed=True)
    with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
        ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="11月成本", target_agent_id="agent_finance", allow_directed=True)

    # Unknown @name -> 没有可用的助手.
    with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
        ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="@不存在助手 查一下", allow_directed=True)

    # Empty question after @mention -> rejected.
    with pytest.raises(ma.DelegationError, match="委派的问题"):
        ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="@销售问数   ", allow_directed=True)

    # Ambiguous duplicate specialist names -> rejected.
    profiles["agent_dup_1"] = {"agent_id": "agent_dup_1", "name": "重名助手", "description": "a", "visibility": {"mode": "all"}}
    profiles["agent_dup_2"] = {"agent_id": "agent_dup_2", "name": "重名助手", "description": "b", "visibility": {"mode": "all"}}
    with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
        ma.resolve_delivery_routing(topic=main_topic, user_id=admin.id, content="@重名助手 查数据", allow_directed=True)

    # Child topic rejects direct delivery.
    child_topic = {"topic_id": "t_child", "agent_id": "agent_sales", "parent_topic_id": "t1", "is_agent_preview": False}
    with pytest.raises(ma.DelegationError, match="子会话不能直接发送消息"):
        ma.resolve_delivery_routing(topic=child_topic, user_id=alice.id, content="按品类拆", allow_directed=True)

    # Non-main specialist direct topic rejects target_agent_id but allows plain direct chat.
    direct_topic = {"topic_id": "t_direct", "agent_id": "agent_sales", "parent_topic_id": None, "is_agent_preview": False}
    assert ma.resolve_delivery_routing(topic=direct_topic, user_id=alice.id, content="普通续聊", allow_directed=True) is None
    with pytest.raises(ma.DelegationError, match="仅默认助手主会话"):
        ma.resolve_delivery_routing(topic=direct_topic, user_id=alice.id, content="普通续聊", target_agent_id="agent_odw", allow_directed=True)

    # Remote / scheduled channel (`allow_directed=False`) still produces auto routing for agent_default,
    # and rejects explicit target_agent_id / quoted_topic_id.
    remote_routing = ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="@财务问数 定时查询", allow_directed=False)
    assert remote_routing["mode"] == "auto"
    with pytest.raises(ma.DelegationError, match="当前入口不支持"):
        ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="按品类拆", quoted_topic_id="t_child", allow_directed=False)

    # Quote continuation routing & mutual exclusion with target_agent_id / leading @mention.
    quoted = ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="按品类拆", quoted_topic_id="t_child", allow_directed=True)
    assert quoted["mode"] == "quote" and quoted["quoted_topic_id"] == "t_child" and quoted["max_delegations"] == 1 and quoted["sub_prompt"] == "按品类拆"
    with pytest.raises(ma.DelegationError, match="不能同时指定专家和引用子会话"):
        ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="按品类拆", target_agent_id="agent_sales", quoted_topic_id="t_child", allow_directed=True)
    with pytest.raises(ma.DelegationError, match="不能同时指定专家和引用子会话"):
        ma.resolve_delivery_routing(topic=main_topic, user_id=alice.id, content="@销售问数 按品类拆", quoted_topic_id="t_child", allow_directed=True)
    with pytest.raises(ma.DelegationError, match="仅默认助手主会话"):
        ma.resolve_delivery_routing(topic=direct_topic, user_id=alice.id, content="按品类拆", quoted_topic_id="t_child", allow_directed=True)


def test_validate_delegation_tool_args_and_utf8_truncation():
    assert ma.validate_delegation_tool_args({"target": "agent_sales", "task": "查退货"}) == ("agent_sales", "查退货")
    with pytest.raises(ma.DelegationError, match="额外字段"):
        ma.validate_delegation_tool_args({"target": "agent_sales", "task": "查", "user_id": 1})
    with pytest.raises(ma.DelegationError, match="不能为空"):
        ma.validate_delegation_tool_args({"target": "agent_sales", "task": "   "})
    with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
        ma.validate_delegation_tool_args({"target": "", "task": "查"})

    big_cjk = "退货率统计结果" * 800
    summary, truncated = ma.truncate_utf8_summary(big_cjk, max_bytes=4096, child_topic_id="topic_c1")
    assert truncated is True
    assert len(summary.encode("utf-8")) <= 4096
    assert "topic_c1" in summary
    summary.encode("utf-8").decode("utf-8")  # valid UTF-8 boundary


def test_delegation_prompts_never_expose_internal_ids(monkeypatch):
    _, _, alice, _ = _setup_catalog(monkeypatch)
    candidates = ma.specialist_candidates_for_model(ma.list_accessible_specialists(alice.id))
    sys_prompt = ma.build_delegation_system_prompt(candidates, remaining=2)
    assert "`销售问数`：销售与退货率" in sys_prompt
    assert "`ODW开发`：工作流与任务" in sys_prompt
    for forbidden in ("agent_sales", "agent_odw", "agent_finance", DEFAULT_AGENT_ID, ma.DIGEST_AGENT_ID):
        assert forbidden not in sys_prompt

    resume_prompt = ma.build_delegation_resume_prompt(
        pending_result={
            "delegation_no": 1,
            "tool_call_id": "call-99",
            "agent_id": "agent_sales",
            "agent_name": "销售问数",
            "child_topic_id": "topic_child_1",
            "child_task_id": "task_child_1",
            "status": "finished",
            "summary": "上月华东退货率 3.2%",
            "truncated": False,
        },
        original_question="上月华东退货率",
        include_original_question=True,
    )
    assert "销售问数" in resume_prompt
    assert "上月华东退货率 3.2%" in resume_prompt
    for forbidden in ("agent_id", "agent_sales", "child_topic_id", "topic_child_1", "child_task_id", "task_child_1", "tool_call_id", "call-99"):
        assert forbidden not in resume_prompt


def test_resolve_specialist_by_name_and_accept_delegation_denies_without_creating_child(monkeypatch):
    import json
    from core.delegation_store import DelegationStore

    store, admin, alice, profiles = _setup_catalog(monkeypatch)

    # Exact display name resolves to the right specialist.
    assert ma.resolve_specialist_by_name(alice.id, "销售问数")["agent_id"] == "agent_sales"
    assert ma.resolve_specialist_by_name(alice.id, "  ODW开发  ")["agent_id"] == "agent_odw"

    # Unknown, ungranted, raw agent_id, built-in, and blank names are denied.
    for bad_name in ("", "   ", None, "不存在助手", "财务问数", "agent_sales", "默认助手", "经验总结"):
        with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
            ma.resolve_specialist_by_name(alice.id, bad_name)

    # Duplicate display names among accessible specialists are denied.
    profiles["agent_dup_1"] = {"agent_id": "agent_dup_1", "name": "重名助手", "description": "a", "visibility": {"mode": "all"}}
    profiles["agent_dup_2"] = {"agent_id": "agent_dup_2", "name": "重名助手", "description": "b", "visibility": {"mode": "all"}}
    with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
        ma.resolve_specialist_by_name(admin.id, "重名助手")

    # End-to-end accept_delegation check without MySQL: name resolves and denials roll back with zero child created.
    class _FakeCursor:
        def __init__(self, owner_uid: int):
            self.owner_uid = owner_uid
            self.rowcount = 1
            self._next = None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            if "FROM da_agent_task" in sql:
                self._next = {
                    "task_id": "task_p1", "topic_id": "topic_p1", "task_status": "running",
                    "cancel_requested_at": None, "parent_task_id": None, "provider_id": "p1",
                    "model_name": "m1", "agent_id": DEFAULT_AGENT_ID, "agent_snapshot_json": "{}",
                    "timeout_seconds": 600, "sql_read_timeout_seconds": 60, "sql_write_timeout_seconds": 60,
                    "interactive": 1, "routing_json": json.dumps(ma.build_initial_routing(mode="auto")),
                }
            elif "FROM da_agent_topic" in sql:
                self._next = {
                    "topic_id": "topic_p1", "agent_id": DEFAULT_AGENT_ID, "parent_topic_id": None,
                    "is_agent_preview": 0, "current_task_id": "task_p1", "permission_mode": "default",
                    "source": "web", "website_id": "", "user_id": self.owner_uid,
                }
            else:
                self._next = None

        def fetchone(self):
            return self._next

    class _FakeConn:
        def __init__(self, owner_uid: int):
            self.owner_uid = owner_uid
            self.committed = False
            self.rolled_back = False

        def cursor(self):
            return _FakeCursor(self.owner_uid)

        def commit(self):
            self.committed = True

        def rollback(self):
            self.rolled_back = True

        def close(self):
            pass

    class _HarnessStore(DelegationStore):
        def __init__(self, owner_uid: int):
            self.owner_uid = owner_uid
            self.last_conn = None
            self.inserted_topics: list[dict] = []
            self.inserted_tasks: list[dict] = []

        def _ensure_ready(self):
            pass

        def _schema_name(self):
            return "test_db"

        def _connect(self, database=None):
            self.last_conn = _FakeConn(self.owner_uid)
            return self.last_conn

        def _normalize_context(self, ctx):
            return ctx

        def _insert_topic_cur(self, cur, **kwargs):
            self.inserted_topics.append(kwargs)
            return "topic_child_1"

        def _insert_task_cur(self, cur, **kwargs):
            self.inserted_tasks.append(kwargs)
            return "task_child_1"

        def _insert_user_message_cur(self, cur, **kwargs):
            pass

        def _insert_assistant_placeholder_cur(self, cur, **kwargs):
            pass

        def _insert_delegation_record_cur(self, cur, **kwargs):
            pass

    # Valid display name -> resolves to agent_sales and creates child.
    ok_store = _HarnessStore(alice.id)
    handoff = ok_store.accept_delegation(parent_task_id="task_p1", target_agent_name="销售问数", sub_prompt="查退货率")
    assert handoff["agent_id"] == "agent_sales"
    assert handoff["agent_name"] == "销售问数"
    assert len(ok_store.inserted_topics) == 1 and len(ok_store.inserted_tasks) == 1
    assert ok_store.last_conn.committed is True

    # Unknown, ungranted, raw agent_id, and duplicate names -> denied, rolled back, zero child created.
    for owner_uid, bad_name in (
        (alice.id, "不存在助手"),
        (alice.id, "财务问数"),
        (alice.id, "agent_sales"),
        (admin.id, "重名助手"),
    ):
        deny_store = _HarnessStore(owner_uid)
        with pytest.raises(ma.DelegationDeniedError, match=ma.NO_AVAILABLE_AGENT_MESSAGE):
            deny_store.accept_delegation(parent_task_id="task_p1", target_agent_name=bad_name, sub_prompt="查数据")
        assert deny_store.inserted_topics == []
        assert deny_store.inserted_tasks == []
        assert deny_store.last_conn.rolled_back is True
        assert deny_store.last_conn.committed is False
