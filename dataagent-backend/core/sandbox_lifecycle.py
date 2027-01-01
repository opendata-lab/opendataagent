"""Backend Docker sandbox lifecycle: process-group stop, idle sweep, and delete cleanup."""
from __future__ import annotations

import asyncio
import logging
import subprocess
from typing import Any

from config import get_settings
from core.sandbox_lease import SandboxLeaseStore, docker_container_name, get_sandbox_lease_store

logger = logging.getLogger(__name__)

STOP_PGROUP_SCRIPT = r"""
import os, pathlib, signal, sys, time
key, val = sys.argv[1], sys.argv[2]
expected = int(sys.argv[3]) if len(sys.argv) > 3 else 0
needle = f"{key}={val}".encode()
me = os.getpid()
def scan():
    pids, pgids = set(), set()
    for e in pathlib.Path("/proc").iterdir():
        if not e.name.isdigit(): continue
        pid = int(e.name)
        if pid <= 1 or pid == me: continue
        try:
            rest = (e / "stat").read_text().rsplit(")", 1)[1].split()
            if rest[0] == "Z": continue
            pgid = int(rest[2])
            env = (e / "environ").read_bytes().split(b"\0")
        except OSError: continue
        if needle in env:
            pids.add(pid)
            if pgid > 1: pgids.add(pgid)
    if expected > 1 and expected in pgids:
        for e in pathlib.Path("/proc").iterdir():
            if not e.name.isdigit(): continue
            pid = int(e.name)
            if pid <= 1 or pid == me: continue
            try:
                rest = (e / "stat").read_text().rsplit(")", 1)[1].split()
                if rest[0] != "Z" and int(rest[2]) == expected: pids.add(pid)
            except OSError: continue
    return pids, pgids
pids, pgids = scan()
if not pids: print("STOPPED"); sys.exit(0)
for sig in (signal.SIGTERM, signal.SIGKILL):
    for pg in pgids:
        try: os.killpg(pg, sig)
        except OSError: pass
    for pid in pids:
        try: os.kill(pid, sig)
        except OSError: pass
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        pids, pgids = scan()
        if not pids: print("STOPPED"); sys.exit(0)
        time.sleep(0.05)
print("ALIVE:" + ",".join(map(str, sorted(pids))), file=sys.stderr)
sys.exit(2)
"""


def remove_docker_container(container_name: str, *, cli: str = "docker") -> bool:
    """Remove a Docker container by name and verify it is absent. Returns False on daemon error."""
    try:
        rm = subprocess.run([cli, "rm", "-f", container_name], capture_output=True, text=True, timeout=15)
        if rm.returncode == 0:
            return True
        ps = subprocess.run([cli, "ps", "-aq", "--filter", f"name=^/{container_name}$"], capture_output=True, text=True, timeout=15)
        return ps.returncode == 0 and not ps.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False


async def remove_docker_container_async(container_name: str, *, cli: str = "docker") -> bool:
    return await asyncio.to_thread(remove_docker_container, container_name, cli=cli)


def stop_docker_process_group_sync(
    container_name: str, *, key: str = "ODA_RUN_ID", value: str, pgid: int = 0, cli: str = "docker"
) -> bool:
    """Stop and verify no surviving processes for a run/op inside a Docker container."""
    try:
        proc = subprocess.run(
            [cli, "exec", container_name, "python", "-c", STOP_PGROUP_SCRIPT, key, value, str(pgid)],
            capture_output=True, text=True, timeout=10,
        )
        if proc.returncode == 0:
            return True
        err = (proc.stderr or "").lower()
        return "no such container" in err or "no such object" in err or "is not running" in err
    except (OSError, subprocess.SubprocessError):
        return False


async def stop_docker_process_group(
    container_name: str, *, key: str = "ODA_RUN_ID", value: str, pgid: int = 0, cli: str = "docker"
) -> bool:
    return await asyncio.to_thread(stop_docker_process_group_sync, container_name, key=key, value=value, pgid=pgid, cli=cli)


def cleanup_marked_leases(
    leases: list[dict[str, Any]], *, store: SandboxLeaseStore | None = None, cli: str = "docker"
) -> int:
    lease_store = store or get_sandbox_lease_store()
    cleaned = 0
    for lease in leases:
        if lease.get("provider", "docker") != "docker":
            continue
        name = str(lease.get("sandbox_id") or "") or docker_container_name(str(lease.get("creation_id") or ""))
        if not remove_docker_container(name, cli=cli):
            logger.warning("sandbox.cleanup_retry_pending topic_id=%s container=%s", lease.get("topic_id"), name)
            continue
        if lease_store.finalize_deleted_lease(
            str(lease["topic_id"]), str(lease.get("capability") or "terminal"),
            expected_creation_id=str(lease.get("creation_id") or ""),
        ):
            cleaned += 1
    return cleaned


def sweep_docker_sandboxes(
    *, idle_seconds: int | None = None, store: SandboxLeaseStore | None = None, cli: str = "docker", limit: int = 20
) -> dict[str, int]:
    lease_store = store or get_sandbox_lease_store()
    ttl = int(idle_seconds if idle_seconds is not None else getattr(get_settings(), "dataagent_sandbox_docker_idle_seconds", 900))
    retried = cleanup_marked_leases(lease_store.list_deleting_leases(provider="docker", limit=limit), store=lease_store, cli=cli)
    idle_rows = lease_store.claim_idle_docker_leases(ttl, limit=limit)
    swept = cleanup_marked_leases(idle_rows, store=lease_store, cli=cli)
    return {"retried": retried, "swept": swept}
