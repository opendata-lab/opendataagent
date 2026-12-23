from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pymysql
import pytest
from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import core.accounts.service as account_service
import core.topic_share as topic_share
import core.topic_workspace as topic_workspace
import main
from core.accounts import ROLE_USER, hash_password
from core.topic_task_store import TopicTaskStore
from tests.account_test_helpers import bearer_headers, install_fake_accounts


class _FakeShareCursor:
    def __init__(self, db: _FakeShareDB):
        self.db = db
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql: str, params=()):
        q = " ".join(sql.split())
        if q.startswith("SELECT share_id, source_topic_id") and "WHERE share_id = %s" in q:
            self._row = self.db.shares.get(params[0])
        elif q.startswith("SELECT share_id, source_topic_id") and "WHERE source_topic_id = %s" in q:
            self._row = next((r for r in self.db.shares.values() if r["source_topic_id"] == params[0]), None)
        elif q.startswith("INSERT INTO da_agent_topic_share"):
            share_id, source_topic_id, owner_uid, owner_name, agent_id, agent_name, title, msgs, files = params
            if self.db.fail_next_share_insert_duplicate or any(
                r["source_topic_id"] == source_topic_id for r in self.db.shares.values()
            ):
                self.db.fail_next_share_insert_duplicate = False
                raise pymysql.err.IntegrityError(1062, "Duplicate entry")
            self.db.pending_shares[share_id] = {
                "share_id": share_id,
                "source_topic_id": source_topic_id,
                "owner_user_id": owner_uid,
                "owner_display_name": owner_name,
                "agent_id": agent_id,
                "agent_name": agent_name,
                "title": title,
                "messages_json": msgs,
                "files_json": files,
                "created_at": datetime(2026, 12, 20, 10, 0, tzinfo=UTC),
            }
        elif q.startswith("DELETE FROM da_agent_topic_share WHERE share_id = %s"):
            self.db.pending_deletes.append(params[0])
        elif q.startswith("INSERT INTO da_agent_topic "):
            topic_id, title, last_seq, agent_id, snapshot_json, perm_mode, user_id = params
            snap = json.loads(snapshot_json)
            self.db.pending_topics[topic_id] = {
                "topic_id": topic_id,
                "title": title,
                "agent_id": agent_id,
                "agent_snapshot": snap,
                "agent": {"agent_id": agent_id, "name": snap.get("name", ""), "description": "", "is_default": False},
                "permission_mode": perm_mode,
                "source": "web",
                "user_id": user_id,
                "username": "",
                "display_name": "",
                "current_task_id": None,
                "current_task_status": None,
                "last_message_seq": last_seq,
                "is_agent_preview": False,
                "created_at": "2026-12-20T10:00:00Z",
                "updated_at": "2026-12-20T10:00:00Z",
            }
        elif q.startswith("INSERT INTO da_agent_message "):
            if self.db.fail_next_fork_message_insert:
                self.db.fail_next_fork_message_insert = False
                raise RuntimeError("simulated DB failure")
            msg_id, topic_id, sender, msg_type, content, seq_id, err_json, att_json, fork_blocks_json = params
            self.db.pending_messages.setdefault(topic_id, []).append(
                {
                    "message_id": msg_id,
                    "topic_id": topic_id,
                    "task_id": None,
                    "sender_type": sender,
                    "type": msg_type,
                    "status": "success",
                    "content": content,
                    "seq_id": seq_id,
                    "usage_json": None,
                    "feedback": "",
                    "error_json": err_json,
                    "attachments_json": att_json,
                    "fork_blocks_json": fork_blocks_json,
                    "show_in_ui": 1,
                    "created_at": datetime(2026, 12, 20, 10, 0, tzinfo=UTC),
                    "updated_at": datetime(2026, 12, 20, 10, 0, tzinfo=UTC),
                    "finished_at": None,
                }
            )
        else:
            raise AssertionError(f"Unexpected SQL: {q}")

    def fetchone(self):
        return self._row


