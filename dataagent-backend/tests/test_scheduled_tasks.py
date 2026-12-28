"""Tests for scheduled tasks (#141): U1 create modes, U2 recent logs & read state, U3 firing & waiting sync."""
from __future__ import annotations

import asyncio
import importlib.util
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from api import routes
from core import agent_profile_service, task_coordinator
from core.accounts import AccountContext, AgentAccessDeniedError, ROLE_ADMIN, RoleRef, User, current_account_context
from core.session_checkpoint import SessionCheckpointStore
from core.task_coordinator import TaskCoordinator
from core.time_utils import to_rfc3339
from main import app
from tests.account_test_helpers import install_fake_accounts


def _user(user_id: int, username: str, *, is_admin: bool = False) -> User:
    roles = [RoleRef(id=1, role_key=ROLE_ADMIN, name="管理员", is_builtin=True)] if is_admin else []
    return User(id=user_id, username=username, display_name=username.title(), is_active=True, roles=roles)


class _ScheduleStore:
    def __init__(self) -> None:
        self.topics: dict[str, dict] = {}
        self.schedules: dict[str, dict] = {}
        self.logs: dict[str, dict] = {}
        self.queues: dict[str, dict] = {}
        self._seq = 0

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}_{self._seq}"

    def _owns_topic(self, topic: dict | None, context: dict | None) -> bool:
        if not topic:
            return False
        if context is None:
            return True
        return topic.get("user_id") == context.get("user_id")

    def create_topic(self, *, title: str, agent_snapshot=None, permission_mode=None, context=None, **_kwargs):
        topic_id = self._next_id("topic")
        snapshot = dict(agent_snapshot or {"agent_id": "agent_default", "name": "默认助手"})
        rec = {
            "topic_id": topic_id,
            "title": title,
            "agent_id": snapshot.get("agent_id", "agent_default"),
            "agent_snapshot": snapshot,
            "agent": {"agent_id": snapshot.get("agent_id", "agent_default"), "name": snapshot.get("name", "默认助手")},
            "permission_mode": permission_mode or "default",
            "source": (context or {}).get("source", "web"),
            "website_id": (context or {}).get("website_id", ""),
            "user_id": (context or {}).get("user_id"),
            "created_at": "2026-12-13T00:00:00Z",
            "updated_at": "2026-12-13T00:00:00Z",
        }
        self.topics[topic_id] = rec
        return dict(rec)

    def get_topic(self, topic_id: str, context: dict | None = None):
        topic = self.topics.get(topic_id)
        return dict(topic) if self._owns_topic(topic, context) else None

    def _enrich_schedule(self, schedule: dict) -> dict:
        topic = self.topics.get(schedule["topic_id"]) or {}
        related_logs = [l for l in self.logs.values() if l["schedule_id"] == schedule["schedule_id"]]
        latest = related_logs[-1] if related_logs else None
        return {
            **schedule,
            "topic_title": topic.get("title", ""),
            "agent_id": topic.get("agent_id", "agent_default"),
            "agent": topic.get("agent"),
            "last_run_status": latest["status"] if latest else None,
            "last_run_topic_id": latest["topic_id"] if latest else None,
        }

    def get_message_schedule(self, schedule_id: str, context: dict | None = None):
        sch = self.schedules.get(schedule_id)
        if not sch:
            return None
        if not self._owns_topic(self.topics.get(sch["topic_id"]), context):
            return None
        return self._enrich_schedule(sch)

    def query_message_schedules(self, *, topic_id: str | None = None, page: int = 1, page_size: int = 50, context=None):
        items = [
            self._enrich_schedule(s)
            for s in self.schedules.values()
            if self._owns_topic(self.topics.get(s["topic_id"]), context)
            and (not topic_id or s["topic_id"] == topic_id)
        ]
        return {"page": page, "page_size": page_size, "total": len(items), "list": items[:page_size]}

    def create_message_schedule(
        self,
        *,
        topic_id: str,
        name: str,
        message_type: str,
        message_content,
        cron_expr: str,
        enabled: bool,
        timezone: str,
        next_run_at,
        run_mode: str = "current_topic",
    ):
        sid = self._next_id("schedule")
        rec = {
            "schedule_id": sid,
            "topic_id": topic_id,
            "name": name,
            "message_type": message_type,
            "message_content": message_content,
            "cron_expr": cron_expr,
            "timezone": timezone,
            "run_mode": run_mode,
            "enabled": enabled,
            "last_task_id": None,
            "last_queue_id": None,
            "last_run_at": None,
            "next_run_at": to_rfc3339(next_run_at) if next_run_at else None,
            "last_error_message": None,
            "created_at": "2026-12-13T00:00:00Z",
            "updated_at": "2026-12-13T00:00:00Z",
        }
        self.schedules[sid] = rec
        return self._enrich_schedule(rec)

    def update_message_schedule(
        self,
        *,
        schedule_id: str,
        topic_id: str,
        name: str,
        message_type: str,
        message_content,
        cron_expr: str,
        enabled: bool,
        timezone: str,
        next_run_at,
        run_mode: str = "current_topic",
    ):
        sch = self.schedules.get(schedule_id)
        if not sch:
            return None
        sch.update(
            topic_id=topic_id,
            name=name,
            message_type=message_type,
            message_content=message_content,
            cron_expr=cron_expr,
            timezone=timezone,
            run_mode=run_mode,
            enabled=enabled,
            next_run_at=to_rfc3339(next_run_at) if next_run_at else None,
            last_error_message=None,
        )
        return self._enrich_schedule(sch)

    def delete_message_schedule(self, schedule_id: str) -> bool:
        return self.schedules.pop(schedule_id, None) is not None

    def mark_message_schedule_triggered(self, *, schedule_id: str, queue_id: str | None, fired_at: datetime, next_run_at):
        sch = self.schedules[schedule_id]
        if queue_id is not None:
            sch["last_queue_id"] = queue_id
        sch["last_run_at"] = to_rfc3339(fired_at)
        sch["next_run_at"] = to_rfc3339(next_run_at) if next_run_at else None
        sch["last_error_message"] = None
        return self._enrich_schedule(sch)

    def mark_message_schedule_failed(self, *, schedule_id: str, error_message: str):
        sch = self.schedules[schedule_id]
        sch["last_error_message"] = error_message
        return self._enrich_schedule(sch)

    def create_message_queue(self, *, topic_id: str, message_type: str, message_content, source_schedule_id=None, source_schedule_log_id=None):
        qid = self._next_id("queue")
        rec = {
            "queue_id": qid,
            "topic_id": topic_id,
            "message_type": message_type,
            "message_content": message_content,
            "source_schedule_id": source_schedule_id,
            "source_schedule_log_id": source_schedule_log_id,
            "status": "queued",
            "error_message": None,
        }
        self.queues[qid] = rec
        return dict(rec)

    def mark_message_queue_failed(self, *, queue_id: str, error_message: str):
        self.queues[queue_id]["status"] = "failed"
        self.queues[queue_id]["error_message"] = error_message

    def create_message_schedule_log(self, *, schedule_id: str, topic_id: str | None = None, status: str = "running", started_at=None):
        lid = self._next_id("schedule_log")
        sch = self.schedules[schedule_id]
        rec = {
            "schedule_log_id": lid,
            "schedule_id": schedule_id,
            "topic_id": topic_id or sch["topic_id"],
            "queue_id": None,
            "task_id": None,
            "status": status,
            "error_message": None,
            "read_at": None,
            "started_at": to_rfc3339(started_at) if started_at else "2026-12-13T00:00:00Z",
            "finished_at": None,
            "created_at": "2026-12-13T00:00:00Z",
        }
        self.logs[lid] = rec
        return self._enrich_log(rec)

    def attach_queue_to_schedule_log(self, *, schedule_log_id: str, queue_id: str, topic_id: str | None = None):
        log = self.logs[schedule_log_id]
        log["queue_id"] = queue_id
        if topic_id:
            log["topic_id"] = topic_id
        return self._enrich_log(log)

    def finish_message_schedule_log(self, *, schedule_log_id: str, status: str, error_message: str | None = None, task_id: str | None = None):
        log = self.logs[schedule_log_id]
        if task_id:
            log["task_id"] = task_id
        log["status"] = status
        log["error_message"] = error_message
        log["finished_at"] = "2026-12-13T00:01:00Z"
        return self._enrich_log(log)

    def _enrich_log(self, log: dict) -> dict:
        sch = self.schedules[log["schedule_id"]]
        source_topic = self.topics.get(sch["topic_id"]) or {}
        target_topic = self.topics.get(log["topic_id"]) or source_topic
        return {
            **log,
            "schedule_name": sch["name"],
            "run_mode": sch["run_mode"],
            "topic_title": target_topic.get("title", ""),
            "agent_id": source_topic.get("agent_id", "agent_default"),
            "agent": source_topic.get("agent"),
            "is_read": bool(log.get("read_at")),
        }

    def list_message_schedule_logs(self, *, schedule_id: str, page: int = 1, page_size: int = 50):
        items = [self._enrich_log(l) for l in self.logs.values() if l["schedule_id"] == schedule_id]
        return {"schedule_id": schedule_id, "page": page, "page_size": page_size, "total": len(items), "list": items[:page_size]}

    def list_recent_message_schedule_logs(self, *, schedule_id: str | None = None, page: int = 1, page_size: int = 50, context=None):
        matched = []
        for log in reversed(list(self.logs.values())):
            sch = self.schedules.get(log["schedule_id"])
            if not sch or not self._owns_topic(self.topics.get(sch["topic_id"]), context):
                continue
            if schedule_id and log["schedule_id"] != schedule_id:
                continue
            matched.append(self._enrich_log(log))
        unread = sum(1 for item in matched if not item["is_read"])
        return {
            "page": page,
            "page_size": page_size,
            "total": len(matched),
            "unread_count": unread,
            "list": matched[:page_size],
        }

    def mark_message_schedule_log_read(self, *, schedule_log_id: str, context=None):
        log = self.logs.get(schedule_log_id)
        if not log:
            return None
        sch = self.schedules.get(log["schedule_id"])
        if not sch or not self._owns_topic(self.topics.get(sch["topic_id"]), context):
            return None
        if not log["read_at"]:
            log["read_at"] = "2026-12-13T00:05:00Z"
        return self._enrich_log(log)


