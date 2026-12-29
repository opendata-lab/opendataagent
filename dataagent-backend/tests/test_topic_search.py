from __future__ import annotations

import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import api.routes as nl2sql_routes
import core.accounts.service as account_service
import main
from core.accounts import ROLE_ADMIN, ROLE_USER, hash_password
from core.topic_task_store import (
    TopicTaskStore,
    _build_like_predicate,
    _decode_search_cursor,
    _encode_search_cursor,
    _extract_snippet,
    _find_highlight_ranges,
    _parse_search_terms,
)
from tests.account_test_helpers import bearer_headers, install_fake_accounts


# ── Pure helper unit tests ───────────────────────────────────────────────────


def test_parse_search_terms_dedups_and_caps():
    assert _parse_search_terms("   ") == []
    assert _parse_search_terms("退货率  GMV  gmv  华东") == ["退货率", "GMV", "华东"]
    assert _parse_search_terms("a b c d e f g") == ["a", "b", "c", "d", "e"]


def test_like_predicate_escapes_wildcards_and_handles_short_or_special_terms():
    sql, params = _build_like_predicate("m.content", ["退货", "AI"])
    assert sql == "m.content LIKE %s ESCAPE '!' AND m.content LIKE %s ESCAPE '!'"
    assert params == ["%退货%", "%AI%"]

    sql1, params1 = _build_like_predicate("m.content", ["率"])
    assert sql1 == "m.content LIKE %s ESCAPE '!'"
    assert params1 == ["%率%"]

    sql_op, params_op = _build_like_predicate("m.content", ['+退货率-"test"*()'])
    assert params_op == ['%+退货率-"test"*()%']

    sql_esc, params_esc = _build_like_predicate("m.content", ["100%_!a"])
    assert params_esc == ["%100!%!_!!a%"]


def test_cursor_roundtrip_and_invalid_cursor():
    ts = datetime(2026, 12, 20, 8, 30, 15, tzinfo=UTC)
    encoded = _encode_search_cursor(1, ts, "topic_abc")
    rank, decoded_ts, tid = _decode_search_cursor(encoded)
    assert (rank, decoded_ts, tid) == (1, ts, "topic_abc")
    assert _decode_search_cursor("") is None
    with pytest.raises(ValueError):
        _decode_search_cursor("not-valid-base64!!!")
    with pytest.raises(ValueError):
        _decode_search_cursor("e30")  # {}


def test_snippet_extraction_and_unicode_codepoint_highlights():
    text = "📊 " + ("这是一段很长的前置背景说明文字" * 3) + "华东区退货率环比上升 1.8 个百分点" + ("后续分析内容" * 15)
    snippet = _extract_snippet(text, ["退货率"])
    assert snippet["text"].startswith("…")
    assert snippet["text"].endswith("…")
    assert snippet["highlights"]
    start, end = snippet["highlights"][0]
    assert snippet["text"][start:end] == "退货率"

    # Multi-term highlighting with emoji prefix preserves Python code-point offsets.
    title = "📊 华东区退货率分析"
    ranges = _find_highlight_ranges(title, ["退货率", "华东"])
    assert [title[s:e] for s, e in ranges] == ["华东", "退货率"]


# ── Route auth & isolation contract tests (Platform + Widget) ────────────────


