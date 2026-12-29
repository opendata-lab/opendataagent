"""Real MySQL integration tests for PR B Task 2.2: parent/child history & isolation."""
from __future__ import annotations

import os
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import core.accounts.service as account_service  # noqa: E402
import main  # noqa: E402
from core import main_assistant as ma  # noqa: E402
from core.accounts import get_account_store, hash_password  # noqa: E402
from core.agent_profile_service import (  # noqa: E402
    DEFAULT_AGENT_ID,
    build_agent_snapshot,
    ensure_builtin_agent_profiles,
    get_agent_profile_store,
)
from core.topic_task_store import TopicTaskStore  # noqa: E402
from tests.account_test_helpers import bearer_headers  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("DATAAGENT_TEST_MYSQL") != "1",
    reason="local MySQL integration opt-in",
)


def _tag() -> str:
    return uuid.uuid4().hex[:8]


def _set_updated_at(store: TopicTaskStore, topic_id: str, dt: datetime) -> None:
    conn = store._connect(database=store._schema_name())
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE da_agent_topic SET updated_at=%s WHERE topic_id=%s", (dt.strftime("%Y-%m-%d %H:%M:%S"), topic_id))
        conn.commit()
    finally:
        conn.close()


def test_history_web_widget_cross_site_p3_p5_and_admin_auth(monkeypatch):
    ensure_builtin_agent_profiles()
    store = TopicTaskStore()
    acc = get_account_store()
    prof = get_agent_profile_store()
    tag = _tag()

    admin = acc.create_user(
        username=f"hist_admin_{tag}", display_name="HistAdmin",
        password_hash=hash_password("Password!123"), role_keys=["admin"],
    )
    alice = acc.create_user(
        username=f"hist_alice_{tag}", display_name="HistAlice",
        password_hash=hash_password("Password!123"), role_keys=["user"],
    )
    sales_id, finance_id = f"agent_hist_sales_{tag}", f"agent_hist_fin_{tag}"
    sales = prof.save_profile({"agent_id": sales_id, "name": f"销售_{tag}", "description": "销售", "visibility": {"mode": "selected"}})
    finance = prof.save_profile({"agent_id": finance_id, "name": f"财务_{tag}", "description": "财务", "visibility": {"mode": "selected"}})
    acc.set_agent_grants(sales_id, user_ids=[alice.id, admin.id])
    acc.set_agent_grants(finance_id, user_ids=[alice.id, admin.id])
    default_prof = prof.get_profile(DEFAULT_AGENT_ID)

    monkeypatch.setattr(
        account_service,
        "_allowed_widget_sites",
        lambda: [
            {"website_id": "site_a", "allowed_origins": ["https://a.example"]},
            {"website_id": "site_b", "allowed_origins": ["https://b.example"]},
        ],
    )

    created_topics: list[str] = []
    client = TestClient(main.app)
    web_admin_ctx = {"source": "web", "website_id": "", "user_id": admin.id, "is_admin": True}
    web_alice_ctx = {"source": "web", "website_id": "", "user_id": alice.id, "is_admin": False}
    site_a_admin_ctx = {"source": "widget", "website_id": "site_a", "user_id": admin.id, "is_admin": True}
    remote_admin_ctx = {"source": "remote", "website_id": "", "user_id": admin.id, "is_admin": True}

    def _delegate_and_finish(parent_topic_id: str, target_agent_id: str, prompt: str, quoted_topic_id: str | None = None):
        mode = "quote" if quoted_topic_id else "auto"
        t = store.create_task(
            topic_id=parent_topic_id, prompt=prompt, provider_id="p", model="m",
            timeout_seconds=300, sql_read_timeout_seconds=60, sql_write_timeout_seconds=60,
            routing=ma.build_initial_routing(mode=mode, target_agent_id=target_agent_id, quoted_topic_id=quoted_topic_id, sub_prompt=prompt),
        )
        store.mark_task_running(t["task_id"])
        h = store.accept_delegation(
            parent_task_id=t["task_id"], target_agent_id=target_agent_id,
            sub_prompt=prompt, quoted_topic_id=quoted_topic_id,
        )
        if h["child_topic_id"] not in created_topics:
            created_topics.append(h["child_topic_id"])
        store.finish_task(task_id=h["child_task_id"], task_status="finished")
        store.mark_task_running(t["task_id"])
        store.finish_task(task_id=t["task_id"], task_status="finished")
        return h["child_topic_id"]

    try:
        # 1) Admin Web topics: P3 main (2 children), legacy default (0 children), legacy direct specialist, preview.
        t_p3 = store.create_topic(title="P3对比", agent_snapshot=build_agent_snapshot(default_prof), context=web_admin_ctx)["topic_id"]
        t_legacy_def = store.create_topic(title="旧默认会话", agent_snapshot=build_agent_snapshot(default_prof), context=web_admin_ctx)["topic_id"]
        t_legacy_dir = store.create_topic(title="旧销售直聊", agent_snapshot=build_agent_snapshot(sales), context=web_admin_ctx)["topic_id"]
        t_preview = store.create_topic(title="草稿预览", agent_snapshot=build_agent_snapshot(sales), context=web_admin_ctx, is_agent_preview=True)["topic_id"]
        t_remote = store.create_topic(title="远程会话", agent_snapshot=build_agent_snapshot(default_prof), context=remote_admin_ctx)["topic_id"]
        t_site_a = store.create_topic(title="站点A主会话", agent_snapshot=build_agent_snapshot(default_prof), context=site_a_admin_ctx)["topic_id"]
        t_alice_web = store.create_topic(title="Alice会话", agent_snapshot=build_agent_snapshot(sales), context=web_alice_ctx)["topic_id"]
        created_topics.extend([t_p3, t_legacy_def, t_legacy_dir, t_preview, t_remote, t_site_a, t_alice_web])

        c_sales = _delegate_and_finish(t_p3, sales_id, "查华东退货率")
        c_fin = _delegate_and_finish(t_p3, finance_id, "查11月成本")
        c_site_a = _delegate_and_finish(t_site_a, sales_id, "站点A查退货率")

        base = datetime(2026, 12, 25, 10, 0, 0, tzinfo=UTC)
        _set_updated_at(store, c_sales, base - timedelta(minutes=10))
        _set_updated_at(store, c_fin, base - timedelta(minutes=5))

        # Web unified history (`include_children=true`, no agent_id) returns ONLY admin's own non-preview Web topics.
        admin_hdr = bearer_headers(admin.id)
        web_list = client.get("/api/v1/nl2sql/topics", params={"include_children": "true"}, headers=admin_hdr)
        assert web_list.status_code == 200
        web_items = {item["topic_id"]: item for item in web_list.json()}
        assert set(web_items.keys()) == {t_p3, c_sales, c_fin, t_legacy_def, t_legacy_dir}
        assert web_items[t_p3]["parent_topic_id"] is None
        assert web_items[t_legacy_def]["parent_topic_id"] is None and web_items[t_legacy_def]["agent_id"] == DEFAULT_AGENT_ID
        assert web_items[t_legacy_dir]["parent_topic_id"] is None and web_items[t_legacy_dir]["agent_id"] == sales_id
        assert web_items[c_sales]["parent_topic_id"] == t_p3 and web_items[c_sales]["agent_id"] == sales_id
        assert web_items[c_fin]["parent_topic_id"] == t_p3 and web_items[c_fin]["agent_id"] == finance_id
        # Excluded: Widget, Remote, Preview, Alice's topic.
        for excluded in (t_site_a, c_site_a, t_remote, t_preview, t_alice_web):
            assert excluded not in web_items

        # Topic detail exposes parent_topic_id.
        detail_child = client.get(f"/api/v1/nl2sql/topics/{c_sales}", headers=admin_hdr)
        assert detail_child.status_code == 200 and detail_child.json()["parent_topic_id"] == t_p3
        detail_parent = client.get(f"/api/v1/nl2sql/topics/{t_p3}", headers=admin_hdr)
        assert detail_parent.status_code == 200 and detail_parent.json()["parent_topic_id"] is None

        # P5 quote continuation reuses original child topic (no duplicate!) and bumps it ahead of sibling.
        reused = _delegate_and_finish(t_p3, sales_id, "按品类拆", quoted_topic_id=c_sales)
        assert reused == c_sales
        web_after = client.get("/api/v1/nl2sql/topics", params={"include_children": "true"}, headers=admin_hdr).json()
        p3_children_order = [item["topic_id"] for item in web_after if item.get("parent_topic_id") == t_p3]
        assert p3_children_order == [c_sales, c_fin]  # c_sales reused (count=2) and now newer than c_fin!

        # 2) Widget Site A (`agent_id=agent_default&include_children=true`) includes visible default parents + direct children,
        # and excludes other specialists' direct chats (t_legacy_dir).
        hdr_site_a = {
            "X-DataAgent-Client": "widget", "X-DataAgent-Website-Id": "site_a",
            "X-DataAgent-User-Id": admin.username, "Origin": "https://a.example",
        }
        hdr_site_b = {
            "X-DataAgent-Client": "widget", "X-DataAgent-Website-Id": "site_b",
            "X-DataAgent-User-Id": admin.username, "Origin": "https://b.example",
        }
        wa_list = client.get(
            "/api/v1/nl2sql/topics", params={"agent_id": DEFAULT_AGENT_ID, "include_children": "true"}, headers=hdr_site_a,
        )
        assert wa_list.status_code == 200
        wa_ids = {item["topic_id"] for item in wa_list.json()}
        assert {t_site_a, c_site_a, t_p3, c_sales, c_fin, t_legacy_def, t_remote} <= wa_ids
        assert t_legacy_dir not in wa_ids  # specialist direct chat excluded from default widget!
        assert t_preview not in wa_ids and t_alice_web not in wa_ids
        assert client.get(f"/api/v1/nl2sql/topics/{c_site_a}", headers=hdr_site_a).json()["parent_topic_id"] == t_site_a

        # Widget Site B cannot list or open Site A's Widget parent or child!
        wb_list = client.get(
            "/api/v1/nl2sql/topics", params={"agent_id": DEFAULT_AGENT_ID, "include_children": "true"}, headers=hdr_site_b,
        )
        assert wb_list.status_code == 200
        wb_ids = {item["topic_id"] for item in wb_list.json()}
        assert t_site_a not in wb_ids and c_site_a not in wb_ids
        assert client.get(f"/api/v1/nl2sql/topics/{t_site_a}", headers=hdr_site_b).status_code == 404
        assert client.get(f"/api/v1/nl2sql/topics/{c_site_a}", headers=hdr_site_b).status_code == 404

        # 3) Admin audit endpoint requires admin role and filters by specialist agent_id across users (including children).
        assert client.get("/api/v1/nl2sql-admin/topics", params={"agent_id": sales_id}).status_code == 401
        assert client.get("/api/v1/nl2sql-admin/topics", params={"agent_id": sales_id}, headers=bearer_headers(alice.id)).status_code == 403
        admin_sales = client.get("/api/v1/nl2sql-admin/topics", params={"agent_id": sales_id}, headers=admin_hdr)
        assert admin_sales.status_code == 200
        admin_sales_map = {item["topic_id"]: item for item in admin_sales.json()["items"]}
        assert {c_sales, c_site_a, t_legacy_dir, t_alice_web} <= set(admin_sales_map.keys())
        assert admin_sales_map[c_sales]["parent_topic_id"] == t_p3
        assert t_p3 not in admin_sales_map and c_fin not in admin_sales_map
    finally:
        for tid in reversed(created_topics):
            try:
                store.delete_topic(tid)
            except Exception:
                pass
        for aid in (sales_id, finance_id):
            try:
                prof.delete_profile(aid)
            except Exception:
                pass
