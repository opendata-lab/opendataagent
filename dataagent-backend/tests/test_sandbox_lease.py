"""MySQL integration tests for da_topic_sandbox_lease (E4.1-E4.3, E5.2, E5.3)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import sys
import uuid

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.db import connect_mysql
from core.sandbox_lease import (
    SandboxLeaseBusyError,
    SandboxLeaseDeletedError,
    SandboxLeaseStore,
    docker_container_name,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("DATAAGENT_TEST_MYSQL") != "1",
    reason="Set DATAAGENT_TEST_MYSQL=1 with an isolated MySQL schema to run lease DB tests",
)


def _seed_topic(topic_id: str) -> None:
    conn = connect_mysql()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO da_agent_topic (topic_id, title, source, agent_id)
                VALUES (%s, 'lease-test', 'web', 'agent_default')
                """,
                (topic_id,),
            )
        conn.commit()
    finally:
        conn.close()


def _cleanup_topic(topic_id: str) -> None:
    conn = connect_mysql()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM da_topic_sandbox_lease WHERE topic_id = %s", (topic_id,))
            cur.execute("DELETE FROM da_agent_topic WHERE topic_id = %s", (topic_id,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def topic_id():
    tid = f"topic_lease_{uuid.uuid4().hex[:12]}"
    _seed_topic(tid)
    try:
        yield tid
    finally:
        _cleanup_topic(tid)


def test_two_connections_compete_for_first_claim_and_share_one_sandbox_id(topic_id):
    store = SandboxLeaseStore()
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)

    def attempt(run_id: str):
        try:
            return ("won", run_id, store.claim_lease(topic_id, run_id=run_id, lease_ttl_seconds=60, now=t0))
        except SandboxLeaseBusyError:
            return ("busy", run_id, None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ["run-a", "run-b"]))

    winners = [r for r in results if r[0] == "won"]
    losers = [r for r in results if r[0] == "busy"]
    assert len(winners) == 1 and len(losers) == 1
    winner_run = winners[0][1]
    loser_run = losers[0][1]
    grant = winners[0][2]
    assert grant["action"] == "create" and grant["sandbox_id"] is None

    sbx_id = docker_container_name(grant["creation_id"])
    assert store.confirm_sandbox_id(
        topic_id, run_id=winner_run, creation_id=grant["creation_id"], sandbox_id=sbx_id, now=t0
    )["confirmed"] is True
    assert store.release_lease(topic_id, run_id=winner_run, now=t0 + timedelta(seconds=2)) is True

    second = store.claim_lease(topic_id, run_id=loser_run, lease_ttl_seconds=60, now=t0 + timedelta(seconds=3))
    assert second["action"] == "reconnect"
    assert second["sandbox_id"] == sbx_id
    assert second["creation_id"] == grant["creation_id"]


def test_expired_takeover_blocks_stale_owner_from_renew_confirm_or_release(topic_id):
    store = SandboxLeaseStore()
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
    g1 = store.claim_lease(topic_id, run_id="run-old", lease_ttl_seconds=30, now=t0)
    sbx_id = docker_container_name(g1["creation_id"])
    assert store.confirm_sandbox_id(
        topic_id, run_id="run-old", creation_id=g1["creation_id"], sandbox_id=sbx_id, now=t0
    )["confirmed"] is True

    t_expired = t0 + timedelta(seconds=45)
    g2 = store.claim_lease(topic_id, run_id="run-new", lease_ttl_seconds=60, now=t_expired)
    assert g2["action"] == "reconnect"
    assert g2["sandbox_id"] == sbx_id
    assert g2["previous_owner_run_id"] == "run-old"
    assert g2["unverified_run_id"] == "run-old"

    assert store.verify_owner(topic_id, run_id="run-old", now=t_expired) is False
    assert store.verify_owner(topic_id, run_id="run-new", now=t_expired) is True
    assert store.renew_lease(topic_id, run_id="run-old", now=t_expired) is False
    assert store.release_lease(topic_id, run_id="run-old", now=t_expired) is False
    stale_confirm = store.confirm_sandbox_id(
        topic_id, run_id="run-old", creation_id=g1["creation_id"], sandbox_id="oda-sandbox-000000000000000000000000", now=t_expired
    )
    assert stale_confirm["confirmed"] is False
    assert stale_confirm["reason"] == "owner_mismatch"
    assert store.clear_unverified_stop(topic_id, run_id="run-new", now=t_expired) is True
    assert store.get_lease(topic_id)["unverified_run_id"] is None


