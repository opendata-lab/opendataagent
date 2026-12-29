"""Transactional parent/child delegation persistence, mixed into TopicTaskStore.

All cross-task operations lock parent rows before child rows so concurrent
handoffs, card answers, finishes, and bidirectional cancels never deadlock.
"""
from __future__ import annotations

import json
import math
from typing import Any

from config import get_settings, resolve_run_limits
from core.agent_profile_service import build_agent_snapshot, normalize_agent_snapshot
from core.main_assistant import (
    MAX_AUTO_DELEGATIONS,
    NO_AVAILABLE_AGENT_MESSAGE,
    DelegationBudgetExhaustedError,
    DelegationConflictError,
    DelegationDeniedError,
    DelegationError,
    build_initial_routing,
    effective_child_permission_mode,
    extract_last_turn_assistant_text,
    is_main_assistant_topic,
    is_unknown_write_error,
    require_specialist_access,
    resolve_specialist_by_name,
    truncate_utf8_summary,
)
from core.pi_runtime import accumulate_usage
from core.task_status import ACTIVE_TASK_STATUSES, TERMINAL_TASK_STATUSES, to_downstream_status

_IMMEDIATE_CANCEL_STATUSES = frozenset({"waiting", "waiting_permission", "waiting_input", "waiting_child"})
_ACTIVE_TASK_STATUS_LIST = tuple(sorted(ACTIVE_TASK_STATUSES))
_ACTIVE_STATUS_PLACEHOLDERS = ", ".join(["%s"] * len(_ACTIVE_TASK_STATUS_LIST))


def _load_json(raw: Any) -> Any:
    if raw is None or isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except Exception:
        return None


def _dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


