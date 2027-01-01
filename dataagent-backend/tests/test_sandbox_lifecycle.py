"""Backend sandbox lifecycle tests: idle sweep, topic/preview delete, retries, and crash stop."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import uuid

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import sandbox_lifecycle as lifecycle
from core.sandbox_lease import SegmentLeaseHandler, docker_container_name


def test_cleanup_marked_leases_retries_on_daemon_failure_and_finalizes_on_success(monkeypatch):
    finalized = []
    class _Store:
        def finalize_deleted_lease(self, topic_id, capability, *, expected_creation_id=None):
            finalized.append((topic_id, capability, expected_creation_id))
            return True

    lease = {"topic_id": "t1", "capability": "terminal", "provider": "docker", "sandbox_id": None, "creation_id": "cid-1"}
    calls = []
    monkeypatch.setattr(lifecycle, "remove_docker_container", lambda name, cli="docker": (calls.append(name), False)[1])
    assert lifecycle.cleanup_marked_leases([lease], store=_Store()) == 0
    assert calls == [docker_container_name("cid-1")]
    assert finalized == []

    monkeypatch.setattr(lifecycle, "remove_docker_container", lambda name, cli="docker": (calls.append(name), True)[1])
    assert lifecycle.cleanup_marked_leases([lease], store=_Store()) == 1
    assert finalized == [("t1", "terminal", "cid-1")]


def test_sweep_docker_sandboxes_retries_deleting_and_sweeps_idle_only(monkeypatch):
    events = []
    class _Store:
        def list_deleting_leases(self, *, provider=None, limit=20):
            return [{"topic_id": "t-del", "capability": "terminal", "provider": "docker", "sandbox_id": "oda-sandbox-000000000000000000000001", "creation_id": "c1"}]
        def claim_idle_docker_leases(self, idle_seconds, *, limit=20):
            events.append(("claim_idle", idle_seconds))
            return [{"topic_id": "t-idle", "capability": "terminal", "provider": "docker", "sandbox_id": "oda-sandbox-000000000000000000000002", "creation_id": "c2"}]
        def finalize_deleted_lease(self, topic_id, capability, *, expected_creation_id=None):
            events.append(("finalize", topic_id))
            return True

    removed = []
    monkeypatch.setattr(lifecycle, "remove_docker_container", lambda name, cli="docker": (removed.append(name), True)[1])
    stats = lifecycle.sweep_docker_sandboxes(idle_seconds=900, store=_Store())
    assert stats == {"retried": 1, "swept": 1}
    assert removed == ["oda-sandbox-000000000000000000000001", "oda-sandbox-000000000000000000000002"]
    assert events == [("finalize", "t-del"), ("claim_idle", 900), ("finalize", "t-idle")]


@pytest.mark.asyncio
async def test_unsettled_exit_stops_leftover_processes_or_marks_unverified():
    released = []
    class _Store:
        def claim_lease(self, *a, **kw):
            return {"action": "reconnect", "creation_id": "c1", "sandbox_id": "oda-sandbox-0123456789abcdef01234567", "provider": "docker", "unverified_run_id": None}
        def release_lease(self, topic_id, capability, *, run_id, mark_stop_unverified=False):
            released.append((run_id, mark_stop_unverified))
            return True

    # 1) Verified stop clears mark_stop_unverified.
    h_ok = SegmentLeaseHandler(
        topic_id="t1", run_id="r-crash-1", store=_Store(),
        on_verify_stop=lambda sbx, run: _async_val(True),
    )
    await h_ok.request({"request_id": "req1"}, remaining_seconds=5)
    await h_ok.release(cell_settled=False)
    assert released[-1] == ("r-crash-1", False)

    # 2) Failed stop verification marks unverified_run_id.
    h_fail = SegmentLeaseHandler(
        topic_id="t1", run_id="r-crash-2", store=_Store(),
        on_verify_stop=lambda sbx, run: _async_val(False),
    )
    await h_fail.request({"request_id": "req2"}, remaining_seconds=5)
    await h_fail.release(cell_settled=False)
    assert released[-1] == ("r-crash-2", True)


async def _async_val(v):
    return v


def test_agent_draft_delete_marks_preview_leases_deleting_and_cleans_up(monkeypatch):
    from unittest.mock import MagicMock
    from core import agent_draft_service as drafts
    import core.sandbox_lease as lease_mod
    import core.topic_workspace as ws_mod

    store = drafts.AgentDraftStore()
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    # SELECT COUNT(*) -> 0 regular topics; SELECT preview topics -> 1 preview topic
    cur.fetchone.return_value = {"total": 0}
    cur.fetchall.return_value = [{"topic_id": "preview_t1", "current_task_status": "finished"}]
    monkeypatch.setattr(store, "_connect", lambda: conn)
    monkeypatch.setattr(store, "ensure", lambda _: None)
    monkeypatch.setattr(store, "_read", lambda *a, **kw: {"draft_json": '{"name":"tmp","is_builtin":false,"is_default":false}'})
    marked_calls = []
    cleaned_calls = []
    class _FakeLeaseStore:
        def mark_topic_leases_deleting(self, cursor, topic_ids):
            marked_calls.append(list(topic_ids))
            return [{"topic_id": tid, "capability": "terminal", "provider": "docker", "sandbox_id": "oda-sandbox-000000000000000000000009", "creation_id": "cp1"} for tid in topic_ids]
    monkeypatch.setattr(lease_mod, "get_sandbox_lease_store", lambda: _FakeLeaseStore())
    monkeypatch.setattr(lifecycle, "cleanup_marked_leases", lambda leases: cleaned_calls.append(leases))
    monkeypatch.setattr(ws_mod, "delete_topic_workspace", lambda tid: True)

    assert store.delete("agent_tmp") is True
    assert marked_calls == [["preview_t1"]]
    assert len(cleaned_calls) == 1 and cleaned_calls[0][0]["topic_id"] == "preview_t1"


@pytest.mark.skipif(not os.environ.get("DATAAGENT_SANDBOX_TEST_IMAGE"), reason="Set DATAAGENT_SANDBOX_TEST_IMAGE to run real Docker stop check")
def test_backend_docker_stop_kills_leftover_run_group_and_keeps_container():
    image = os.environ["DATAAGENT_SANDBOX_TEST_IMAGE"]
    name = f"oda-sandbox-{uuid.uuid4().hex[:24]}"
    run_id = f"run-{uuid.uuid4().hex[:8]}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "--network=none", image, "sleep", "infinity"], check=True)
    try:
        bg = subprocess.Popen([
            "docker", "exec", "-e", f"ODA_RUN_ID={run_id}", name,
            "setsid", "--wait", "bash", "-c", "sleep 600 & sleep 600 & wait",
        ])
        import time
        time.sleep(0.5)
        assert lifecycle.stop_docker_process_group_sync(name, key="ODA_RUN_ID", value=run_id) is True
        bg.wait(timeout=5)
        # Container must still be running and healthy for reuse!
        running = subprocess.check_output(["docker", "inspect", "--format", "{{.State.Running}}", name], text=True).strip()
        assert running == "true"
        assert lifecycle.remove_docker_container(name) is True
        # Idempotent remove of already-absent container returns True.
        assert lifecycle.remove_docker_container(name) is True
    finally:
        subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