def _setup_api(monkeypatch, active_ctx_holder: dict[str, AccountContext]):
    store = _ScheduleStore()
    monkeypatch.setattr(routes, "_get_store", lambda: store)
    monkeypatch.setattr(routes, "current_account_context", lambda _req: active_ctx_holder["ctx"])
    monkeypatch.setitem(app.dependency_overrides, current_account_context, lambda: active_ctx_holder["ctx"])
    monkeypatch.setattr(routes, "require_agent_access", lambda *a, **kw: None)
    monkeypatch.setattr(routes, "get_settings", lambda: SimpleNamespace(dataagent_timezone="Asia/Shanghai"))
    monkeypatch.setattr(
        routes,
        "resolved_chat_settings_payload",
        lambda: {"default_provider_id": "", "default_model": "", "providers": []},
    )
    monkeypatch.setattr(routes, "max_context_tokens", lambda _s: 128000)
    return TestClient(app), store


def test_create_both_modes_and_query_list_u1(monkeypatch):
    alice = _user(1, "alice")
    bob = _user(2, "bob")
    holder = {"ctx": AccountContext(user=alice, source="web")}
    client, store = _setup_api(monkeypatch, holder)

    alice_topic = store.create_topic(title="日报分析", context={"user_id": 1, "source": "web"})
    bob_topic = store.create_topic(title="Bob 的会话", context={"user_id": 2, "source": "web"})

    cfg = client.get("/api/v1/nl2sql/runtime-config")
    assert cfg.status_code == 200
    assert cfg.json()["timezone"] == "Asia/Shanghai"

    res_current = client.post(
        "/api/v1/nl2sql/message-schedule",
        json={
            "topic_id": alice_topic["topic_id"],
            "name": "每日续接日报",
            "message_type": "text",
            "message_content": "汇总昨日核心指标",
            "cron_expr": "0 9 * * *",
            "run_mode": "current_topic",
            "enabled": True,
        },
    )
    assert res_current.status_code == 200
    assert res_current.json()["run_mode"] == "current_topic"
    assert res_current.json()["timezone"] == "Asia/Shanghai"
    assert res_current.json()["next_run_at"]

    res_new = client.post(
        "/api/v1/nl2sql/message-schedule",
        json={
            "topic_id": alice_topic["topic_id"],
            "name": "每周独立周报",
            "message_type": "text",
            "message_content": "生成本周销售周报",
            "cron_expr": "30 9 * * 1",
            "run_mode": "new_topic",
            "enabled": True,
        },
    )
    assert res_new.status_code == 200
    assert res_new.json()["run_mode"] == "new_topic"

    # Query returns both items from store["list"] (regression test for old items/list bug).
    queried = client.post("/api/v1/nl2sql/message-schedule/queries", json={"page": 1, "page_size": 20})
    assert queried.status_code == 200
    body = queried.json()
    assert body["total"] == 2
    assert {item["run_mode"] for item in body["list"]} == {"current_topic", "new_topic"}
    assert all(item["topic_title"] == "日报分析" for item in body["list"])

    # Invalid inputs and cross-user topic are rejected.
    assert client.post(
        "/api/v1/nl2sql/message-schedule",
        json={"topic_id": alice_topic["topic_id"], "name": " ", "message_type": "text", "message_content": "hi", "cron_expr": "0 9 * * *"},
    ).status_code == 400
    assert client.post(
        "/api/v1/nl2sql/message-schedule",
        json={"topic_id": alice_topic["topic_id"], "name": "空消息", "message_type": "text", "message_content": "  ", "cron_expr": "0 9 * * *"},
    ).status_code == 400
    assert client.post(
        "/api/v1/nl2sql/message-schedule",
        json={"topic_id": alice_topic["topic_id"], "name": "坏cron", "message_type": "text", "message_content": "hi", "cron_expr": "not-a-cron"},
    ).status_code == 400
    assert client.post(
        "/api/v1/nl2sql/message-schedule",
        json={"topic_id": alice_topic["topic_id"], "name": "坏模式", "message_type": "text", "message_content": "hi", "cron_expr": "0 9 * * *", "run_mode": "invalid"},
    ).status_code == 422
    assert client.post(
        "/api/v1/nl2sql/message-schedule",
        json={"topic_id": bob_topic["topic_id"], "name": "跨用户", "message_type": "text", "message_content": "hi", "cron_expr": "0 9 * * *"},
    ).status_code == 404

    # Bob cannot update Alice's schedule even if he passes his own topic_id.
    holder["ctx"] = AccountContext(user=bob, source="web")
    hijack = client.put(
        f"/api/v1/nl2sql/message-schedule/{res_current.json()['schedule_id']}",
        json={"topic_id": bob_topic["topic_id"], "name": "劫持", "message_type": "text", "message_content": "x", "cron_expr": "0 9 * * *"},
    )
    assert hijack.status_code == 404