class DelegationStore:
    def _insert_delegation_record_cur(
        self, cur, *, topic_id: str, task_id: str, turn_index: int, data: dict[str, Any]
    ) -> None:
        cur.execute(
            "INSERT INTO da_agent_sdk_record (topic_id, task_id, turn_index, record_type, event_type, data) "
            "VALUES (%s, %s, %s, 'delegation', NULL, %s)",
            (topic_id, task_id, int(turn_index), _dump_json(data)),
        )

    def _finalize_task_cur(
        self, cur, *, task_row: dict[str, Any], task_status: str,
        error: dict[str, Any] | None = None, assistant_content: str | None = None,
        only_if_unfinished: bool = False,
    ) -> int:
        task_id, topic_id = str(task_row["task_id"]), str(task_row["topic_id"])
        error_json = _dump_json(error) if error else None
        error_message = str((error or {}).get("message") or "").strip() or None
        downstream_status = to_downstream_status(task_status)
        guard = " AND finished_at IS NULL" if only_if_unfinished else ""
        cur.execute(
            f"UPDATE da_agent_task SET task_status=%s, error_json=%s, heartbeat_at=CURRENT_TIMESTAMP, "
            f"finished_at=COALESCE(finished_at, CURRENT_TIMESTAMP), updated_at=CURRENT_TIMESTAMP "
            f"WHERE task_id=%s{guard}",
            (task_status, error_json, task_id),
        )
        affected = int(cur.rowcount or 0)
        if only_if_unfinished and affected == 0:
            return 0
        cur.execute(
            "UPDATE da_agent_topic SET current_task_status=%s, updated_at=CURRENT_TIMESTAMP "
            "WHERE topic_id=%s AND current_task_id=%s",
            (task_status, topic_id, task_id),
        )
        if assistant_content is not None:
            cur.execute(
                "UPDATE da_agent_message SET status=%s, content=%s, error_json=%s, updated_at=CURRENT_TIMESTAMP "
                "WHERE topic_id=%s AND task_id=%s AND sender_type='assistant' AND show_in_ui=1 ORDER BY seq_id ASC LIMIT 1",
                (task_status, assistant_content, error_json, topic_id, task_id),
            )
        if task_row.get("source_queue_id"):
            cur.execute(
                "UPDATE da_agent_message_queue SET status=%s, last_task_id=%s, error_message=%s, "
                "consumed_at=COALESCE(consumed_at, CURRENT_TIMESTAMP), updated_at=CURRENT_TIMESTAMP WHERE queue_id=%s",
                (downstream_status, task_id, error_message, str(task_row["source_queue_id"])),
            )
        if task_row.get("source_schedule_id"):
            cur.execute(
                "UPDATE da_agent_message_schedule SET last_task_id=%s, last_error_message=%s, updated_at=CURRENT_TIMESTAMP WHERE schedule_id=%s",
                (task_id, error_message, str(task_row["source_schedule_id"])),
            )
        if task_row.get("source_schedule_log_id"):
            cur.execute(
                "UPDATE da_agent_message_schedule_log SET task_id=%s, status=%s, error_message=%s, finished_at=CURRENT_TIMESTAMP WHERE schedule_log_id=%s",
                (task_id, downstream_status, error_message, str(task_row["source_schedule_log_id"])),
            )
        return affected

    def _has_active_task_cur(self, cur, topic_id: str) -> bool:
        cur.execute(
            f"SELECT task_id FROM da_agent_task WHERE topic_id=%s AND task_status IN ({_ACTIVE_STATUS_PLACEHOLDERS}) LIMIT 1",
            (topic_id, *_ACTIVE_TASK_STATUS_LIST),
        )
        return cur.fetchone() is not None

    def _lock_and_verify_quoted_child_cur(
        self, cur, *, parent_topic: dict[str, Any], quoted_topic_id: str, context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        parent_topic_id = str(parent_topic.get("topic_id") or "")
        clean_quote = str(quoted_topic_id or "").strip()
        if not clean_quote or clean_quote == parent_topic_id:
            raise DelegationError("引用的子会话无效")
        ctx_sql, ctx_params = self._topic_context_predicate(context, alias="t")
        cur.execute(
            f"SELECT t.topic_id, t.agent_id, t.agent_snapshot_json, t.parent_topic_id, t.is_agent_preview, "
            f"t.current_task_id, t.current_task_status, t.permission_mode, t.source, t.website_id, t.user_id "
            f"FROM da_agent_topic t WHERE t.topic_id=%s AND {ctx_sql} FOR UPDATE",
            [clean_quote, *ctx_params],
        )
        child_topic = cur.fetchone()
        if (
            not child_topic
            or bool(child_topic.get("is_agent_preview"))
            or str(child_topic.get("parent_topic_id") or "") != parent_topic_id
            or child_topic.get("user_id") != parent_topic.get("user_id")
            or (
                str(parent_topic.get("source") or "") == "widget"
                and (
                    str(child_topic.get("source") or "") != "widget"
                    or str(child_topic.get("website_id") or "") != str(parent_topic.get("website_id") or "")
                )
            )
        ):
            raise DelegationError("引用的子会话无效")
        require_specialist_access(parent_topic.get("user_id"), str(child_topic.get("agent_id") or ""))
        if self._has_active_task_cur(cur, clean_quote):
            raise DelegationConflictError("引用的子会话正在处理中，请稍后再试")
        return child_topic, normalize_agent_snapshot(child_topic.get("agent_snapshot_json"))

    def create_quoted_task_turn(
        self, *, parent_topic_id: str, quoted_topic_id: str, prompt: str,
        provider_id: str, model: str, timeout_seconds: int,
        sql_read_timeout_seconds: int, sql_write_timeout_seconds: int,
        source_queue_id: str | None = None, source_schedule_id: str | None = None,
        source_schedule_log_id: str | None = None, interactive: bool = True,
        request_key: str | None = None, context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically verify parent/child quote invariants, busy state, and insert the parent turn."""
        self._ensure_ready()
        ctx_sql, ctx_params = self._topic_context_predicate(context, alias="t")
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT t.topic_id, t.agent_id, t.agent_snapshot_json, t.parent_topic_id, t.is_agent_preview, "
                    f"t.current_task_id, t.current_task_status, t.permission_mode, t.source, t.website_id, t.user_id "
                    f"FROM da_agent_topic t WHERE t.topic_id=%s AND {ctx_sql} FOR UPDATE",
                    [parent_topic_id, *ctx_params],
                )
                parent_topic = cur.fetchone()
                if not parent_topic or not is_main_assistant_topic(parent_topic):
                    raise DelegationError("仅默认助手主会话支持引用子会话")
                _child_topic, child_snapshot = self._lock_and_verify_quoted_child_cur(
                    cur, parent_topic=parent_topic, quoted_topic_id=quoted_topic_id, context=context,
                )
                if self._has_active_task_cur(cur, parent_topic_id):
                    raise DelegationConflictError("当前会话正在处理中，请稍后再试")
                routing = build_initial_routing(
                    mode="quote",
                    target_agent_id=str(child_snapshot.get("agent_id") or ""),
                    target_agent_name=str(child_snapshot.get("name") or ""),
                    quoted_topic_id=str(quoted_topic_id or "").strip(),
                    sub_prompt=prompt,
                )
                parent_snapshot = normalize_agent_snapshot(parent_topic.get("agent_snapshot_json"))
                task_id = self._insert_task_cur(
                    cur, topic_id=parent_topic_id, prompt=prompt,
                    provider_id=provider_id, model=model,
                    timeout_seconds=timeout_seconds,
                    sql_read_timeout_seconds=sql_read_timeout_seconds,
                    sql_write_timeout_seconds=sql_write_timeout_seconds,
                    snapshot=parent_snapshot,
                    source_queue_id=source_queue_id,
                    source_schedule_id=source_schedule_id,
                    source_schedule_log_id=source_schedule_log_id,
                    interactive=interactive,
                    request_key=request_key,
                    routing=routing,
                )
                user_msg_id = self._insert_user_message_cur(
                    cur, topic_id=parent_topic_id, task_id=task_id, content=prompt,
                    quoted_topic_id=str(quoted_topic_id or "").strip(),
                )
                self._insert_assistant_placeholder_cur(cur, topic_id=parent_topic_id, task_id=task_id, status="waiting")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {
            "task": self.get_task(task_id) or {},
            "user_message": self.get_message(user_msg_id) or {},
            "assistant_message": self.get_assistant_message(task_id) or {},
        }

    def accept_delegation(
        self, *, parent_task_id: str, target_agent_id: str | None = None,
        target_agent_name: str | None = None, sub_prompt: str,
        tool_call_id: str = "", request_id: str = "", checkpoint: dict[str, Any] | None = None,
        expected_version: int = 0, state: dict[str, Any] | None = None,
        turn_index: int = 0, consume_delegation_no: int | None = None,
        quoted_topic_id: str | None = None,
    ) -> dict[str, Any]:
        """Atomically park parent in `waiting_child` and create the specialist child task."""
        self._ensure_ready()
        clean_prompt = str(sub_prompt or "").strip()
        if not clean_prompt:
            raise DelegationError("委派子问题不能为空")
        if checkpoint is not None:
            if len(_dump_json(checkpoint).encode("utf-8")) > 8 * 1024 * 1024:
                raise ValueError("SESSION_SNAPSHOT_TOO_LARGE")
            if not isinstance(checkpoint.get("header"), dict) or not isinstance(checkpoint.get("entries"), list):
                raise ValueError("Invalid session checkpoint")

        cfg = get_settings()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT task_id, topic_id, task_status, cancel_requested_at, parent_task_id, provider_id, "
                    "model_name, agent_id, agent_snapshot_json, timeout_seconds, sql_read_timeout_seconds, "
                    "sql_write_timeout_seconds, interactive, routing_json FROM da_agent_task WHERE task_id=%s FOR UPDATE",
                    (parent_task_id,),
                )
                parent_task = cur.fetchone()
                if not parent_task or parent_task["task_status"] != "running" or parent_task.get("cancel_requested_at"):
                    raise ValueError("Parent task is no longer running")
                if parent_task.get("parent_task_id"):
                    raise DelegationDeniedError("子任务不允许再次委派")

                parent_topic_id = str(parent_task["topic_id"])
                cur.execute(
                    "SELECT topic_id, agent_id, parent_topic_id, is_agent_preview, current_task_id, "
                    "permission_mode, source, website_id, user_id FROM da_agent_topic WHERE topic_id=%s FOR UPDATE",
                    (parent_topic_id,),
                )
                parent_topic = cur.fetchone()
                if not parent_topic or str(parent_topic.get("current_task_id") or "") != parent_task_id:
                    raise ValueError("Parent topic is no longer bound to this task")
                if not is_main_assistant_topic(parent_topic):
                    raise DelegationDeniedError("当前会话不支持委派")

                routing = _load_json(parent_task.get("routing_json"))
                if not isinstance(routing, dict):
                    routing = {
                        "mode": "auto", "max_delegations": MAX_AUTO_DELEGATIONS, "delegation_count": 0,
                        "active_delegation": None, "pending_result": None, "completed_delegations": [],
                        "child_usage": {"elapsed_seconds": 0.0, "turns": 0, "tool_calls": 0, "tokens": {}},
                    }
                if routing.get("active_delegation"):
                    raise DelegationError("已有进行中的子任务")
                max_d = int(routing.get("max_delegations") or MAX_AUTO_DELEGATIONS)
                count = int(routing.get("delegation_count") or 0)
                if count >= max_d:
                    raise DelegationError("本轮委派次数已达上限")
                mode = str(routing.get("mode") or "auto")
                delegation_no = count + 1
                parent_owner_uid = parent_topic.get("user_id")
                parent_interactive = bool(parent_task.get("interactive", 1))
                reused_child_topic: dict[str, Any] | None = None
                if mode == "quote" or str(quoted_topic_id or "").strip():
                    resolved_quote = str(quoted_topic_id or routing.get("quoted_topic_id") or "").strip()
                    if mode != "quote" or not resolved_quote or (routing.get("quoted_topic_id") and str(routing.get("quoted_topic_id")) != resolved_quote):
                        raise DelegationError("引用的子会话无效")
                    reused_child_topic, specialist_snapshot = self._lock_and_verify_quoted_child_cur(
                        cur, parent_topic=parent_topic, quoted_topic_id=resolved_quote, context=None,
                    )
                    specialist_id, specialist_name = str(specialist_snapshot["agent_id"]), str(specialist_snapshot["name"])
                else:
                    resolved_target_id = str(target_agent_id or "").strip()
                    if not resolved_target_id and target_agent_name is not None:
                        resolved_target_id = str(
                            resolve_specialist_by_name(parent_owner_uid, target_agent_name).get("agent_id") or ""
                        )
                    if mode == "directed" and str(routing.get("target_agent_id") or "") != resolved_target_id:
                        raise DelegationDeniedError(NO_AVAILABLE_AGENT_MESSAGE)
                    profile = require_specialist_access(parent_owner_uid, resolved_target_id)
                    specialist_snapshot = build_agent_snapshot(profile)
                    specialist_id, specialist_name = str(specialist_snapshot["agent_id"]), str(specialist_snapshot["name"])

                parent_snapshot = normalize_agent_snapshot(parent_task.get("agent_snapshot_json"))
                limits = resolve_run_limits(
                    cfg, agent_max_turns=int(parent_snapshot.get("max_turns") or 0),
                    total_timeout_seconds=int(parent_task.get("timeout_seconds") or 0),
                )
                p_usage = (state or {}).get("usage") if isinstance(state, dict) and isinstance(state.get("usage"), dict) else {}
                c_usage = routing.get("child_usage") if isinstance(routing.get("child_usage"), dict) else {}
                rem_timeout = int(limits["total_timeout_seconds"]) - math.ceil(float(p_usage.get("elapsed_seconds") or 0) + float(c_usage.get("elapsed_seconds") or 0))
                rem_turns = int(limits["max_turns"]) - (int(p_usage.get("turns") or 0) + int(c_usage.get("turns") or 0))
                rem_tools = int(limits["max_tool_calls"]) - (int(p_usage.get("tool_calls") or 0) + int(c_usage.get("tool_calls") or 0))
                if rem_timeout <= 0 or rem_turns <= 0 or rem_tools < 0:
                    raise DelegationBudgetExhaustedError("单轮执行超时")

                if checkpoint is not None:
                    cur.execute("SELECT version FROM da_agent_session_checkpoint WHERE topic_id=%s FOR UPDATE", (parent_topic_id,))
                    if int((cur.fetchone() or {}).get("version", 0)) != int(expected_version):
                        raise ValueError("Stale session checkpoint")
                    cur.execute(
                        "INSERT INTO da_agent_session_checkpoint (topic_id, task_id, header_json, entries_json, leaf_id, version, state_json) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE task_id=VALUES(task_id), "
                        "header_json=VALUES(header_json), entries_json=VALUES(entries_json), leaf_id=VALUES(leaf_id), "
                        "version=VALUES(version), state_json=VALUES(state_json)",
                        (parent_topic_id, parent_task_id, _dump_json(checkpoint["header"]),
                         _dump_json(checkpoint["entries"]), checkpoint.get("leaf_id"), int(expected_version) + 1, _dump_json(state or {})),
                    )

                if reused_child_topic is not None:
                    child_topic_id = str(reused_child_topic["topic_id"])
                    reapplied_mode = effective_child_permission_mode(
                        parent_topic.get("permission_mode"),
                        interactive=parent_interactive,
                        existing_child_mode=reused_child_topic.get("permission_mode"),
                    )
                    cur.execute(
                        "UPDATE da_agent_topic SET permission_mode=%s, updated_at=CURRENT_TIMESTAMP WHERE topic_id=%s",
                        (reapplied_mode, child_topic_id),
                    )
                else:
                    child_context = self._normalize_context({
                        "source": str(parent_topic.get("source") or "web"),
                        "website_id": str(parent_topic.get("website_id") or ""),
                        "user_id": parent_owner_uid,
                    })
                    child_topic_id = self._insert_topic_cur(
                        cur, title=clean_prompt.splitlines()[0].strip()[:60] or specialist_name,
                        snapshot=specialist_snapshot,
                        permission_mode=effective_child_permission_mode(parent_topic.get("permission_mode"), interactive=parent_interactive),
                        normalized_context=child_context, parent_topic_id=parent_topic_id,
                    )
                child_task_id = self._insert_task_cur(
                    cur, topic_id=child_topic_id, prompt=clean_prompt,
                    provider_id=str(parent_task.get("provider_id") or ""), model=str(parent_task.get("model_name") or ""),
                    timeout_seconds=rem_timeout,
                    sql_read_timeout_seconds=min(int(parent_task.get("sql_read_timeout_seconds") or rem_timeout), rem_timeout),
                    sql_write_timeout_seconds=min(int(parent_task.get("sql_write_timeout_seconds") or 60), rem_timeout),
                    snapshot=specialist_snapshot, interactive=parent_interactive,
                    parent_task_id=parent_task_id, delegation_no=delegation_no,
                    routing={"parent_budget": {"max_turns": rem_turns, "max_tool_calls": rem_tools}},
                )
                self._insert_user_message_cur(cur, topic_id=child_topic_id, task_id=child_task_id, content=clean_prompt)
                self._insert_assistant_placeholder_cur(cur, topic_id=child_topic_id, task_id=child_task_id, status="waiting")
                self._insert_delegation_record_cur(
                    cur, topic_id=parent_topic_id, task_id=parent_task_id, turn_index=turn_index,
                    data={"delegation_no": delegation_no, "status": "running", "agent_id": specialist_id,
                          "agent_name": specialist_name, "child_topic_id": child_topic_id,
                          "child_task_id": child_task_id, "task": clean_prompt, "tool_call_id": str(tool_call_id or "")},
                )
                if consume_delegation_no is not None:
                    pending = routing.get("pending_result")
                    if isinstance(pending, dict) and int(pending.get("delegation_no") or 0) == int(consume_delegation_no):
                        routing["pending_result"] = None
                routing["delegation_count"] = delegation_no
                routing["active_delegation"] = {
                    "delegation_no": delegation_no, "child_topic_id": child_topic_id, "child_task_id": child_task_id,
                    "agent_id": specialist_id, "agent_name": specialist_name,
                    "tool_call_id": str(tool_call_id or ""), "request_id": str(request_id or ""),
                }
                cur.execute(
                    "UPDATE da_agent_task SET task_status='waiting_child', routing_json=%s, heartbeat_at=NULL, "
                    "updated_at=CURRENT_TIMESTAMP WHERE task_id=%s AND task_status='running'",
                    (_dump_json(routing), parent_task_id),
                )
                if int(cur.rowcount or 0) != 1:
                    raise ValueError("Parent task status changed concurrently")
                cur.execute(
                    "UPDATE da_agent_topic SET current_task_status='waiting_child', updated_at=CURRENT_TIMESTAMP "
                    "WHERE topic_id=%s AND current_task_id=%s",
                    (parent_topic_id, parent_task_id),
                )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {
            "parent_task_id": parent_task_id, "parent_topic_id": parent_topic_id,
            "child_topic_id": child_topic_id, "child_task_id": child_task_id,
            "delegation_no": delegation_no, "agent_id": specialist_id, "agent_name": specialist_name,
        }

    def _settle_child_into_parent_cur(
        self, cur, *, parent_row: dict[str, Any], child_row: dict[str, Any],
        child_status: str, child_error: dict[str, Any] | None,
    ) -> str | None:
        parent_task_id, parent_topic_id = str(parent_row["task_id"]), str(parent_row["topic_id"])
        child_task_id, child_topic_id = str(child_row["task_id"]), str(child_row["topic_id"])
        child_no = int(child_row.get("delegation_no") or 0)
        if str(parent_row.get("task_status") or "") != "waiting_child" or parent_row.get("cancel_requested_at"):
            return None
        routing = _load_json(parent_row.get("routing_json"))
        active = routing.get("active_delegation") if isinstance(routing, dict) else None
        if not isinstance(active, dict) or str(active.get("child_task_id") or "") != child_task_id or int(active.get("delegation_no") or 0) != child_no:
            return None

        cur.execute("SELECT state_json FROM da_agent_session_checkpoint WHERE topic_id=%s AND task_id=%s LIMIT 1", (child_topic_id, child_task_id))
        c_state = _load_json((cur.fetchone() or {}).get("state_json")) or {}
        c_cp = c_state.get("usage") if isinstance(c_state.get("usage"), dict) else {}
        child_usage = dict(routing.get("child_usage") or {})
        child_usage["elapsed_seconds"] = float(child_usage.get("elapsed_seconds") or 0) + float(c_cp.get("elapsed_seconds") or 0)
        child_usage["turns"] = int(child_usage.get("turns") or 0) + int(c_cp.get("turns") or 0)
        child_usage["tool_calls"] = int(child_usage.get("tool_calls") or 0) + int(c_cp.get("tool_calls") or 0)
        child_usage["tokens"] = accumulate_usage(child_usage.get("tokens"), c_cp.get("tokens"))
        routing["child_usage"] = child_usage

        cur.execute("SELECT record_type, event_type, data FROM da_agent_sdk_record WHERE task_id=%s ORDER BY id ASC", (child_task_id,))
        child_records = [{"record_type": str(r.get("record_type") or ""), "event_type": r.get("event_type"), "data": _load_json(r.get("data")) or {}} for r in (cur.fetchall() or [])]
        cur.execute("SELECT content FROM da_agent_message WHERE task_id=%s AND sender_type='assistant' AND show_in_ui=1 ORDER BY seq_id ASC LIMIT 1", (child_task_id,))
        raw_text = extract_last_turn_assistant_text(child_records, fallback_content=str((cur.fetchone() or {}).get("content") or ""))
        if not raw_text and child_status != "finished" and isinstance(child_error, dict):
            raw_text = str(child_error.get("message") or "")
        summary, truncated = truncate_utf8_summary(raw_text, child_topic_id=child_topic_id)

        agent_id = str(active.get("agent_id") or child_row.get("agent_id") or "")
        agent_name = str(active.get("agent_name") or agent_id)
        tool_call_id = str(active.get("tool_call_id") or "")
        self._insert_delegation_record_cur(
            cur, topic_id=parent_topic_id, task_id=parent_task_id, turn_index=0,
            data={"delegation_no": child_no, "status": child_status, "agent_id": agent_id, "agent_name": agent_name,
                  "child_topic_id": child_topic_id, "child_task_id": child_task_id, "truncated": truncated, "tool_call_id": tool_call_id},
        )
        routing["active_delegation"] = None
        routing["completed_delegations"] = [
            *list(routing.get("completed_delegations") or []),
            {"delegation_no": child_no, "agent_id": agent_id, "agent_name": agent_name,
             "child_topic_id": child_topic_id, "child_task_id": child_task_id, "status": child_status},
        ]

        def _stop_parent(status: str, err: dict[str, Any], content: str) -> None:
            cur.execute("UPDATE da_agent_task SET routing_json=%s WHERE task_id=%s", (_dump_json(routing), parent_task_id))
            self._finalize_task_cur(cur, task_row=parent_row, task_status=status, error=err, assistant_content=content, only_if_unfinished=True)

        error_code = str((child_error or {}).get("code") or "") if isinstance(child_error, dict) else ""
        if error_code == "agent_access_denied":
            _stop_parent("error", {"code": "agent_access_denied", "message": NO_AVAILABLE_AGENT_MESSAGE}, NO_AVAILABLE_AGENT_MESSAGE)
            return None
        if is_unknown_write_error(child_error):
            msg = str((child_error or {}).get("message") or "外部写入结果未知，请核对外部状态后再决定是否重试。")
            _stop_parent("suspended", {"code": error_code or "OPERATION_RESULT_UNKNOWN", "message": msg}, msg)
            return None
        if child_status == "suspended" and error_code == "task_cancelled":
            _stop_parent("suspended", {"code": "task_cancelled", "message": "任务已取消"}, "")
            return None

        cur.execute("SELECT state_json FROM da_agent_session_checkpoint WHERE topic_id=%s AND task_id=%s LIMIT 1", (parent_topic_id, parent_task_id))
        p_state = _load_json((cur.fetchone() or {}).get("state_json")) or {}
        p_cp = p_state.get("usage") if isinstance(p_state.get("usage"), dict) else {}
        p_limits = resolve_run_limits(
            get_settings(),
            agent_max_turns=int(normalize_agent_snapshot(parent_row.get("agent_snapshot_json")).get("max_turns") or 0),
            total_timeout_seconds=int(parent_row.get("timeout_seconds") or 0),
        )
        tot_elapsed = float(p_cp.get("elapsed_seconds") or 0) + float(child_usage["elapsed_seconds"])
        tot_turns = int(p_cp.get("turns") or 0) + int(child_usage["turns"])
        tot_tools = int(p_cp.get("tool_calls") or 0) + int(child_usage["tool_calls"])
        if error_code == "PI_RUN_TIMEOUT" or int(p_limits["total_timeout_seconds"]) - math.ceil(tot_elapsed) <= 0:
            _stop_parent("error", {"code": "PI_RUN_TIMEOUT", "message": "单轮执行超时"}, "单轮执行超时")
            return None
        if int(p_limits["max_turns"]) - tot_turns <= 0 or int(p_limits["max_tool_calls"]) - tot_tools < 0:
            _stop_parent("error", {"code": "PI_LIMIT_EXCEEDED", "message": "已达到本次任务执行上限"}, "已达到本次任务执行上限")
            return None

        routing["pending_result"] = {
            "delegation_no": child_no, "tool_call_id": tool_call_id, "request_id": str(active.get("request_id") or ""),
            "agent_id": agent_id, "agent_name": agent_name, "child_topic_id": child_topic_id,
            "child_task_id": child_task_id, "status": child_status, "summary": summary, "truncated": truncated,
        }
        cur.execute(
            "UPDATE da_agent_task SET task_status='waiting', routing_json=%s, updated_at=CURRENT_TIMESTAMP "
            "WHERE task_id=%s AND task_status='waiting_child' AND cancel_requested_at IS NULL",
            (_dump_json(routing), parent_task_id),
        )
        if int(cur.rowcount or 0) != 1:
            return None
        cur.execute("UPDATE da_agent_topic SET current_task_status='waiting', updated_at=CURRENT_TIMESTAMP WHERE topic_id=%s AND current_task_id=%s", (parent_topic_id, parent_task_id))
        return parent_task_id

    def terminate_delegation_on_revoke(self, child_task_id: str) -> None:
        self._ensure_ready()
        err = {"code": "agent_access_denied", "message": NO_AVAILABLE_AGENT_MESSAGE}
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT parent_task_id FROM da_agent_task WHERE task_id=%s LIMIT 1", (child_task_id,))
                peek = cur.fetchone() or {}
                conn.rollback()
                parent_task_id = str(peek.get("parent_task_id") or "").strip() or None
                parent_row = None
                if parent_task_id:
                    cur.execute(
                        "SELECT task_id, topic_id, task_status, routing_json, source_queue_id, source_schedule_id, source_schedule_log_id "
                        "FROM da_agent_task WHERE task_id=%s FOR UPDATE",
                        (parent_task_id,),
                    )
                    parent_row = cur.fetchone()
                cur.execute(
                    "SELECT task_id, topic_id, task_status, delegation_no, agent_id, source_queue_id, source_schedule_id, source_schedule_log_id "
                    "FROM da_agent_task WHERE task_id=%s FOR UPDATE",
                    (child_task_id,),
                )
                child_row = cur.fetchone()
                if not child_row:
                    conn.rollback()
                    return
                if str(child_row.get("task_status") or "") not in TERMINAL_TASK_STATUSES:
                    self._finalize_task_cur(cur, task_row=child_row, task_status="error", error=err, assistant_content=NO_AVAILABLE_AGENT_MESSAGE, only_if_unfinished=True)
                if parent_row and str(parent_row.get("task_status") or "") == "waiting_child":
                    routing = _load_json(parent_row.get("routing_json")) or {}
                    active = routing.get("active_delegation") if isinstance(routing, dict) else None
                    if isinstance(active, dict) and str(active.get("child_task_id") or "") == child_task_id:
                        self._insert_delegation_record_cur(
                            cur, topic_id=str(parent_row["topic_id"]), task_id=parent_task_id, turn_index=0,
                            data={"delegation_no": int(active.get("delegation_no") or 0), "status": "error",
                                  "agent_id": str(active.get("agent_id") or ""), "agent_name": str(active.get("agent_name") or ""),
                                  "child_topic_id": str(child_row["topic_id"]), "child_task_id": child_task_id,
                                  "tool_call_id": str(active.get("tool_call_id") or "")},
                        )
                        routing["active_delegation"] = None
                        cur.execute("UPDATE da_agent_task SET routing_json=%s WHERE task_id=%s", (_dump_json(routing), parent_task_id))
                        self._finalize_task_cur(cur, task_row=parent_row, task_status="error", error=err, assistant_content=NO_AVAILABLE_AGENT_MESSAGE, only_if_unfinished=True)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