class _FakeConn:
    def __init__(self, db: _FakeShareDB):
        self.db = db

    def cursor(self):
        return _FakeShareCursor(self.db)

    def commit(self):
        self.db.shares.update(self.db.pending_shares)
        for sid in self.db.pending_deletes:
            self.db.shares.pop(sid, None)
        self.db.topics.update(self.db.pending_topics)
        for tid, msgs in self.db.pending_messages.items():
            self.db.raw_fork_rows.setdefault(tid, []).extend(msgs)
        self._clear_pending()

    def rollback(self):
        self._clear_pending()

    def _clear_pending(self):
        self.db.pending_shares.clear()
        self.db.pending_deletes.clear()
        self.db.pending_topics.clear()
        self.db.pending_messages.clear()

    def close(self):
        return None


class _FakeShareDB:
    def __init__(self):
        self.topics: dict[str, dict] = {}
        self.messages: dict[str, list[dict]] = {}
        self.raw_fork_rows: dict[str, list[dict]] = {}
        self.shares: dict[str, dict] = {}
        self.pending_shares: dict[str, dict] = {}
        self.pending_deletes: list[str] = []
        self.pending_topics: dict[str, dict] = {}
        self.pending_messages: dict[str, list[dict]] = {}
        self.fail_next_share_insert_duplicate = False
        self.fail_next_fork_message_insert = False
        self._normalizer = TopicTaskStore()

    def _ensure_ready(self):
        return None

    def _schema_name(self):
        return "test_schema"

    def _connect(self, database=None):
        return _FakeConn(self)

    def get_topic(self, topic_id: str, context=None):
        topic = self.topics.get(topic_id)
        if not topic:
            return None
        if context and context.get("user_id") and int(topic["user_id"]) != int(context["user_id"]):
            return None
        return dict(topic)

    def list_topic_messages(self, topic_id: str):
        if topic_id in self.raw_fork_rows:
            return [self._normalizer._normalize_message_row(r, history=None) for r in self.raw_fork_rows[topic_id]]
        return list(self.messages.get(topic_id, []))


@pytest.fixture
def share_env(tmp_path, monkeypatch):
    acc_store, admin, alice = install_fake_accounts(user_username="alice")
    bob = acc_store.create_user(
        username="bob",
        display_name="Bob",
        password_hash=hash_password("bob12345"),
        role_keys=[ROLE_USER],
    )
    db = _FakeShareDB()
    agents = {
        "agent_public": {
            "agent_id": "agent_public",
            "name": "公开分析助手",
            "description": "",
            "permission_mode": "default",
            "visibility": {"mode": "all"},
        },
        "agent_restricted": {
            "agent_id": "agent_restricted",
            "name": "受限财务助手",
            "description": "",
            "permission_mode": "default",
            "visibility": {"mode": "selected"},
        },
    }
    acc_store.set_agent_grants("agent_restricted", user_ids=[alice.id])

    monkeypatch.setattr(topic_workspace, "_resolve_runtime_root", lambda raw=None: tmp_path)
    monkeypatch.setattr(topic_share, "get_topic_task_store", lambda: db)
    monkeypatch.setattr(topic_share, "get_agent_profile", lambda aid: agents.get(aid))
    monkeypatch.setattr("core.agent_profile_service.get_agent_profile", lambda aid: agents.get(aid))
    monkeypatch.setattr(
        account_service,
        "_allowed_widget_sites",
        lambda: [{"website_id": "site_1", "allowed_origins": ["https://host.example"]}],
    )

    def seed_topic(topic_id: str, owner_id: int, agent_id: str = "agent_public", *, status=None, preview=False):
        db.topics[topic_id] = {
            "topic_id": topic_id,
            "title": "Q4 营收分析",
            "agent_id": agent_id,
            "agent": {"agent_id": agent_id, "name": agents[agent_id]["name"]},
            "user_id": owner_id,
            "current_task_status": status,
            "is_agent_preview": preview,
        }
        db.messages[topic_id] = [
            {
                "message_id": "m1",
                "topic_id": topic_id,
                "task_id": "t1",
                "sender_type": "user",
                "type": "chat",
                "status": "success",
                "content": "查一下各地区营收",
                "seq_id": 1,
                "feedback": "",
                "attachments": [],
                "created_at": "2026-12-20T09:00:00Z",
            },
            {
                "message_id": "m2",
                "topic_id": topic_id,
                "task_id": "t1",
                "sender_type": "assistant",
                "type": "assistant",
                "status": "finished",
                "content": "结果见 [报告](output/report.csv)。",
                "seq_id": 2,
                "feedback": "like",
                "attachments": [{"name": "report.csv", "rel_path": "output/report.csv", "size": 12, "kind": "output"}],
                "error": {"message": "部分字段缺失", "traceback": "secret stack", "provider_error": {"key": "sk-xxx"}},
                "blocks": [
                    {"type": "thinking", "text": "先确认口径"},
                    {"type": "main_text", "text": "结果见 [报告](output/report.csv)。"},
                    {"type": "tool_use", "tool_id": "tc_sql", "tool_name": "run_sql", "input": {"sql": "SELECT 1"}, "output": {"rows": [[1]]}, "is_error": False},
                    {"type": "tool_use", "tool_id": "tc_write", "tool_name": "write_table", "input": {"secret_token": "leak"}, "output": "ok", "approval_status": "allowed", "is_error": False},
                    {"type": "permission_request", "request_id": "req_1", "tool_call_id": "tc_write", "tool_name": "write_table", "tool_title": "写入表", "title": "确认写入", "summary": "写结果表", "payload_preview": {"secret": "hide"}, "source": "user", "decision": "allow"},
                    {"type": "question_request", "request_id": "q_1", "questions": [{"id": "q1", "question": "统计口径"}], "answers": [{"question_id": "q1", "selected": ["含税"]}], "answered": True},
                ],
                "records": [{"record_type": "sdk_event", "data": {"topic_id": topic_id}}],
                "created_at": "2026-12-20T09:01:00Z",
                "finished_at": "2026-12-20T09:02:00Z",
            },
        ]
        ws = topic_workspace.resolve_topic_workspace(topic_id)
        (ws / "output").mkdir(parents=True, exist_ok=True)
        (ws / "output" / "report.csv").write_text("region,rev\nCN,100\n", encoding="utf-8")
        (ws / ".claude").mkdir(parents=True, exist_ok=True)
        (ws / ".claude" / "state.json").write_text('{"secret":true}', encoding="utf-8")
        outside = tmp_path / "outside.txt"
        outside.write_text("nope", encoding="utf-8")
        (ws / "output" / "link.txt").symlink_to(outside)

    return {
        "client": TestClient(main.app),
        "db": db,
        "agents": agents,
        "admin": admin,
        "alice": alice,
        "bob": bob,
        "tmp_path": tmp_path,
        "seed_topic": seed_topic,
    }