def test_recent_logs_and_read_state_u2(monkeypatch):
    alice = _user(1, "alice")
    bob = _user(2, "bob")
    holder = {"ctx": AccountContext(user=alice, source="web")}
    client, store = _setup_api(monkeypatch, holder)

    alice_topic = store.create_topic(title="Alice 会话", context={"user_id": 1, "source": "web"})
    bob_topic = store.create_topic(title="Bob 会话", context={"user_id": 2, "source": "web"})
    run_topic = store.create_topic(title="每日新会话 · 12-13 09:00", context={"user_id": 1, "source": "web"})

    sch_a = store.create_message_schedule(
        topic_id=alice_topic["topic_id"],
        name="每日新会话",
        message_type="text",
        message_content="hi",
        cron_expr="0 9 * * *",
        enabled=True,
        timezone="Asia/Shanghai",
        next_run_at=datetime(2026, 12, 14, 1, 0, tzinfo=UTC),
        run_mode="new_topic",
    )
    sch_b = store.create_message_schedule(
        topic_id=bob_topic["topic_id"],
        name="Bob 任务",
        message_type="text",
        message_content="hi",
        cron_expr="0 9 * * *",
        enabled=True,
        timezone="Asia/Shanghai",
        next_run_at=datetime(2026, 12, 14, 1, 0, tzinfo=UTC),
    )
    log_a1 = store.create_message_schedule_log(schedule_id=sch_a["schedule_id"], topic_id=run_topic["topic_id"], status="completed")
    log_a2 = store.create_message_schedule_log(schedule_id=sch_a["schedule_id"], topic_id=alice_topic["topic_id"], status="waiting_permission")
    store.create_message_schedule_log(schedule_id=sch_b["schedule_id"], topic_id=bob_topic["topic_id"], status="completed")

    recent = client.post("/api/v1/nl2sql/message-schedule/logs/recent", json={"page": 1, "page_size": 20})
    assert recent.status_code == 200
    data = recent.json()
    assert data["total"] == 2
    assert data["unread_count"] == 2
    assert {item["schedule_log_id"] for item in data["list"]} == {log_a1["schedule_log_id"], log_a2["schedule_log_id"]}
    by_id = {item["schedule_log_id"]: item for item in data["list"]}
    assert by_id[log_a1["schedule_log_id"]]["topic_id"] == run_topic["topic_id"]
    assert by_id[log_a1["schedule_log_id"]]["is_read"] is False

    marked = client.post(f"/api/v1/nl2sql/message-schedule/logs/{log_a1['schedule_log_id']}/read")
    assert marked.status_code == 200
    assert marked.json()["is_read"] is True
    assert marked.json()["read_at"]
    first_read_at = marked.json()["read_at"]

    # Idempotent repeat read preserves read_at and unread_count stays 1.
    marked_again = client.post(f"/api/v1/nl2sql/message-schedule/logs/{log_a1['schedule_log_id']}/read")
    assert marked_again.status_code == 200
    assert marked_again.json()["read_at"] == first_read_at

    recent_after = client.post("/api/v1/nl2sql/message-schedule/logs/recent", json={"page": 1, "page_size": 20}).json()
    assert recent_after["unread_count"] == 1

    # Bob cannot read Alice's log.
    holder["ctx"] = AccountContext(user=bob, source="web")
    assert client.post(f"/api/v1/nl2sql/message-schedule/logs/{log_a2['schedule_log_id']}/read").status_code == 404


