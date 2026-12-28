"""Transactional session boundaries, mixed into the topic/task store.

Settled SDK segments can provide context for the next run.
"""
from __future__ import annotations

import json
from typing import Any


class SessionCheckpointStore:
    def get_session_checkpoint(self, topic_id: str) -> dict[str, Any] | None:
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM da_agent_session_checkpoint WHERE topic_id=%s", (topic_id,))
                row = cur.fetchone()
                if not row:
                    return None
                return {"task_id": row["task_id"], "version": int(row["version"]),
                        "header": json.loads(row["header_json"]), "entries": json.loads(row["entries_json"]),
                        "leaf_id": row["leaf_id"], "state": json.loads(row["state_json"])}
        finally:
            conn.close()

    def commit_session_segment(self, *, task_id: str, checkpoint: dict[str, Any], expected_version: int,
                               state: dict[str, Any], card: dict[str, Any] | None = None,
                               turn_index: int = 0, allow_cancel_requested: bool = False,
                               consume_delegation_no: int | None = None) -> None:
        from core.main_assistant import sanitize_projected_card

        serialized = json.dumps(checkpoint, ensure_ascii=False)
        if len(serialized.encode()) > 8 * 1024 * 1024:
            raise ValueError("SESSION_SNAPSHOT_TOO_LARGE")
        if not isinstance(checkpoint.get("header"), dict) or not isinstance(checkpoint.get("entries"), list):
            raise ValueError("Invalid session checkpoint")
        for attempt in range(3):
            try:
                self._commit_session_segment_once(
                    task_id=task_id, checkpoint=checkpoint, expected_version=expected_version,
                    state=state, card=card, turn_index=turn_index,
                    allow_cancel_requested=allow_cancel_requested,
                    consume_delegation_no=consume_delegation_no,
                )
                return
            except Exception as exc:
                if getattr(exc, "args", (None,))[0] == 1213 and attempt < 2:
                    continue
                raise

    def _commit_session_segment_once(self, *, task_id: str, checkpoint: dict[str, Any], expected_version: int,
                                     state: dict[str, Any], card: dict[str, Any] | None = None,
                                     turn_index: int = 0, allow_cancel_requested: bool = False,
                                     consume_delegation_no: int | None = None) -> None:
        from core.main_assistant import sanitize_projected_card

        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT parent_task_id FROM da_agent_task WHERE task_id=%s LIMIT 1", (task_id,))
                peek = cur.fetchone() or {}
                conn.rollback()
                parent_task_id = str(peek.get("parent_task_id") or "").strip() or None
                parent_row = None
                if card and parent_task_id:
                    cur.execute(
                        "SELECT topic_id,task_status,cancel_requested_at,routing_json FROM da_agent_task WHERE task_id=%s FOR UPDATE",
                        (parent_task_id,),
                    )
                    parent_row = cur.fetchone()

                cur.execute(
                    "SELECT topic_id,task_status,cancel_requested_at,agent_id,agent_snapshot_json,routing_json FROM da_agent_task WHERE task_id=%s FOR UPDATE",
                    (task_id,),
                )
                task = cur.fetchone()
                if (
                    not task
                    or task["task_status"] != "running"
                    or (task["cancel_requested_at"] and (not allow_cancel_requested or card is not None))
                ):
                    raise ValueError("Session task is no longer running")
                topic_id = task["topic_id"]
                if card and parent_task_id:
                    parent_routing = json.loads(parent_row["routing_json"]) if parent_row and parent_row.get("routing_json") else {}
                    active = (parent_routing or {}).get("active_delegation") or {}
                    if (
                        not parent_row
                        or parent_row["task_status"] != "waiting_child"
                        or parent_row["cancel_requested_at"]
                        or str(active.get("child_task_id") or "") != task_id
                    ):
                        raise ValueError("Parent delegation is no longer waiting")
                cur.execute("SELECT version FROM da_agent_session_checkpoint WHERE topic_id=%s FOR UPDATE", (topic_id,))
                previous = cur.fetchone()
                if int((previous or {}).get("version", 0)) != expected_version:
                    raise ValueError("Stale session checkpoint")
                cur.execute("""INSERT INTO da_agent_session_checkpoint
                    (topic_id,task_id,header_json,entries_json,leaf_id,version,state_json)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)
                    ON DUPLICATE KEY UPDATE task_id=VALUES(task_id),header_json=VALUES(header_json),
                    entries_json=VALUES(entries_json),leaf_id=VALUES(leaf_id),version=VALUES(version),state_json=VALUES(state_json)""",
                    (topic_id, task_id, json.dumps(checkpoint["header"], ensure_ascii=False),
                     json.dumps(checkpoint["entries"], ensure_ascii=False), checkpoint.get("leaf_id"),
                     expected_version + 1, json.dumps(state, ensure_ascii=False)))
                if consume_delegation_no is not None and task.get("routing_json"):
                    routing = json.loads(task["routing_json"]) if isinstance(task["routing_json"], str) else dict(task["routing_json"])
                    pending = (routing or {}).get("pending_result")
                    if isinstance(pending, dict) and int(pending.get("delegation_no") or 0) == int(consume_delegation_no):
                        routing["pending_result"] = None
                        cur.execute(
                            "UPDATE da_agent_task SET routing_json=%s WHERE task_id=%s",
                            (json.dumps(routing, ensure_ascii=False), task_id),
                        )
                if card:
                    cur.execute("""INSERT INTO da_agent_sdk_record
                        (topic_id,task_id,turn_index,record_type,event_type,data)
                        VALUES (%s,%s,%s,%s,NULL,%s)""",
                        (topic_id,task_id,turn_index,card["record_type"],json.dumps(card["data"],ensure_ascii=False)))
                    status = "waiting_input" if card["record_type"] == "question_request" else "waiting_permission"
                    cur.execute("UPDATE da_agent_task SET task_status=%s,heartbeat_at=NULL WHERE task_id=%s", (status,task_id))
                    cur.execute("UPDATE da_agent_topic SET current_task_status=%s WHERE topic_id=%s AND current_task_id=%s", (status,topic_id,task_id))
                    cur.execute(
                        "UPDATE da_agent_message_schedule_log SET status=%s WHERE task_id=%s AND finished_at IS NULL",
                        (status, task_id),
                    )
                    if parent_task_id and parent_row:
                        snap = json.loads(task["agent_snapshot_json"]) if isinstance(task.get("agent_snapshot_json"), str) else (task.get("agent_snapshot_json") or {})
                        child_agent_id = str(task.get("agent_id") or snap.get("agent_id") or "")
                        child_agent_name = str(snap.get("name") or child_agent_id)
                        projected = sanitize_projected_card(
                            card["record_type"],
                            card["data"],
                            child_task_id=task_id,
                            child_topic_id=topic_id,
                            agent_id=child_agent_id,
                            agent_name=child_agent_name,
                        )
                        cur.execute(
                            """INSERT INTO da_agent_sdk_record
                                (topic_id,task_id,turn_index,record_type,event_type,data)
                                VALUES (%s,%s,0,%s,NULL,%s)""",
                            (
                                str(parent_row["topic_id"]),
                                parent_task_id,
                                card["record_type"],
                                json.dumps(projected, ensure_ascii=False),
                            ),
                        )
                        cur.execute(
                            "UPDATE da_agent_message_schedule_log SET status=%s WHERE task_id=%s AND finished_at IS NULL",
                            (status, parent_task_id),
                        )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def claim_confirmed_operation(self, *, topic_id: str, task_id: str, request_id: str) -> dict[str, Any]:
        """Claim once before launching the segment; an interrupted claim is unknown."""
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT state_json FROM da_agent_session_checkpoint WHERE topic_id=%s AND task_id=%s FOR UPDATE", (topic_id,task_id))
                row = cur.fetchone()
                if not row:
                    raise ValueError("Session checkpoint missing")
                state = json.loads(row["state_json"])
                interaction = state.get("interaction") or {}
                if interaction.get("request_id") != request_id or (interaction.get("result") or {}).get("decision") != "allow":
                    raise ValueError("Operation approval mismatch")
                status = interaction.get("operation_status", "ready")
                if status == "executing":
                    raise ValueError("OPERATION_RESULT_UNKNOWN: check external state before retrying")
                if status == "done":
                    return interaction
                interaction["operation_status"] = "executing"
                cur.execute("UPDATE da_agent_session_checkpoint SET state_json=%s WHERE topic_id=%s", (json.dumps(state,ensure_ascii=False),topic_id))
            conn.commit()
            return interaction
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def save_confirmed_operation_result(self, *, topic_id: str, task_id: str, request_id: str, result: Any) -> None:
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT state_json FROM da_agent_session_checkpoint WHERE topic_id=%s AND task_id=%s FOR UPDATE", (topic_id,task_id))
                row = cur.fetchone()
                if not row:
                    raise ValueError("Operation checkpoint missing")
                state = json.loads(row["state_json"])
                interaction = state.get("interaction") or {}
                if interaction.get("request_id") != request_id or interaction.get("operation_status") != "executing":
                    raise ValueError("Operation claim mismatch")
                interaction.update(operation_status="done", operation_result=result)
                cur.execute("UPDATE da_agent_session_checkpoint SET state_json=%s WHERE topic_id=%s", (json.dumps(state,ensure_ascii=False),topic_id))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