def test_uc1_create_idempotent_immutable_and_revoke(share_env):
    c, db, alice, bob, admin = share_env["client"], share_env["db"], share_env["alice"], share_env["bob"], share_env["admin"]
    share_env["seed_topic"]("topic_a", alice.id)

    # Empty / active / preview rejected with 400
    share_env["seed_topic"]("topic_run", alice.id, status="running")
    assert c.post("/api/v1/nl2sql/topics/topic_run/share", headers=bearer_headers(alice.id)).status_code == 400
    share_env["seed_topic"]("topic_prev", alice.id, preview=True)
    assert c.post("/api/v1/nl2sql/topics/topic_prev/share", headers=bearer_headers(alice.id)).status_code == 400
    share_env["seed_topic"]("topic_empty", alice.id)
    db.messages["topic_empty"] = []
    assert c.post("/api/v1/nl2sql/topics/topic_empty/share", headers=bearer_headers(alice.id)).status_code == 400

    # No share yet -> {"share": null}
    assert c.get("/api/v1/nl2sql/topics/topic_a/share", headers=bearer_headers(alice.id)).json() == {"share": None}

    # Idempotent create
    r1 = c.post("/api/v1/nl2sql/topics/topic_a/share", headers=bearer_headers(alice.id))
    r2 = c.post("/api/v1/nl2sql/topics/topic_a/share", headers=bearer_headers(alice.id))
    assert r1.status_code == 200 and r2.status_code == 200
    share_id = r1.json()["share_id"]
    assert share_id == r2.json()["share_id"]
    assert c.get("/api/v1/nl2sql/topics/topic_a/share", headers=bearer_headers(alice.id)).json()["share"]["share_id"] == share_id

    # Immutability after new message + deleting source topic
    db.messages["topic_a"].append({"sender_type": "user", "content": "后续消息", "seq_id": 3})
    db.topics.pop("topic_a")
    topic_workspace.delete_topic_workspace("topic_a")
    detail = c.get(f"/api/v1/nl2sql/shares/{share_id}", headers=bearer_headers(bob.id))
    assert detail.status_code == 200
    body = detail.json()
    assert len(body["messages"]) == 2
    assert not any("后续消息" in m["content"] for m in body["messages"])
    assert body["can_revoke"] is False

    # Non-owner revoke -> 403; owner revoke after source topic deleted -> 200 + 404 afterwards
    assert c.delete(f"/api/v1/nl2sql/shares/{share_id}", headers=bearer_headers(bob.id)).status_code == 403
    assert c.delete(f"/api/v1/nl2sql/shares/{share_id}", headers=bearer_headers(alice.id)).status_code == 200
    assert not topic_workspace.resolve_share_root(share_id).exists()
    assert c.get(f"/api/v1/nl2sql/shares/{share_id}", headers=bearer_headers(bob.id)).status_code == 404
    assert c.delete(f"/api/v1/nl2sql/shares/{share_id}", headers=bearer_headers(admin.id)).status_code == 404


