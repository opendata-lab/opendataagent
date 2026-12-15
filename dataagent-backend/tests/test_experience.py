"""Experience library tests:
- Unconditional unit/contract/migration tests (SQLite in-memory harness, no MySQL required).
- Real MySQL integration tests gated by DATAAGENT_TEST_MYSQL=1.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import sqlite3
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.config import Config as AlembicConfig
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import experience  # noqa: E402
from core.time_utils import business_day_bounds, get_business_tz, utc_now  # noqa: E402
from core.topic_task_store import TopicTaskStore  # noqa: E402

_mysql = pytest.mark.skipif(
    os.environ.get("DATAAGENT_TEST_MYSQL") != "1",
    reason="local MySQL integration opt-in",
)

BACKEND_ROOT = Path(__file__).resolve().parent.parent
MIGRATION_000050 = (
    BACKEND_ROOT / "alembic" / "versions" / "20261209_000050_knowledge_digest_schema.py"
)
AGENT = "agent_exp_test"


def _sample_candidate(**overrides):
    base = {
        "operation": "add",
        "target_experience_id": None,
        "domain": "交易",
        "canonical_subject": "订单",
        "claim_key": "monthly_new_buyer_retention",
        "entry_type": "procedure",
        "subtype": "analysis_method",
        "title": "新客月度留存按首单月对齐",
        "when": "分析新客按月复购留存趋势时",
        "body": "按 user_id 求有效订单首购月 cohort_month，再关联后续月订单算月差并核对 M0 总人数。",
        "source_task_ids": ["task_201"],
        "meta": {
            "verified_by": "both",
            "source_ref": "task_201#step3-5",
            "checked_scope": "bi_dw.dws_trade_order_d 近半年聚合校验",
            "applicability": {"audience": "数据分析助手", "condition": "按月计算新客留存矩阵"},
            "targets": ["bi_dw.dws_trade_order_d"],
            "evidence": "参数化 CTE 校验：SUM(m0_users)=当月新客数（差值=0），留存率在 [0,1]",
            "feedback_signal": "like",
            "confidence": 0.99,
            "load_tier": "L1",
            "fields": {
                "decision": "评估不同获客月份新客复购表现",
                "prerequisites": ["已明确有效订单过滤口径"],
                "steps": ["求首单月 cohort_month", "按月差聚合留存率"],
                "validation": "核对 M0 人数等于新增买家数",
            },
        },
    }
    for k, v in overrides.items():
        if k == "meta" and isinstance(v, dict):
            base["meta"] = {**base["meta"], **v}
        else:
            base[k] = v
    return base


# ---- In-memory SQLite harness for DB-backed experience unit tests --------

_DT_COLUMNS = frozenset({
    "created_at",
    "updated_at",
    "reviewed_at",
    "finished_at",
    "feedback_at",
})


def _parse_sqlite_dt(val):
    if val is None or isinstance(val, datetime):
        return val
    text = str(val).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return val


def _format_sqlite_param(val):
    if isinstance(val, datetime):
        dt = val.astimezone(UTC) if val.tzinfo else val.replace(tzinfo=UTC)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    return val


class _SqliteCompatCursor:
    def __init__(self, cur: sqlite3.Cursor):
        self._cur = cur

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._cur.close()
        return False

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def execute(self, sql: str, params=()):
        translated = sql.replace("%%", "%").replace("%s", "?")
        seq = tuple(_format_sqlite_param(p) for p in (params or ()))
        self._cur.execute(translated, seq)

    def _convert_row(self, row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for col in _DT_COLUMNS:
            if col in d and d[col] is not None:
                d[col] = _parse_sqlite_dt(d[col])
        return d

    def fetchone(self):
        return self._convert_row(self._cur.fetchone())

    def fetchall(self):
        return [self._convert_row(r) for r in self._cur.fetchall()]


class _SqliteCompatConn:
    def __init__(self, raw: sqlite3.Connection):
        self._raw = raw

    def cursor(self):
        return _SqliteCompatCursor(self._raw.cursor())

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        # Keep in-memory DB alive across calls in the same test.
        pass


@pytest.fixture
def mem_db(monkeypatch):
    raw = sqlite3.connect(":memory:", check_same_thread=False)
    raw.row_factory = sqlite3.Row
    raw.create_function("LOCATE", 2, lambda sub, s: (str(s or "").find(str(sub or "")) + 1) if sub else 1)
    raw.create_function("JSON_UNQUOTE", 1, lambda v: v)
    raw.create_function("LEFT", 2, lambda s, n: str(s or "")[: int(n or 0)])
    raw.executescript(
        """
        CREATE TABLE da_user (
            id INTEGER PRIMARY KEY,
            username TEXT,
            display_name TEXT
        );
        CREATE TABLE da_agent_topic (
            topic_id TEXT PRIMARY KEY,
            agent_id TEXT,
            user_id INTEGER,
            title TEXT,
            source TEXT DEFAULT 'web',
            is_agent_preview INTEGER DEFAULT 0,
            current_task_status TEXT,
            digest_target_agent_id TEXT,
            digest_context_json TEXT,
            daily_digest_key TEXT UNIQUE,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE da_agent_task (
            task_id TEXT PRIMARY KEY,
            topic_id TEXT,
            agent_id TEXT,
            task_status TEXT,
            error_json TEXT,
            finished_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE da_agent_message (
            message_id TEXT PRIMARY KEY,
            topic_id TEXT,
            task_id TEXT,
            sender_type TEXT,
            seq_id INTEGER,
            content TEXT,
            feedback TEXT DEFAULT '',
            feedback_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE da_agent_sdk_record (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT,
            topic_id TEXT,
            turn_index INTEGER DEFAULT 1,
            record_type TEXT DEFAULT 'agent_event',
            event_type TEXT,
            data TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE da_agent_experience (
            experience_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            when_text TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT 'agent',
            agent_id TEXT,
            content TEXT NOT NULL,
            domain TEXT,
            canonical_subject TEXT,
            claim_key TEXT,
            entry_type TEXT,
            subtype TEXT,
            operation TEXT NOT NULL DEFAULT 'add',
            target_experience_id TEXT,
            dedup_key TEXT,
            meta_json TEXT,
            review_decision TEXT,
            reviewed_at TEXT,
            original_proposal_json TEXT,
            source_task_ids_json TEXT,
            digest_topic_id TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            user_id INTEGER,
            updated_by TEXT NOT NULL DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE da_agent_experience_version (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            experience_id TEXT NOT NULL,
            version_no INTEGER NOT NULL,
            source TEXT NOT NULL,
            source_ref TEXT,
            title TEXT NOT NULL,
            when_text TEXT NOT NULL,
            content TEXT NOT NULL,
            status TEXT NOT NULL,
            scope TEXT NOT NULL,
            agent_id TEXT,
            domain TEXT,
            canonical_subject TEXT,
            claim_key TEXT,
            entry_type TEXT,
            subtype TEXT,
            meta_json TEXT,
            user_id INTEGER,
            updated_by TEXT NOT NULL DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (experience_id, version_no)
        );
        """
    )
    raw.commit()
    monkeypatch.setattr(experience, "_connect", lambda: _SqliteCompatConn(raw))
    yield raw
    raw.close()


# ---- Migration 000050 unit tests (no MySQL 3326 touched) ----------------

def _load_migration_000050():
    spec = importlib.util.spec_from_file_location("mig_20261209_000050", MIGRATION_000050)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_000050_revision_chain_schema_and_idempotency():
    mig = _load_migration_000050()
    assert mig.revision == "20261209_000050"
    assert mig.down_revision == "20261203_000049"

    # Verify Alembic script graph links 20261203_000049 -> 20261209_000050.
    cfg = AlembicConfig()
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    rev = script.get_revision("20261209_000050")
    assert rev is not None and rev.down_revision == "20261203_000049"

    with pytest.raises(RuntimeError, match="restore-db.sh"):
        mig.downgrade()

    # Run upgrade() twice against an in-memory SQLite DB mimicking pre-000050 schema.
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                """
                CREATE TABLE da_agent_experience (
                    experience_id VARCHAR(64) PRIMARY KEY,
                    title VARCHAR(40) NOT NULL,
                    when_text VARCHAR(120) NOT NULL,
                    scope VARCHAR(16) NOT NULL,
                    agent_id VARCHAR(64),
                    content TEXT NOT NULL,
                    source_task_ids_json TEXT,
                    digest_topic_id VARCHAR(64),
                    status VARCHAR(16) NOT NULL,
                    user_id BIGINT,
                    updated_by VARCHAR(255) NOT NULL,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(
            sa.text(
                """
                CREATE TABLE da_agent_topic (
                    topic_id VARCHAR(64) PRIMARY KEY,
                    title VARCHAR(255) NOT NULL,
                    agent_id VARCHAR(64),
                    digest_target_agent_id VARCHAR(64)
                )
                """
            )
        )
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
            # Re-run upgrade() to verify full idempotency.
            mig.upgrade()

        insp = sa.inspect(conn)
        cols = {c["name"] for c in insp.get_columns("da_agent_experience")}
        expected_cols = {
            "domain",
            "canonical_subject",
            "claim_key",
            "entry_type",
            "subtype",
            "operation",
            "target_experience_id",
            "dedup_key",
            "meta_json",
            "review_decision",
            "reviewed_at",
            "original_proposal_json",
        }
        assert expected_cols <= cols
        for removed_col in (
            "version",
            "ontology_object_id",
            "target_version",
            "content_fingerprint",
            "recheck_after",
            "load_tier",
            "superseded_by",
            "target_before_json",
        ):
            assert removed_col not in cols
        topic_cols = {c["name"] for c in insp.get_columns("da_agent_topic")}
        assert "digest_context_json" in topic_cols

        exp_indexes = {idx["name"] for idx in insp.get_indexes("da_agent_experience")}
        assert {
            "idx_da_agent_experience_domain_subject",
            "idx_da_agent_experience_target",
            "idx_da_agent_experience_dedup",
        } <= exp_indexes
        assert "idx_da_agent_experience_ontology" not in exp_indexes
        assert not insp.has_table("da_agent_experience_review")


# ---- Plan §1 unit/contract tests -----------------------------------------


def test_dedup_key_recomputes_on_subject_edit_and_suppresses_duplicates(mem_db, monkeypatch, tmp_path):
    from core import topic_files

    k1 = experience.compute_dedup_key("agent", AGENT, "订单", "retention_method")
    k2 = experience.compute_dedup_key("agent", AGENT, "订单", "order_status_dict")
    k3 = experience.compute_dedup_key("agent", AGENT, "GMV", "retention_method")
    assert k1 and k2 and k3
    assert k1 != k2  # Same subject, different claim_key do NOT collide.
    assert k1 != k3  # Different subject does NOT collide.

    entry = experience.create_experience(
        title="订单留存",
        when_text="查留存时",
        body="按首购月对齐。",
        scope="agent",
        agent_id=AGENT,
        domain="交易",
        canonical_subject="订单",
        claim_key="retention_method",
    )
    assert entry["dedup_key"] == k1

    # Editing domain only does NOT change dedup_key.
    dom_edited = experience.update_experience(entry["experience_id"], domain="电商交易")
    assert dom_edited["dedup_key"] == k1

    # Editing canonical_subject recomputes dedup_key.
    subj_edited = experience.update_experience(entry["experience_id"], canonical_subject="GMV")
    assert subj_edited["dedup_key"] == k3

    # dedup_key suppresses duplicate add proposals across days (even if body text varies),
    # while allowing one update proposal targeting an active entry with the same dedup_key.
    out = tmp_path / "candidates.json"
    cand = _sample_candidate(claim_key="idempotent_claim")
    out.write_text(json.dumps([cand], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(topic_files, "safe_workspace_file", lambda tid, rel: out)
    monkeypatch.setattr(
        experience,
        "get_topic_task_store",
        lambda: SimpleNamespace(
            get_topic=lambda tid: {
                "topic_id": tid,
                "agent_id": experience.DIGEST_AGENT_ID,
                "digest_target_agent_id": AGENT,
            }
        ),
    )
    assert experience.collect_candidates("topic_day1", "task_day1") == 1
    out.write_text(
        json.dumps([_sample_candidate(claim_key="idempotent_claim", body="同 dedup_key 不同正文")], ensure_ascii=False),
        encoding="utf-8",
    )
    assert experience.collect_candidates("topic_day2", "task_day2") == 0

    # Active entry with same dedup_key blocks duplicate add, but allows one pending update proposal.
    upd_cand = _sample_candidate(
        operation="update",
        target_experience_id=entry["experience_id"],
        canonical_subject="GMV",
        claim_key="retention_method",
        body="更新后的留存方法正文。",
    )
    dup_add_same_key = _sample_candidate(
        operation="add",
        canonical_subject="GMV",
        claim_key="retention_method",
        body="重复新增同 dedup_key。",
    )
    out.write_text(json.dumps([dup_add_same_key, upd_cand], ensure_ascii=False), encoding="utf-8")
    assert experience.collect_candidates("topic_day3", "task_day3") == 1
    # A second pending update for the same dedup_key is deduplicated.
    assert experience.collect_candidates("topic_day4", "task_day4") == 0


def test_review_actions_approve_reject_target_validation_and_snapshot_preservation(mem_db):
    # Create an active target entry.
    target = experience.create_experience(
        title="旧 GMV 口径",
        when_text="计算 GMV 时",
        body="旧版 GMV 说明。",
        scope="agent",
        agent_id=AGENT,
        domain="交易",
        canonical_subject="GMV",
        claim_key="gmv_rule",
        entry_type="business",
        subtype="metric_definition",
        meta={"verified_by": "user", "targets": ["bi_dw.dws_trade_order_d"]},
        source_task_ids=["task_old"],
    )

    # Create a pending update proposal targeting it.
    upd = experience.create_experience(
        title="新版 GMV 口径",
        when_text="计算电商线 GMV 时",
        body="排除测试单和取消单，不扣退款。",
        scope="agent",
        agent_id=AGENT,
        status="pending",
        digest_topic_id="topic_d_upd",
        domain="交易",
        canonical_subject="GMV",
        claim_key="gmv_rule",
        entry_type="business",
        subtype="metric_definition",
        operation="update",
        target_experience_id=target["experience_id"],
        source_task_ids=["task_new"],
        meta={"verified_by": "user", "evidence": "用户确认不扣退款"},
        capture_original_proposal=True,
    )

    # Cross-scope update attempt rejected with plain ValueError (HTTP 400).
    with pytest.raises(ValueError, match="scope/agent mismatch"):
        experience.update_experience(
            upd["experience_id"],
            status="active",
            scope="global",
            agent_id=None,
            user_id=7,
        )

    # Editing target before approving update still lets update apply cleanly (no concurrency check).
    experience.update_experience(target["experience_id"], title="人工修订 GMV", user_id=7)

    applied_proposal = experience.update_experience(
        upd["experience_id"],
        status="active",
        user_id=7,
        updated_by="admin",
    )
    # Proposal is preserved (NOT deleted), archived with review_decision='applied'.
    assert applied_proposal["status"] == "disabled"
    assert applied_proposal["review_decision"] == "applied"
    assert applied_proposal["reviewed_at"]
    assert applied_proposal["target_item"]["title"] == "新版 GMV 口径"

    row = mem_db.execute(
        "SELECT original_proposal_json FROM da_agent_experience WHERE experience_id = ?",
        (upd["experience_id"],),
    ).fetchone()
    orig = json.loads(row["original_proposal_json"])
    assert orig["title"] == "新版 GMV 口径"

    updated_target = experience.get_experience(target["experience_id"])
    assert updated_target["title"] == "新版 GMV 口径"
    assert updated_target["source_task_ids"] == ["task_old", "task_new"]

    # Archived proposal is hidden from default list, visible via review_decision filter.
    default_ids = {i["experience_id"] for i in experience.list_experiences(agent_id=AGENT)["items"]}
    assert target["experience_id"] in default_ids
    assert upd["experience_id"] not in default_ids
    archived_ids = {
        i["experience_id"]
        for i in experience.list_experiences(agent_id=AGENT, review_decision="applied")["items"]
    }
    assert upd["experience_id"] in archived_ids

    # Pending deprecate proposal: retiring disables target and archives proposal.
    dep = experience.create_experience(
        title="废弃旧 GMV 口径",
        when_text="旧口径已废止",
        body="新表已替换旧口径。",
        scope="agent",
        agent_id=AGENT,
        status="pending",
        digest_topic_id="topic_d_dep",
        domain="交易",
        canonical_subject="GMV",
        claim_key="gmv_rule",
        operation="deprecate",
        target_experience_id=target["experience_id"],
        capture_original_proposal=True,
    )
    retired_prop = experience.update_experience(
        dep["experience_id"],
        status="disabled",
        review_decision="retired",
        user_id=7,
    )
    assert retired_prop["status"] == "disabled"
    assert retired_prop["review_decision"] == "retired"
    assert experience.get_experience(target["experience_id"])["status"] == "disabled"

    # Targeting an already-disabled entry raises plain ValueError (HTTP 400).
    dep2 = experience.create_experience(
        title="重复废弃",
        when_text="已停用",
        body="目标已停用。",
        scope="agent",
        agent_id=AGENT,
        status="pending",
        digest_topic_id="topic_d_dep2",
        operation="deprecate",
        target_experience_id=target["experience_id"],
    )
    with pytest.raises(ValueError, match="not active"):
        experience.update_experience(dep2["experience_id"], review_decision="retired")

    # Rejecting a pending proposal preserves it with review_decision='rejected'.
    rejected = experience.update_experience(dep2["experience_id"], status="disabled", user_id=7)
    assert rejected["status"] == "disabled"
    assert rejected["review_decision"] == "rejected"
    assert experience.get_experience(dep2["experience_id"]) is not None

    # Disabled manual entry (review_decision=NULL) must still be listed under status='disabled' and default list.
    manual_disabled = experience.create_experience(
        title="手动停用条目",
        when_text="查订单时",
        body="人工创建的条目，稍后停用。",
        scope="agent",
        agent_id=AGENT,
    )
    experience.update_experience(manual_disabled["experience_id"], status="disabled", user_id=7)
    assert manual_disabled["review_decision"] is None
    disabled_ids = {i["experience_id"] for i in experience.list_experiences(status="disabled", agent_id=AGENT)["items"]}
    assert manual_disabled["experience_id"] in disabled_ids
    assert target["experience_id"] in disabled_ids
    assert upd["experience_id"] not in disabled_ids
    assert dep["experience_id"] not in disabled_ids
    assert dep2["experience_id"] not in disabled_ids
    all_default_ids = {i["experience_id"] for i in experience.list_experiences(agent_id=AGENT)["items"]}
    assert manual_disabled["experience_id"] in all_default_ids


def test_admin_routes_filters_400_target_error_and_backward_compatibility(mem_db):
    from main import app
    from tests.account_test_helpers import bearer_headers, install_fake_accounts

    _store, admin, _alice = install_fake_accounts()
    client = TestClient(app, headers=bearer_headers(admin.id))

    # Legacy minimal create payload still works unchanged.
    created = client.post(
        "/api/v1/nl2sql-admin/experiences",
        json={
            "scope": "agent",
            "agent_id": AGENT,
            "title": "兼容旧前端创建",
            "when_text": "查订单时",
            "body": "排除测试单。",
        },
    )
    assert created.status_code == 200
    item = created.json()
    assert item["operation"] == "add"
    assert "version" not in item

    # Edit domain/subject works.
    ok_patch = client.patch(
        f"/api/v1/nl2sql-admin/experiences/{item['experience_id']}",
        json={
            "domain": "交易",
            "canonical_subject": "订单",
            "claim_key": "exclude_test",
            "entry_type": "business",
            "meta": {"verified_by": "user", "targets": ["bi_dw.dws_trade_order_d"]},
        },
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["domain"] == "交易"

    # Approving an update proposal whose target no longer exists returns plain 400.
    orphan_upd = experience.create_experience(
        title="孤儿更新提案",
        when_text="查订单时",
        body="目标已被删除。",
        scope="agent",
        agent_id=AGENT,
        status="pending",
        digest_topic_id="topic_orphan",
        operation="update",
        target_experience_id="exp_missing_target",
    )
    missing_resp = client.patch(
        f"/api/v1/nl2sql-admin/experiences/{orphan_upd['experience_id']}",
        json={"status": "active"},
    )
    assert missing_resp.status_code == 400
    assert "no longer exists" in missing_resp.json()["detail"]

    # New query filters work on GET /experiences.
    filtered = client.get(
        "/api/v1/nl2sql-admin/experiences",
        params={"domain": "交易", "canonical_subject": "订单", "entry_type": "business", "verified_by": "user"},
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1

    # Injection preview returns semantic catalog metrics.
    preview = client.get("/api/v1/nl2sql-admin/experiences/injection-preview", params={"agent_id": AGENT})
    assert preview.status_code == 200
    body = preview.json()
    assert "catalog_text" in body and "catalog_bytes" in body and "max_catalog_bytes" in body


# ---- Plan §2 unit/contract tests -----------------------------------------

def test_pure_error_day_and_pure_late_feedback_day_discovery_and_extraction(mem_db, monkeypatch):
    day = date(2026, 12, 8)
    day_start, _ = business_day_bounds(day)
    earlier = (day_start - timedelta(days=3)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
    in_day = (day_start + timedelta(hours=2)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")

    # Agent 1: pure error day (only an error task with tool error, zero finished tasks).
    mem_db.execute(
        "INSERT INTO da_agent_topic (topic_id, agent_id, title, is_agent_preview) VALUES (?, ?, ?, 0)",
        ("t_err", "agent_pure_error", "err"),
    )
    mem_db.execute(
        "INSERT INTO da_agent_task (task_id, topic_id, agent_id, task_status, error_json, finished_at) VALUES (?, ?, ?, 'error', ?, ?)",
        ("task_err_1", "t_err", "agent_pure_error", '{"code":"sql_err"}', in_day),
    )
    mem_db.execute(
        "INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content) VALUES ('m1', 't_err', 'task_err_1', 'user', 1, '排查提交态')",
    )
    mem_db.execute(
        "INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content) VALUES ('m2', 't_err', 'task_err_1', 'assistant', 2, '查询失败')",
    )

    # Agent 2: pure late-feedback day (finished 3 days earlier, rated dislike on `day`).
    mem_db.execute(
        "INSERT INTO da_agent_topic (topic_id, agent_id, title, is_agent_preview) VALUES (?, ?, ?, 0)",
        ("t_fb", "agent_late_fb", "fb"),
    )
    mem_db.execute(
        "INSERT INTO da_agent_task (task_id, topic_id, agent_id, task_status, finished_at) VALUES (?, ?, ?, 'finished', ?)",
        ("task_fb_1", "t_fb", "agent_late_fb", earlier),
    )
    mem_db.execute(
        "INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content) VALUES ('m3', 't_fb', 'task_fb_1', 'user', 1, '查 GMV')",
    )
    mem_db.execute(
        "INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content, feedback, feedback_at) VALUES ('m4', 't_fb', 'task_fb_1', 'assistant', 2, '结果 100', 'dislike', ?)",
        (in_day,),
    )
    mem_db.commit()

    monkeypatch.setattr(
        experience,
        "get_topic_task_store",
        lambda: SimpleNamespace(list_sdk_records=lambda *, task_id, after_id=0, limit=500: []),
    )

    discovered = experience.agents_with_tasks(day)
    assert "agent_pure_error" in discovered
    assert "agent_late_fb" in discovered

    err_md, err_cnt = experience.build_session_records("agent_pure_error", day)
    assert err_cnt == 1
    assert "- 结果：失败" in err_md
    assert "- 用户评价：无" in err_md

    fb_md, fb_cnt = experience.build_session_records("agent_late_fb", day)
    assert fb_cnt == 1
    assert "- 结果：完成" in fb_md
    assert "- 用户评价：dislike" in fb_md


def test_awaiting_approval_excluded_pagination_over_500_and_tail_budget_preservation():
    # 1. awaiting_approval / not_executed excluded from success evidence & [重试修复] pairing.
    records = [
        {"seq_id": 1, "event_type": "tool.started", "data": {"tool_call_id": "c1", "tool_name": "bash", "input": {"command": "run_sql --sql 'select 1'"}}},
        {"seq_id": 2, "event_type": "tool.completed", "data": {"tool_call_id": "c1", "tool_name": "bash", "is_error": True, "output": "ERROR: unknown column"}},
        {"seq_id": 3, "event_type": "tool.started", "data": {"tool_call_id": "c2", "tool_name": "bash", "input": {"command": "delete_table"}}},
        {"seq_id": 4, "event_type": "tool.completed", "data": {"tool_call_id": "c2", "tool_name": "bash", "is_error": False, "awaiting_approval": True, "output": None}},
        {"seq_id": 5, "event_type": "tool.started", "data": {"tool_call_id": "c3", "tool_name": "bash", "input": {"command": "skipped_cmd"}}},
        {"seq_id": 6, "event_type": "tool.completed", "data": {"tool_call_id": "c3", "tool_name": "bash", "is_error": False, "not_executed": True, "output": None}},
        {"seq_id": 7, "event_type": "tool.started", "data": {"tool_call_id": "c4", "tool_name": "bash", "input": {"command": "SHOW CREATE TABLE orders"}}},
        {"seq_id": 8, "event_type": "tool.completed", "data": {"tool_call_id": "c4", "tool_name": "bash", "is_error": False, "output": "CREATE TABLE orders (order_status INT COMMENT '10=待支付')"}},
    ]
    steps = experience._structured_steps(records)
    assert steps[0]["kind"] == "error"
    assert steps[1]["kind"] == "not_executed" and "待审批/未执行" in steps[1]["text"] and "[重试修复]" not in steps[1]["text"]
    assert steps[2]["kind"] == "not_executed" and "待审批/未执行" in steps[2]["text"] and "[重试修复]" not in steps[2]["text"]
    # Real execution after prior error IS paired as [重试修复] even across intervening not_executed events.
    assert steps[3]["kind"] == "retry_fix" and "[重试修复]" in steps[3]["text"]

    # 2. Pagination pulls >500 SDK records without truncation.
    total_records = [
        {"seq_id": i, "event_type": "content.completed", "data": {}}
        for i in range(1, 651)
    ]

    class _PagedStore:
        def __init__(self):
            self.calls = 0

        def list_sdk_records(self, *, task_id, after_id=0, limit=500):
            self.calls += 1
            return [r for r in total_records if r["seq_id"] > after_id][:limit]

    pstore = _PagedStore()
    fetched = experience._fetch_all_sdk_records(pstore, "task_big")
    assert len(fetched) == 650
    assert pstore.calls == 2

    # TypeError from list_sdk_records must surface (no silent single-page fallback).
    class _BrokenStore:
        def list_sdk_records(self, *, task_id, limit=500):
            return []

    with pytest.raises(TypeError):
        experience._fetch_all_sdk_records(_BrokenStore(), "task_broken")

    # 3. Long task (>6500 chars): middle exploration steps dropped, final fix + answer + feedback preserved!
    many_steps = []
    for i in range(1, 35):
        many_steps.append({
            "seq_id": i * 2 - 1,
            "event_type": "tool.started",
            "data": {"tool_call_id": f"e{i}", "tool_name": "bash", "input": {"command": f"explore_step_{i} " + ("x" * 200)}},
        })
        many_steps.append({
            "seq_id": i * 2,
            "event_type": "tool.completed",
            "data": {"tool_call_id": f"e{i}", "tool_name": "bash", "is_error": False, "output": f"mid_out_{i} " + ("y" * 200)},
        })
    # Add decisive error -> retry_fix at the very end.
    many_steps.extend([
        {"seq_id": 901, "event_type": "tool.started", "data": {"tool_call_id": "err_last", "tool_name": "bash", "input": {"command": "bad_join_query"}}},
        {"seq_id": 902, "event_type": "tool.completed", "data": {"tool_call_id": "err_last", "tool_name": "bash", "is_error": True, "output": "ERROR: duplicate join key"}},
        {"seq_id": 903, "event_type": "tool.started", "data": {"tool_call_id": "fix_last", "tool_name": "bash", "input": {"command": "fixed_pre_agg_query"}}},
        {"seq_id": 904, "event_type": "tool.completed", "data": {"tool_call_id": "fix_last", "tool_name": "bash", "is_error": False, "output": '{"rows": [{"diff": 0}], "columns": ["diff"]}'}},
    ])
    task = {
        "task_id": "task_long",
        "topic_id": "topic_long",
        "task_status": "finished",
        "feedback": "like",
        "question": "统计电商线 GMV",
        "answer": "已按用户纠正后的口径重新计算：电商线 GMV 排除测试单和取消单，不扣退款。\n```sql\nSELECT SUM(pay_amt_fen)/100 FROM bi_dw.dws_trade_order_d WHERE dt = '2026-12-01' AND user_id = 12345678\n```\n| user | amt |\n| --- | --- |\n| 张三 | 999 |\n```chart_spec\n{\"type\":\"bar\"}\n```",
    }
    section = experience._format_task_section(1, task, many_steps)
    assert len(section) <= experience.MAX_TASK_CHARS
    assert "已省略" in section
    assert "bad_join_query" in section
    assert "fixed_pre_agg_query" in section and "[重试修复]" in section
    assert "已按用户纠正后的口径重新计算" in section
    assert "- 用户评价：like" in section
    # SQL block preserved; table & chart_spec omitted.
    assert "```sql" in section
    assert "张三" not in section and "chart_spec" not in section


def test_retry_fix_pairs_same_tool_across_schema_lookup_and_preserves_pair_on_clip():
    # Sequence: SQL fail -> schema lookup ok -> corrected SQL ok -> final call.
    seq_records = [
        {"seq_id": 1, "event_type": "tool.started", "data": {"tool_call_id": "sql1", "tool_name": "run_sql", "input": {"sql": "SELECT bad_col FROM orders"}}},
        {"seq_id": 2, "event_type": "tool.completed", "data": {"tool_call_id": "sql1", "tool_name": "run_sql", "is_error": True, "output": "ERROR: Unknown column 'bad_col'"}},
        {"seq_id": 3, "event_type": "tool.started", "data": {"tool_call_id": "meta1", "tool_name": "describe_table", "input": {"table": "orders"}}},
        {"seq_id": 4, "event_type": "tool.completed", "data": {"tool_call_id": "meta1", "tool_name": "describe_table", "is_error": False, "output": "columns: order_id, pay_amt"}},
        {"seq_id": 5, "event_type": "tool.started", "data": {"tool_call_id": "sql2", "tool_name": "run_sql", "input": {"sql": "SELECT SUM(pay_amt) FROM orders"}}},
        {"seq_id": 6, "event_type": "tool.completed", "data": {"tool_call_id": "sql2", "tool_name": "run_sql", "is_error": False, "output": '{"rows": [{"sum": 100}]}'}},
        {"seq_id": 7, "event_type": "tool.started", "data": {"tool_call_id": "fin1", "tool_name": "render_summary", "input": {"title": "final_chart_call"}}},
        {"seq_id": 8, "event_type": "tool.completed", "data": {"tool_call_id": "fin1", "tool_name": "render_summary", "is_error": False, "output": "ok"}},
    ]
    steps = experience._structured_steps(seq_records)
    assert len(steps) == 4
    assert steps[0]["kind"] == "error" and steps[0]["tool_name"] == "run_sql"
    assert steps[1]["kind"] == "ok" and "[重试修复]" not in steps[1]["text"]
    assert steps[2]["kind"] == "retry_fix" and steps[2]["retry_of"] == 0 and "[重试修复]" in steps[2]["text"]
    assert steps[3]["kind"] == "ok" and "[重试修复]" not in steps[3]["text"]

    # Long trace clipping keeps the failed SQL, its same-tool retry, and the final call together.
    long_records = []
    for i in range(1, 20):
        long_records.append({"seq_id": i * 2 - 1, "event_type": "tool.started", "data": {"tool_call_id": f"pre{i}", "tool_name": "list_tables", "input": {"q": f"pre_{i}_" + ("a" * 180)}}})
        long_records.append({"seq_id": i * 2, "event_type": "tool.completed", "data": {"tool_call_id": f"pre{i}", "tool_name": "list_tables", "is_error": False, "output": f"pre_out_{i}_" + ("b" * 180)}})
    long_records.extend([
        {"seq_id": 501, "event_type": "tool.started", "data": {"tool_call_id": "sql_fail", "tool_name": "run_sql", "input": {"sql": "SELECT bad_col_marker FROM orders"}}},
        {"seq_id": 502, "event_type": "tool.completed", "data": {"tool_call_id": "sql_fail", "tool_name": "run_sql", "is_error": True, "output": "ERROR: Unknown column 'bad_col_marker'"}},
        {"seq_id": 503, "event_type": "tool.started", "data": {"tool_call_id": "schema_ok", "tool_name": "describe_table", "input": {"table": "orders_schema_lookup"}}},
        {"seq_id": 504, "event_type": "tool.completed", "data": {"tool_call_id": "schema_ok", "tool_name": "describe_table", "is_error": False, "output": "columns: pay_amt_marker"}},
    ])
    for i in range(1, 16):
        long_records.append({"seq_id": 600 + i * 2 - 1, "event_type": "tool.started", "data": {"tool_call_id": f"mid{i}", "tool_name": "read_doc", "input": {"p": f"mid_{i}_" + ("c" * 180)}}})
        long_records.append({"seq_id": 600 + i * 2, "event_type": "tool.completed", "data": {"tool_call_id": f"mid{i}", "tool_name": "read_doc", "is_error": False, "output": f"mid_out_{i}_" + ("d" * 180)}})
    long_records.extend([
        {"seq_id": 901, "event_type": "tool.started", "data": {"tool_call_id": "sql_fix", "tool_name": "run_sql", "input": {"sql": "SELECT SUM(pay_amt_marker) FROM orders"}}},
        {"seq_id": 902, "event_type": "tool.completed", "data": {"tool_call_id": "sql_fix", "tool_name": "run_sql", "is_error": False, "output": '{"rows": [{"sum": 42}]}'}},
        {"seq_id": 903, "event_type": "tool.started", "data": {"tool_call_id": "fin_call", "tool_name": "render_summary", "input": {"title": "final_call_marker"}}},
        {"seq_id": 904, "event_type": "tool.completed", "data": {"tool_call_id": "fin_call", "tool_name": "render_summary", "is_error": False, "output": "rendered"}},
    ])
    task = {
        "task_id": "task_retry_pair",
        "topic_id": "topic_retry_pair",
        "task_status": "finished",
        "feedback": "",
        "question": "查订单总支付额",
        "answer": "已按 pay_amt_marker 修正查询。",
    }
    section = experience._format_task_section(1, task, long_records)
    assert len(section) <= experience.MAX_TASK_CHARS
    assert "已省略" in section
    assert "bad_col_marker" in section
    assert "pay_amt_marker" in section and "run_sql（成功） [重试修复]" in section
    assert "describe_table（成功） [重试修复]" not in section
    assert "final_call_marker" in section


def test_digest_uploads_sessions_and_existing_knowledge_snapshot(mem_db, monkeypatch):
    from core import agent_profile_service, task_submission_service, topic_files

    # Seed one active entry to verify existing_knowledge.json upload.
    experience.create_experience(
        title="订单状态字典",
        when_text="按 order_status 过滤时",
        body="10=待支付，20=已支付，90=已取消。",
        scope="agent",
        agent_id=AGENT,
        domain="交易",
        canonical_subject="订单",
        claim_key="order_status_dict",
        entry_type="fact",
        subtype="enum_mapping",
        meta={"verified_by": "authoritative_doc", "targets": ["bi_dw.dws_trade_order_d"]},
    )

    day = date(2026, 12, 8)
    day_start, _ = business_day_bounds(day)
    in_day = (day_start + timedelta(hours=1)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
    mem_db.execute(
        "INSERT INTO da_agent_topic (topic_id, agent_id, title, is_agent_preview) VALUES ('t_s', ?, 's', 0)",
        (AGENT,),
    )
    mem_db.execute(
        "INSERT INTO da_agent_task (task_id, topic_id, agent_id, task_status, finished_at) VALUES ('k_s', 't_s', ?, 'finished', ?)",
        (AGENT, in_day),
    )
    mem_db.execute(
        "INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content) VALUES ('ms1', 't_s', 'k_s', 'user', 1, '查询订单状态分布')",
    )
    mem_db.execute(
        "INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content) VALUES ('ms2', 't_s', 'k_s', 'assistant', 2, '查询完毕')",
    )
    mem_db.commit()

    sdk_records = [
        {"seq_id": 1, "event_type": "tool.started", "data": {"tool_call_id": "c1", "tool_name": "run_sql", "input": {"sql": "SELECT order_status, COUNT(*) FROM orders GROUP BY order_status"}}},
        {"seq_id": 2, "event_type": "tool.completed", "data": {"tool_call_id": "c1", "tool_name": "run_sql", "is_error": False, "output": "x" * 600}},
    ]

    uploads = {}

    async def fake_submit(**kwargs):
        return {}

    fake_store = SimpleNamespace(
        list_sdk_records=lambda *, task_id, after_id=0, limit=500: sdk_records if after_id == 0 else [],
        create_topic=lambda **kw: {"topic_id": "topic_digest_upload"},
    )
    monkeypatch.setattr(experience, "get_topic_task_store", lambda: fake_store)
    monkeypatch.setattr(task_submission_service, "submit_message_task", fake_submit)
    monkeypatch.setattr(
        topic_files,
        "save_upload",
        lambda tid, name, data: uploads.__setitem__(name, data.decode("utf-8")) or {},
    )
    monkeypatch.setattr(
        agent_profile_service,
        "get_agent_profile",
        lambda aid: {"agent_id": aid, "name": "交易助手"},
    )

    tid = asyncio.run(experience._start_digest(fake_store, {"agent_id": experience.DIGEST_AGENT_ID}, AGENT, day))
    assert tid == "topic_digest_upload"
    assert f"sessions-{day.isoformat()}.md" in uploads
    assert experience.EXISTING_KNOWLEDGE_FILE in uploads

    sessions_md = uploads[f"sessions-{day.isoformat()}.md"]
    assert "SELECT order_status, COUNT(*) FROM orders" in sessions_md
    assert "…（已截断）" in sessions_md

    existing_json = json.loads(uploads[experience.EXISTING_KNOWLEDGE_FILE])
    assert len(existing_json) == 1
    assert existing_json[0]["domain"] == "交易"
    assert existing_json[0]["canonical_subject"] == "订单"
    assert existing_json[0]["targets"] == ["bi_dw.dws_trade_order_d"]
    assert "version" not in existing_json[0]
    assert "ontology_object_id" not in existing_json[0]


def test_collect_candidates_enforces_taxonomy_admission_and_domain_subject_targets_separation(
    mem_db, monkeypatch, tmp_path
):
    from core import topic_files

    out = tmp_path / "candidates.json"
    out.write_text(
        json.dumps(
            [
                # Invalid: business with verified_by='tool' alone -> rejected.
                _sample_candidate(
                    claim_key="bad_biz_tool",
                    entry_type="business",
                    subtype="metric_definition",
                    meta={"verified_by": "tool"},
                ),
                # Invalid: preference with verified_by='tool' -> rejected.
                _sample_candidate(
                    claim_key="bad_pref_tool",
                    entry_type="preference",
                    subtype=None,
                    meta={"verified_by": "tool"},
                ),
                # Invalid: troubleshooting missing resolution_evidence -> rejected.
                _sample_candidate(
                    claim_key="bad_ts",
                    entry_type="troubleshooting",
                    subtype=None,
                    meta={"verified_by": "tool", "fields": {"symptom": "卡住", "root_cause": "无节点", "fix": "切分组"}},
                ),
                # Invalid: analysis_method missing validation -> rejected.
                _sample_candidate(
                    claim_key="bad_am",
                    entry_type="procedure",
                    subtype="analysis_method",
                    meta={"fields": {"decision": "d", "prerequisites": ["p"], "steps": ["s"]}},
                ),
                # Valid: fact/enum_mapping verified_by authoritative_doc with targets separated from canonical_subject.
                _sample_candidate(
                    domain="交易",
                    canonical_subject="订单",
                    claim_key="order_status_code_dict",
                    entry_type="fact",
                    subtype="enum_mapping",
                    title="订单状态码值字典",
                    when="按 order_status 解读或过滤时",
                    body="10=待支付，20=已支付，90=已取消。",
                    meta={
                        "verified_by": "authoritative_doc",
                        "source_ref": "task_215#step2",
                        "checked_scope": "bi_dw.dws_trade_order_d 表注释",
                        "applicability": {"condition": "引用 order_status 字段"},
                        "targets": ["bi_dw.dws_trade_order_d", "bi_dw.dws_trade_order_d.order_status"],
                        "evidence": "SHOW CREATE TABLE 字段注释确认 10/20/90 含义",
                        "fields": {"column": "order_status", "values": {"10": "待支付"}, "complete": False},
                    },
                ),
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(topic_files, "safe_workspace_file", lambda tid, rel: out)
    monkeypatch.setattr(
        experience,
        "get_topic_task_store",
        lambda: SimpleNamespace(
            get_topic=lambda tid: {
                "topic_id": tid,
                "agent_id": experience.DIGEST_AGENT_ID,
                "digest_target_agent_id": AGENT,
            }
        ),
    )

    stored = experience.collect_candidates("topic_tax", "task_tax")
    assert stored == 1
    [item] = experience.list_experiences(status="pending", agent_id=AGENT)["items"]
    assert item["status"] == "pending"  # Never auto-promoted.
    assert item["domain"] == "交易"
    assert item["canonical_subject"] == "订单"
    assert "ontology_object_id" not in item
    assert item["targets"] == ["bi_dw.dws_trade_order_d", "bi_dw.dws_trade_order_d.order_status"]
    assert item["verified_by"] == "authoritative_doc"
    assert "confidence" not in (item["meta"] or {})
    assert "load_tier" not in (item["meta"] or {})


# ---- Manual digest launcher & post-launch evaluation export tests --------

def _make_admin_client(monkeypatch, *, is_admin: bool = True):
    from main import app
    from tests.account_test_helpers import bearer_headers, install_fake_accounts

    _store, admin, alice = install_fake_accounts()
    user = admin if is_admin else alice
    return TestClient(app, headers=bearer_headers(user.id))


def test_manual_digest_api_validation_and_admin_guard(mem_db, monkeypatch):
    # Non-admin gets 403 on both manual digest launch and export.
    non_admin_client = _make_admin_client(monkeypatch, is_admin=False)
    assert non_admin_client.post(
        "/api/v1/nl2sql-admin/experiences/digest-runs",
        json={"day": "2026-12-08"},
    ).status_code == 403
    assert non_admin_client.get("/api/v1/nl2sql-admin/experiences/digest-runs/export").status_code == 403

    client = _make_admin_client(monkeypatch, is_admin=True)
    # Neither selector -> 422
    assert client.post("/api/v1/nl2sql-admin/experiences/digest-runs", json={}).status_code == 422
    # Both selectors -> 422
    assert client.post(
        "/api/v1/nl2sql-admin/experiences/digest-runs",
        json={"day": "2026-12-08", "topic_ids": ["t1"]},
    ).status_code == 422
    # topic_ids + agent_id -> 422
    assert client.post(
        "/api/v1/nl2sql-admin/experiences/digest-runs",
        json={"topic_ids": ["t1"], "agent_id": AGENT},
    ).status_code == 422
    # Empty topic_ids -> 422
    assert client.post(
        "/api/v1/nl2sql-admin/experiences/digest-runs",
        json={"topic_ids": ["   ", ""]},
    ).status_code == 422
    # Future day in business timezone -> 422
    future_day = (datetime.now(get_business_tz()).date() + timedelta(days=1)).isoformat()
    assert client.post(
        "/api/v1/nl2sql-admin/experiences/digest-runs",
        json={"day": future_day},
    ).status_code == 422
    # Invalid day format -> 422
    assert client.post(
        "/api/v1/nl2sql-admin/experiences/digest-runs",
        json={"day": "2026/12/08"},
    ).status_code == 422
    # Export with from > to -> 422
    assert client.get(
        "/api/v1/nl2sql-admin/experiences/digest-runs/export",
        params={"from": "2026-12-09", "to": "2026-12-01"},
    ).status_code == 422


def test_manual_digest_by_day_reruns_scheduler_off_and_enqueue_failure(mem_db, monkeypatch):
    from config import get_settings
    from core import agent_profile_service, task_submission_service, topic_files

    # Works even with scheduler flag OFF.
    monkeypatch.setattr(get_settings(), "dataagent_experience_digest_enabled", False)

    day = date(2026, 12, 8)
    day_start, _ = business_day_bounds(day)
    in_day = (day_start + timedelta(hours=3)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")

    # Seed 12 assistants with eligible tasks on `day` (no assistant cap).
    for i in range(12):
        aid = f"agent_{i:02d}"
        tid = f"topic_{i:02d}"
        kid = f"task_{i:02d}"
        mem_db.execute(
            "INSERT INTO da_agent_topic (topic_id, agent_id, title, is_agent_preview) VALUES (?, ?, ?, 0)",
            (tid, aid, f"机密源标题_{i}_禁止泄露"),
        )
        mem_db.execute(
            "INSERT INTO da_agent_task (task_id, topic_id, agent_id, task_status, finished_at) VALUES (?, ?, ?, 'finished', ?)",
            (kid, tid, aid, in_day),
        )
        mem_db.execute(
            "INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content) VALUES (?, ?, ?, 'user', 1, '分析订单留存')",
            (f"mu_{i}", tid, kid),
        )
        mem_db.execute(
            "INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content) VALUES (?, ?, ?, 'assistant', 2, '已完成统计')",
            (f"ma_{i}", tid, kid),
        )
    mem_db.commit()

    created_topics = []
    uploads = {}
    seq = {"n": 0}
    fail_agents = set()

    def fake_create_topic(**kw):
        seq["n"] += 1
        dtid = f"digest_topic_{seq['n']}"
        mem_db.execute(
            """
            INSERT INTO da_agent_topic (topic_id, agent_id, title, digest_target_agent_id, digest_context_json, current_task_status)
            VALUES (?, ?, ?, ?, ?, 'waiting')
            """,
            (
                dtid,
                experience.DIGEST_AGENT_ID,
                kw["title"],
                kw.get("digest_target_agent_id"),
                json.dumps(kw.get("digest_context"), ensure_ascii=False),
            ),
        )
        mem_db.commit()
        created_topics.append({"topic_id": dtid, **kw})
        return {"topic_id": dtid}

    async def fake_submit(**kw):
        trow = mem_db.execute(
            "SELECT digest_target_agent_id FROM da_agent_topic WHERE topic_id = ?",
            (kw["topic_id"],),
        ).fetchone()
        if trow and trow["digest_target_agent_id"] in fail_agents:
            raise RuntimeError("queue down")
        return {"accepted": True, "topic_id": kw["topic_id"], "task_id": f"dtask_{kw['topic_id']}"}

    fake_store = SimpleNamespace(
        list_sdk_records=lambda *, task_id, after_id=0, limit=500: [],
        create_topic=fake_create_topic,
    )
    monkeypatch.setattr(experience, "get_topic_task_store", lambda: fake_store)
    monkeypatch.setattr(task_submission_service, "submit_message_task", fake_submit)
    monkeypatch.setattr(
        topic_files,
        "save_upload",
        lambda tid, name, data: uploads.__setitem__((tid, name), data.decode("utf-8")) or {},
    )
    monkeypatch.setattr(
        agent_profile_service,
        "get_agent_profile",
        lambda aid: {"agent_id": aid, "name": f"助手{aid}"},
    )

    client = _make_admin_client(monkeypatch, is_admin=True)

    # 1. All-assistants run launches all 12 assistants without cap.
    resp_all = client.post("/api/v1/nl2sql-admin/experiences/digest-runs", json={"day": "2026-12-08"})
    assert resp_all.status_code == 200
    body_all = resp_all.json()
    assert len(body_all["runs"]) == 12
    assert body_all["skipped"] == []
    assert body_all["digest_agent_id"] == experience.DIGEST_AGENT_ID
    # Titles follow manual day format and never contain source conversation titles.
    for ct in created_topics:
        assert ct["title"].startswith(f"经验总结 · 助手{ct['digest_target_agent_id']} · 手动 2026-12-08 · ")
        assert "机密源标题" not in ct["title"]
        assert ct["digest_context"]["mode"] == "manual"
        assert ct["digest_context"]["day"] == "2026-12-08"
        assert len(ct["digest_context"]["source_topic_ids"]) == 1

    # 2. Deliberate re-run for same agent & day ALWAYS creates a new digest topic.
    resp_rerun = client.post(
        "/api/v1/nl2sql-admin/experiences/digest-runs",
        json={"day": "2026-12-08", "agent_id": "agent_00"},
    )
    assert resp_rerun.status_code == 200
    rerun_body = resp_rerun.json()
    assert len(rerun_body["runs"]) == 1
    assert rerun_body["runs"][0]["topic_id"] != body_all["runs"][0]["topic_id"]
    assert rerun_body["runs"][0]["source_task_count"] == 1

    # 3. Single assistant with no eligible tasks -> skipped with no_eligible_tasks.
    resp_empty = client.post(
        "/api/v1/nl2sql-admin/experiences/digest-runs",
        json={"day": "2026-12-08", "agent_id": "agent_none"},
    )
    assert resp_empty.status_code == 200
    assert resp_empty.json()["runs"] == []
    assert resp_empty.json()["skipped"] == [{"agent_id": "agent_none", "topic_id": None, "reason": "no_eligible_tasks"}]

    # 4. Enqueue failure -> skipped with enqueue_failed.
    fail_agents.add("agent_01")
    resp_fail = client.post(
        "/api/v1/nl2sql-admin/experiences/digest-runs",
        json={"day": "2026-12-08", "agent_id": "agent_01"},
    )
    assert resp_fail.status_code == 200
    assert resp_fail.json()["runs"] == []
    assert resp_fail.json()["skipped"] == [{"agent_id": "agent_01", "topic_id": None, "reason": "enqueue_failed"}]


def test_manual_digest_by_topics_visibility_and_snapshot(
    mem_db, monkeypatch, tmp_path
):
    from core import agent_profile_service, task_submission_service, topic_files, topic_workspace

    cutoff = datetime(2026, 12, 9, 10, 0, 0, tzinfo=UTC)
    before_cutoff = (cutoff - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
    after_cutoff = (cutoff + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")

    # Seed topics:
    # - topic_good: 1 finished task before cutoff (effective agent overridden by task.agent_id),
    #               1 running task (must be omitted), 1 finished task after cutoff (must be omitted).
    # - topic_running_only: only a running task -> skipped no_eligible_tasks.
    # - topic_preview: is_agent_preview=1 -> skipped not_found.
    # - topic_digest_self: agent_id=DIGEST_AGENT_ID -> skipped digest_topic.
    mem_db.execute(
        "INSERT INTO da_agent_topic (topic_id, agent_id, title, is_agent_preview) VALUES ('topic_good', 'agent_topic_fallback', '私密会话标题_不要泄露', 0)"
    )
    mem_db.execute(
        "INSERT INTO da_agent_topic (topic_id, agent_id, title, is_agent_preview) VALUES ('topic_running_only', 'agent_a', '进行中会话', 0)"
    )
    mem_db.execute(
        "INSERT INTO da_agent_topic (topic_id, agent_id, title, is_agent_preview) VALUES ('topic_preview', 'agent_a', '预览', 1)"
    )
    mem_db.execute(
        "INSERT INTO da_agent_topic (topic_id, agent_id, title, is_agent_preview) VALUES ('topic_digest_self', ?, '总结会话', 0)",
        (experience.DIGEST_AGENT_ID,),
    )
    # Effective task assistant uses COALESCE(NULLIF(k.agent_id, ''), t.agent_id) -> 'agent_eff'
    mem_db.execute(
        "INSERT INTO da_agent_task (task_id, topic_id, agent_id, task_status, finished_at) VALUES ('k_done', 'topic_good', 'agent_eff', 'finished', ?)",
        (before_cutoff,),
    )
    mem_db.execute(
        "INSERT INTO da_agent_task (task_id, topic_id, agent_id, task_status, finished_at) VALUES ('k_running', 'topic_good', 'agent_eff', 'running', NULL)"
    )
    mem_db.execute(
        "INSERT INTO da_agent_task (task_id, topic_id, agent_id, task_status, finished_at) VALUES ('k_future', 'topic_good', 'agent_eff', 'finished', ?)",
        (after_cutoff,),
    )
    mem_db.execute(
        "INSERT INTO da_agent_task (task_id, topic_id, agent_id, task_status, finished_at) VALUES ('k_only_run', 'topic_running_only', 'agent_a', 'running', NULL)"
    )
    mem_db.execute(
        "INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content) VALUES ('mu1', 'topic_good', 'k_done', 'user', 1, '客户 13812345678 订单口径')"
    )
    mem_db.execute(
        "INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content) VALUES ('ma1', 'topic_good', 'k_done', 'assistant', 2, '联系 ops@corp.com 核对完成')"
    )
    mem_db.commit()

    def _ws(tid):
        p = tmp_path / f"ws_{tid}"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def fake_get_topic(tid, context=None):
        row = mem_db.execute("SELECT * FROM da_agent_topic WHERE topic_id = ?", (tid,)).fetchone()
        if not row:
            return None
        return {
            "topic_id": row["topic_id"],
            "agent_id": row["agent_id"],
            "is_agent_preview": bool(row["is_agent_preview"]),
            "digest_target_agent_id": row["digest_target_agent_id"],
        }

    created_titles = []

    def fake_create_topic(**kw):
        dtid = "digest_manual_topic_1"
        created_titles.append(kw["title"])
        mem_db.execute(
            """
            INSERT INTO da_agent_topic (topic_id, agent_id, title, digest_target_agent_id, digest_context_json, current_task_status)
            VALUES (?, ?, ?, ?, ?, 'finished')
            """,
            (
                dtid,
                experience.DIGEST_AGENT_ID,
                kw["title"],
                kw.get("digest_target_agent_id"),
                json.dumps(kw.get("digest_context"), ensure_ascii=False),
            ),
        )
        mem_db.commit()
        return {"topic_id": dtid}

    def fake_save_upload(tid, filename, data):
        target = _ws(tid) / "uploads" / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return {"rel_path": f"uploads/{filename}"}

    async def fake_submit(**kw):
        return {"accepted": True, "topic_id": kw["topic_id"], "task_id": "dtask_manual_1"}

    fake_store = SimpleNamespace(
        get_topic=fake_get_topic,
        list_sdk_records=lambda *, task_id, after_id=0, limit=500: [],
        create_topic=fake_create_topic,
    )
    monkeypatch.setattr(experience, "get_topic_task_store", lambda: fake_store)
    monkeypatch.setattr(task_submission_service, "submit_message_task", fake_submit)
    monkeypatch.setattr(topic_files, "save_upload", fake_save_upload)
    monkeypatch.setattr(topic_workspace, "resolve_topic_workspace", _ws)
    monkeypatch.setattr(
        agent_profile_service,
        "get_agent_profile",
        lambda aid: {"agent_id": aid, "name": "效能助手"},
    )

    result = asyncio.run(
        experience.start_manual_digest_runs(
            topic_ids=[
                " topic_good ",
                "topic_good",  # deduplicated
                "topic_missing",
                "topic_preview",
                "topic_digest_self",
                "topic_running_only",
            ],
            cutoff=cutoff,
        )
    )
    assert len(result["runs"]) == 1
    run = result["runs"][0]
    assert run["agent_id"] == "agent_eff"
    assert run["topic_id"] == "digest_manual_topic_1"
    assert run["task_id"] == "dtask_manual_1"
    assert run["source_task_count"] == 1

    # Verify manual topic title format and privacy (no source title).
    assert created_titles[0].startswith("经验总结 · 效能助手 · 手动 指定会话 1 段 · ")
    assert "私密会话标题" not in created_titles[0]

    # Verify all skip reasons.
    skipped_map = {s["topic_id"]: s["reason"] for s in result["skipped"]}
    assert skipped_map == {
        "topic_missing": "not_found",
        "topic_preview": "not_found",
        "topic_digest_self": "digest_topic",
        "topic_running_only": "no_eligible_tasks",
    }

    # Verify uploaded session file omitted running/after-cutoff tasks.
    uploaded_files = list((_ws("digest_manual_topic_1") / "uploads").glob("sessions-*.md"))
    assert len(uploaded_files) == 1
    md = uploaded_files[0].read_text(encoding="utf-8")
    assert "k_done" in md
    assert "k_running" not in md
    assert "k_future" not in md

    # Verify digest_context_json recorded source_topic_ids.
    ctx_row = mem_db.execute(
        "SELECT digest_context_json FROM da_agent_topic WHERE topic_id = 'digest_manual_topic_1'"
    ).fetchone()
    ctx = json.loads(ctx_row["digest_context_json"])
    assert ctx["source_topic_ids"] == ["topic_good"]


def test_digest_runs_export_by_digest_day_original_proposal_and_final_state(
    mem_db, monkeypatch, tmp_path
):
    from core import topic_files

    # Seed one active target for agent_sales so we also test update proposal export.
    existing_target = experience.create_experience(
        title="旧版指标说明",
        when_text="计算旧指标时",
        body="旧版正文内容。",
        scope="agent",
        agent_id="agent_sales",
        domain="交易",
        canonical_subject="GMV",
        claim_key="sales_gmv_rule",
        entry_type="business",
        subtype="metric_definition",
        meta={"verified_by": "user", "targets": ["bi_dw.dws_trade_order_d"]},
    )

    # Create two digest topics:
    # 1) Digest topic for 2026-12-05, even though created_at is 2026-12-09 (backfill!).
    # 2) Digest topic for 2026-12-09 for another agent.
    mem_db.execute(
        """
        INSERT INTO da_agent_topic (topic_id, agent_id, title, digest_target_agent_id, digest_context_json, current_task_status, created_at)
        VALUES ('dt_backfill', ?, '经验总结 · 销售助手 · 手动 2026-12-05 · abc123', 'agent_sales', ?, 'finished', '2026-12-09 08:00:00')
        """,
        (
            experience.DIGEST_AGENT_ID,
            json.dumps({
                "mode": "manual",
                "day": "2026-12-05",
                "run_day": "2026-12-05",
                "source_topic_ids": ["topic_s1", "topic_s2"],
            }),
        ),
    )
    mem_db.execute(
        """
        INSERT INTO da_agent_topic (topic_id, agent_id, title, digest_target_agent_id, digest_context_json, current_task_status, created_at)
        VALUES ('dt_other', ?, '经验总结 · 运维助手（agent_ops）· 2026-12-09', 'agent_ops', ?, 'finished', '2026-12-09 09:00:00')
        """,
        (
            experience.DIGEST_AGENT_ID,
            json.dumps({
                "mode": "daily",
                "day": "2026-12-09",
                "run_day": "2026-12-09",
                "source_topic_ids": ["topic_o1"],
            }),
        ),
    )
    mem_db.commit()

    # Ingest 4 candidates for dt_backfill: 1 valid add, 1 duplicate add, 1 valid update, 1 invalid.
    cand_valid = _sample_candidate(
        title="原始提案标题",
        body="原始提炼正文，核对 M0 人数。",
        source_task_ids=["task_s1"],
    )
    cand_dup = dict(cand_valid)
    cand_upd = _sample_candidate(
        operation="update",
        target_experience_id=existing_target["experience_id"],
        domain="交易",
        canonical_subject="GMV",
        claim_key="sales_gmv_rule",
        entry_type="business",
        subtype="metric_definition",
        title="提案更新指标说明",
        when="计算电商 GMV 时",
        body="提案更新后的 GMV 说明。",
        source_task_ids=["task_s2"],
        meta={"verified_by": "user", "evidence": "用户确认新口径"},
    )
    cand_bad = _sample_candidate(
        claim_key="bad_pref",
        entry_type="preference",
        subtype=None,
        meta={"verified_by": "tool"},  # preference requires verified_by='user'
    )
    out = tmp_path / "candidates.json"
    out.write_text(json.dumps([cand_valid, cand_dup, cand_upd, cand_bad], ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(topic_files, "safe_workspace_file", lambda tid, rel: out)
    monkeypatch.setattr(
        experience,
        "get_topic_task_store",
        lambda: SimpleNamespace(
            get_topic=lambda tid: {
                "topic_id": tid,
                "agent_id": experience.DIGEST_AGENT_ID,
                "digest_target_agent_id": "agent_sales",
            }
        ),
    )

    stored = experience.collect_candidates("dt_backfill", "dtask_backfill")
    assert stored == 2

    # Admin edits and approves both proposals (add + update).
    pending_items = experience.list_experiences(status="pending", agent_id="agent_sales")["items"]
    add_prop = next(i for i in pending_items if i["operation"] == "add")
    upd_prop = next(i for i in pending_items if i["operation"] == "update")
    experience.update_experience(
        add_prop["experience_id"],
        user_id=77,
        updated_by="reviewer",
        title="审核修订后标题",
        body="审核修订后正文，口径更精确。",
        status="active",
    )
    experience.update_experience(
        upd_prop["experience_id"],
        user_id=77,
        updated_by="reviewer",
        title="审核定稿指标说明",
        status="active",
    )

    client = _make_admin_client(monkeypatch, is_admin=True)

    # Filter by digest day 2026-12-05 (from digest_context, NOT created_at 2026-12-09!).
    res_day5 = client.get(
        "/api/v1/nl2sql-admin/experiences/digest-runs/export",
        params={"from": "2026-12-05", "to": "2026-12-05"},
    )
    assert res_day5.status_code == 200
    data = res_day5.json()
    assert data["run_count"] == 1
    run = data["runs"][0]
    assert run["topic_id"] == "dt_backfill"
    assert run["target_agent_id"] == "agent_sales"
    assert run["mode"] == "manual"
    assert run["day"] == "2026-12-05"
    assert run["source_topic_ids"] == ["topic_s1", "topic_s2"]
    assert run["status"] == "finished"
    assert "counts" not in run
    assert len(run["proposals"]) == 2
    by_pid = {p["proposal_id"]: p for p in run["proposals"]}
    exported_add = by_pid[add_prop["experience_id"]]
    # Original proposal preserved untouched despite admin edit + approval!
    assert exported_add["original_proposal"]["title"] == "原始提案标题"
    assert exported_add["original_proposal"]["body"] == "原始提炼正文，核对 M0 人数。"
    assert "target_before" not in exported_add
    assert exported_add["final_state"]["title"] == "审核修订后标题"
    assert exported_add["final_state"]["status"] == "active"
    assert exported_add["review_decision"] == "applied"

    exported_upd = by_pid[upd_prop["experience_id"]]
    assert exported_upd["operation"] == "update"
    assert exported_upd["original_proposal"]["title"] == "提案更新指标说明"
    assert exported_upd["final_state"]["title"] == "审核定稿指标说明"
    assert exported_upd["review_decision"] == "applied"

    # Filter by 2026-12-09 excludes dt_backfill and includes dt_other.
    res_day9 = client.get(
        "/api/v1/nl2sql-admin/experiences/digest-runs/export",
        params={"from": "2026-12-09", "to": "2026-12-09"},
    )
    assert res_day9.status_code == 200
    assert [r["topic_id"] for r in res_day9.json()["runs"]] == ["dt_other"]

    # Filter by agent_id
    res_agent = client.get(
        "/api/v1/nl2sql-admin/experiences/digest-runs/export",
        params={"agent_id": "agent_sales"},
    )
    assert res_agent.status_code == 200
    assert [r["topic_id"] for r in res_agent.json()["runs"]] == ["dt_backfill"]


# ---- Real MySQL integration tests (opt-in via DATAAGENT_TEST_MYSQL=1) ----

def _drop_test_digests(store) -> None:
    conn = experience._connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT topic_id FROM da_agent_topic WHERE agent_id = %s AND title LIKE %s",
                (experience.DIGEST_AGENT_ID, "%测试助手%"),
            )
            ids = [row["topic_id"] for row in cur.fetchall() or []]
    finally:
        conn.close()
    for topic_id in ids:
        store.delete_topic(topic_id)


@pytest.fixture
def store():
    store = TopicTaskStore()
    _drop_test_digests(store)
    made: list[str] = []
    store.made = made  # type: ignore[attr-defined]
    yield store
    for topic_id in made:
        store.delete_topic(topic_id)
    _drop_test_digests(store)
    conn = experience._connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM da_agent_experience WHERE agent_id IN (%s, 'agent_other', 'agent_support') OR content LIKE 'TEST-%%'",
                (AGENT,),
            )
        conn.commit()
    finally:
        conn.close()


def _task(
    store,
    *,
    question,
    answer,
    status="finished",
    feedback="",
    agent=AGENT,
    preview=False,
    context=None,
    steps=(),
    topic_id=None,
    finished_at=None,
):
    if topic_id is None:
        topic = store.create_topic(
            title=question,
            agent_snapshot={"agent_id": agent, "name": agent},
            is_agent_preview=preview,
            context=context,
        )
        topic_id = topic["topic_id"]
        store.made.append(topic_id)
    task = store.create_task(
        topic_id=topic_id,
        prompt=question,
        provider_id="local-test",
        model="stub",
        timeout_seconds=1800,
        sql_read_timeout_seconds=300,
        sql_write_timeout_seconds=60,
    )
    store.append_user_message(topic_id=topic_id, task_id=task["task_id"], content=question)
    message = store.ensure_assistant_message(topic_id=topic_id, task_id=task["task_id"], status=status)
    store.update_assistant_message(topic_id=topic_id, task_id=task["task_id"], status=status, content=answer)
    for event_type, data in steps:
        store.append_sdk_record(
            task_id=task["task_id"],
            topic_id=topic_id,
            turn_index=1,
            record_type="agent_event",
            event_type=event_type,
            data=data,
        )
    if feedback:
        store.update_message_feedback(topic_id=topic_id, message_id=message["message_id"], feedback=feedback)
    store.finish_task(task_id=task["task_id"], task_status=status)
    if finished_at is not None:
        conn = experience._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE da_agent_task SET finished_at = %s WHERE task_id = %s",
                    (finished_at, task["task_id"]),
                )
            conn.commit()
        finally:
            conn.close()
    return topic_id, task["task_id"]


@_mysql
def test_review_flow_body_search_and_catalog_visibility(store):
    with pytest.raises(ValueError, match="digest_topic_id"):
        experience.create_experience(
            title="TEST-no-digest",
            when_text="关联时",
            scope="agent",
            agent_id=AGENT,
            body="TEST-missing-digest",
            status="pending",
        )

    candidate = experience.create_experience(
        title="TEST-title",
        when_text="关联时",
        scope="agent",
        agent_id=AGENT,
        body="TEST-先确认关联键唯一，正文独有词XYZ99",
        updated_by="digest",
        status="pending",
        digest_topic_id="topic_digest_1",
        source_task_ids=["t1"],
    )
    assert candidate["source"] == "digest"
    assert candidate["status"] == "pending"

    edited_pending = experience.update_experience(
        candidate["experience_id"],
        title="TEST-title-v2",
        status="pending",
        updated_by="admin",
    )
    assert edited_pending["title"] == "TEST-title-v2" and edited_pending["status"] == "pending"
    assert experience.build_injection(experience.active_experiences_for(AGENT))["prompt"] == ""

    experience.update_experience(candidate["experience_id"], updated_by="admin", status="active")

    long_body = "TEST-平台规范-" + ("口" * 19980)
    platform = experience.create_experience(
        title="TEST-global",
        when_text="任何任务",
        scope="global",
        agent_id=AGENT,
        body=long_body,
        updated_by="admin",
    )
    assert platform["agent_id"] is None
    assert platform["status"] == "active"
    assert platform["source"] == "manual"
    assert len(platform["body"]) == len(long_body)

    experience.create_experience(
        title="TEST-other",
        when_text="任意时",
        scope="agent",
        agent_id="agent_other",
        body="TEST-别的助手",
        updated_by="admin",
    )
    disabled_entry = experience.create_experience(
        title="TEST-disabled",
        when_text="任意时",
        scope="agent",
        agent_id=AGENT,
        body="TEST-已停用",
        updated_by="admin",
    )
    experience.update_experience(disabled_entry["experience_id"], updated_by="admin", status="disabled")
    disabled_list = experience.list_experiences(status="disabled", agent_id=AGENT)["items"]
    assert disabled_entry["experience_id"] in {item["experience_id"] for item in disabled_list}
    assert disabled_entry["review_decision"] is None
    still_pending = experience.create_experience(
        title="TEST-pending-2",
        when_text="任意时",
        scope="agent",
        agent_id=AGENT,
        body="TEST-仍待审",
        status="pending",
        digest_topic_id="topic_digest_2",
    )
    assert still_pending["status"] == "pending"

    injection = experience.build_injection(experience.active_experiences_for(AGENT))
    section = injection["prompt"]
    assert "TEST-global" in section and "TEST-title-v2" in section
    assert "TEST-other" not in section and "TEST-disabled" not in section and "TEST-pending-2" not in section

    by_body = experience.list_experiences(status="active", agent_id=AGENT, keyword="正文独有词XYZ99")
    assert [item["experience_id"] for item in by_body["items"]] == [candidate["experience_id"]]
    assert experience.list_experiences(scope="global", keyword="no-match")["total"] == 0

    experience.update_experience(candidate["experience_id"], updated_by="admin", status="disabled")
    experience.update_experience(candidate["experience_id"], updated_by="admin", status="active", title="TEST-edited")
    kept_active = experience.update_experience(candidate["experience_id"], updated_by="admin", title="TEST-edited-2")
    assert kept_active["status"] == "active" and kept_active["title"] == "TEST-edited-2"
    with pytest.raises(ValueError):
        experience.update_experience(candidate["experience_id"], updated_by="admin", status="pending")
    assert experience.get_experience(candidate["experience_id"])["status"] == "active"

    assert experience.delete_experience(candidate["experience_id"])
    assert experience.get_experience(candidate["experience_id"]) is None
    assert not experience.delete_experience(candidate["experience_id"])


@_mysql
def test_session_records_group_interleaved_topics_include_errors_ratings_and_cap_40(store):
    today = datetime.now(get_business_tz()).date()
    day_start, _ = business_day_bounds(today)

    topic_a, _ = _task(
        store,
        question="A第一轮：查退款率",
        feedback="dislike",
        answer="结果如下\n| 渠道 | 退款率 |\n| --- | --- |\n| 甲 | 3.2% |\n```sql\nselect 1\n```\n结论：偏高",
        steps=[
            ("tool.started", {"tool_call_id": "c1", "tool_name": "bash", "input": {"command": "run_sql.py --sql 'select'"}}),
            ("tool.completed", {"tool_call_id": "c1", "tool_name": "bash", "is_error": True, "output": "SQL error: unknown column"}),
        ],
        finished_at=day_start + timedelta(minutes=10),
    )
    topic_b, _ = _task(
        store,
        question="B第一轮：普通问题",
        feedback="like",
        answer="好的",
        finished_at=day_start + timedelta(minutes=20),
    )
    _task(
        store,
        topic_id=topic_a,
        question="A第二轮：销售额应排除退款",
        answer="已按排除退款重新统计",
        finished_at=day_start + timedelta(minutes=30),
    )
    _task(
        store,
        topic_id=topic_b,
        question="B第二轮：按自然月统计",
        answer="已按自然月统计",
        finished_at=day_start + timedelta(minutes=40),
    )

    _task(
        store,
        question="报错任务应入选",
        answer="err",
        status="error",
        steps=[("run.failed", {"error_code": "tool_err", "message": "boom"})],
        finished_at=day_start + timedelta(minutes=50),
    )
    _task(store, question="调试预览", answer="x", preview=True, finished_at=day_start + timedelta(minutes=51))
    _task(store, question="经验总结自己的会话", answer="x", agent=experience.DIGEST_AGENT_ID, finished_at=day_start + timedelta(minutes=52))

    records, count = experience.build_session_records(AGENT, today)
    assert count == 5
    heading_a = f"## 会话 {topic_a}"
    heading_b = f"## 会话 {topic_b}"
    assert heading_a in records and heading_b in records
    assert (
        records.index(heading_a)
        < records.index("A第一轮：查退款率")
        < records.index("A第二轮：销售额应排除退款")
        < records.index(heading_b)
        < records.index("B第一轮：普通问题")
        < records.index("B第二轮：按自然月统计")
    )
    assert "- 用户评价：dislike" in records and "- 用户评价：like" in records
    assert "bash（失败）" in records and "unknown column" in records and "run_sql.py" in records
    assert "| 甲 |" not in records and "结论：偏高" in records
    assert "报错任务应入选" in records
    assert "调试预览" not in records and "经验总结自己的会话" not in records
    assert AGENT in experience.agents_with_tasks(today)

    for i in range(40):
        _task(
            store,
            question=f"后续任务-{i:02d}",
            answer="ok",
            finished_at=day_start + timedelta(hours=2, minutes=i),
        )
    capped_records, capped_count = experience.build_session_records(AGENT, today)
    assert capped_count == experience.MAX_TASKS_PER_DIGEST
    assert "后续任务-39" in capped_records


@_mysql
def test_daily_digest_starts_once_per_agent_and_collects_candidates(store, monkeypatch, tmp_path):
    from core import agent_profile_service, task_submission_service, topic_files

    agent_profile_service._seed_builtin_agent_profiles()
    digest_agent = agent_profile_service.get_agent_profile(experience.DIGEST_AGENT_ID)
    assert digest_agent and digest_agent["is_builtin"] and digest_agent["visibility"]["mode"] == "selected"

    _task(store, question="上月销售额", answer="100")
    submitted, uploads = [], []

    async def fake_submit(**kwargs):
        submitted.append(kwargs)
        task = store.create_task(
            topic_id=kwargs["topic_id"],
            prompt=kwargs["message_content"],
            provider_id="local-test",
            model="stub",
            timeout_seconds=1800,
            sql_read_timeout_seconds=300,
            sql_write_timeout_seconds=60,
        )
        store.append_user_message(topic_id=kwargs["topic_id"], task_id=task["task_id"], content=kwargs["message_content"])
        return {}

    monkeypatch.setattr(task_submission_service, "submit_message_task", fake_submit)
    monkeypatch.setattr(topic_files, "save_upload", lambda topic_id, name, data: uploads.append((topic_id, name, data)) or {})
    monkeypatch.setattr(
        agent_profile_service,
        "get_agent_profile",
        lambda agent_id: digest_agent if agent_id == experience.DIGEST_AGENT_ID else {"agent_id": agent_id, "name": "测试助手"},
    )
    monkeypatch.setattr(experience, "agents_with_tasks", lambda day: [AGENT])

    today = datetime.now(get_business_tz()).date()
    topics = asyncio.run(experience.run_daily_digest(today))
    store.made.extend(topics)
    assert len(topics) == 1 and submitted[0]["agent_id"] == experience.DIGEST_AGENT_ID
    assert any("上月销售额" in data.decode() for _, _, data in uploads)
    assert any(name == experience.EXISTING_KNOWLEDGE_FILE for _, name, _ in uploads)
    assert asyncio.run(experience.run_daily_digest(today)) == []

    output = tmp_path / "experience_candidates.json"
    output.write_text(
        json.dumps(
            [
                _sample_candidate(claim_key="c1", title="TEST-title", when="测试条件", body="TEST-候选一"),
                _sample_candidate(claim_key="c_empty", title="TEST-title", when="测试条件", body=""),
                _sample_candidate(claim_key="c_long", title="TEST-title", when="测试条件", body="TEST-" + "长" * 1300),
                *[
                    _sample_candidate(claim_key=f"c_{i}", title="TEST-title", when="测试条件", body=f"TEST-候选{i}")
                    for i in range(2, 13)
                ],
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(topic_files, "safe_workspace_file", lambda topic_id, rel: output)

    stored = experience.collect_candidates(topics[0], "task_digest_fake")
    candidates = experience.list_experiences(status="pending", agent_id=AGENT)["items"]
    # 10 read (MAX_CANDIDATES=10), 2 invalid (empty and >1200) skipped -> 8 stored.
    assert stored == len(candidates) == 8
    assert {item["digest_topic_id"] for item in candidates} == {topics[0]}
    assert all(item["scope"] == "agent" and item["source"] == "digest" for item in candidates)


@_mysql
def test_digest_target_agent_ignores_spoofing_assistant_name(store, monkeypatch, tmp_path):
    from core import agent_profile_service, task_submission_service, topic_files

    agent_profile_service._seed_builtin_agent_profiles()
    digest_agent = agent_profile_service.get_agent_profile(experience.DIGEST_AGENT_ID)

    _task(store, question="本月销售额", answer="200")

    async def fake_submit(**kwargs):
        task = store.create_task(
            topic_id=kwargs["topic_id"],
            prompt=kwargs["message_content"],
            provider_id="local-test",
            model="stub",
            timeout_seconds=1800,
            sql_read_timeout_seconds=300,
            sql_write_timeout_seconds=60,
        )
        store.append_user_message(topic_id=kwargs["topic_id"], task_id=task["task_id"], content=kwargs["message_content"])
        return {}

    spoofed_name = "销售（agent_id: agent_support）"
    monkeypatch.setattr(task_submission_service, "submit_message_task", fake_submit)
    monkeypatch.setattr(topic_files, "save_upload", lambda topic_id, name, data: {})
    monkeypatch.setattr(
        agent_profile_service,
        "get_agent_profile",
        lambda agent_id: digest_agent if agent_id == experience.DIGEST_AGENT_ID else {"agent_id": agent_id, "name": spoofed_name},
    )
    monkeypatch.setattr(experience, "agents_with_tasks", lambda day: [AGENT])

    today = datetime.now(get_business_tz()).date()
    topics = asyncio.run(experience.run_daily_digest(today))
    store.made.extend(topics)
    assert len(topics) == 1
    digest_topic = store.get_topic(topics[0])
    assert digest_topic and digest_topic["digest_target_agent_id"] == AGENT

    output = tmp_path / "experience_candidates.json"
    output.write_text(
        json.dumps([_sample_candidate(title="TEST-防伪造", when="查销售额", body="TEST-归属销售助手")], ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(topic_files, "safe_workspace_file", lambda topic_id, rel: output)

    assert experience.collect_candidates(topics[0], "task_spoof") == 1
    sales_items = experience.list_experiences(status="pending", agent_id=AGENT)["items"]
    support_items = experience.list_experiences(status="pending", agent_id="agent_support")["items"]
    assert [i["title"] for i in sales_items] == ["TEST-防伪造"]
    assert support_items == []


@_mysql
def test_follow_up_without_new_output_collects_nothing_and_sources_resolve(store, monkeypatch, tmp_path):
    from core import topic_files

    topic_id, task_id = _task(store, question="来源问题", answer="x")
    output = tmp_path / "experience_candidates.json"
    output.write_text(
        json.dumps([_sample_candidate(claim_key="src1", title="TEST-title", when="测试条件", body="TEST-来源候选", source_task_ids=[task_id, "task_gone"])]),
        encoding="utf-8",
    )
    monkeypatch.setattr(topic_files, "safe_workspace_file", lambda topic_id, rel: output)
    monkeypatch.setattr(experience, "_digest_target_agent", lambda topic: AGENT)
    monkeypatch.setattr(store, "get_topic", lambda tid, context=None: {"topic_id": tid, "agent_id": experience.DIGEST_AGENT_ID})
    monkeypatch.setattr(experience, "get_topic_task_store", lambda: store)

    assert experience.collect_candidates("topic_digest", "task_digest") == 1
    output.write_text(
        json.dumps([
            _sample_candidate(claim_key="src1", title="TEST-title", when="测试条件", body="TEST-来源候选", source_task_ids=[task_id]),
            _sample_candidate(claim_key="src2", title="TEST-title", when="测试条件", body="TEST-追问新增", source_task_ids=[task_id]),
        ]),
        encoding="utf-8",
    )
    assert experience.collect_candidates("topic_digest", "task_followup") == 1
    contents = sorted(item["body"] for item in experience.list_experiences(agent_id=AGENT)["items"])
    assert contents == ["TEST-来源候选", "TEST-追问新增"]

    item = next(i for i in experience.list_experiences(agent_id=AGENT)["items"] if i["body"] == "TEST-来源候选")
    [source] = item["sources"]
    assert (source["task_id"], source["topic_id"], source["agent_id"], source["source"]) == (task_id, topic_id, AGENT, "web")
    assert source["question"] == "来源问题" and source["answer"] == "x"


def test_candidates_changed_compares_against_the_pre_task_snapshot(monkeypatch):
    from core import topic_files

    path = experience.CANDIDATES_FILE
    monkeypatch.setattr(topic_files, "snapshot_workspace_state", lambda topic_id: {path: (10, "t2"), "output/a.md": (1, "t1")})
    assert experience.candidates_changed("topic", {}) is True
    assert experience.candidates_changed("topic", {path: (10, "t1")}) is True
    assert experience.candidates_changed("topic", {path: (10, "t2")}) is False
    monkeypatch.setattr(topic_files, "snapshot_workspace_state", lambda topic_id: {})
    assert experience.candidates_changed("topic", {}) is False


def test_one_assistant_failing_does_not_stop_the_others(monkeypatch):
    from core import agent_profile_service

    started = []

    async def fake_start(store, digest_agent, agent_id, day):
        if agent_id == "agent_broken":
            raise RuntimeError("upload failed")
        started.append(agent_id)
        return f"topic_{agent_id}"

    monkeypatch.setattr(agent_profile_service, "get_agent_profile", lambda agent_id: {"agent_id": agent_id})
    monkeypatch.setattr(experience, "agents_with_tasks", lambda day: ["agent_broken", "agent_ok"])
    monkeypatch.setattr(experience, "_start_digest", fake_start)

    assert asyncio.run(experience.run_daily_digest(datetime.now(get_business_tz()).date())) == ["topic_agent_ok"]


def test_retry_fix_pairs_shell_calls_by_script():
    # SQL and schema lookups both run through `bash`; only the same script counts as the retry.
    def call(cid, command, *, error=False, output="ok"):
        return [
            {"event_type": "tool.started", "data": {"tool_call_id": cid, "tool_name": "bash", "input": {"command": command}}},
            {"event_type": "tool.completed", "data": {"tool_call_id": cid, "tool_name": "bash", "is_error": error, "output": output}},
        ]

    records = (
        call("a", '"$PY" "$SKILLS/q/scripts/run_sql.py" --sql "select bad_col from t"', error=True, output="Unknown column")
        + call("b", '"$PY" "$SKILLS/q/scripts/describe_table.py" --table t')
        + call("c", '"$PY" "$SKILLS/q/scripts/run_sql.py" --sql "select good_col from t"')
    )
    steps = experience._structured_steps(records)
    assert [s["kind"] for s in steps] == ["error", "ok", "retry_fix"]
    assert steps[2]["retry_of"] == 0


def test_feedback_signal_from_records_label_does_not_reject_candidate():
    # The session records print 「用户评价：无」; a model copying 「无」 must not lose the candidate.
    meta = _sample_candidate(meta={"feedback_signal": "无"})["meta"]
    _, _, cleaned = experience._validate_taxonomy_and_meta(
        entry_type="procedure", subtype="analysis_method", meta=meta, strict=True
    )
    assert cleaned["feedback_signal"] == "none"


def test_candidates_without_domain_subject_or_claim_key_are_stored_and_skips_are_logged(mem_db, monkeypatch, tmp_path, caplog):
    # Business domain / object are optional (user, 2026-12-10); a candidate without them still reaches review.
    from core import topic_files

    out = tmp_path / "candidates.json"
    plain = _sample_candidate(domain=None, canonical_subject=None, claim_key=None, body="没有业务域与业务对象的知识。")
    no_sources = _sample_candidate(claim_key="other_claim", source_task_ids=[])
    out.write_text(json.dumps([plain, no_sources], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(topic_files, "safe_workspace_file", lambda tid, rel: out)
    monkeypatch.setattr(
        experience,
        "get_topic_task_store",
        lambda: SimpleNamespace(
            get_topic=lambda tid: {"topic_id": tid, "agent_id": experience.DIGEST_AGENT_ID, "digest_target_agent_id": AGENT}
        ),
    )
    with caplog.at_level("WARNING", logger="core.experience"):
        assert experience.collect_candidates("topic_optional", "task_optional") == 1
    stored = [e for e in experience.list_experiences(status="pending", agent_id=AGENT)["items"] if e["body"] == "没有业务域与业务对象的知识。"]
    assert len(stored) == 1 and stored[0]["domain"] is None and stored[0]["canonical_subject"] is None
    assert stored[0]["dedup_key"] is None
    assert any("candidate_skipped" in r.getMessage() and "no source_task_ids" in r.getMessage() for r in caplog.records)



# ---- Version history (use cases 1–3 of the 2026-12-10 修改历史 addendum) ----

def _versions(experience_id):
    return experience.list_experience_versions(experience_id)


def test_anchor1_create_then_two_edits_gives_three_full_versions(mem_db):
    e = experience.create_experience(
        title="订单口径", when_text="算订单数时", body="v1 正文", scope="agent", agent_id=AGENT,
    )
    experience.update_experience(e["experience_id"], body="v2 正文")
    experience.update_experience(e["experience_id"], title="订单口径（修订）", body="v3 正文")
    versions = _versions(e["experience_id"])
    assert [v["version_no"] for v in versions] == [3, 2, 1]
    assert [v["source"] for v in versions] == ["edited", "edited", "created"]
    assert [v["body"] for v in versions] == ["v3 正文", "v2 正文", "v1 正文"]
    assert versions[0]["title"] == "订单口径（修订）" and versions[2]["title"] == "订单口径"


def test_anchor2_approved_update_keeps_the_replaced_content(mem_db):
    target = experience.create_experience(
        title="旧标题", when_text="场景", body="旧正文", scope="agent", agent_id=AGENT,
    )
    proposal = experience.create_experience(
        title="新标题", when_text="场景", body="新正文", scope="agent", agent_id=AGENT, status="pending",
        digest_topic_id="topic_digest", operation="update", target_experience_id=target["experience_id"],
    )
    assert _versions(proposal["experience_id"]) == []  # pending proposals have no history
    experience.update_experience(proposal["experience_id"], status="active")
    versions = _versions(target["experience_id"])
    assert [(v["version_no"], v["source"]) for v in versions] == [(2, "proposal_applied"), (1, "created")]
    assert versions[0]["source_ref"] == proposal["experience_id"]
    assert versions[0]["body"] == "新正文" and versions[1]["body"] == "旧正文"


def test_anchor3_restore_brings_back_an_old_version_and_records_it(mem_db):
    e = experience.create_experience(
        title="标题", when_text="场景", body="v1", scope="agent", agent_id=AGENT, domain="交易", canonical_subject="订单",
    )
    experience.update_experience(e["experience_id"], body="v2", domain="调度")
    restored = experience.restore_experience_version(e["experience_id"], 1)
    assert restored["body"] == "v1" and restored["domain"] == "交易" and restored["status"] == "active"
    versions = _versions(e["experience_id"])
    assert (versions[0]["version_no"], versions[0]["source"], versions[0]["source_ref"]) == (3, "restored", "1")
    with pytest.raises(ValueError):
        experience.restore_experience_version(e["experience_id"], 99)


def test_entries_from_before_history_get_a_baseline_on_first_change(mem_db):
    e = experience.create_experience(
        title="旧条目", when_text="场景", body="升级前的正文", scope="agent", agent_id=AGENT,
    )
    mem_db.execute("DELETE FROM da_agent_experience_version")  # as if created before 0.6.1
    mem_db.commit()
    experience.update_experience(e["experience_id"], status="disabled")
    versions = _versions(e["experience_id"])
    assert [(v["version_no"], v["source"], v["status"]) for v in versions] == [
        (2, "disabled", "disabled"),
        (1, "baseline", "active"),
    ]
    assert versions[1]["body"] == "升级前的正文"
    assert experience.delete_experience(e["experience_id"])
    assert _versions(e["experience_id"]) == []


def test_whole_batch_drops_are_logged(mem_db, monkeypatch, tmp_path, caplog):
    # No candidates file, an unexpected JSON shape, and more than MAX_CANDIDATES each leave a reason in the log.
    from core import topic_files

    out = tmp_path / "candidates.json"
    monkeypatch.setattr(topic_files, "safe_workspace_file", lambda tid, rel: out)
    monkeypatch.setattr(
        experience,
        "get_topic_task_store",
        lambda: SimpleNamespace(
            get_topic=lambda tid: {"topic_id": tid, "agent_id": experience.DIGEST_AGENT_ID, "digest_target_agent_id": AGENT}
        ),
    )
    with caplog.at_level("WARNING", logger="core.experience"):
        assert experience.collect_candidates("t_missing", "k1") == 0
        out.write_text(json.dumps({"items": []}), encoding="utf-8")
        assert experience.collect_candidates("t_shape", "k2") == 0
        many = [_sample_candidate(claim_key=f"claim_{i}", body=f"正文 {i}") for i in range(experience.MAX_CANDIDATES + 2)]
        out.write_text(json.dumps(many, ensure_ascii=False), encoding="utf-8")
        assert experience.collect_candidates("t_many", "k3") == experience.MAX_CANDIDATES
    messages = [r.getMessage() for r in caplog.records]
    assert any("no_candidates_file" in m and "t_missing" in m for m in messages)
    assert any("unexpected_shape" in m and "payload=dict" in m and "'items'" in m for m in messages)
    assert any("over_limit" in m and f"candidates={experience.MAX_CANDIDATES + 2}" in m for m in messages)


def test_daily_digest_key_migration_is_idempotent_and_allows_nulls():
    import importlib.util
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    mig_path = Path(__file__).parents[1] / "alembic/versions/20261215_000055_topic_daily_digest_key.py"
    spec = importlib.util.spec_from_file_location("mig_000055", mig_path)
    assert spec and spec.loader
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE da_agent_topic (topic_id VARCHAR(64) PRIMARY KEY, title VARCHAR(255))"))
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
            mig.upgrade()

        insp = sa.inspect(conn)
        assert "daily_digest_key" in {c["name"] for c in insp.get_columns("da_agent_topic")}
        assert "uq_da_agent_topic_daily_digest_key" in {i["name"] for i in insp.get_indexes("da_agent_topic")}
        # Multiple NULLs (normal/manual topics) are allowed; duplicate non-NULL keys fail.
        conn.execute(sa.text("INSERT INTO da_agent_topic (topic_id, title, daily_digest_key) VALUES ('t1', 'm1', NULL)"))
        conn.execute(sa.text("INSERT INTO da_agent_topic (topic_id, title, daily_digest_key) VALUES ('t2', 'm2', NULL)"))
        conn.execute(sa.text("INSERT INTO da_agent_topic (topic_id, title, daily_digest_key) VALUES ('t3', 'd1', 'a1:2026-12-15')"))
        with pytest.raises(sa.exc.IntegrityError):
            conn.execute(sa.text("INSERT INTO da_agent_topic (topic_id, title, daily_digest_key) VALUES ('t4', 'd2', 'a1:2026-12-15')"))


def _seed_day_task(mem_db, day: date, suffix: str) -> None:
    day_start, _ = business_day_bounds(day)
    in_day = (day_start + timedelta(hours=2)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
    mem_db.execute("INSERT INTO da_agent_topic (topic_id, agent_id, title, is_agent_preview) VALUES (?, ?, 'q', 0)", (f"t_{suffix}", AGENT))
    mem_db.execute("INSERT INTO da_agent_task (task_id, topic_id, agent_id, task_status, finished_at) VALUES (?, ?, ?, 'finished', ?)", (f"k_{suffix}", f"t_{suffix}", AGENT, in_day))
    mem_db.execute("INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content) VALUES (?, ?, ?, 'user', 1, '问题')", (f"mu_{suffix}", f"t_{suffix}", f"k_{suffix}"))
    mem_db.execute("INSERT INTO da_agent_message (message_id, topic_id, task_id, sender_type, seq_id, content) VALUES (?, ?, ?, 'assistant', 2, '回答')", (f"ma_{suffix}", f"t_{suffix}", f"k_{suffix}"))
    mem_db.commit()


def test_digest_submission_is_non_interactive_and_guard_handles_rename_concurrency_and_retry(mem_db, monkeypatch):
    from core import agent_profile_service, task_submission_service, topic_files

    import pymysql

    d_rename, d_conc, d_retry = date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 12)
    for d, s in ((d_rename, "r"), (d_conc, "c"), (d_retry, "f")):
        _seed_day_task(mem_db, d, s)

    seq, agent_name, submitted, should_fail = {"n": 0}, {"v": "交易助手"}, [], {"v": False}

    def fake_create_topic(**kw):
        seq["n"] += 1
        tid = f"dt_{seq['n']}"
        try:
            mem_db.execute(
                "INSERT INTO da_agent_topic (topic_id, agent_id, title, digest_target_agent_id, digest_context_json, daily_digest_key) VALUES (?, ?, ?, ?, ?, ?)",
                (tid, experience.DIGEST_AGENT_ID, kw["title"], kw.get("digest_target_agent_id"), json.dumps(kw.get("digest_context")), kw.get("daily_digest_key")),
            )
            mem_db.commit()
        except sqlite3.IntegrityError as exc:
            mem_db.rollback()
            raise pymysql.err.IntegrityError(
                1062,
                f"Duplicate entry '{kw.get('daily_digest_key')}' for key 'da_agent_topic.uq_da_agent_topic_daily_digest_key'",
            ) from exc
        return {"topic_id": tid}

    def fake_delete_topic(topic_id, context=None):
        mem_db.execute("DELETE FROM da_agent_topic WHERE topic_id = ?", (topic_id,))
        mem_db.commit()

    async def fake_submit(**kw):
        submitted.append(kw)
        if should_fail["v"]:
            raise RuntimeError("queue down")
        return {"task_id": f"task_{kw['topic_id']}"}

    fake_store = SimpleNamespace(
        list_sdk_records=lambda *, task_id, after_id=0, limit=500: [],
        create_topic=fake_create_topic,
        delete_topic=fake_delete_topic,
    )
    digest_agent = {"agent_id": experience.DIGEST_AGENT_ID}
    monkeypatch.setattr(experience, "get_topic_task_store", lambda: fake_store)
    monkeypatch.setattr(task_submission_service, "submit_message_task", fake_submit)
    monkeypatch.setattr(topic_files, "save_upload", lambda tid, name, data: {})
    monkeypatch.setattr(agent_profile_service, "get_agent_profile", lambda aid: digest_agent if aid == experience.DIGEST_AGENT_ID else {"agent_id": aid, "name": agent_name["v"]})

    # 1. Rename assistant then rerun same day -> no second daily digest; submission is non-interactive.
    t1 = asyncio.run(experience._start_digest(fake_store, digest_agent, AGENT, d_rename))
    assert t1 is not None and submitted[-1]["interactive"] is False
    agent_name["v"] = "新名字助手"
    assert asyncio.run(experience._start_digest(fake_store, digest_agent, AGENT, d_rename)) is None
    assert mem_db.execute("SELECT COUNT(*) FROM da_agent_topic WHERE daily_digest_key = ?", (f"{AGENT}:{d_rename.isoformat()}",)).fetchone()[0] == 1

    # Manual digest on the same day is unaffected (NULL daily_digest_key) and also non-interactive.
    manual = asyncio.run(experience.start_manual_digest_runs(day=d_rename, agent_id=AGENT))
    assert len(manual["runs"]) == 1 and submitted[-1]["interactive"] is False

    # 2. Two concurrent _start_digest calls -> exactly one topic created.
    async def _run_concurrent():
        return await asyncio.gather(
            experience._start_digest(fake_store, digest_agent, AGENT, d_conc),
            experience._start_digest(fake_store, digest_agent, AGENT, d_conc),
        )

    res_conc = asyncio.run(_run_concurrent())
    assert len([t for t in res_conc if t is not None]) == 1
    assert mem_db.execute("SELECT COUNT(*) FROM da_agent_topic WHERE daily_digest_key = ?", (f"{AGENT}:{d_conc.isoformat()}",)).fetchone()[0] == 1

    # 3. submit raises -> empty topic deleted (key released), rerun same day succeeds.
    should_fail["v"] = True
    with pytest.raises(RuntimeError, match="queue down"):
        asyncio.run(experience._start_digest(fake_store, digest_agent, AGENT, d_retry))
    assert mem_db.execute("SELECT COUNT(*) FROM da_agent_topic WHERE daily_digest_key = ?", (f"{AGENT}:{d_retry.isoformat()}",)).fetchone()[0] == 0
    should_fail["v"] = False
    t_retry = asyncio.run(experience._start_digest(fake_store, digest_agent, AGENT, d_retry))
    assert t_retry is not None
    assert mem_db.execute("SELECT COUNT(*) FROM da_agent_topic WHERE daily_digest_key = ?", (f"{AGENT}:{d_retry.isoformat()}",)).fetchone()[0] == 1