def test_coordinator_fire_schedule_modes_and_failure(monkeypatch):
    _acc_store, _admin, alice = install_fake_accounts()
    store = _ScheduleStore()
    old_snapshot = {
        "agent_id": "agent_sales",
        "name": "销售助手 v1",
        "description": "旧版本",
        "system_prompt": "v1 prompt",
        "sandbox_tools": ["ls"],
        "mcp_server_ids": ["mcp_a"],
        "mcp_tool_selection": {"mcp_a": ["read_a"]},
        "skill_folders": [],
        "max_turns": 10,
        "plan_timeout_action": "park",
        "env_vars": {},
        "is_default": False,
        "is_builtin": False,
    }
    source_topic = store.create_topic(
        title="源会话",
        agent_snapshot=old_snapshot,
        permission_mode="plan",
        context={"user_id": alice.id, "source": "web", "website_id": ""},
    )
    published_profiles: dict[str, dict] = {
        "agent_sales": {**old_snapshot, "visibility": {"mode": "all"}},
    }
    monkeypatch.setattr(agent_profile_service, "get_agent_profile", lambda aid: published_profiles.get(aid))

    submitted: list[dict] = []

    async def fake_submit(**kwargs):
        submitted.append(kwargs)
        return {"accepted": True, "task_id": "task_1"}

    monkeypatch.setattr(task_coordinator, "submit_message_task", fake_submit)
    monkeypatch.setattr(task_coordinator, "utc_now", lambda: datetime(2026, 12, 13, 1, 0, tzinfo=UTC))

    coordinator = TaskCoordinator(store=store)

    # Create both schedules while v1 is published.
    sch_current = store.create_message_schedule(
        topic_id=source_topic["topic_id"],
        name="续接任务",
        message_type="text",
        message_content="继续分析",
        cron_expr="0 9 * * *",
        enabled=True,
        timezone="Asia/Shanghai",
        next_run_at=datetime(2026, 12, 13, 1, 0, tzinfo=UTC),
        run_mode="current_topic",
    )
    sch_new = store.create_message_schedule(
        topic_id=source_topic["topic_id"],
        name="独立晨报",
        message_type="text",
        message_content="生成晨报",
        cron_expr="0 9 * * *",
        enabled=True,
        timezone="Asia/Shanghai",
        next_run_at=datetime(2026, 12, 13, 1, 0, tzinfo=UTC),
        run_mode="new_topic",
    )

    # Publish a new agent version (v2) AFTER the schedules were created.
    published_profiles["agent_sales"] = {
        **old_snapshot,
        "name": "销售助手 v2",
        "description": "新版本",
        "system_prompt": "v2 prompt",
        "sandbox_tools": ["ls", "grep"],
        "mcp_tool_selection": {"mcp_a": ["read_a", "read_b"]},
        "max_turns": 20,
        "visibility": {"mode": "all"},
    }

    # 1) current_topic mode keeps source conversation and its frozen v1 snapshot.
    asyncio.run(coordinator._fire_schedule(sch_current))
    assert submitted[-1]["topic_id"] == source_topic["topic_id"]
    assert store.topics[source_topic["topic_id"]]["agent_snapshot"]["name"] == "销售助手 v1"
    current_logs = store.list_message_schedule_logs(schedule_id=sch_current["schedule_id"])["list"]
    assert len(current_logs) == 1
    assert current_logs[0]["topic_id"] == source_topic["topic_id"]

    # 2) new_topic mode resolves the latest published v2 config for the new conversation.
    asyncio.run(coordinator._fire_schedule(sch_new))
    new_topic_id = submitted[-1]["topic_id"]
    assert new_topic_id != source_topic["topic_id"]
    new_topic = store.topics[new_topic_id]
    assert new_topic["user_id"] == alice.id
    assert new_topic["agent_id"] == "agent_sales"
    assert new_topic["permission_mode"] == "plan"
    assert new_topic["title"].startswith("独立晨报 · 12-13 09:00")
    assert new_topic["agent_snapshot"]["name"] == "销售助手 v2"
    assert new_topic["agent_snapshot"]["system_prompt"] == "v2 prompt"
    assert new_topic["agent_snapshot"]["sandbox_tools"] == ["ls", "grep"]
    assert new_topic["agent_snapshot"]["mcp_tool_selection"] == {"mcp_a": ["read_a", "read_b"]}
    assert new_topic["agent_snapshot"]["max_turns"] == 20
    new_logs = store.list_message_schedule_logs(schedule_id=sch_new["schedule_id"])["list"]
    assert new_logs[0]["topic_id"] == new_topic_id

    # 3) new_topic mode when agent is deleted/unpublished: fails with clear reason, creates NO topic, advances next_run_at.
    published_profiles.pop("agent_sales")
    topic_count_before = len(store.topics)
    submitted_before = len(submitted)
    asyncio.run(coordinator._fire_schedule(sch_new))
    assert len(store.topics) == topic_count_before
    assert len(submitted) == submitted_before
    new_logs_after = store.list_message_schedule_logs(schedule_id=sch_new["schedule_id"])["list"]
    assert new_logs_after[-1]["status"] == "failed"
    assert "智能体已删除、未发布或当前用户已无访问权限" in (new_logs_after[-1]["error_message"] or "")
    assert store.schedules[sch_new["schedule_id"]]["next_run_at"] == "2026-12-14T01:00:00Z"

    # 4) new_topic mode when owner loses access (restricted visibility): fails with clear reason, creates NO topic.
    published_profiles["agent_sales"] = {**old_snapshot, "visibility": {"mode": "selected"}}
    asyncio.run(coordinator._fire_schedule(sch_new))
    assert len(store.topics) == topic_count_before
    new_logs_denied = store.list_message_schedule_logs(schedule_id=sch_new["schedule_id"])["list"]
    assert new_logs_denied[-1]["status"] == "failed"
    assert "智能体已删除、未发布或当前用户已无访问权限" in (new_logs_denied[-1]["error_message"] or "")

    # 5) current_topic mode when access is denied also fails and advances next_run_at.
    asyncio.run(coordinator._fire_schedule(sch_current))
    failed_logs = store.list_message_schedule_logs(schedule_id=sch_current["schedule_id"])["list"]
    assert failed_logs[-1]["status"] == "failed"
    assert failed_logs[-1]["error_message"]
    assert store.schedules[sch_current["schedule_id"]]["next_run_at"] == "2026-12-14T01:00:00Z"