def test_sanitization_file_security_and_limits(share_env, monkeypatch):
    c, alice, bob = share_env["client"], share_env["alice"], share_env["bob"]
    share_env["seed_topic"]("topic_sec", alice.id)
    share_id = c.post("/api/v1/nl2sql/topics/topic_sec/share", headers=bearer_headers(alice.id)).json()["share_id"]

    detail = c.get(f"/api/v1/nl2sql/shares/{share_id}", headers=bearer_headers(bob.id)).json()
    dumped = json.dumps(detail["messages"], ensure_ascii=False)
    for forbidden in ("topic_sec", "t1", "m2", "secret_token", "payload_preview", "req_1", "q_1", "secret stack", "sk-xxx"):
        assert forbidden not in dumped
    assistant = detail["messages"][1]
    assert assistant["feedback"] == ""
    assert assistant["error"] == {"message": "部分字段缺失"}
    blocks = assistant["blocks"]
    assert blocks[0] == {"type": "thinking", "text": "先确认口径"}
    assert blocks[1] == {"type": "main_text", "text": "结果见 [报告](output/report.csv)。"}
    assert blocks[2]["tool_name"] == "run_sql" and blocks[2]["input"] == {"sql": "SELECT 1"}
    assert blocks[3]["tool_name"] == "write_table" and "input" not in blocks[3]
    assert blocks[4]["title"] == "确认写入" and blocks[4]["decision"] == "allow"
    assert blocks[5]["answered"] is True and blocks[5]["answers"][0]["selected"] == ["含税"]

    # File allowlist excludes .claude and symlinks; security headers present; traversal/hidden -> 404
    assert [f["rel_path"] for f in detail["files"]] == ["output/report.csv"]
    f_resp = c.get(f"/api/v1/nl2sql/shares/{share_id}/files/output/report.csv?download=1", headers=bearer_headers(bob.id))
    assert f_resp.status_code == 200
    assert f_resp.headers["x-content-type-options"] == "nosniff"
    assert f_resp.headers["cache-control"] == "private, no-store"
    assert "attachment" in f_resp.headers["content-disposition"]
    assert c.get(f"/api/v1/nl2sql/shares/{share_id}/files/.claude/state.json", headers=bearer_headers(bob.id)).status_code == 404
    assert c.get(f"/api/v1/nl2sql/shares/{share_id}/files/output/..%2Foutside.txt", headers=bearer_headers(bob.id)).status_code == 404
    assert c.get(f"/api/v1/nl2sql/shares/{share_id}/files/output/link.txt", headers=bearer_headers(bob.id)).status_code == 404

    # Size / file count limit -> 400
    share_env["seed_topic"]("topic_big", alice.id)
    monkeypatch.setattr(topic_share, "MAX_SHARE_BYTES", 5)
    assert c.post("/api/v1/nl2sql/topics/topic_big/share", headers=bearer_headers(alice.id)).status_code == 400