class _SpySearchStore:
    def __init__(self, response: dict[str, Any] | None = None, error: Exception | None = None):
        self.calls: list[dict[str, Any]] = []
        self.response = response or {"items": [], "next_cursor": None, "has_more": False}
        self.error = error

    def init_schema(self):
        return None

    def search_topics(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response

    def get_topic(self, topic_id: str, context=None):
        raise AssertionError(f"/topics/search must not route to get_topic({topic_id!r})")


def _setup_route_env(monkeypatch, spy_store: _SpySearchStore):
    account_store, admin_u, user_a = install_fake_accounts(valid_agent_ids={"agent_a", "agent_restricted"})
    profiles = {
        "agent_a": {"agent_id": "agent_a", "name": "运营助手", "visibility": {"mode": "all"}},
        "agent_restricted": {"agent_id": "agent_restricted", "name": "机密助手", "visibility": {"mode": "selected"}},
    }
    monkeypatch.setattr("core.agent_profile_service.get_agent_profile", lambda aid: profiles.get(aid))
    monkeypatch.setattr(
        account_service,
        "_allowed_widget_sites",
        lambda: [{"website_id": "site_1", "allowed_origins": ["https://host.example"]}],
    )
    monkeypatch.setattr(nl2sql_routes, "_get_store", lambda: spy_store)
    return account_store, user_a, admin_u


def test_route_platform_auth_agent_access_and_precedence(monkeypatch):
    sample_resp = {
        "items": [
            {
                "topic_id": "topic_1",
                "title": "月度复盘",
                "title_highlights": [],
                "updated_at": "2026-12-20T08:00:00Z",
                "match_kind": "content",
                "message_id": "msg_1",
                "sender_type": "assistant",
                "snippet": {"text": "…华东区退货率环比上升…", "highlights": [[4, 7]]},
            }
        ],
        "next_cursor": None,
        "has_more": False,
    }
    spy = _SpySearchStore(response=sample_resp)
    _, user_a, admin_u = _setup_route_env(monkeypatch, spy)
    client = TestClient(main.app)

    # Unauthenticated -> 401
    assert client.get("/api/v1/nl2sql/topics/search", params={"q": "退货"}).status_code == 401

    # Platform Web search does NOT require agent_id and searches across all own agents.
    res_no_agent = client.get(
        "/api/v1/nl2sql/topics/search",
        params={"q": "退货率", "limit": 10},
        headers=bearer_headers(user_a.id),
    )
    assert res_no_agent.status_code == 200
    assert res_no_agent.json()["items"][0]["topic_id"] == "topic_1"
    assert spy.calls[-1]["agent_id"] is None
    assert spy.calls[-1]["context"]["user_id"] == user_a.id
    assert spy.calls[-1]["context"]["source"] == "web"

    # Platform Web ignores any legacy agent_id query param (even restricted/deleted) and keeps own cross-agent scope.
    for legacy_aid in ("agent_a", "agent_restricted", "agent_deleted"):
        res = client.get(
            "/api/v1/nl2sql/topics/search",
            params={"agent_id": legacy_aid, "q": "退货率"},
            headers=bearer_headers(user_a.id),
        )
        assert res.status_code == 200
        assert spy.calls[-1]["agent_id"] is None
        assert spy.calls[-1]["context"]["user_id"] == user_a.id

    # Admin search passes admin's own user_id (still scoped to own topics in store)
    res_admin = client.get(
        "/api/v1/nl2sql/topics/search",
        params={"q": "退货率"},
        headers=bearer_headers(admin_u.id),
    )
    assert res_admin.status_code == 200
    assert spy.calls[-1]["agent_id"] is None
    assert spy.calls[-1]["context"]["user_id"] == admin_u.id

    # Invalid cursor -> 400
    spy.error = ValueError("invalid cursor")
    res_bad = client.get(
        "/api/v1/nl2sql/topics/search",
        params={"q": "退货率", "cursor": "bad"},
        headers=bearer_headers(user_a.id),
    )
    assert res_bad.status_code == 400


def test_route_widget_auth_and_scoping(monkeypatch):
    spy = _SpySearchStore()
    _, user_a, _ = _setup_route_env(monkeypatch, spy)
    client = TestClient(main.app)

    # Missing user id -> 401 WIDGET_LOGIN_REQUIRED
    res_unauth = client.get(
        "/api/v1/nl2sql/topics/search",
        params={"agent_id": "agent_a", "q": "退货"},
        headers={
            "X-DataAgent-Client": "widget",
            "X-DataAgent-Website-Id": "site_1",
            "Origin": "https://host.example",
        },
    )
    assert res_unauth.status_code == 401

    # Disallowed site -> 403
    res_bad_site = client.get(
        "/api/v1/nl2sql/topics/search",
        params={"agent_id": "agent_a", "q": "退货"},
        headers={
            "X-DataAgent-Client": "widget",
            "X-DataAgent-Website-Id": "unknown_site",
            "X-DataAgent-User-Id": "alice",
            "Origin": "https://host.example",
        },
    )
    assert res_bad_site.status_code == 403

    # Widget missing or blank agent_id -> 400
    w_hdr = {
        "X-DataAgent-Client": "widget",
        "X-DataAgent-Website-Id": "site_1",
        "X-DataAgent-User-Id": "alice",
        "Origin": "https://host.example",
    }
    assert client.get("/api/v1/nl2sql/topics/search", params={"q": "退货"}, headers=w_hdr).status_code == 400
    assert client.get("/api/v1/nl2sql/topics/search", params={"agent_id": "  ", "q": "退货"}, headers=w_hdr).status_code == 400

    # Valid Widget request -> 200, resolves to alice with widget context and agent_id
    res_ok = client.get(
        "/api/v1/nl2sql/topics/search",
        params={"agent_id": "agent_a", "q": "退货率"},
        headers=w_hdr,
    )
    assert res_ok.status_code == 200
    assert spy.calls[-1]["agent_id"] == "agent_a"
    assert spy.calls[-1]["context"]["source"] == "widget"
    assert spy.calls[-1]["context"]["website_id"] == "site_1"
    assert spy.calls[-1]["context"]["user_id"] == user_a.id

    # Restricted or non-existent agent via Widget -> 404
    assert client.get("/api/v1/nl2sql/topics/search", params={"agent_id": "agent_restricted", "q": "退货率"}, headers=w_hdr).status_code == 404
    assert client.get("/api/v1/nl2sql/topics/search", params={"agent_id": "agent_deleted", "q": "退货率"}, headers=w_hdr).status_code == 404


# ── Real MySQL 8.0 scoped LIKE integration tests ─────────────────────────────


@pytest.mark.skipif(os.environ.get("DATAAGENT_TEST_MYSQL") != "1", reason="local MySQL integration opt-in")
def test_mysql_topic_search_isolation_ranking_cursor_and_ai_term():
    store = TopicTaskStore()
    store.init_schema()
    conn = store._connect(database=store._schema_name())
    created_topics: list[str] = []
    created_users: list[int] = []
    try:
        with conn.cursor() as cur:
            # Verify composite index exists and no FULLTEXT index was created.
            cur.execute("SHOW INDEX FROM da_agent_topic")
            topic_idx = {str(r["Key_name"]): str(r.get("Index_type") or "") for r in cur.fetchall() or []}
            assert "idx_da_agent_topic_user_agent_updated" in topic_idx
            assert "FULLTEXT" not in topic_idx.values()

            cur.execute("SHOW INDEX FROM da_agent_message")
            msg_idx = {str(r["Key_name"]): str(r.get("Index_type") or "") for r in cur.fetchall() or []}
            assert "FULLTEXT" not in msg_idx.values()

            # Create 3 throwaway users (A, B, Admin C) in da_user.
            for uname in ("search_u_a", "search_u_b", "search_admin_c"):
                cur.execute(
                    "INSERT INTO da_user (username, display_name, password_hash, is_active) VALUES (%s, %s, 'x', 1)",
                    (uname, uname),
                )
                created_users.append(int(cur.lastrowid))
        conn.commit()
    finally:
        conn.close()

    uid_a, uid_b, uid_admin = created_users
    ctx_a = {"source": "web", "website_id": "", "user_id": uid_a, "is_admin": False}
    ctx_b = {"source": "web", "website_id": "", "user_id": uid_b, "is_admin": False}
    ctx_admin = {"source": "web", "website_id": "", "user_id": uid_admin, "is_admin": True}
    ctx_a_w1 = {"source": "widget", "website_id": "site_1", "user_id": uid_a, "is_admin": False}
    ctx_a_w2 = {"source": "widget", "website_id": "site_2", "user_id": uid_a, "is_admin": False}

    def _mk_topic(title: str, agent_id: str, ctx: dict[str, Any], *, updated_offset_mins: int = 0, preview: bool = False):
        t = store.create_topic(
            title=title,
            agent_snapshot={"agent_id": agent_id, "name": agent_id},
            context=ctx,
            is_agent_preview=preview,
        )
        tid = t["topic_id"]
        created_topics.append(tid)
        if updated_offset_mins:
            c = store._connect(database=store._schema_name())
            try:
                with c.cursor() as cur:
                    ts = (datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=updated_offset_mins)).strftime("%Y-%m-%d %H:%M:%S")
                    cur.execute("UPDATE da_agent_topic SET updated_at = %s WHERE topic_id = %s", (ts, tid))
                c.commit()
            finally:
                c.close()
        return tid

    def _add_msg(tid: str, sender: str, content: str, *, show_in_ui: int = 1):
        c = store._connect(database=store._schema_name())
        try:
            with c.cursor() as cur:
                seq = store._next_topic_seq(cur, tid)
                mid = f"msg_{tid[-8:]}_{seq}"
                cur.execute(
                    """
                    INSERT INTO da_agent_message (
                        message_id, topic_id, task_id, sender_type, type, status, content, seq_id, show_in_ui
                    ) VALUES (%s, %s, NULL, %s, %s, 'success', %s, %s, %s)
                    """,
                    (mid, tid, sender, "chat" if sender == "user" else "assistant", content, seq, show_in_ui),
                )
            c.commit()
            return mid
        finally:
            c.close()

    try:
        # 1. Title + content match (older) — must rank BEFORE newer content-only match, and appear ONCE.
        t_title = _mk_topic("华东区退货率专题分析", "agent_x", ctx_a, updated_offset_mins=120)
        _add_msg(t_title, "user", "查看退货率明细")

        # 2. Content-only match (assistant) — U1 & U4 anchor ("退货" matches "退货率").
        t_content1 = _mk_topic("月度运营复盘", "agent_x", ctx_a, updated_offset_mins=30)
        _add_msg(t_content1, "user", "帮我看下上周数据")
        m_hit = _add_msg(t_content1, "assistant", "统计显示华东区退货率环比上升 1.8 个百分点，需关注物流时效。")

        # 3. Second content-only match (user, widget site_1) for pagination & widget scope.
        t_content2 = _mk_topic("周报摘要", "agent_x", ctx_a_w1, updated_offset_mins=60)
        _add_msg(t_content2, "user", "请核对华北退货率趋势")

        # 4. Hidden message (show_in_ui=0) & admin preview topic — must NEVER match.
        t_hidden = _mk_topic("普通话题", "agent_x", ctx_a, updated_offset_mins=10)
        _add_msg(t_hidden, "assistant", "隐藏消息里的独家机密退货率", show_in_ui=0)
        t_preview = _mk_topic("预览退货率", "agent_x", ctx_admin, updated_offset_mins=5, preview=True)
        _add_msg(t_preview, "user", "预览中的退货率")

        # 5. Another agent (agent_y) owned by A — must NOT appear when searching agent_x.
        t_other_agent = _mk_topic("其他助手退货率", "agent_y", ctx_a, updated_offset_mins=1)
        _add_msg(t_other_agent, "assistant", "agent_y 的退货率")

        # 6. Another user's (B) topic in agent_x — must NOT appear for A or Admin C.
        t_other_user = _mk_topic("B 的退货率报告", "agent_x", ctx_b, updated_offset_mins=1)
        _add_msg(t_other_user, "assistant", "用户 B 独享的退货率结论")

        # 7. Topic whose visible message contains "AI 报表" (F2 regression: must be found by "AI").
        t_ai = _mk_topic("周度汇报", "agent_x", ctx_a, updated_offset_mins=5)
        m_ai = _add_msg(t_ai, "assistant", "已生成最新的 AI 报表，请查收指标明细。")

        # 8. Main + child + remote topics for cross-agent platform Web search (PR B Task 2.3 / P7).
        ctx_a_remote = {"source": "remote", "website_id": "", "user_id": uid_a, "is_admin": False}
        t_main_def = _mk_topic("我的助手综合提问", "agent_default", ctx_a, updated_offset_mins=40)
        _add_msg(t_main_def, "assistant", "销售问数总结了本月退货率变化。")
        t_remote = _mk_topic("远程退货率查询", "agent_default", ctx_a_remote, updated_offset_mins=50)
        _add_msg(t_remote, "user", "远程查退货率")
        c_sub = store._connect(database=store._schema_name())
        try:
            with c_sub.cursor() as cur:
                t_child = store._insert_topic_cur(
                    cur, title="销售子会话", snapshot={"agent_id": "agent_sales", "name": "销售问数"},
                    permission_mode="default", normalized_context=store._normalize_context(ctx_a),
                    parent_topic_id=t_main_def,
                )
            c_sub.commit()
        finally:
            c_sub.close()
        created_topics.append(t_child)
        m_child_hit = _add_msg(t_child, "assistant", "销售子会话明细：华东区退货率 3.2%。")

        # Fix timestamps after message inserts (which bump updated_at).
        c = store._connect(database=store._schema_name())
        try:
            with c.cursor() as cur:
                base = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
                cur.execute("UPDATE da_agent_topic SET updated_at = %s WHERE topic_id = %s", (base - timedelta(hours=3), t_title))
                cur.execute("UPDATE da_agent_topic SET updated_at = %s WHERE topic_id = %s", (base - timedelta(hours=1), t_content1))
                cur.execute("UPDATE da_agent_topic SET updated_at = %s WHERE topic_id = %s", (base - timedelta(hours=2), t_content2))
                cur.execute("UPDATE da_agent_topic SET updated_at = %s WHERE topic_id = %s", (base - timedelta(hours=4), t_remote))
                cur.execute("UPDATE da_agent_topic SET updated_at = %s WHERE topic_id = %s", (base - timedelta(hours=5), t_other_agent))
                cur.execute("UPDATE da_agent_topic SET updated_at = %s WHERE topic_id = %s", (base - timedelta(hours=6), t_main_def))
                cur.execute("UPDATE da_agent_topic SET updated_at = %s WHERE topic_id = %s", (base - timedelta(hours=7), t_child))
            c.commit()
        finally:
            c.close()

        # U1 + U4: Chinese 2-char "退货" matches "退货率", title first, deduped, hidden/preview/other-agent/other-user excluded.
        res_all = store.search_topics(agent_id="agent_x", q="退货", context=ctx_a, limit=20)
        ids = [item["topic_id"] for item in res_all["items"]]
        assert ids == [t_title, t_content1, t_content2]
        assert res_all["items"][0]["match_kind"] == "title"
        assert res_all["items"][0]["message_id"] is None
        assert res_all["items"][1]["match_kind"] == "content"
        assert res_all["items"][1]["message_id"] == m_hit
        assert res_all["items"][1]["sender_type"] == "assistant"
        snip = res_all["items"][1]["snippet"]
        assert snip is not None and "退货率" in snip["text"]
        s, e = snip["highlights"][0]
        assert snip["text"][s:e] == "退货"

        # PR B Task 2.3 (P7): Cross-agent Web search (`agent_id=None`) returns main, child, direct, widget, and remote topics
        # of user A with title hits first, highlights preserved, and excludes hidden, preview, and user B's topics.
        res_cross = store.search_topics(agent_id=None, q="退货", context=ctx_a, limit=20)
        cross_ids = [item["topic_id"] for item in res_cross["items"]]
        assert cross_ids == [t_title, t_remote, t_other_agent, t_content1, t_content2, t_main_def, t_child]
        assert [i["match_kind"] for i in res_cross["items"][:3]] == ["title", "title", "title"]
        child_item = next(i for i in res_cross["items"] if i["topic_id"] == t_child)
        assert child_item["match_kind"] == "content" and child_item["message_id"] == m_child_hit
        assert t_other_user not in cross_ids and t_hidden not in cross_ids and t_preview not in cross_ids
        assert store.search_topics(agent_id=None, q="退货", context=ctx_admin)["items"] == []
        # Cross-agent cursor pagination yields exact same ordered list with no duplicates.
        paged_ids: list[str] = []
        cur_tok: str | None = None
        while True:
            page = store.search_topics(agent_id=None, q="退货", context=ctx_a, limit=2, cursor=cur_tok)
            paged_ids.extend(i["topic_id"] for i in page["items"])
            if not page["has_more"]:
                assert page["next_cursor"] is None
                break
            cur_tok = page["next_cursor"]
        assert paged_ids == cross_ids

        # Cursor pagination across title -> content boundary (limit=1 and limit=2).
        p1 = store.search_topics(agent_id="agent_x", q="退货", context=ctx_a, limit=1)
        assert [i["topic_id"] for i in p1["items"]] == [t_title]
        assert p1["has_more"] is True and p1["next_cursor"]
        p2 = store.search_topics(agent_id="agent_x", q="退货", context=ctx_a, limit=1, cursor=p1["next_cursor"])
        assert [i["topic_id"] for i in p2["items"]] == [t_content1]
        assert p2["has_more"] is True and p2["next_cursor"]
        p3 = store.search_topics(agent_id="agent_x", q="退货", context=ctx_a, limit=1, cursor=p2["next_cursor"])
        assert [i["topic_id"] for i in p3["items"]] == [t_content2]
        assert p3["has_more"] is False and p3["next_cursor"] is None

        # U3: User B and Admin C cannot see A's topics; A in agent_y only sees agent_y.
        assert store.search_topics(agent_id="agent_x", q="退货", context=ctx_admin)["items"] == []
        res_b = store.search_topics(agent_id="agent_x", q="退货", context=ctx_b)
        assert [i["topic_id"] for i in res_b["items"]] == [t_other_user]
        res_y = store.search_topics(agent_id="agent_y", q="退货", context=ctx_a)
        assert [i["topic_id"] for i in res_y["items"]] == [t_other_agent]

        # Widget isolation: site_2 sees A's web topics (t_title, t_content1) but NOT site_1's widget topic (t_content2) or other agents.
        res_w2 = store.search_topics(agent_id="agent_x", q="退货", context=ctx_a_w2)
        assert [i["topic_id"] for i in res_w2["items"]] == [t_title, t_content1]
        res_w1 = store.search_topics(agent_id="agent_x", q="退货", context=ctx_a_w1)
        assert [i["topic_id"] for i in res_w1["items"]] == [t_title, t_content1, t_content2]
        assert store.search_topics(agent_id=None, q="退货", context=ctx_a_w1)["items"] == []

        # Single-char, "AI" (would fail under MySQL ngram default stopwords), and operator strings.
        res_1char = store.search_topics(agent_id="agent_x", q="率", context=ctx_a)
        assert set(i["topic_id"] for i in res_1char["items"]) == {t_title, t_content1, t_content2}
        res_ai = store.search_topics(agent_id="agent_x", q="AI", context=ctx_a)
        assert [i["topic_id"] for i in res_ai["items"]] == [t_ai]
        assert res_ai["items"][0]["message_id"] == m_ai
        ai_snip = res_ai["items"][0]["snippet"]
        assert ai_snip is not None and "AI 报表" in ai_snip["text"]
        s_ai, e_ai = ai_snip["highlights"][0]
        assert ai_snip["text"][s_ai:e_ai].upper() == "AI"
        res_ops = store.search_topics(agent_id="agent_x", q='+退货率-"test"*()', context=ctx_a)
        assert res_ops["items"] == []
    finally:
        for tid in created_topics:
            store.delete_topic(tid)
        c = store._connect(database=store._schema_name())
        try:
            with c.cursor() as cur:
                for uid in created_users:
                    cur.execute("DELETE FROM da_agent_topic WHERE user_id = %s", (uid,))
                    cur.execute("DELETE FROM da_user WHERE id = %s", (uid,))
            c.commit()
        finally:
            c.close()