def test_commit_session_segment_updates_schedule_log_waiting_status():
    executed: list[tuple[str, tuple]] = []

    class _FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=()):
            executed.append((sql.strip(), params))
            self._last_sql = sql

        def fetchone(self):
            if "FROM da_agent_task" in self._last_sql:
                return {"topic_id": "topic_1", "task_status": "running", "cancel_requested_at": None}
            return {"version": 0}

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    class _Store(SessionCheckpointStore):
        def _schema_name(self):
            return "dataagent"

        def _connect(self, database=None):
            return _FakeConn()

    _Store().commit_session_segment(
        task_id="task_99",
        checkpoint={"header": {}, "entries": [], "leaf_id": None},
        expected_version=0,
        state={},
        card={"record_type": "permission_request", "data": {"request_id": "req_1"}},
    )
    schedule_updates = [
        (sql, params) for sql, params in executed if "UPDATE da_agent_message_schedule_log" in sql
    ]
    assert schedule_updates == [
        (
            "UPDATE da_agent_message_schedule_log SET status=%s WHERE task_id=%s AND finished_at IS NULL",
            ("waiting_permission", "task_99"),
        )
    ]


def test_migration_000053_links_from_000052():
    path = BACKEND_ROOT / "alembic/versions/20261213_000053_schedule_run_mode_and_log_read.py"
    spec = importlib.util.spec_from_file_location("mig_000053", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "20261213_000053"
    assert mod.down_revision == "20261213_000052"


def test_commit_session_segment_syncs_child_card_status_to_parent_schedule_log():
    executed: list[tuple[str, tuple]] = []

    class _FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=()):
            executed.append((sql.strip(), params))
            self._last_sql = sql
            self._last_params = params

        def fetchone(self):
            if "SELECT parent_task_id" in self._last_sql:
                return {"parent_task_id": "task_parent"}
            if "FROM da_agent_task" in self._last_sql and self._last_params == ("task_parent",):
                return {
                    "topic_id": "topic_parent",
                    "task_status": "waiting_child",
                    "cancel_requested_at": None,
                    "routing_json": '{"active_delegation":{"child_task_id":"task_child"}}',
                }
            if "FROM da_agent_task" in self._last_sql:
                return {
                    "topic_id": "topic_child",
                    "task_status": "running",
                    "cancel_requested_at": None,
                    "agent_id": "agent_odw",
                    "agent_snapshot_json": '{"agent_id":"agent_odw","name":"ODW开发"}',
                    "routing_json": None,
                }
            return {"version": 0}

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    class _Store(SessionCheckpointStore):
        def _schema_name(self):
            return "dataagent"

        def _connect(self, database=None):
            return _FakeConn()

    _Store().commit_session_segment(
        task_id="task_child",
        checkpoint={"header": {}, "entries": [], "leaf_id": None},
        expected_version=0,
        state={},
        card={"record_type": "permission_request", "data": {"request_id": "req_child_1", "tool_name": "create_task"}},
    )
    schedule_updates = [params for sql, params in executed if "UPDATE da_agent_message_schedule_log" in sql]
    assert ("waiting_permission", "task_parent") in schedule_updates
    projected_inserts = [params for sql, params in executed if "INSERT INTO da_agent_sdk_record" in sql and params[1] == "task_parent"]
    assert len(projected_inserts) == 1
    assert '"child_task_id": "task_child"' in projected_inserts[0][3]