def test_uc2_uc4_auth_boundaries_and_agent_degradation(share_env):
    c, agents, alice, bob = share_env["client"], share_env["agents"], share_env["alice"], share_env["bob"]
    share_env["seed_topic"]("topic_r", alice.id, agent_id="agent_restricted")
    share_id = c.post("/api/v1/nl2sql/topics/topic_r/share", headers=bearer_headers(alice.id)).json()["share_id"]

    # Unauthenticated -> 401
    assert c.get(f"/api/v1/nl2sql/shares/{share_id}").status_code == 401
    assert c.get(f"/api/v1/nl2sql/shares/{share_id}/files/output/report.csv").status_code == 401

    # Widget credentials -> 403
    widget_headers = {
        "X-DataAgent-Client": "widget",
        "X-DataAgent-Website-Id": "site_1",
        "Origin": "https://host.example",
        "X-DataAgent-User-Id": "alice",
    }
    assert c.get(f"/api/v1/nl2sql/shares/{share_id}", headers=widget_headers).status_code == 403
    assert c.get(f"/api/v1/nl2sql/shares/{share_id}/files/output/report.csv", headers=widget_headers).status_code == 403

    # Bob has no access to restricted agent -> view 200 with can_fork=False, fork -> 403
    detail = c.get(f"/api/v1/nl2sql/shares/{share_id}", headers=bearer_headers(bob.id))
    assert detail.status_code == 200
    assert detail.json()["can_fork"] is False
    assert detail.json()["cannot_fork_reason"] == "no_agent_access"
    assert c.post(f"/api/v1/nl2sql/shares/{share_id}/fork", headers=bearer_headers(bob.id)).status_code == 403

    # Agent deleted -> view 200 with agent_deleted, fork -> 409
    agents.pop("agent_restricted")
    detail_del = c.get(f"/api/v1/nl2sql/shares/{share_id}", headers=bearer_headers(bob.id))
    assert detail_del.status_code == 200
    assert detail_del.json()["cannot_fork_reason"] == "agent_deleted"
    assert c.post(f"/api/v1/nl2sql/shares/{share_id}/fork", headers=bearer_headers(bob.id)).status_code == 409


def test_uc3_fork_hydrates_blocks_preserves_clarification_and_rolls_back(share_env):
    c, db, alice, bob = share_env["client"], share_env["db"], share_env["alice"], share_env["bob"]
    share_env["seed_topic"]("topic_pub", alice.id, agent_id="agent_public")
    share_id = c.post("/api/v1/nl2sql/topics/topic_pub/share", headers=bearer_headers(alice.id)).json()["share_id"]

    # Rollback on DB failure cleans workspace and leaves no topic
    db.fail_next_fork_message_insert = True
    with pytest.raises(RuntimeError, match="simulated DB failure"):
        topic_share.fork_share(share_id, bob)
    assert all(t["user_id"] != bob.id for t in db.topics.values())

    # Successful fork
    fork_resp = c.post(f"/api/v1/nl2sql/shares/{share_id}/fork", headers=bearer_headers(bob.id))
    assert fork_resp.status_code == 200
    forked = fork_resp.json()
    new_tid = forked["topic_id"]
    assert forked["title"].startswith("来自分享 · ")
    assert forked["user_id"] == bob.id
    assert (topic_workspace.resolve_topic_workspace(new_tid) / "output" / "report.csv").is_file()

    reloaded = db.list_topic_messages(new_tid)
    assert len(reloaded) == 2
    assistant = reloaded[1]
    assert assistant["task_id"] is None
    assert assistant["feedback"] == ""
    assert assistant["records"] == []
    assert any(b["type"] == "question_request" for b in assistant["blocks"])
    assert "[澄清确认] 统计口径: 含税" in assistant["content"]


def test_duplicate_unique_key_race_cleans_dir_and_returns_existing(share_env):
    db, alice = share_env["db"], share_env["alice"]
    share_env["seed_topic"]("topic_race", alice.id)
    first = topic_share.create_or_get_share("topic_race", alice)
    # Simulate race: bypass initial select by clearing then triggering duplicate on insert
    saved = db.shares.pop(first["share_id"])
    orig_select = topic_share._select_share_by_topic
    calls = {"n": 0}

    def flaky_select(conn, tid):
        calls["n"] += 1
        if calls["n"] == 1:
            return None
        return saved

    db.fail_next_share_insert_duplicate = True
    topic_share._select_share_by_topic = flaky_select
    try:
        second = topic_share.create_or_get_share("topic_race", alice)
    finally:
        topic_share._select_share_by_topic = orig_select
        db.shares[first["share_id"]] = saved
    assert second["share_id"] == first["share_id"]
    shares_dir = share_env["tmp_path"] / "shares"
    assert [p.name for p in shares_dir.iterdir()] == [first["share_id"]]