def test_lost_create_response_reuses_creation_id_and_recreate_rotates_once(topic_id):
    store = SandboxLeaseStore()
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
    g1 = store.claim_lease(topic_id, run_id="run-lost", lease_ttl_seconds=10, now=t0)
    # run-lost crashes without confirming sandbox_id; after expiry run-recover gets same creation_id.
    t1 = t0 + timedelta(seconds=20)
    g2 = store.claim_lease(topic_id, run_id="run-recover", lease_ttl_seconds=60, now=t1)
    assert g2["action"] == "create"
    assert g2["creation_id"] == g1["creation_id"]

    sbx1 = docker_container_name(g2["creation_id"])
    assert store.confirm_sandbox_id(
        topic_id, run_id="run-recover", creation_id=g2["creation_id"], sandbox_id=sbx1, now=t1
    )["confirmed"] is True
    assert store.release_lease(topic_id, run_id="run-recover", now=t1) is True

    # Confirmed gone externally -> recreate rotates creation_id.
    g3 = store.claim_lease(
        topic_id, run_id="run-rebuild", recreate=True, expected_sandbox_id=sbx1, lease_ttl_seconds=60, now=t1 + timedelta(seconds=5)
    )
    assert g3["action"] == "create" and g3["creation_id"] != g1["creation_id"]
    sbx2 = docker_container_name(g3["creation_id"])
    assert store.confirm_sandbox_id(
        topic_id, run_id="run-rebuild", creation_id=g3["creation_id"], sandbox_id=sbx2, now=t1 + timedelta(seconds=6)
    )["confirmed"] is True
    assert store.release_lease(topic_id, run_id="run-rebuild", now=t1 + timedelta(seconds=7)) is True

    # Stale recreate request referencing old sbx1 reconnects to sbx2 instead of recreating again.
    g4 = store.claim_lease(
        topic_id, run_id="run-stale", recreate=True, expected_sandbox_id=sbx1, lease_ttl_seconds=60, now=t1 + timedelta(seconds=8)
    )
    assert g4["action"] == "reconnect" and g4["sandbox_id"] == sbx2


def test_delete_mark_rejects_late_confirm_and_retains_cleanup_record(topic_id):
    store = SandboxLeaseStore()
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
    grant = store.claim_lease(topic_id, run_id="run-creating", lease_ttl_seconds=60, now=t0)

    conn = connect_mysql()
    try:
        with conn.cursor() as cur:
            marked = store.mark_topic_leases_deleting(cur, [topic_id])
            cur.execute("DELETE FROM da_agent_topic WHERE topic_id = %s", (topic_id,))
        conn.commit()
    finally:
        conn.close()
    assert len(marked) == 1 and marked[0]["status"] == "deleting"

    # Late confirm is rejected and handed back for cleanup, and saved on the deleting row.
    late_id = docker_container_name(grant["creation_id"])
    res = store.confirm_sandbox_id(
        topic_id, run_id="run-creating", creation_id=grant["creation_id"], sandbox_id=late_id, now=t0 + timedelta(seconds=1)
    )
    assert res["confirmed"] is False and res["reason"] == "deleting"
    assert res["cleanup_sandbox_id"] == late_id
    row = store.get_lease(topic_id)
    assert row["status"] == "deleting" and row["sandbox_id"] == late_id

    # Cannot finalize while active owner hasn't released or expired.
    assert store.finalize_deleted_lease(topic_id, now=t0 + timedelta(seconds=5)) is False
    assert store.release_lease(topic_id, run_id="run-creating", now=t0 + timedelta(seconds=6)) is True
    assert store.finalize_deleted_lease(topic_id, now=t0 + timedelta(seconds=7)) is True
    assert store.get_lease(topic_id) is None


def test_idle_docker_claim_only_picks_expired_idle_rows(topic_id):
    store = SandboxLeaseStore()
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
    grant = store.claim_lease(topic_id, run_id="run-1", lease_ttl_seconds=60, now=t0)
    sbx_id = docker_container_name(grant["creation_id"])
    store.confirm_sandbox_id(topic_id, run_id="run-1", creation_id=grant["creation_id"], sandbox_id=sbx_id, now=t0)

    # Active lease is never claimed even if last_used_at is old.
    assert store.claim_idle_docker_leases(10, now=t0 + timedelta(seconds=100)) == []

    store.release_lease(topic_id, run_id="run-1", now=t0 + timedelta(seconds=5))
    # Idle but younger than idle_seconds.
    assert store.claim_idle_docker_leases(900, now=t0 + timedelta(seconds=100)) == []
    # Idle past threshold -> claimed and marked sweeping (busy until finalized).
    claimed = store.claim_idle_docker_leases(900, now=t0 + timedelta(seconds=950))
    assert [r["topic_id"] for r in claimed] == [topic_id]
    assert claimed[0]["sandbox_id"] == sbx_id
    with pytest.raises(SandboxLeaseBusyError):
        store.claim_lease(topic_id, run_id="run-2", now=t0 + timedelta(seconds=951))
    assert store.finalize_deleted_lease(topic_id, now=t0 + timedelta(seconds=952)) is True
    # After sweep completes, a new turn cleanly gets a fresh creation_id.
    fresh = store.claim_lease(topic_id, run_id="run-2", now=t0 + timedelta(seconds=953))
    assert fresh["action"] == "create" and fresh["creation_id"] != grant["creation_id"]
