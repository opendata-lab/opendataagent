"""Per-topic sandbox lease coordination backed by MySQL (da_topic_sandbox_lease)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib
from typing import Any
import uuid

from core.db import connect_mysql

TERMINAL_CAPABILITY = "terminal"


class SandboxLeaseError(RuntimeError):
    """Base error for sandbox lease operations."""


class SandboxLeaseDeletedError(SandboxLeaseError):
    """Topic was deleted or its sandbox lease is marked for deletion."""


class SandboxLeaseBusyError(SandboxLeaseError):
    """Another active execution segment currently holds the sandbox lease."""


def docker_container_name(creation_id: str) -> str:
    """Deterministic Docker container name derived from a lease creation UUID."""
    return "oda-sandbox-" + hashlib.sha256(str(creation_id).encode("utf-8")).hexdigest()[:24]


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    return now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)


def _is_active_owner(row: dict[str, Any], now: datetime) -> bool:
    expires = row.get("lease_expires_at")
    return bool(row.get("owner_run_id")) and expires is not None and expires > now


class SandboxLeaseStore:
    def _connect(self):
        return connect_mysql()

    def get_lease(self, topic_id: str, capability: str = TERMINAL_CAPABILITY) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM da_topic_sandbox_lease WHERE topic_id = %s AND capability = %s", (topic_id, capability))
                return cur.fetchone()
        finally:
            conn.close()

    def claim_lease(
        self, topic_id: str, capability: str = TERMINAL_CAPABILITY, *, run_id: str,
        provider: str = "docker", lease_ttl_seconds: int = 60, recreate: bool = False,
        expected_sandbox_id: str | None = None, now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = _utc_now(now)
        expires = ts + timedelta(seconds=max(1, int(lease_ttl_seconds)))
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT topic_id FROM da_agent_topic WHERE topic_id = %s FOR UPDATE", (topic_id,))
                if not cur.fetchone():
                    raise SandboxLeaseDeletedError("SANDBOX_TOPIC_DELETED: topic no longer exists")
                cur.execute("SELECT * FROM da_topic_sandbox_lease WHERE topic_id = %s AND capability = %s FOR UPDATE", (topic_id, capability))
                row = cur.fetchone()
                if row is None:
                    creation_id = uuid.uuid4().hex
                    cur.execute(
                        "INSERT INTO da_topic_sandbox_lease (topic_id, capability, provider, sandbox_id, creation_id, "
                        "owner_run_id, unverified_run_id, lease_expires_at, last_used_at, status, updated_at) "
                        "VALUES (%s, %s, %s, NULL, %s, %s, NULL, %s, %s, 'creating', %s)",
                        (topic_id, capability, provider, creation_id, run_id, expires, ts, ts),
                    )
                    conn.commit()
                    return {"action": "create", "creation_id": creation_id, "sandbox_id": None, "provider": provider, "previous_owner_run_id": None, "unverified_run_id": None}
                if row["status"] == "deleting":
                    raise SandboxLeaseDeletedError("SANDBOX_LEASE_DELETING: sandbox lease is being deleted")
                if row["status"] == "sweeping":
                    raise SandboxLeaseBusyError("Sandbox lease is being swept after idle timeout")

                previous_owner = None
                unverified = row.get("unverified_run_id")
                if row.get("owner_run_id") and row["owner_run_id"] != run_id:
                    if _is_active_owner(row, ts):
                        raise SandboxLeaseBusyError(f"Sandbox lease busy (owner={row['owner_run_id']})")
                    previous_owner = unverified = row["owner_run_id"]

                if recreate and (row.get("sandbox_id") == expected_sandbox_id or not row.get("sandbox_id")):
                    creation_id = uuid.uuid4().hex
                    cur.execute(
                        "UPDATE da_topic_sandbox_lease SET sandbox_id = NULL, creation_id = %s, owner_run_id = %s, "
                        "unverified_run_id = NULL, lease_expires_at = %s, last_used_at = %s, status = 'creating', updated_at = %s "
                        "WHERE topic_id = %s AND capability = %s",
                        (creation_id, run_id, expires, ts, ts, topic_id, capability),
                    )
                    conn.commit()
                    return {"action": "create", "creation_id": creation_id, "sandbox_id": None, "provider": row["provider"], "previous_owner_run_id": previous_owner, "unverified_run_id": None}

                action = "reconnect" if row.get("sandbox_id") else "create"
                next_status = "active" if row.get("sandbox_id") else "creating"
                cur.execute(
                    "UPDATE da_topic_sandbox_lease SET owner_run_id = %s, unverified_run_id = %s, lease_expires_at = %s, "
                    "last_used_at = %s, status = %s, updated_at = %s WHERE topic_id = %s AND capability = %s",
                    (run_id, unverified, expires, ts, next_status, ts, topic_id, capability),
                )
                conn.commit()
                return {"action": action, "creation_id": row["creation_id"], "sandbox_id": row.get("sandbox_id"), "provider": row["provider"], "previous_owner_run_id": previous_owner, "unverified_run_id": unverified}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def clear_unverified_stop(self, topic_id: str, capability: str = TERMINAL_CAPABILITY, *, run_id: str, now: datetime | None = None) -> bool:
        ts = _utc_now(now)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE da_topic_sandbox_lease SET unverified_run_id = NULL, updated_at = %s WHERE topic_id = %s AND capability = %s AND owner_run_id = %s", (ts, topic_id, capability, run_id))
                changed = cur.rowcount > 0
            conn.commit()
            return changed
        finally:
            conn.close()

    def confirm_sandbox_id(
        self, topic_id: str, capability: str = TERMINAL_CAPABILITY, *, run_id: str,
        creation_id: str, sandbox_id: str, now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = _utc_now(now)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT topic_id FROM da_agent_topic WHERE topic_id = %s FOR UPDATE", (topic_id,))
                topic_exists = bool(cur.fetchone())
                cur.execute("SELECT * FROM da_topic_sandbox_lease WHERE topic_id = %s AND capability = %s FOR UPDATE", (topic_id, capability))
                row = cur.fetchone()
                if row is None or row["status"] == "deleting" or not topic_exists:
                    provider = row["provider"] if row else "docker"
                    if row is not None and (row["status"] == "deleting" or not topic_exists):
                        cur.execute(
                            "UPDATE da_topic_sandbox_lease SET sandbox_id = COALESCE(sandbox_id, %s), status = 'deleting', updated_at = %s "
                            "WHERE topic_id = %s AND capability = %s",
                            (sandbox_id, ts, topic_id, capability),
                        )
                    conn.commit()
                    return {"confirmed": False, "reason": "deleting", "cleanup_sandbox_id": sandbox_id, "provider": provider}
                if row.get("owner_run_id") != run_id or row.get("creation_id") != creation_id or not _is_active_owner(row, ts):
                    conn.commit()
                    return {"confirmed": False, "reason": "owner_mismatch", "cleanup_sandbox_id": sandbox_id if sandbox_id != row.get("sandbox_id") else None, "provider": row["provider"]}
                cur.execute("UPDATE da_topic_sandbox_lease SET sandbox_id = %s, status = 'active', last_used_at = %s, updated_at = %s WHERE topic_id = %s AND capability = %s", (sandbox_id, ts, ts, topic_id, capability))
            conn.commit()
            return {"confirmed": True, "sandbox_id": sandbox_id, "provider": row["provider"]}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def renew_lease(self, topic_id: str, capability: str = TERMINAL_CAPABILITY, *, run_id: str, lease_ttl_seconds: int = 60, now: datetime | None = None) -> bool:
        ts = _utc_now(now)
        expires = ts + timedelta(seconds=max(1, int(lease_ttl_seconds)))
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE da_topic_sandbox_lease SET lease_expires_at = %s, last_used_at = %s, updated_at = %s "
                    "WHERE topic_id = %s AND capability = %s AND owner_run_id = %s AND status IN ('creating', 'active') "
                    "AND (lease_expires_at IS NULL OR lease_expires_at > %s)",
                    (expires, ts, ts, topic_id, capability, run_id, ts),
                )
                renewed = cur.rowcount > 0
            conn.commit()
            return renewed
        finally:
            conn.close()

    def verify_owner(self, topic_id: str, capability: str = TERMINAL_CAPABILITY, *, run_id: str, now: datetime | None = None) -> bool:
        ts = _utc_now(now)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT l.owner_run_id, l.lease_expires_at, l.status FROM da_topic_sandbox_lease l "
                    "INNER JOIN da_agent_topic t ON t.topic_id = l.topic_id WHERE l.topic_id = %s AND l.capability = %s",
                    (topic_id, capability),
                )
                row = cur.fetchone()
                return bool(row and row["status"] in ("creating", "active") and row.get("owner_run_id") == run_id and _is_active_owner(row, ts))
        finally:
            conn.close()

    def release_lease(self, topic_id: str, capability: str = TERMINAL_CAPABILITY, *, run_id: str, mark_stop_unverified: bool = False, now: datetime | None = None) -> bool:
        ts = _utc_now(now)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM da_topic_sandbox_lease WHERE topic_id = %s AND capability = %s FOR UPDATE", (topic_id, capability))
                row = cur.fetchone()
                if row is None or row.get("owner_run_id") != run_id:
                    conn.commit()
                    return False
                next_unverified = run_id if mark_stop_unverified else row.get("unverified_run_id")
                next_status = "deleting" if row["status"] == "deleting" else ("idle" if row.get("sandbox_id") else "creating")
                cur.execute(
                    "UPDATE da_topic_sandbox_lease SET owner_run_id = NULL, lease_expires_at = NULL, unverified_run_id = %s, "
                    "last_used_at = %s, status = %s, updated_at = %s WHERE topic_id = %s AND capability = %s",
                    (next_unverified, ts, next_status, ts, topic_id, capability),
                )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def mark_topic_leases_deleting(self, cur: Any, topic_ids: list[str]) -> list[dict[str, Any]]:
        clean_ids = [str(tid).strip() for tid in topic_ids if str(tid or "").strip()]
        if not clean_ids:
            return []
        placeholders = ", ".join(["%s"] * len(clean_ids))
        cur.execute(f"SELECT * FROM da_topic_sandbox_lease WHERE topic_id IN ({placeholders}) FOR UPDATE", tuple(clean_ids))
        rows = list(cur.fetchall() or [])
        if rows:
            cur.execute(f"UPDATE da_topic_sandbox_lease SET status = 'deleting', updated_at = CURRENT_TIMESTAMP(6) WHERE topic_id IN ({placeholders})", tuple(clean_ids))
            for row in rows:
                row["status"] = "deleting"
        return rows

    def claim_idle_docker_leases(self, idle_seconds: int, *, limit: int = 20, now: datetime | None = None) -> list[dict[str, Any]]:
        ts = _utc_now(now)
        cutoff = ts - timedelta(seconds=max(1, int(idle_seconds)))
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM da_topic_sandbox_lease WHERE provider = 'docker' AND status = 'idle' "
                    "AND owner_run_id IS NULL AND sandbox_id IS NOT NULL AND last_used_at <= %s "
                    "ORDER BY last_used_at ASC LIMIT %s FOR UPDATE SKIP LOCKED",
                    (cutoff, max(1, int(limit))),
                )
                rows = list(cur.fetchall() or [])
                for row in rows:
                    cur.execute("UPDATE da_topic_sandbox_lease SET status = 'sweeping', updated_at = %s WHERE topic_id = %s AND capability = %s", (ts, row["topic_id"], row["capability"]))
                    row["status"] = "sweeping"
            conn.commit()
            return rows
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def list_deleting_leases(self, *, provider: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                where = "status IN ('deleting', 'sweeping')" + (" AND provider = %s" if provider else "")
                params = (provider, max(1, int(limit))) if provider else (max(1, int(limit)),)
                cur.execute(f"SELECT * FROM da_topic_sandbox_lease WHERE {where} ORDER BY updated_at ASC LIMIT %s", params)
                return list(cur.fetchall() or [])
        finally:
            conn.close()

    def finalize_deleted_lease(self, topic_id: str, capability: str = TERMINAL_CAPABILITY, *, expected_creation_id: str | None = None, now: datetime | None = None) -> bool:
        ts = _utc_now(now)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM da_topic_sandbox_lease WHERE topic_id = %s AND capability = %s FOR UPDATE", (topic_id, capability))
                row = cur.fetchone()
                if row is None or row["status"] not in ("deleting", "sweeping"):
                    conn.commit()
                    return False
                if (expected_creation_id and row["creation_id"] != expected_creation_id) or _is_active_owner(row, ts):
                    conn.commit()
                    return False
                cur.execute("DELETE FROM da_topic_sandbox_lease WHERE topic_id = %s AND capability = %s", (topic_id, capability))
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


_lease_store = SandboxLeaseStore()


def get_sandbox_lease_store() -> SandboxLeaseStore:
    return _lease_store
