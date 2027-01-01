from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from config import get_settings
from core.agent_record_compat import normalize_tool_output
from core.db import connect_mysql
from core.task_status import to_downstream_status
from core.agent_profile_service import (
    DEFAULT_AGENT_ID,
    agent_summary_from_snapshot,
    default_agent_payload,
    normalize_agent_snapshot,
    normalize_permission_mode,
)
from core.permission_gate import normalize_permission_decision
from core.time_utils import to_rfc3339
from core.topic_workspace import delete_topic_workspace

logger = logging.getLogger(__name__)


def _json_default(value):
    if isinstance(value, datetime):
        return to_rfc3339(value)
    return str(value)


def _safe_json_load(raw: Any) -> Any:
    if not raw:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return None


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=_json_default)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


# Widget behavior tracking: allowlisted event types and ingest limits.
WIDGET_EVENT_TYPES = frozenset({
    "widget_open",
    "widget_close",
    "history_open",
    "history_close",
    "conversation_new",
    "message_send",
})
MAX_WIDGET_EVENTS_PER_BATCH = 50
MAX_WIDGET_PAYLOAD_BYTES = 4096
SKILL_LAUNCH_OUTPUT_RE = re.compile(r"^Launching skill(?::\s*(.+))?$", re.IGNORECASE)
MAX_SEARCH_TERMS = 5


def _parse_search_terms(raw_query: str) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    for part in str(raw_query or "").strip().split():
        lowered = part.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        terms.append(part)
        if len(terms) >= MAX_SEARCH_TERMS:
            break
    return terms


def _escape_like(term: str) -> str:
    return term.replace("!", "!!").replace("%", "!%").replace("_", "!_")


def _build_like_predicate(column: str, terms: list[str]) -> tuple[str, list[Any]]:
    clauses = [f"{column} LIKE %s ESCAPE '!'" for _ in terms]
    params = [f"%{_escape_like(term)}%" for term in terms]
    return " AND ".join(clauses), params


def _encode_search_cursor(rank: int, updated_at: Any, topic_id: str) -> str:
    ts = to_rfc3339(updated_at) if isinstance(updated_at, datetime) else str(updated_at or "").strip()
    raw = json.dumps({"r": int(rank), "u": ts, "t": str(topic_id)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_search_cursor(cursor: str | None) -> tuple[int, datetime, str] | None:
    text = str(cursor or "").strip()
    if not text:
        return None
    try:
        padded = text + "=" * (-len(text) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("cursor must be object")
        rank = int(payload["r"])
        if rank not in (0, 1):
            raise ValueError("invalid cursor rank")
        ts_raw = str(payload["u"] or "").strip()
        ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        if ts.tzinfo is None or ts.utcoffset() is None:
            ts = ts.replace(tzinfo=timezone.utc)
        else:
            ts = ts.astimezone(timezone.utc)
        topic_id = str(payload["t"] or "").strip()
        if not topic_id:
            raise ValueError("missing cursor topic_id")
        return rank, ts, topic_id
    except Exception as exc:
        raise ValueError("invalid cursor") from exc


def _compile_highlight_pattern(terms: list[str]) -> re.Pattern[str] | None:
    ordered = sorted((t for t in terms if t), key=len, reverse=True)
    if not ordered:
        return None
    return re.compile("|".join(re.escape(t) for t in ordered), re.IGNORECASE)


def _find_highlight_ranges(text: str, terms: list[str]) -> list[list[int]]:
    pattern = _compile_highlight_pattern(terms)
    if pattern is None or not text:
        return []
    return [[match.start(), match.end()] for match in pattern.finditer(text)]


def _extract_snippet(content: str, terms: list[str], *, before: int = 25, after: int = 55) -> dict[str, Any]:
    normalized = re.sub(r"\s+", " ", str(content or "")).strip()
    if not normalized:
        return {"text": "", "highlights": []}
    pattern = _compile_highlight_pattern(terms)
    first = pattern.search(normalized) if pattern is not None else None
    if first is None:
        max_len = before + after
        truncated = normalized[:max_len] + ("…" if len(normalized) > max_len else "")
        return {"text": truncated, "highlights": []}
    start = max(0, first.start() - before)
    end = min(len(normalized), first.end() + after)
    window = ("…" if start > 0 else "") + normalized[start:end] + ("…" if end < len(normalized) else "")
    return {"text": window, "highlights": _find_highlight_ranges(window, terms)}


def _parse_client_ts(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _project_sdk_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Rebuild v2-compatible blocks from da_agent_sdk_record rows.

    Mirrors the logic in v2StreamParser.js so history blocks match the
    schema produced during live streaming.
    """
    ordered_blocks: list[dict[str, Any]] = []
    current_turn_blocks: list[dict[str, Any]] | None = None
    block_by_index: dict[int, dict[str, Any]] = {}
    # Pi events address content blocks by an opaque content_id rather than the
    # SDK's integer block index, so they need their own lookup.
    block_by_content_id: dict[str, dict[str, Any]] = {}
    current_turn_id = ""
    blocks_by_tool_id: dict[str, dict[str, Any]] = {}
    perm_blocks_by_request_id: dict[str, dict[str, Any]] = {}
    delegation_blocks_by_child_task_id: dict[str, dict[str, Any]] = {}
    max_seq_id = 0

    for record in records:
        seq_id = int(record.get("seq_id") or 0)
        if seq_id > max_seq_id:
            max_seq_id = seq_id

        record_type = str(record.get("record_type") or "")
        data = dict(record.get("data") or {})

        if record_type == "stream":
            etype = str(data.get("type") or "")

            if etype == "message_start":
                current_turn_blocks = []
                block_by_index = {}

            elif etype == "content_block_start" and current_turn_blocks is not None:
                cb = dict(data.get("content_block") or {})
                block_type = str(cb.get("type") or "text")
                raw_index = data.get("index")
                index = raw_index if isinstance(raw_index, int) else len(current_turn_blocks)

                if block_type == "thinking":
                    block: dict[str, Any] = {"type": "thinking", "text": "", "_idx": index}
                elif block_type == "tool_use":
                    tool_id = str(cb.get("id") or "")
                    block = {
                        "type": "tool_use",
                        "tool_id": tool_id,
                        "tool_name": str(cb.get("name") or "Tool"),
                        "_input_json": "",
                        "input": None,
                        "output": None,
                        "is_error": False,
                        "_idx": index,
                    }
                    if tool_id:
                        blocks_by_tool_id[tool_id] = block
                else:
                    block = {"type": "main_text", "text": "", "_idx": index}

                current_turn_blocks.append(block)
                block_by_index[index] = block
                ordered_blocks.append(block)

            elif etype == "content_block_delta" and current_turn_blocks is not None:
                raw_index = data.get("index")
                if isinstance(raw_index, int):
                    block = block_by_index.get(raw_index)
                else:
                    block = current_turn_blocks[-1] if current_turn_blocks else None
                if block:
                    delta = dict(data.get("delta") or {})
                    dtype = str(delta.get("type") or "")
                    if dtype == "thinking_delta":
                        block["text"] = str(block.get("text") or "") + str(delta.get("thinking") or "")
                    elif dtype == "text_delta":
                        block["text"] = str(block.get("text") or "") + str(delta.get("text") or "")
                    elif dtype == "input_json_delta":
                        block["_input_json"] = str(block.get("_input_json") or "") + str(delta.get("partial_json") or "")

            elif etype == "content_block_stop" and current_turn_blocks is not None:
                raw_index = data.get("index")
                if isinstance(raw_index, int):
                    block = block_by_index.get(raw_index)
                else:
                    block = current_turn_blocks[-1] if current_turn_blocks else None
                if block and block.get("type") == "tool_use":
                    input_json = str(block.get("_input_json") or "")
                    if input_json:
                        try:
                            block["input"] = json.loads(input_json)
                        except Exception:
                            block["input"] = input_json

        elif record_type in ("pi_event", "agent_event"):
            # "pi_event" is the pre-envelope name. Both carry the same neutral
            # events, so they project identically; only the stored envelope
            # differs.
            # Neutral events from the Pi data plane. Projected into exactly the
            # same block shapes the SDK "stream" branch above produces, so a
            # topic whose turns were executed by different engines still renders
            # through one set of components. Locked by the shared fixture at
            # contracts/sdk-block-projection/cases.json.
            etype = str(record.get("event_type") or "")

            if etype == "turn.started":
                current_turn_blocks = []
                block_by_content_id = {}
                current_turn_id = str(data.get("turn_id") or "")

            elif etype == "run.retrying":
                # The retry replaces the failed attempt's turn; its partial text
                # would otherwise sit above the reply that starts over.
                discard = str(data.get("discard_turn_id") or "")
                if discard and discard == current_turn_id and current_turn_blocks is not None:
                    dropped = {id(block) for block in current_turn_blocks}
                    ordered_blocks[:] = [block for block in ordered_blocks if id(block) not in dropped]
                    current_turn_blocks = []
                    block_by_content_id = {}

            elif etype in {"content.started", "content.delta"} and current_turn_blocks is not None:
                is_reasoning = str(data.get("kind") or "") == "reasoning"
                block_type = "thinking" if is_reasoning else "main_text"
                key = str(data.get("content_id") or "")
                block = block_by_content_id.get(key) if key else None
                if block is None or block.get("type") != block_type:
                    index = len(current_turn_blocks)
                    block = {"type": block_type, "text": "", "_idx": index}
                    current_turn_blocks.append(block)
                    ordered_blocks.append(block)
                    if key:
                        block_by_content_id[key] = block
                if etype == "content.delta":
                    # ``text`` is the block's full text so far (an interrupted
                    # block stored once); ``delta`` is an increment.
                    if "text" in data:
                        block["text"] = str(data.get("text") or "")
                    else:
                        block["text"] = str(block.get("text") or "") + str(data.get("delta") or "")

            elif etype == "content.completed" and current_turn_blocks is not None:
                key = str(data.get("content_id") or "")
                block = block_by_content_id.get(key) if key else None
                if block is not None and "text" in data and data.get("text") is not None:
                    if not block.get("text"):
                        block["text"] = str(data.get("text") or "")

            elif etype == "tool.started":
                tool_id = str(data.get("tool_call_id") or "")
                existing = blocks_by_tool_id.get(tool_id) if tool_id else None
                if existing is not None:
                    if data.get("tool_name"):
                        existing["tool_name"] = str(data.get("tool_name"))
                    tool_title = data.get("tool_title")
                    if isinstance(tool_title, str) and tool_title:
                        existing["tool_title"] = tool_title
                    if "input" in data:
                        existing["input"] = data.get("input")
                    existing["output"] = None
                    existing["is_error"] = False
                    existing.pop("awaiting_approval", None)
                    existing.pop("approval_status", None)
                elif current_turn_blocks is not None:
                    block = {
                        "type": "tool_use",
                        "tool_id": tool_id,
                        "tool_name": str(data.get("tool_name") or "Tool"),
                        "_input_json": "",
                        "input": data.get("input"),
                        "output": None,
                        "is_error": False,
                        "_idx": len(current_turn_blocks),
                    }
                    tool_title = data.get("tool_title")
                    if isinstance(tool_title, str) and tool_title:
                        block["tool_title"] = tool_title
                    current_turn_blocks.append(block)
                    ordered_blocks.append(block)
                    if tool_id:
                        blocks_by_tool_id[tool_id] = block

            elif etype == "tool.completed":
                tool_id = str(data.get("tool_call_id") or "")
                block = blocks_by_tool_id.get(tool_id) if tool_id else None
                if block is not None:
                    # Records written before the producer unwrapped Pi results
                    # still hold the raw {content, details} wrapper; replaying
                    # one verbatim renders it as JSON instead of a chart.
                    data = normalize_tool_output(data)
                    block["output"] = data.get("output")
                    if data.get("output_meta"):
                        block["output_meta"] = data.get("output_meta")
                    block["is_error"] = bool(data.get("is_error"))
                    if data.get("awaiting_approval"):
                        block["awaiting_approval"] = True
                        block.pop("approval_status", None)
                    elif data.get("not_executed"):
                        block.pop("awaiting_approval", None)
                        block["approval_status"] = "not_executed"
                    else:
                        block.pop("awaiting_approval", None)
                        block.pop("approval_status", None)

            elif etype in {"run.completed", "run.failed", "run.cancelled", "run.suspended"}:
                for blk in ordered_blocks:
                    if blk.get("type") == "tool_use" and blk.get("awaiting_approval"):
                        blk.pop("awaiting_approval", None)
                        blk["approval_status"] = "not_executed"

        elif record_type == "permission_request":
            request_id = str(data.get("request_id") or "")
            block = {
                "type": "permission_request",
                "request_id": request_id,
                "tool_name": str(data.get("tool_name") or ""),
                "risk_level": str(data.get("risk_level") or "high"),
                "title": str(data.get("title") or ""),
                "summary": str(data.get("summary") or ""),
                "payload_preview": data.get("payload_preview"),
                "deadline_at": str(data.get("deadline_at") or ""),
                "decision": "pending",
                "note": "",
                "decided_at": "",
                "source": "",
                "_idx": len(ordered_blocks),
            }
            if data.get("tool_call_id"):
                block["tool_call_id"] = str(data["tool_call_id"])
            if "destructive" in data:
                block["destructive"] = bool(data.get("destructive"))
            if isinstance(data.get("tool_title"), str) and data["tool_title"]:
                block["tool_title"] = data["tool_title"]
            for key in ("child_task_id", "child_topic_id", "agent_id", "agent_name"):
                if data.get(key):
                    block[key] = str(data[key])
            ordered_blocks.append(block)
            if current_turn_blocks is not None:
                current_turn_blocks.append(block)
            if request_id:
                perm_blocks_by_request_id[request_id] = block

        elif record_type == "permission_decision":
            request_id = str(data.get("request_id") or "")
            block = perm_blocks_by_request_id.get(request_id)
            if block is not None:
                decision = str(data.get("decision") or "pending")
                block["decision"] = decision
                block["note"] = str(data.get("note") or "")
                block["decided_at"] = str(data.get("decided_at") or "")
                block["source"] = str(data.get("source") or "user")
                if data.get("remember"):
                    block["remember"] = str(data["remember"])
                tool_call_id = str(block.get("tool_call_id") or "")
                tool_block = blocks_by_tool_id.get(tool_call_id) if tool_call_id else None
                if tool_block is not None and tool_block.get("awaiting_approval"):
                    if decision == "deny":
                        tool_block.pop("awaiting_approval", None)
                        tool_block["approval_status"] = "denied"
                    elif decision == "timeout":
                        tool_block.pop("awaiting_approval", None)
                        tool_block["approval_status"] = "not_executed"

        elif record_type == "question_request":
            request_id = str(data.get("request_id") or "")
            questions = data.get("questions")
            block = {
                "type": "question_request",
                "request_id": request_id,
                "questions": questions if isinstance(questions, list) else [],
                "deadline_at": str(data.get("deadline_at") or ""),
                "answers": [],
                "answered": False,
                "answered_at": "",
                "source": "",
                "_idx": len(ordered_blocks),
            }
            for key in ("child_task_id", "child_topic_id", "agent_id", "agent_name"):
                if data.get(key):
                    block[key] = str(data[key])
            ordered_blocks.append(block)
            if current_turn_blocks is not None:
                current_turn_blocks.append(block)
            if request_id:
                perm_blocks_by_request_id[request_id] = block

        elif record_type == "question_answer":
            request_id = str(data.get("request_id") or "")
            block = perm_blocks_by_request_id.get(request_id)
            if block is not None and block.get("type") == "question_request":
                answers = data.get("answers")
                block["answers"] = answers if isinstance(answers, list) else []
                block["answered"] = True
                block["answered_at"] = str(data.get("answered_at") or "")
                block["source"] = str(data.get("source") or "user")

        elif record_type == "delegation":
            child_task_id = str(data.get("child_task_id") or "")
            block = delegation_blocks_by_child_task_id.get(child_task_id) if child_task_id else None
            if block is None:
                block = {
                    "type": "delegation",
                    "delegation_no": int(data.get("delegation_no") or 0),
                    "agent_id": str(data.get("agent_id") or ""),
                    "agent_name": str(data.get("agent_name") or ""),
                    "child_topic_id": str(data.get("child_topic_id") or ""),
                    "child_task_id": child_task_id,
                    "status": str(data.get("status") or "running"),
                    "_idx": len(ordered_blocks),
                }
                if data.get("task"):
                    block["task"] = str(data["task"])
                if data.get("tool_call_id"):
                    block["tool_call_id"] = str(data["tool_call_id"])
                if "truncated" in data:
                    block["truncated"] = bool(data.get("truncated"))
                ordered_blocks.append(block)
                if current_turn_blocks is not None:
                    current_turn_blocks.append(block)
                if child_task_id:
                    delegation_blocks_by_child_task_id[child_task_id] = block
            else:
                if data.get("status"):
                    block["status"] = str(data["status"])
                if data.get("agent_name"):
                    block["agent_name"] = str(data["agent_name"])
                if data.get("child_topic_id"):
                    block["child_topic_id"] = str(data["child_topic_id"])
                if "truncated" in data:
                    block["truncated"] = bool(data.get("truncated"))

        elif record_type == "tool_result":
            tool_use_id = str(data.get("tool_use_id") or "")
            if tool_use_id and tool_use_id in blocks_by_tool_id:
                blk = blocks_by_tool_id[tool_use_id]
                blk["output"] = data.get("content")
                blk["is_error"] = bool(data.get("is_error"))
            elif tool_use_id:
                block = _synthetic_tool_result_block(data, len(ordered_blocks))
                ordered_blocks.append(block)
                blocks_by_tool_id[tool_use_id] = block
                if current_turn_blocks is not None:
                    current_turn_blocks.append(block)

    result: list[dict[str, Any]] = []
    for block in ordered_blocks:
        btype = block.get("type")
        if btype in {"thinking", "main_text"} and not str(block.get("text") or "").strip():
            continue
        clean = {k: v for k, v in block.items() if not k.startswith("_")}
        result.append(clean)

    return {"blocks": result, "resume_after_seq": max_seq_id}


def _synthetic_tool_result_block(data: dict[str, Any], index: int) -> dict[str, Any]:
    skill_name = _extract_skill_launch_name(data.get("content"))
    if skill_name is not None:
        tool_name = "Skill"
        tool_input = {"skill": skill_name} if skill_name else None
    else:
        tool_name = "Tool"
        tool_input = None
    return {
        "type": "tool_use",
        "tool_id": str(data.get("tool_use_id") or f"synthetic_tool_{index}"),
        "tool_name": tool_name,
        "input": tool_input,
        "output": data.get("content"),
        "is_error": bool(data.get("is_error")),
        "_idx": index,
    }


def _extract_skill_launch_name(content: Any) -> str | None:
    if not isinstance(content, str):
        return None
    match = SKILL_LAUNCH_OUTPUT_RE.match(content.strip())
    if not match:
        return None
    return str(match.group(1) or "").strip()


# MEDIUMTEXT holds 2^24 - 1 bytes.
SYSTEM_PROMPT_MAX_BYTES = 16 * 1024 * 1024 - 1
# The write sits on the run's critical path; a stalled database must not hold it.
SYSTEM_PROMPT_IO_TIMEOUT_SECONDS = 5


from core.delegation_store import DelegationStore, _IMMEDIATE_CANCEL_STATUSES
from core.session_checkpoint import SessionCheckpointStore
from core.task_status import TERMINAL_TASK_STATUSES


class TopicTaskStore(SessionCheckpointStore, DelegationStore):
    def __init__(self):
        self._ready = False
        self._ready_lock = threading.Lock()

    def _connect(self, database: str | None, *, io_timeout_seconds: int | None = None):
        return connect_mysql(database=database, io_timeout_seconds=io_timeout_seconds)

    def _schema_name(self) -> str:
        cfg = get_settings()
        return cfg.session_mysql_database

    def init_schema(self):
        if self._ready:
            return
        with self._ready_lock:
            if self._ready:
                return
            self._ready = True
            logger.info("Topic/task store is ready; schema is expected to be managed by Alembic")

    def _ensure_ready(self):
        if not self._ready:
            self.init_schema()

    def _normalize_context(self, context: dict[str, Any] | None = None) -> dict[str, Any]:
        ctx = context or {}
        requested_source = str(ctx.get("source") or "").strip().lower()
        widget = requested_source == "widget"
        raw_uid = ctx.get("user_id")
        user_id = (
            raw_uid
            if isinstance(raw_uid, int) and not isinstance(raw_uid, bool) and raw_uid > 0
            else None
        )
        return {
            # 'remote' marks a conversation started from the published MCP endpoint;
            # it is otherwise an ordinary signed-in conversation.
            "source": "widget" if widget else ("remote" if requested_source == "remote" else "web"),
            "website_id": str(ctx.get("website_id") or "").strip() if widget else "",
            "user_id": user_id,
            "is_admin": bool(ctx.get("is_admin")),
            "system_digest": bool(ctx.get("system_digest")),
        }

    def _topic_context_predicate(
        self, context: dict[str, Any] | None = None, *, alias: str = "t"
    ) -> tuple[str, list[Any]]:
        if context is None:
            return "1 = 1", []

        normalized = self._normalize_context(context)
        if normalized["system_digest"]:
            return "1 = 1", []

        prefix = f"{alias}." if alias else ""
        regular_topic = f"{prefix}is_agent_preview = 0"

        user_id = normalized["user_id"]
        if user_id is None:
            return "1 = 0", []

        if normalized["source"] != "widget":
            sources = ["web", "widget", "remote"]
            source_in = f"{prefix}source IN (%s, %s, %s)"
            if normalized["is_admin"]:
                scope = f"({regular_topic} OR {prefix}source = %s)"
                return (
                    f"{source_in} AND {prefix}user_id = %s AND {scope}",
                    [*sources, user_id, "web"],
                )
            return (
                f"{source_in} AND {prefix}user_id = %s AND {regular_topic}",
                [*sources, user_id],
            )

        # Personal widget: user's web + remote topics + personal widget topics for this site.
        return (
            f"({prefix}source IN (%s, %s) OR ({prefix}source = %s AND {prefix}website_id = %s)) "
            f"AND {prefix}user_id = %s AND {regular_topic}",
            ["web", "remote", "widget", normalized["website_id"], user_id],
        )

    def _next_topic_seq(self, cur, topic_id: str) -> int:
        cur.execute(
            """
            UPDATE da_agent_topic
            SET last_message_seq = last_message_seq + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE topic_id = %s
            """,
            (topic_id,),
        )
        cur.execute("SELECT last_message_seq FROM da_agent_topic WHERE topic_id = %s LIMIT 1", (topic_id,))
        row = cur.fetchone() or {}
        return int(row.get("last_message_seq") or 0)

    def record_widget_events(
        self,
        events: list[dict[str, Any]],
        context: dict[str, Any] | None = None,
    ) -> int:
        """Persist widget behavior events. Identity comes only from `context`
        (HTTP headers), never from the event body. Best-effort: unknown event
        types and oversized payloads are skipped rather than rejected."""
        self._ensure_ready()
        if not events:
            return 0
        normalized_context = self._normalize_context(context)
        rows: list[tuple] = []
        for event in events[:MAX_WIDGET_EVENTS_PER_BATCH]:
            event_type = str((event or {}).get("event_type") or "").strip()
            if event_type not in WIDGET_EVENT_TYPES:
                continue
            payload = (event or {}).get("payload")
            payload_json = None
            if payload is not None:
                dumped = _json_dump(payload)
                if len(dumped.encode("utf-8")) <= MAX_WIDGET_PAYLOAD_BYTES:
                    payload_json = dumped
            rows.append((
                event_type,
                normalized_context["source"],
                normalized_context["website_id"],
                normalized_context["user_id"],
                "",
                "",
                str((event or {}).get("agent_id") or "").strip()[:64],
                (str((event or {}).get("topic_id") or "").strip()[:64] or None),
                (str((event or {}).get("task_id") or "").strip()[:64] or None),
                (str((event or {}).get("message_id") or "").strip()[:64] or None),
                payload_json,
                _parse_client_ts((event or {}).get("client_ts")),
            ))
        if not rows:
            return 0
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                # Kept for widget behaviour analysis; not dead despite having no in-app reader.
                cur.executemany(
                    """
                    INSERT INTO da_agent_widget_event (
                        event_type, source, website_id, user_id, external_user_id, visitor_id,
                        agent_id, topic_id, task_id, message_id, payload_json, client_ts
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    rows,
                )
            conn.commit()
        finally:
            conn.close()
        return len(rows)

    def _insert_topic_cur(
        self,
        cur,
        *,
        title: str,
        snapshot: dict[str, Any],
        permission_mode: str | None,
        normalized_context: dict[str, Any],
        parent_topic_id: str | None = None,
        is_agent_preview: bool = False,
        digest_target_agent_id: str | None = None,
        digest_context: dict[str, Any] | None = None,
        daily_digest_key: str | None = None,
    ) -> str:
        agent_id = str(snapshot.get("agent_id") or DEFAULT_AGENT_ID)
        target_agent_id = str(digest_target_agent_id or "").strip() or None
        digest_context_json = _json_dump(digest_context) if isinstance(digest_context, dict) else None
        resolved_daily_digest_key = str(daily_digest_key or "").strip() or None
        resolved_permission_mode = normalize_permission_mode(permission_mode)
        resolved_parent = str(parent_topic_id or "").strip() or None
        topic_id = _new_id("topic")
        cur.execute(
            """
            INSERT INTO da_agent_topic (
                topic_id, title,
                current_task_id, current_task_status, last_message_seq,
                agent_id, agent_snapshot_json, permission_mode,
                source, website_id, user_id, external_user_id, visitor_id,
                auth_user_id, auth_username, is_agent_preview, digest_target_agent_id,
                digest_context_json, daily_digest_key, parent_topic_id
            ) VALUES (%s, %s, NULL, NULL, 0, %s, %s, %s, %s, %s, %s, %s, '', '', '', %s, %s, %s, %s, %s)
            """,
            (
                topic_id,
                title or "新话题",
                agent_id,
                _json_dump(snapshot),
                resolved_permission_mode,
                normalized_context["source"],
                normalized_context["website_id"],
                normalized_context["user_id"],
                "",
                1 if is_agent_preview else 0,
                target_agent_id,
                digest_context_json,
                resolved_daily_digest_key,
                resolved_parent,
            ),
        )
        return topic_id

    def create_topic(
        self,
        *,
        title: str,
        agent_snapshot: dict[str, Any] | None = None,
        permission_mode: str | None = None,
        context: dict[str, Any] | None = None,
        is_agent_preview: bool = False,
        digest_target_agent_id: str | None = None,
        digest_context: dict[str, Any] | None = None,
        daily_digest_key: str | None = None,
    ) -> dict[str, Any]:
        self._ensure_ready()
        normalized_context = self._normalize_context(context)
        snapshot = normalize_agent_snapshot(agent_snapshot or default_agent_payload())
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                topic_id = self._insert_topic_cur(
                    cur,
                    title=title,
                    snapshot=snapshot,
                    permission_mode=permission_mode,
                    normalized_context=normalized_context,
                    is_agent_preview=is_agent_preview,
                    digest_target_agent_id=digest_target_agent_id,
                    digest_context=digest_context,
                    daily_digest_key=daily_digest_key,
                )
            conn.commit()
        finally:
            conn.close()
        # Re-read with the caller's context: None (internal callers) is unscoped.
        return self.get_topic(topic_id, context=context) or {}

    def list_topics(
        self,
        include_messages: bool = False,
        context: dict[str, Any] | None = None,
        agent_id: str | None = None,
        include_children: bool = False,
    ) -> list[dict[str, Any]]:
        self._ensure_ready()
        context_sql, context_params = self._topic_context_predicate(context, alias="t")
        filters = [context_sql, "t.is_agent_preview = 0"]
        params: list[Any] = [*context_params]
        safe_agent_id = str(agent_id or "").strip()
        if include_children:
            if safe_agent_id:
                parent_ctx_sql, parent_ctx_params = self._topic_context_predicate(context, alias="p")
                filters.append(
                    f"(t.agent_id = %s OR ("
                    f"t.parent_topic_id IS NOT NULL AND EXISTS ("
                    f"SELECT 1 FROM da_agent_topic p "
                    f"WHERE p.topic_id = t.parent_topic_id AND p.parent_topic_id IS NULL "
                    f"AND p.agent_id = %s AND p.is_agent_preview = 0 AND {parent_ctx_sql}"
                    f")))"
                )
                params.extend([safe_agent_id, safe_agent_id, *parent_ctx_params])
            elif context is not None and self._normalize_context(context)["source"] == "web":
                filters.append("t.source = %s")
                params.append("web")
        elif safe_agent_id:
            filters.append("t.agent_id = %s")
            params.append(safe_agent_id)
        where_sql = " AND ".join(filters)
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT t.topic_id, t.title,
                           t.current_task_id, t.current_task_status, t.source, t.website_id,
                           t.user_id, u.username AS user_username, u.display_name AS user_display_name,
                           t.external_user_id, t.visitor_id, t.auth_user_id, t.auth_username, t.agent_id, t.agent_snapshot_json,
                           t.permission_mode, t.is_agent_preview, t.digest_target_agent_id, t.digest_context_json,
                           t.parent_topic_id, t.created_at, t.updated_at,
                           COALESCE(stats.message_count, 0) AS message_count,
                           COALESCE(stats.last_message_preview, '') AS last_message_preview
                    FROM da_agent_topic t
                    LEFT JOIN da_user u ON u.id = t.user_id
                    LEFT JOIN (
                        SELECT topic_id,
                               COUNT(*) AS message_count,
                               SUBSTRING_INDEX(
                                   GROUP_CONCAT(COALESCE(NULLIF(content, ''), '') ORDER BY seq_id DESC SEPARATOR '\n'),
                                   '\n',
                                   1
                               ) AS last_message_preview
                        FROM da_agent_message
                        WHERE show_in_ui = 1
                        GROUP BY topic_id
                    ) stats ON stats.topic_id = t.topic_id
                    WHERE {where_sql}
                    ORDER BY t.updated_at DESC, t.created_at DESC, t.topic_id DESC
                    """,
                    params,
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()

        result = [self._normalize_topic_row(row, include_messages=False) for row in rows]
        if include_messages:
            for item in result:
                item["messages"] = self.list_topic_messages(item["topic_id"])
        return result

    def search_topics(
        self,
        *,
        agent_id: str | None = None,
        q: str,
        context: dict[str, Any],
        cursor: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search the caller's own non-preview topics by title and visible
        user/assistant message text. Platform Web searches across all agents;
        Widget searches within the bound site and requested agent. Admins are
        restricted to their own topics just like regular users."""
        self._ensure_ready()
        safe_agent_id = str(agent_id or "").strip()
        terms = _parse_search_terms(q)
        decoded_cursor = _decode_search_cursor(cursor)
        normalized = self._normalize_context(context)
        user_id = normalized["user_id"]
        if not terms or user_id is None:
            return {"items": [], "next_cursor": None, "has_more": False}

        safe_limit = max(1, min(50, int(limit or 20)))
        if normalized["source"] == "widget":
            if not safe_agent_id:
                return {"items": [], "next_cursor": None, "has_more": False}
            owner_sql = (
                "(t.source IN (%s, %s) OR (t.source = %s AND t.website_id = %s)) "
                "AND t.user_id = %s AND t.agent_id = %s AND t.is_agent_preview = 0"
            )
            owner_params: list[Any] = ["web", "remote", "widget", normalized["website_id"], user_id, safe_agent_id]
        else:
            owner_sql = (
                "t.source IN (%s, %s, %s) "
                "AND t.user_id = %s AND t.is_agent_preview = 0"
            )
            owner_params = ["web", "widget", "remote", user_id]
            if safe_agent_id:
                owner_sql += " AND t.agent_id = %s"
                owner_params.append(safe_agent_id)

        title_like_sql, title_like_params = _build_like_predicate("t.title", terms)
        msg_like_sql, msg_like_params = _build_like_predicate("m.content", terms)

        entries: list[tuple[int, dict[str, Any]]] = []
        has_more = False

        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                if decoded_cursor is None or decoded_cursor[0] == 0:
                    cursor_sql = ""
                    cursor_params: list[Any] = []
                    if decoded_cursor is not None:
                        _, cur_ts, cur_tid = decoded_cursor
                        cursor_sql = " AND (t.updated_at < %s OR (t.updated_at = %s AND t.topic_id < %s))"
                        cursor_params = [cur_ts, cur_ts, cur_tid]
                    cur.execute(
                        f"""
                        SELECT t.topic_id, t.title, t.updated_at
                        FROM da_agent_topic t
                        WHERE {owner_sql}
                          AND ({title_like_sql}){cursor_sql}
                        ORDER BY t.updated_at DESC, t.topic_id DESC
                        LIMIT %s
                        """,
                        [*owner_params, *title_like_params, *cursor_params, safe_limit + 1],
                    )
                    title_rows = list(cur.fetchall() or [])
                    if len(title_rows) > safe_limit:
                        has_more = True
                        title_rows = title_rows[:safe_limit]
                    entries.extend((0, row) for row in title_rows)

                remaining = safe_limit - len(entries)
                if not has_more and remaining >= 0:
                    content_limit = remaining + 1
                    cursor_sql = ""
                    cursor_params = []
                    if decoded_cursor is not None and decoded_cursor[0] == 1:
                        _, cur_ts, cur_tid = decoded_cursor
                        cursor_sql = " AND (t.updated_at < %s OR (t.updated_at = %s AND t.topic_id < %s))"
                        cursor_params = [cur_ts, cur_ts, cur_tid]
                    cur.execute(
                        f"""
                        SELECT t.topic_id, t.title, t.updated_at, MAX(m.seq_id) AS hit_seq_id
                        FROM da_agent_topic t
                        JOIN da_agent_message m ON m.topic_id = t.topic_id
                        WHERE {owner_sql}
                          AND NOT COALESCE(({title_like_sql}), 0)
                          AND m.show_in_ui = 1
                          AND m.sender_type IN ('user', 'assistant')
                          AND ({msg_like_sql}){cursor_sql}
                        GROUP BY t.topic_id, t.title, t.updated_at
                        ORDER BY t.updated_at DESC, t.topic_id DESC
                        LIMIT %s
                        """,
                        [*owner_params, *title_like_params, *msg_like_params, *cursor_params, content_limit],
                    )
                    content_rows = list(cur.fetchall() or [])
                    if len(content_rows) > remaining:
                        has_more = True
                        content_rows = content_rows[:remaining]
                    entries.extend((1, row) for row in content_rows)

                content_pairs = [
                    (str(row.get("topic_id") or ""), int(row.get("hit_seq_id") or 0))
                    for rank, row in entries
                    if rank == 1
                ]
                hit_messages: dict[str, dict[str, Any]] = {}
                if content_pairs:
                    pair_clauses = " OR ".join(["(topic_id = %s AND seq_id = %s)"] * len(content_pairs))
                    pair_params: list[Any] = []
                    for tid, seq in content_pairs:
                        pair_params.extend([tid, seq])
                    cur.execute(
                        f"""
                        SELECT message_id, topic_id, sender_type, content, seq_id
                        FROM da_agent_message
                        WHERE show_in_ui = 1
                          AND sender_type IN ('user', 'assistant')
                          AND ({pair_clauses})
                        ORDER BY seq_id DESC, message_id DESC
                        """,
                        pair_params,
                    )
                    for mrow in cur.fetchall() or []:
                        tid = str(mrow.get("topic_id") or "")
                        if tid and tid not in hit_messages:
                            hit_messages[tid] = mrow
        finally:
            conn.close()

        items: list[dict[str, Any]] = []
        for rank, row in entries:
            tid = str(row.get("topic_id") or "")
            title = str(row.get("title") or "新话题")
            updated_at = to_rfc3339(row.get("updated_at"))
            if rank == 0:
                items.append({
                    "topic_id": tid,
                    "title": title,
                    "title_highlights": _find_highlight_ranges(title, terms),
                    "updated_at": updated_at,
                    "match_kind": "title",
                    "message_id": None,
                    "sender_type": None,
                    "snippet": None,
                })
            else:
                mrow = hit_messages.get(tid) or {}
                sender = str(mrow.get("sender_type") or "")
                items.append({
                    "topic_id": tid,
                    "title": title,
                    "title_highlights": [],
                    "updated_at": updated_at,
                    "match_kind": "content",
                    "message_id": str(mrow.get("message_id") or "") or None,
                    "sender_type": sender if sender in ("user", "assistant") else None,
                    "snippet": _extract_snippet(str(mrow.get("content") or ""), terms),
                })

        next_cursor = None
        if has_more and entries:
            last_rank, last_row = entries[-1]
            next_cursor = _encode_search_cursor(
                last_rank,
                last_row.get("updated_at"),
                str(last_row.get("topic_id") or ""),
            )
        return {
            "items": items,
            "next_cursor": next_cursor,
            "has_more": has_more,
        }

    def admin_list_topics(
        self,
        *,
        source: str = "",
        user_id: int | None = None,
        agent_id: str | None = None,
        keyword: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Admin-only paginated read across topics, bypassing the per-user
        context isolation used by `list_topics`. Filters by source and platform
        user (plus assistant, title keyword and time). All filters are explicit and additive so the isolation
        semantics in `_topic_context_predicate` are never reused or weakened.
        """
        self._ensure_ready()
        filters: list[str] = ["t.is_agent_preview = 0"]
        params: list[Any] = []

        safe_source = str(source or "").strip().lower()
        if safe_source:
            filters.append("t.source = %s")
            params.append(safe_source)

        if user_id is not None:
            filters.append("t.user_id = %s")
            params.append(int(user_id))

        safe_agent = str(agent_id or "").strip()
        if safe_agent:
            filters.append("t.agent_id = %s")
            params.append(safe_agent)

        safe_keyword = str(keyword or "").strip()
        if safe_keyword:
            filters.append("t.title LIKE %s")
            params.append(f"%{safe_keyword}%")

        if start is not None:
            filters.append("t.created_at >= %s")
            params.append(start)
        if end is not None:
            filters.append("t.created_at < %s")
            params.append(end)

        where_sql = " AND ".join(filters) if filters else "1 = 1"
        safe_page = max(1, int(page or 1))
        safe_page_size = max(1, min(200, int(page_size or 20)))
        offset = (safe_page - 1) * safe_page_size

        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT COUNT(*) AS total FROM da_agent_topic t WHERE {where_sql}",
                    params,
                )
                total_row = cur.fetchone() or {}
                cur.execute(
                    f"""
                    SELECT t.topic_id, t.title,
                           t.current_task_id, t.current_task_status, t.source, t.website_id,
                           t.user_id, u.username AS user_username, u.display_name AS user_display_name,
                           t.external_user_id, t.visitor_id, t.auth_user_id, t.auth_username, t.agent_id, t.agent_snapshot_json,
                           t.permission_mode, t.is_agent_preview, t.digest_target_agent_id, t.digest_context_json,
                           t.parent_topic_id, t.created_at, t.updated_at,
                           COALESCE(stats.message_count, 0) AS message_count,
                           COALESCE(stats.last_message_preview, '') AS last_message_preview
                    FROM da_agent_topic t
                    LEFT JOIN da_user u ON u.id = t.user_id
                    LEFT JOIN (
                        SELECT topic_id,
                               COUNT(*) AS message_count,
                               SUBSTRING_INDEX(
                                   GROUP_CONCAT(COALESCE(NULLIF(content, ''), '') ORDER BY seq_id DESC SEPARATOR '\n'),
                                   '\n',
                                   1
                               ) AS last_message_preview
                        FROM da_agent_message
                        WHERE show_in_ui = 1
                        GROUP BY topic_id
                    ) stats ON stats.topic_id = t.topic_id
                    WHERE {where_sql}
                    ORDER BY t.updated_at DESC, t.created_at DESC
                    LIMIT %s OFFSET %s
                    """,
                    [*params, safe_page_size, offset],
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()

        return {
            "items": [self._normalize_topic_row(row, include_messages=False) for row in rows],
            "total": int(total_row.get("total") or 0),
            "page": safe_page,
            "page_size": safe_page_size,
        }

    def get_topic(self, topic_id: str, context: dict[str, Any] | None = None) -> dict[str, Any] | None:
        self._ensure_ready()
        context_sql, context_params = self._topic_context_predicate(context, alias="t")
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT t.topic_id, t.title,
                           t.current_task_id, t.current_task_status, t.source, t.website_id,
                           t.user_id, u.username AS user_username, u.display_name AS user_display_name,
                           t.external_user_id, t.visitor_id, t.auth_user_id, t.auth_username, t.agent_id, t.agent_snapshot_json,
                           t.permission_mode, t.is_agent_preview, t.digest_target_agent_id, t.digest_context_json,
                           t.parent_topic_id, t.created_at, t.updated_at,
                           COALESCE(stats.message_count, 0) AS message_count,
                           COALESCE(stats.last_message_preview, '') AS last_message_preview
                    FROM da_agent_topic t
                    LEFT JOIN da_user u ON u.id = t.user_id
                    LEFT JOIN (
                        SELECT topic_id,
                               COUNT(*) AS message_count,
                               SUBSTRING_INDEX(
                                   GROUP_CONCAT(COALESCE(NULLIF(content, ''), '') ORDER BY seq_id DESC SEPARATOR '\n'),
                                   '\n',
                                   1
                               ) AS last_message_preview
                        FROM da_agent_message
                        WHERE show_in_ui = 1
                        GROUP BY topic_id
                    ) stats ON stats.topic_id = t.topic_id
                    WHERE t.topic_id = %s
                      AND {context_sql}
                    LIMIT 1
                    """,
                    [topic_id, *context_params],
                )
                row = cur.fetchone()
        finally:
            conn.close()
        if not row:
            return None
        return self._normalize_topic_row(row, include_messages=False)

    def get_topic_permission_mode(self, topic_id: str) -> str:
        """Read the session's current permission mode (latest selection).

        Used at task-execution assembly time so a run honors the mode active on
        its topic without snapshotting it onto the task row.
        """
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT permission_mode FROM da_agent_topic WHERE topic_id = %s LIMIT 1",
                    (topic_id,),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        return normalize_permission_mode((row or {}).get("permission_mode"))

    def get_topic_approved_tools(self, topic_id: str) -> list[str]:
        """Read session-approved non-destructive MCP tool keys for a topic."""
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT approved_tools_json FROM da_agent_topic WHERE topic_id = %s LIMIT 1",
                    (topic_id,),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        raw = _safe_json_load((row or {}).get("approved_tools_json"))
        if not isinstance(raw, list):
            return []
        seen: list[str] = []
        for item in raw:
            key = str(item or "").strip()
            if key and key not in seen:
                seen.append(key)
        return seen

    def add_topic_approved_tool(self, topic_id: str, tool_key: str) -> list[str]:
        """Persist one session-approved MCP tool key (`server_identity:tool_name`)."""
        key = str(tool_key or "").strip()
        if not key:
            return self.get_topic_approved_tools(topic_id)
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT approved_tools_json FROM da_agent_topic WHERE topic_id = %s LIMIT 1 FOR UPDATE",
                    (topic_id,),
                )
                row = cur.fetchone()
                if not row:
                    conn.rollback()
                    return []
                raw = _safe_json_load(row.get("approved_tools_json"))
                items = [str(v).strip() for v in raw if str(v or "").strip()] if isinstance(raw, list) else []
                if key not in items:
                    items.append(key)
                    cur.execute(
                        """
                        UPDATE da_agent_topic
                        SET approved_tools_json = %s,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE topic_id = %s
                        """,
                        (json.dumps(items, ensure_ascii=False), topic_id),
                    )
            conn.commit()
            return items
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def update_topic(
        self,
        topic_id: str,
        *,
        title: str | None = None,
        permission_mode: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        self._ensure_ready()
        if not self.get_topic(topic_id, context=context):
            return None
        assignments: list[str] = []
        params: list[Any] = []
        if title is not None:
            assignments.append("title = %s")
            params.append(title or "新话题")
        if permission_mode is not None:
            assignments.append("permission_mode = %s")
            params.append(normalize_permission_mode(permission_mode))
        if not assignments:
            return self.get_topic(topic_id, context=context)
        assignments.append("updated_at = CURRENT_TIMESTAMP")
        params.append(topic_id)
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    UPDATE da_agent_topic
                    SET {", ".join(assignments)}
                    WHERE topic_id = %s
                    """,
                    tuple(params),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_topic(topic_id, context=context)

    def get_sandbox_lease(self, topic_id: str, capability: str = "terminal") -> dict[str, Any] | None:
        from core.sandbox_lease import get_sandbox_lease_store
        return get_sandbox_lease_store().get_lease(topic_id, capability)

    def delete_topic(self, topic_id: str, context: dict[str, Any] | None = None):
        self._ensure_ready()
        if not self.get_topic(topic_id, context=context):
            return
        from core.sandbox_lease import get_sandbox_lease_store
        from core.sandbox_lifecycle import cleanup_marked_leases
        marked_leases: list[dict[str, Any]] = []
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                # Messages, tasks, queues and checkpoints cascade through their
                # foreign keys; the event log has none, so it goes explicitly.
                # Widget behaviour events are kept on purpose for analysis.
                marked_leases = get_sandbox_lease_store().mark_topic_leases_deleting(cur, [topic_id])
                cur.execute("DELETE FROM da_agent_sdk_record WHERE topic_id = %s", (topic_id,))
                cur.execute("DELETE FROM da_agent_topic WHERE topic_id = %s", (topic_id,))
            conn.commit()
        finally:
            conn.close()
        if marked_leases:
            try:
                cleanup_marked_leases(marked_leases)
            except Exception as exc:
                logger.warning("Failed to cleanup topic sandbox topic_id=%s error=%s", topic_id, exc)
        try:
            delete_topic_workspace(topic_id)
        except Exception as exc:
            logger.warning("Failed to delete topic workspace topic_id=%s error=%s", topic_id, exc)

    def list_topic_messages(self, topic_id: str) -> list[dict[str, Any]]:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT m.message_id, m.topic_id, m.task_id, m.sender_type, m.type, m.status, m.content,
                           m.seq_id, m.usage_json, m.feedback, m.error_json, m.attachments_json, m.fork_blocks_json, m.show_in_ui,
                           m.quoted_topic_id, m.created_at, m.updated_at, task.finished_at
                    FROM da_agent_message m
                    LEFT JOIN da_agent_task task ON task.task_id = m.task_id AND m.sender_type = 'assistant'
                    WHERE m.topic_id = %s AND m.show_in_ui = 1
                    ORDER BY m.seq_id ASC, m.created_at ASC
                    """,
                    (topic_id,),
                )
                rows = cur.fetchall() or []
                history_by_task_id = self._load_task_history_views(conn, self._assistant_task_ids_from_rows(rows))
        finally:
            conn.close()
        return [self._normalize_message_row(row, history=history_by_task_id.get(str(row.get("task_id") or "").strip())) for row in rows]

    def list_topic_messages_page(
        self,
        *,
        topic_id: str,
        page: int = 1,
        page_size: int = 200,
        order: str = "asc",
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._ensure_ready()
        if not self.get_topic(topic_id, context=context):
            return {
                "topic_id": topic_id,
                "page": max(1, int(page or 1)),
                "page_size": max(1, min(500, int(page_size or 200))),
                "order": "desc" if str(order or "").strip().lower() == "desc" else "asc",
                "total": 0,
                "items": [],
            }
        safe_page = max(1, int(page or 1))
        safe_page_size = max(1, min(500, int(page_size or 200)))
        sort_direction = "DESC" if str(order or "").strip().lower() == "desc" else "ASC"
        offset = (safe_page - 1) * safe_page_size
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) AS total
                    FROM da_agent_message
                    WHERE topic_id = %s AND show_in_ui = 1
                    """,
                    (topic_id,),
                )
                total_row = cur.fetchone() or {}
                cur.execute(
                    f"""
                    SELECT m.message_id, m.topic_id, m.task_id, m.sender_type, m.type, m.status, m.content,
                           m.seq_id, m.usage_json, m.feedback, m.error_json, m.attachments_json, m.fork_blocks_json, m.show_in_ui,
                           m.quoted_topic_id, m.created_at, m.updated_at, task.finished_at
                    FROM da_agent_message m
                    LEFT JOIN da_agent_task task ON task.task_id = m.task_id AND m.sender_type = 'assistant'
                    WHERE m.topic_id = %s AND m.show_in_ui = 1
                    ORDER BY m.seq_id {sort_direction}, m.created_at {sort_direction}
                    LIMIT %s OFFSET %s
                    """,
                    (topic_id, safe_page_size, offset),
                )
                rows = cur.fetchall() or []
                history_by_task_id = self._load_task_history_views(conn, self._assistant_task_ids_from_rows(rows))
        finally:
            conn.close()
        return {
            "topic_id": topic_id,
            "page": safe_page,
            "page_size": safe_page_size,
            "order": "desc" if sort_direction == "DESC" else "asc",
            "total": int(total_row.get("total") or 0),
            "items": [
                self._normalize_message_row(
                    row,
                    history=history_by_task_id.get(str(row.get("task_id") or "").strip()),
                )
                for row in rows
            ],
        }

    def _insert_user_message_cur(
        self,
        cur,
        *,
        topic_id: str,
        task_id: str,
        content: str,
        quoted_topic_id: str | None = None,
    ) -> str:
        message_id = _new_id("msg")
        seq_id = self._next_topic_seq(cur, topic_id)
        cur.execute(
            """
            INSERT INTO da_agent_message (
                message_id, topic_id, task_id, sender_type, type, status, content,
                seq_id, usage_json, error_json, show_in_ui, quoted_topic_id
            ) VALUES (%s, %s, %s, 'user', 'chat', 'success', %s, %s, NULL, NULL, 1, %s)
            """,
            (message_id, topic_id, task_id, content or "", seq_id, str(quoted_topic_id or "").strip() or None),
        )
        return message_id

    def _insert_assistant_placeholder_cur(
        self,
        cur,
        *,
        topic_id: str,
        task_id: str,
        status: str = "waiting",
    ) -> tuple[str, int]:
        message_id = _new_id("msg")
        seq_id = self._next_topic_seq(cur, topic_id)
        cur.execute(
            """
            INSERT INTO da_agent_message (
                message_id, topic_id, task_id, sender_type, type, status, content,
                seq_id, usage_json, error_json, show_in_ui
            ) VALUES (%s, %s, %s, 'assistant', 'assistant', %s, '', %s, NULL, NULL, 1)
            """,
            (message_id, topic_id, task_id, status, seq_id),
        )
        return message_id, seq_id

    def append_user_message(
        self,
        *,
        topic_id: str,
        task_id: str,
        content: str,
        quoted_topic_id: str | None = None,
    ) -> dict[str, Any]:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                message_id = self._insert_user_message_cur(
                    cur,
                    topic_id=topic_id,
                    task_id=task_id,
                    content=content,
                    quoted_topic_id=quoted_topic_id,
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message(message_id) or {}

    def ensure_assistant_message(self, *, topic_id: str, task_id: str, status: str) -> dict[str, Any]:
        existing = self.get_assistant_message(task_id)
        if existing:
            if status and existing.get("status") != status:
                logger.info(
                    "message.assistant.ensure_update task_id=%s topic_id=%s old_status=%s new_status=%s message_id=%s",
                    task_id,
                    topic_id,
                    str(existing.get("status") or ""),
                    status,
                    str(existing.get("message_id") or ""),
                )
                self.update_assistant_message(
                    topic_id=topic_id,
                    task_id=task_id,
                    status=status,
                    content=str(existing.get("content") or ""),
                    usage=existing.get("usage"),
                    error=existing.get("error"),
                )
            return self.get_assistant_message(task_id) or existing

        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                message_id, seq_id = self._insert_assistant_placeholder_cur(
                    cur, topic_id=topic_id, task_id=task_id, status=status
                )
            conn.commit()
        finally:
            conn.close()
        logger.info(
            "message.assistant.created task_id=%s topic_id=%s message_id=%s status=%s seq_id=%s",
            task_id,
            topic_id,
            message_id,
            status,
            seq_id,
        )
        return self.get_message(message_id) or {}

    def update_assistant_message(
        self,
        *,
        topic_id: str,
        task_id: str,
        status: str,
        content: str,
        usage: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        attachments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        self._ensure_ready()
        usage_json = json.dumps(usage, ensure_ascii=False, default=_json_default) if usage else None
        error_json = json.dumps(error, ensure_ascii=False, default=_json_default) if error else None
        # None means "leave the column untouched" so status-only updates
        # (ensure_assistant_message, error paths) never wipe persisted attachments.
        set_attachments = attachments is not None
        attachments_json = (
            json.dumps(list(attachments), ensure_ascii=False, default=_json_default) if set_attachments else None
        )
        attachments_clause = "attachments_json = %s," if set_attachments else ""
        params: list[Any] = [status, content or "", usage_json, error_json]
        if set_attachments:
            params.append(attachments_json)
        params.extend([topic_id, task_id])
        conn = self._connect(database=self._schema_name())
        affected = 0
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    UPDATE da_agent_message
                    SET status = %s,
                        content = %s,
                        usage_json = %s,
                        error_json = %s,
                        {attachments_clause}
                        updated_at = CURRENT_TIMESTAMP
                    WHERE topic_id = %s
                      AND task_id = %s
                      AND sender_type = 'assistant'
                      AND show_in_ui = 1
                    ORDER BY seq_id ASC
                    LIMIT 1
                    """,
                    params,
                )
                affected = cur.rowcount
            conn.commit()
        finally:
            conn.close()
        logger.info(
            "message.assistant.updated task_id=%s topic_id=%s status=%s affected=%s content_len=%s usage_set=%s error_code=%s attachments_update=%s attachments_count=%s",
            task_id,
            topic_id,
            status,
            affected,
            len(str(content or "")),
            bool(usage),
            str((error or {}).get("code") or ""),
            set_attachments,
            len(attachments or []) if set_attachments else 0,
        )
        return self.get_assistant_message(task_id) or {}

    def get_assistant_message(self, task_id: str) -> dict[str, Any] | None:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT m.message_id, m.topic_id, m.task_id, m.sender_type, m.type, m.status, m.content,
                           m.seq_id, m.usage_json, m.feedback, m.error_json, m.attachments_json, m.show_in_ui,
                           m.quoted_topic_id, m.created_at, m.updated_at, task.finished_at
                    FROM da_agent_message m
                    LEFT JOIN da_agent_task task ON task.task_id = m.task_id
                    WHERE m.task_id = %s AND m.sender_type = 'assistant' AND m.show_in_ui = 1
                    ORDER BY m.seq_id ASC
                    LIMIT 1
                    """,
                    (task_id,),
                )
                row = cur.fetchone()
                history_by_task_id = self._load_task_history_views(conn, [task_id]) if row else {}
        finally:
            conn.close()
        return self._normalize_message_row(row, history=history_by_task_id.get(task_id)) if row else None

    def list_message_feedback(
        self,
        *,
        agent_id: str | None = None,
        feedback: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Rated answers for the admin 用户反馈 menu, newest rating first.

        Admin-only and unscoped by design: it reads ratings across all users and
        both sources. The question is the first user message of the same task.
        """
        self._ensure_ready()
        where = ["m.sender_type = 'assistant'", "m.show_in_ui = 1", "m.feedback IN ('like', 'dislike')"]
        params: list[Any] = []
        if agent_id:
            where.append("COALESCE(NULLIF(k.agent_id, ''), t.agent_id) = %s")
            params.append(agent_id)
        if start is not None:
            where.append("COALESCE(m.feedback_at, m.updated_at) >= %s")
            params.append(start)
        if end is not None:
            where.append("COALESCE(m.feedback_at, m.updated_at) < %s")
            params.append(end)
        base_where = " AND ".join(where)
        list_where = base_where + (" AND m.feedback = %s" if feedback else "")
        list_params = [*params, *([feedback] if feedback else [])]
        page = max(1, int(page or 1))
        page_size = min(100, max(1, int(page_size or 20)))
        joins = """
            FROM da_agent_message m
            JOIN da_agent_topic t ON t.topic_id = m.topic_id
            LEFT JOIN da_user u ON u.id = t.user_id
            LEFT JOIN da_agent_task k ON k.task_id = m.task_id
        """
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT m.feedback, COUNT(*) AS n {joins} WHERE {base_where} GROUP BY m.feedback", params)
                counts = {str(row["feedback"]): int(row["n"]) for row in cur.fetchall() or []}
                cur.execute(f"SELECT COUNT(*) AS n {joins} WHERE {list_where}", list_params)
                total = int((cur.fetchone() or {}).get("n") or 0)
                cur.execute(
                    f"""
                    SELECT m.message_id, m.topic_id, m.task_id, m.feedback,
                           COALESCE(m.feedback_at, m.updated_at) AS feedback_at,
                           LEFT(m.content, 300) AS answer,
                           t.title, t.source, t.website_id,
                           t.user_id, u.username AS user_username, u.display_name AS user_display_name,
                           t.auth_user_id, t.auth_username, t.external_user_id,
                           COALESCE(NULLIF(k.agent_id, ''), t.agent_id) AS agent_id,
                           (SELECT LEFT(u2.content, 300) FROM da_agent_message u2
                             WHERE u2.task_id = m.task_id AND u2.sender_type = 'user'
                             ORDER BY u2.seq_id ASC, u2.created_at ASC LIMIT 1) AS question
                    {joins}
                    WHERE {list_where}
                    ORDER BY feedback_at DESC, m.message_id DESC
                    LIMIT %s OFFSET %s
                    """,
                    [*list_params, page_size, (page - 1) * page_size],
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()
        items = []
        for row in rows:
            raw_uid = row.get("user_id")
            uid = int(raw_uid) if raw_uid is not None else None
            display = (
                str(row.get("user_display_name") or "").strip()
                or str(row.get("user_username") or "").strip()
                or str(row.get("auth_username") or "").strip()
                or str(row.get("auth_user_id") or "").strip()
                or str(row.get("external_user_id") or "").strip()
                or None
            )
            items.append(
                {
                    "message_id": str(row.get("message_id") or ""),
                    "topic_id": str(row.get("topic_id") or ""),
                    "task_id": str(row.get("task_id") or "") or None,
                    "agent_id": str(row.get("agent_id") or ""),
                    "feedback": str(row.get("feedback") or ""),
                    "feedback_at": to_rfc3339(row.get("feedback_at")),
                    "question": str(row.get("question") or ""),
                    "answer": str(row.get("answer") or ""),
                    "topic_title": str(row.get("title") or ""),
                    "source": str(row.get("source") or "web"),
                    "website_id": str(row.get("website_id") or "") or None,
                    "user_id": uid,
                    "legacy_user_id": str(row.get("auth_user_id") or row.get("external_user_id") or "") or None,
                    "user_display_name": display,
                }
            )
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "likes": counts.get("like", 0),
            "dislikes": counts.get("dislike", 0),
        }

    def get_message(self, message_id: str, context: dict[str, Any] | None = None) -> dict[str, Any] | None:
        self._ensure_ready()
        context_sql, context_params = self._topic_context_predicate(context, alias="t")
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT m.message_id, m.topic_id, m.task_id, m.sender_type, m.type, m.status, m.content,
                           m.seq_id, m.usage_json, m.feedback, m.error_json, m.attachments_json, m.show_in_ui,
                           m.quoted_topic_id, m.created_at, m.updated_at, task.finished_at
                    FROM da_agent_message m
                    JOIN da_agent_topic t ON t.topic_id = m.topic_id
                    LEFT JOIN da_agent_task task ON task.task_id = m.task_id AND m.sender_type = 'assistant'
                    WHERE m.message_id = %s
                      AND {context_sql}
                    LIMIT 1
                    """,
                    [message_id, *context_params],
                )
                row = cur.fetchone()
                history_by_task_id = {}
                if row and str(row.get("sender_type") or "") == "assistant":
                    task_id = str(row.get("task_id") or "").strip()
                    history_by_task_id = self._load_task_history_views(conn, [task_id]) if task_id else {}
        finally:
            conn.close()
        return (
            self._normalize_message_row(
                row,
                history=history_by_task_id.get(str(row.get("task_id") or "").strip()),
            )
            if row
            else None
        )

    def update_message_feedback(
        self,
        *,
        topic_id: str,
        message_id: str,
        feedback: str,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        self._ensure_ready()
        safe_feedback = str(feedback or "").strip()
        if safe_feedback not in {"", "like", "dislike"}:
            raise ValueError("feedback must be like, dislike, or empty")

        context_sql, context_params = self._topic_context_predicate(context, alias="t")
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT m.message_id
                    FROM da_agent_message m
                    JOIN da_agent_topic t ON t.topic_id = m.topic_id
                    WHERE m.topic_id = %s
                      AND m.message_id = %s
                      AND m.sender_type = 'assistant'
                      AND m.show_in_ui = 1
                      AND {context_sql}
                    LIMIT 1
                    """,
                    [topic_id, message_id, *context_params],
                )
                if not cur.fetchone():
                    conn.commit()
                    return None

                cur.execute(
                    """
                    UPDATE da_agent_message
                    SET feedback = %s,
                        feedback_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE topic_id = %s
                      AND message_id = %s
                      AND sender_type = 'assistant'
                      AND show_in_ui = 1
                    LIMIT 1
                    """,
                    (safe_feedback, topic_id, message_id),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message(message_id, context=context)

    def find_task_by_request_key(self, request_key: str) -> dict[str, Any] | None:
        """The task an idempotent client request created, if any."""
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT task_id FROM da_agent_task WHERE request_key = %s", (request_key,))
                row = cur.fetchone()
        finally:
            conn.close()
        return self.get_task(row["task_id"]) if row else None

    def _insert_task_cur(
        self,
        cur,
        *,
        topic_id: str,
        prompt: str,
        provider_id: str,
        model: str,
        timeout_seconds: int,
        sql_read_timeout_seconds: int,
        sql_write_timeout_seconds: int,
        snapshot: dict[str, Any],
        source_queue_id: str | None = None,
        source_schedule_id: str | None = None,
        source_schedule_log_id: str | None = None,
        interactive: bool = True,
        request_key: str | None = None,
        parent_task_id: str | None = None,
        delegation_no: int | None = None,
        routing: dict[str, Any] | None = None,
    ) -> str:
        agent_id = str(snapshot.get("agent_id") or DEFAULT_AGENT_ID)
        task_id = _new_id("task")
        routing_json = _json_dump(routing) if isinstance(routing, dict) else None
        cur.execute(
            """
            INSERT INTO da_agent_task (
                task_id, topic_id, source_queue_id, source_schedule_id, source_schedule_log_id,
                task_status, prompt, provider_id, model_name, agent_id, agent_snapshot_json,
                timeout_seconds, sql_read_timeout_seconds,
                sql_write_timeout_seconds, interactive, request_key,
                parent_task_id, delegation_no, routing_json
            ) VALUES (%s, %s, %s, %s, %s, 'waiting', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                task_id,
                topic_id,
                source_queue_id,
                source_schedule_id,
                source_schedule_log_id,
                prompt or "",
                provider_id or "",
                model or "",
                agent_id,
                _json_dump(snapshot),
                int(timeout_seconds or 0),
                int(sql_read_timeout_seconds or 0),
                int(sql_write_timeout_seconds or 0),
                1 if interactive else 0,
                request_key,
                str(parent_task_id or "").strip() or None,
                int(delegation_no) if delegation_no is not None else None,
                routing_json,
            ),
        )
        cur.execute(
            """
            UPDATE da_agent_topic
            SET current_task_id = %s,
                current_task_status = 'waiting',
                updated_at = CURRENT_TIMESTAMP
            WHERE topic_id = %s
            """,
            (task_id, topic_id),
        )
        return task_id

    def create_task(
        self,
        *,
        topic_id: str,
        prompt: str,
        provider_id: str,
        model: str,
        timeout_seconds: int,
        sql_read_timeout_seconds: int,
        sql_write_timeout_seconds: int,
        source_queue_id: str | None = None,
        source_schedule_id: str | None = None,
        source_schedule_log_id: str | None = None,
        agent_snapshot: dict[str, Any] | None = None,
        interactive: bool = True,
        request_key: str | None = None,
        routing: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._ensure_ready()
        topic = self.get_topic(topic_id) or {}
        snapshot = normalize_agent_snapshot(agent_snapshot or topic.get("agent_snapshot") or default_agent_payload())
        agent_id = str(snapshot.get("agent_id") or DEFAULT_AGENT_ID)
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                task_id = self._insert_task_cur(
                    cur,
                    topic_id=topic_id,
                    prompt=prompt,
                    provider_id=provider_id,
                    model=model,
                    timeout_seconds=timeout_seconds,
                    sql_read_timeout_seconds=sql_read_timeout_seconds,
                    sql_write_timeout_seconds=sql_write_timeout_seconds,
                    snapshot=snapshot,
                    source_queue_id=source_queue_id,
                    source_schedule_id=source_schedule_id,
                    source_schedule_log_id=source_schedule_log_id,
                    interactive=interactive,
                    request_key=request_key,
                    routing=routing,
                )
            conn.commit()
        finally:
            conn.close()
        logger.info(
            "task.store.created task_id=%s topic_id=%s agent_id=%s provider=%s model=%s timeout=%s sql_read_timeout=%s source_queue_id=%s source_schedule_id=%s",
            task_id,
            topic_id,
            agent_id,
            provider_id or "",
            model or "",
            int(timeout_seconds or 0),
            int(sql_read_timeout_seconds or 0),
            bool(source_queue_id),
            bool(source_schedule_id),
        )
        return self.get_task(task_id) or {}

    def get_task(self, task_id: str, context: dict[str, Any] | None = None) -> dict[str, Any] | None:
        self._ensure_ready()
        context_sql, context_params = self._topic_context_predicate(context, alias="topic")
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT task.task_id, task.topic_id, task.source_queue_id,
                           task.source_schedule_id, task.source_schedule_log_id,
                           task.task_status, task.prompt, task.provider_id, task.model_name,
                           task.agent_id, task.agent_snapshot_json,
                           task.timeout_seconds,
                           task.sql_read_timeout_seconds, task.sql_write_timeout_seconds,
                           task.cancel_requested_at, task.started_at,
                           task.heartbeat_at, task.finished_at, task.error_json,
                           task.created_at, task.updated_at, task.interactive, task.request_key,
                           task.parent_task_id, task.delegation_no, task.routing_json
                    FROM da_agent_task task
                    JOIN da_agent_topic topic ON topic.topic_id = task.topic_id
                    WHERE task.task_id = %s
                      AND {context_sql}
                    LIMIT 1
                    """,
                    [task_id, *context_params],
                )
                row = cur.fetchone()
        finally:
            conn.close()
        return self._normalize_task_row(row) if row else None

    def list_waiting_tasks(self, *, limit: int = 20) -> list[dict[str, Any]]:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT task_id, topic_id, source_queue_id, source_schedule_id, source_schedule_log_id,
                           task_status, prompt, provider_id, model_name,
                           agent_id, agent_snapshot_json,
                           timeout_seconds, sql_read_timeout_seconds,
                           sql_write_timeout_seconds, cancel_requested_at, started_at,
                           heartbeat_at, finished_at, error_json, created_at, updated_at,
                           interactive, request_key, parent_task_id, delegation_no, routing_json
                    FROM da_agent_task
                    WHERE task_status = 'waiting'
                      AND finished_at IS NULL
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (max(1, limit),),
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()
        return [self._normalize_task_row(row) for row in rows]

    def list_running_tasks(self, *, limit: int = 20) -> list[dict[str, Any]]:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT task_id, topic_id, source_queue_id, source_schedule_id, source_schedule_log_id,
                           task_status, prompt, provider_id, model_name,
                           agent_id, agent_snapshot_json,
                           timeout_seconds, sql_read_timeout_seconds,
                           sql_write_timeout_seconds, cancel_requested_at, started_at,
                           heartbeat_at, finished_at, error_json, created_at, updated_at,
                           interactive, request_key, parent_task_id, delegation_no, routing_json
                    FROM da_agent_task
                    WHERE task_status = 'running'
                      AND finished_at IS NULL
                    ORDER BY updated_at ASC
                    LIMIT %s
                    """,
                    (max(1, limit),),
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()
        return [self._normalize_task_row(row) for row in rows]

    def list_parked_tasks(self, *, limit: int = 20) -> list[dict[str, Any]]:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT task_id, topic_id, source_queue_id, source_schedule_id, source_schedule_log_id,
                           task_status, prompt, provider_id, model_name,
                           agent_id, agent_snapshot_json,
                           timeout_seconds, sql_read_timeout_seconds,
                           sql_write_timeout_seconds, cancel_requested_at, started_at,
                           heartbeat_at, finished_at, error_json, created_at, updated_at,
                           interactive, request_key, parent_task_id, delegation_no, routing_json
                    FROM da_agent_task
                    WHERE task_status IN ('waiting_permission', 'waiting_input')
                      AND finished_at IS NULL
                    ORDER BY updated_at ASC
                    LIMIT %s
                    """,
                    (max(1, limit),),
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()
        return [self._normalize_task_row(row) for row in rows]

    def record_task_system_prompt(self, task_id: str, content: str) -> str | None:
        """Store the effective system prompt once per content and point the task at it.

        Returns the content hash, or ``None`` when the task row does not exist; in
        that case nothing is written, so no orphan prompt is left behind.
        """
        self._ensure_ready()
        encoded = str(content or "").encode("utf-8")
        if len(encoded) > SYSTEM_PROMPT_MAX_BYTES:
            # INSERT IGNORE would truncate silently and leave a hash that no longer
            # matches the stored text.
            raise ValueError(f"system prompt is {len(encoded)} bytes, above the {SYSTEM_PROMPT_MAX_BYTES} limit")
        prompt_sha256 = hashlib.sha256(encoded).hexdigest()
        conn = self._connect(database=self._schema_name(), io_timeout_seconds=SYSTEM_PROMPT_IO_TIMEOUT_SECONDS)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM da_agent_task WHERE task_id = %s FOR UPDATE", (task_id,))
                if not cur.fetchone():
                    conn.rollback()
                    logger.warning("task.system_prompt.task_missing task_id=%s", task_id)
                    return None
                cur.execute(
                    """
                    INSERT IGNORE INTO da_system_prompt (prompt_sha256, content, byte_length)
                    VALUES (%s, %s, %s)
                    """,
                    (prompt_sha256, str(content or ""), len(encoded)),
                )
                cur.execute(
                    """
                    UPDATE da_agent_task
                    SET system_prompt_sha256 = %s
                    WHERE task_id = %s
                    """,
                    (prompt_sha256, task_id),
                )
            conn.commit()
        finally:
            conn.close()
        return prompt_sha256

    def get_task_system_prompt(self, task_id: str) -> dict[str, Any] | None:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT t.task_id, p.prompt_sha256, p.byte_length, p.created_at, p.content
                    FROM da_agent_task t
                    JOIN da_system_prompt p ON p.prompt_sha256 = t.system_prompt_sha256
                    WHERE t.task_id = %s
                    """,
                    (task_id,),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        if not row:
            return None
        return {
            "task_id": str(row.get("task_id") or ""),
            "prompt_sha256": str(row.get("prompt_sha256") or ""),
            "byte_length": int(row.get("byte_length") or 0),
            "created_at": to_rfc3339(row.get("created_at")) or None,
            "content": str(row.get("content") or ""),
        }

    def mark_task_running(self, task_id: str) -> dict[str, Any] | None:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        task_affected = 0
        topic_affected = 0
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE da_agent_task
                    SET task_status = 'running',
                        started_at = COALESCE(started_at, CURRENT_TIMESTAMP),
                        heartbeat_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE task_id = %s
                    """,
                    (task_id,),
                )
                task_affected = cur.rowcount
                cur.execute(
                    """
                    UPDATE da_agent_topic t
                    JOIN da_agent_task k ON k.topic_id = t.topic_id
                    SET t.current_task_status = 'running',
                        t.updated_at = CURRENT_TIMESTAMP
                    WHERE k.task_id = %s
                      AND t.current_task_id = k.task_id
                    """,
                    (task_id,),
                )
                topic_affected = cur.rowcount
                cur.execute(
                    """
                    UPDATE da_agent_message_schedule_log
                    SET status = 'running'
                    WHERE task_id = %s AND finished_at IS NULL
                    """,
                    (task_id,),
                )
                cur.execute(
                    "SELECT parent_task_id FROM da_agent_task WHERE task_id = %s LIMIT 1",
                    (task_id,),
                )
                child_meta = cur.fetchone() or {}
                parent_task_id = str(child_meta.get("parent_task_id") or "").strip()
                if parent_task_id:
                    cur.execute(
                        "SELECT task_status, routing_json FROM da_agent_task WHERE task_id = %s LIMIT 1",
                        (parent_task_id,),
                    )
                    parent_row = cur.fetchone() or {}
                    parent_routing = _safe_json_load(parent_row.get("routing_json")) or {}
                    active = parent_routing.get("active_delegation") if isinstance(parent_routing, dict) else None
                    if (
                        str(parent_row.get("task_status") or "") == "waiting_child"
                        and isinstance(active, dict)
                        and str(active.get("child_task_id") or "") == task_id
                    ):
                        cur.execute(
                            """
                            UPDATE da_agent_message_schedule_log
                            SET status = 'running'
                            WHERE task_id = %s AND finished_at IS NULL
                            """,
                            (parent_task_id,),
                        )
            conn.commit()
        finally:
            conn.close()
        logger.info(
            "task.store.running task_id=%s task_affected=%s topic_affected=%s",
            task_id,
            task_affected,
            topic_affected,
        )
        return self.get_task(task_id)

    def set_task_status(self, task_id: str, status: str) -> dict[str, Any] | None:
        """Set a non-terminal in-flight status (e.g. ``waiting_permission`` while
        a run waits at a confirmation, then back to ``running``).

        Terminal transitions go through the dedicated finalize paths; this is for
        reversible in-flight states only.
        """
        self._ensure_ready()
        safe_status = str(status or "running")
        conn = self._connect(database=self._schema_name())
        task_affected = 0
        topic_affected = 0
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE da_agent_task
                    SET task_status = %s,
                        heartbeat_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE task_id = %s
                    """,
                    (safe_status, task_id),
                )
                task_affected = cur.rowcount
                cur.execute(
                    """
                    UPDATE da_agent_topic t
                    JOIN da_agent_task k ON k.topic_id = t.topic_id
                    SET t.current_task_status = %s,
                        t.updated_at = CURRENT_TIMESTAMP
                    WHERE k.task_id = %s
                      AND t.current_task_id = k.task_id
                    """,
                    (safe_status, task_id),
                )
                topic_affected = cur.rowcount
            conn.commit()
        finally:
            conn.close()
        logger.info(
            "task.store.status_set task_id=%s status=%s task_affected=%s topic_affected=%s",
            task_id,
            safe_status,
            task_affected,
            topic_affected,
        )
        return self.get_task(task_id)

    def get_current_permission_interaction(self, *, task_id: str, request_id: str) -> dict[str, Any] | None:
        return self._get_interaction(task_id=task_id, request_id=request_id, kind="permission")

    def append_permission_decision_if_waiting(
        self,
        *,
        task_id: str,
        request_id: str,
        decision: str,
        note: str = "",
        decided_at: str = "",
        source: str = "user",
        remember: str | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "request_id": str(request_id),
            "decision": normalize_permission_decision(decision),
            "note": str(note or ""),
            "decided_at": decided_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": str(source or "user"),
        }
        if remember:
            payload["remember"] = str(remember)
        return self._append_interaction_if_waiting(
            task_id=task_id,
            request_id=request_id,
            kind="permission",
            waiting_status="waiting_permission",
            payload=payload,
        )

    def get_current_question_interaction(self, *, task_id: str, request_id: str) -> dict[str, Any] | None:
        return self._get_interaction(task_id=task_id, request_id=request_id, kind="question")

    def append_question_answer_if_waiting(
        self,
        *,
        task_id: str,
        request_id: str,
        answers: Any,
        answered_at: str = "",
        source: str = "user",
    ) -> str:
        return self._append_interaction_if_waiting(
            task_id=task_id,
            request_id=request_id,
            kind="question",
            waiting_status="waiting_input",
            payload={
                "request_id": str(request_id),
                "answers": answers if isinstance(answers, list) else [],
                "answered_at": answered_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "source": str(source or "user"),
            },
        )

    def _get_interaction(self, *, task_id: str, request_id: str, kind: str) -> dict[str, Any] | None:
        request_id = str(request_id or "").strip()
        if not request_id:
            return None
        if kind == "permission":
            request_type = "permission_request"
            resolved_type = "permission_decision"
        else:
            request_type = "question_request"
            resolved_type = "question_answer"
        rows = self._fetch_interaction_rows(task_id=task_id, record_types=(request_type, resolved_type))
        return self._interaction_from_rows(rows, request_id=request_id, kind=kind)

    def _append_interaction_if_waiting(
        self,
        *,
        task_id: str,
        request_id: str,
        kind: str,
        waiting_status: str,
        payload: dict[str, Any],
    ) -> str:
        self._ensure_ready()
        request_id = str(request_id or "").strip()
        if not request_id:
            return "not_found"
        if kind == "permission":
            request_type = "permission_request"
            resolved_type = "permission_decision"
        else:
            request_type = "question_request"
            resolved_type = "question_answer"
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT parent_task_id FROM da_agent_task WHERE task_id = %s LIMIT 1",
                    (task_id,),
                )
                peek = cur.fetchone() or {}
                conn.rollback()
                parent_task_id = str(peek.get("parent_task_id") or "").strip() or None
                parent_row = None
                if parent_task_id:
                    cur.execute(
                        """
                        SELECT topic_id, task_status, cancel_requested_at, routing_json
                        FROM da_agent_task
                        WHERE task_id = %s
                        LIMIT 1
                        FOR UPDATE
                        """,
                        (parent_task_id,),
                    )
                    parent_row = cur.fetchone()
                cur.execute(
                    """
                    SELECT topic_id, task_status, cancel_requested_at, agent_id, agent_snapshot_json
                    FROM da_agent_task
                    WHERE task_id = %s
                    LIMIT 1
                    FOR UPDATE
                    """,
                    (task_id,),
                )
                task_row = cur.fetchone()
                if not task_row:
                    conn.rollback()
                    return "not_found"
                cur.execute(
                    """
                    SELECT id, topic_id, turn_index, record_type, data
                    FROM da_agent_sdk_record
                    WHERE task_id = %s
                      AND record_type IN (%s, %s)
                    ORDER BY id ASC
                    LIMIT 500
                    """,
                    (task_id, request_type, resolved_type),
                )
                interaction = self._interaction_from_rows(cur.fetchall() or [], request_id=request_id, kind=kind)
                if not interaction:
                    conn.rollback()
                    return "not_found"
                if str(interaction.get("status") or "") == "resolved":
                    conn.rollback()
                    return "already_resolved"
                if str(task_row.get("task_status") or "") != waiting_status or task_row.get("cancel_requested_at") is not None:
                    conn.rollback()
                    return "status_mismatch"
                if parent_task_id:
                    parent_routing = _safe_json_load((parent_row or {}).get("routing_json")) or {}
                    active = parent_routing.get("active_delegation") if isinstance(parent_routing, dict) else None
                    if (
                        not parent_row
                        or str(parent_row.get("task_status") or "") != "waiting_child"
                        or parent_row.get("cancel_requested_at") is not None
                        or not isinstance(active, dict)
                        or str(active.get("child_task_id") or "") != task_id
                    ):
                        conn.rollback()
                        return "status_mismatch"
                cur.execute(
                    """
                    INSERT INTO da_agent_sdk_record (topic_id, task_id, turn_index, record_type, event_type, data)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        str(interaction.get("topic_id") or ""),
                        task_id,
                        int(interaction.get("turn_index") or 0),
                        resolved_type,
                        None,
                        json.dumps(payload, ensure_ascii=False, default=_json_default),
                    ),
                )
                cur.execute("SELECT topic_id,state_json FROM da_agent_session_checkpoint WHERE task_id=%s FOR UPDATE", (task_id,))
                checkpoint = cur.fetchone()
                if not checkpoint:
                    conn.rollback()
                    return "status_mismatch"
                state = _safe_json_load(checkpoint["state_json"]) or {}
                interaction_state = state.get("interaction") or {}
                if interaction_state.get("request_id") != request_id:
                    conn.rollback()
                    return "status_mismatch"
                interaction_state["result"] = payload
                if interaction_state.get("kind") == "plan":
                    state["plan_approved"] = payload.get("decision") == "allow"
                cur.execute("UPDATE da_agent_session_checkpoint SET state_json=%s WHERE topic_id=%s", (_json_dump(state),checkpoint["topic_id"]))
                cur.execute("UPDATE da_agent_task SET task_status='waiting' WHERE task_id=%s", (task_id,))
                cur.execute("UPDATE da_agent_topic SET current_task_status='waiting' WHERE current_task_id=%s", (task_id,))
                cur.execute(
                    "UPDATE da_agent_message_schedule_log SET status='running' WHERE task_id=%s AND finished_at IS NULL",
                    (task_id,),
                )
                if parent_task_id and parent_row:
                    snap = _safe_json_load(task_row.get("agent_snapshot_json")) or {}
                    projected_decision = {
                        **payload,
                        "child_task_id": task_id,
                        "child_topic_id": str(task_row.get("topic_id") or ""),
                        "agent_id": str(task_row.get("agent_id") or snap.get("agent_id") or ""),
                        "agent_name": str(snap.get("name") or task_row.get("agent_id") or ""),
                    }
                    cur.execute(
                        """
                        INSERT INTO da_agent_sdk_record (topic_id, task_id, turn_index, record_type, event_type, data)
                        VALUES (%s, %s, 0, %s, NULL, %s)
                        """,
                        (
                            str(parent_row["topic_id"]),
                            parent_task_id,
                            resolved_type,
                            json.dumps(projected_decision, ensure_ascii=False, default=_json_default),
                        ),
                    )
                    cur.execute(
                        "UPDATE da_agent_message_schedule_log SET status='running' WHERE task_id=%s AND finished_at IS NULL",
                        (parent_task_id,),
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return "appended"

    def _fetch_interaction_rows(self, *, task_id: str, record_types: tuple[str, str]) -> list[dict[str, Any]]:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, topic_id, turn_index, record_type, data
                    FROM da_agent_sdk_record
                    WHERE task_id = %s
                      AND record_type IN (%s, %s)
                    ORDER BY id ASC
                    LIMIT 500
                    """,
                    (task_id, record_types[0], record_types[1]),
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()
        return list(rows)

    def _interaction_from_rows(self, rows: list[dict[str, Any]], *, request_id: str, kind: str) -> dict[str, Any] | None:
        request: dict[str, Any] | None = None
        resolved: dict[str, Any] | None = None
        if kind == "permission":
            request_type = "permission_request"
            resolved_type = "permission_decision"
        else:
            request_type = "question_request"
            resolved_type = "question_answer"
        for row in rows:
            data = _safe_json_load(row.get("data")) or {}
            if str(data.get("request_id") or "") != request_id:
                continue
            record_type = str(row.get("record_type") or "")
            if record_type == request_type:
                request = {
                    "request_id": request_id,
                    "topic_id": str(row.get("topic_id") or ""),
                    "turn_index": int(row.get("turn_index") or 0),
                    "status": "pending",
                }
                if kind == "permission":
                    request.update(
                        {
                            "tool_name": str(data.get("tool_name") or ""),
                            "risk_level": str(data.get("risk_level") or ""),
                            "title": str(data.get("title") or ""),
                            "summary": str(data.get("summary") or ""),
                            "payload_preview": data.get("payload_preview"),
                            "destructive": bool(data.get("destructive")),
                            "tool_call_id": str(data.get("tool_call_id") or ""),
                        }
                    )
                else:
                    questions = data.get("questions")
                    request["questions"] = questions if isinstance(questions, list) else []
                request["deadline_at"] = str(data.get("deadline_at") or "")
            elif record_type == resolved_type:
                resolved = {
                    "request_id": request_id,
                    "topic_id": str(row.get("topic_id") or ""),
                    "turn_index": int(row.get("turn_index") or 0),
                    "status": "resolved",
                }
                if kind == "permission":
                    resolved.update(
                        {
                            "decision": str(data.get("decision") or ""),
                            "note": str(data.get("note") or ""),
                            "decided_at": str(data.get("decided_at") or ""),
                        }
                    )
                else:
                    answers = data.get("answers")
                    resolved.update(
                        {
                            "answers": answers if isinstance(answers, list) else [],
                            "answered_at": str(data.get("answered_at") or ""),
                        }
                    )
                resolved["source"] = str(data.get("source") or "user")
        if resolved:
            if request:
                resolved.setdefault("topic_id", request.get("topic_id"))
                resolved.setdefault("turn_index", request.get("turn_index"))
            return resolved
        return request

    def heartbeat_task(self, task_id: str):
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE da_agent_task
                    SET heartbeat_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE task_id = %s
                    """,
                    (task_id,),
                )
            conn.commit()
        finally:
            conn.close()

    def _lock_task_cur(self, cur, task_id: str) -> dict[str, Any] | None:
        cur.execute(
            "SELECT task_id, topic_id, task_status, finished_at, cancel_requested_at, "
            "parent_task_id, delegation_no, agent_id, agent_snapshot_json, timeout_seconds, "
            "routing_json, source_queue_id, source_schedule_id, source_schedule_log_id "
            "FROM da_agent_task WHERE task_id = %s LIMIT 1 FOR UPDATE",
            (task_id,),
        )
        return cur.fetchone()

    def finish_task(self, *, task_id: str, task_status: str, error: dict[str, Any] | None = None) -> dict[str, Any] | None:
        self._ensure_ready()
        downstream_status = to_downstream_status(task_status)
        conn = self._connect(database=self._schema_name())
        task_affected = 0
        source_queue_id = source_schedule_id = source_schedule_log_id = None
        wake_parent_task_id: str | None = None
        try:
            with conn.cursor() as cur:
                task_row = self._lock_task_cur(cur, task_id)
                parent_task_id = str((task_row or {}).get("parent_task_id") or "").strip() or None
                parent_row = None
                if parent_task_id:
                    # Release the child lock and re-acquire in parent->child order
                    # so concurrent cancel/settle cannot deadlock.
                    conn.rollback()
                    parent_row = self._lock_task_cur(cur, parent_task_id)
                    task_row = self._lock_task_cur(cur, task_id)
                if task_row:
                    source_queue_id = str(task_row.get("source_queue_id") or "") or None
                    source_schedule_id = str(task_row.get("source_schedule_id") or "") or None
                    source_schedule_log_id = str(task_row.get("source_schedule_log_id") or "") or None
                    task_affected = self._finalize_task_cur(
                        cur, task_row=task_row, task_status=task_status, error=error, only_if_unfinished=bool(parent_task_id),
                    )
                    if task_affected > 0 and parent_row is not None:
                        wake_parent_task_id = self._settle_child_into_parent_cur(
                            cur, parent_row=parent_row, child_row=task_row, child_status=task_status, child_error=error,
                        )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        logger.info(
            "task.store.finished task_id=%s task_status=%s error_code=%s task_affected=%s downstream_status=%s wake_parent=%s",
            task_id, task_status, str((error or {}).get("code") or ""), task_affected, downstream_status, wake_parent_task_id or "",
        )
        result = self.get_task(task_id)
        if result is not None and wake_parent_task_id:
            result["wake_parent_task_id"] = wake_parent_task_id
        return result

    def request_task_cancel(self, task_id: str, context: dict[str, Any] | None = None) -> dict[str, Any] | None:
        self._ensure_ready()
        target = self.get_task(task_id, context=context)
        if not target:
            logger.warning("task.cancel.missing task_id=%s", task_id)
            return None
        cancel_error = {"code": "task_cancelled", "message": "任务已取消"}
        conn = self._connect(database=self._schema_name())
        notify_ids: list[str] = []
        try:
            with conn.cursor() as cur:
                target_parent_id = str(target.get("parent_task_id") or "").strip() or None
                pair_parent_id = target_parent_id or task_id
                parent_row = self._lock_task_cur(cur, pair_parent_id)
                parent_routing = _safe_json_load((parent_row or {}).get("routing_json")) or {}
                active = parent_routing.get("active_delegation") if isinstance(parent_routing, dict) else None
                active_child_id = str((active or {}).get("child_task_id") or "").strip() or None

                tasks_to_cancel: list[dict[str, Any]] = []
                if target_parent_id is None:
                    if parent_row:
                        tasks_to_cancel.append(parent_row)
                    if active_child_id:
                        child_row = self._lock_task_cur(cur, active_child_id)
                        if child_row and str(child_row.get("task_status") or "") not in TERMINAL_TASK_STATUSES:
                            tasks_to_cancel.append(child_row)
                else:
                    child_row = self._lock_task_cur(cur, task_id)
                    if parent_row and str(parent_row.get("task_status") or "") not in TERMINAL_TASK_STATUSES and active_child_id == task_id:
                        tasks_to_cancel.append(parent_row)
                    if child_row:
                        tasks_to_cancel.append(child_row)

                for row in tasks_to_cancel:
                    tid, status = str(row["task_id"]), str(row.get("task_status") or "")
                    if status in TERMINAL_TASK_STATUSES:
                        continue
                    notify_ids.append(tid)
                    cur.execute(
                        "UPDATE da_agent_task SET cancel_requested_at = COALESCE(cancel_requested_at, CURRENT_TIMESTAMP), "
                        "updated_at = CURRENT_TIMESTAMP WHERE task_id = %s",
                        (tid,),
                    )
                    if status in _IMMEDIATE_CANCEL_STATUSES:
                        if tid == pair_parent_id and isinstance(active, dict) and active_child_id:
                            self._insert_delegation_record_cur(
                                cur, topic_id=str(row["topic_id"]), task_id=tid, turn_index=0,
                                data={"delegation_no": int(active.get("delegation_no") or 0), "status": "suspended",
                                      "agent_id": str(active.get("agent_id") or ""), "agent_name": str(active.get("agent_name") or ""),
                                      "child_topic_id": str(active.get("child_topic_id") or ""), "child_task_id": active_child_id,
                                      "tool_call_id": str(active.get("tool_call_id") or "")},
                            )
                            parent_routing["active_delegation"] = None
                            cur.execute("UPDATE da_agent_task SET routing_json = %s WHERE task_id = %s", (_json_dump(parent_routing), tid))
                        self._finalize_task_cur(cur, task_row=row, task_status="suspended", error=cancel_error, assistant_content="", only_if_unfinished=True)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        updated = self.get_task(task_id, context=context)
        if updated is not None and notify_ids:
            updated["cancel_notify_task_ids"] = notify_ids
        return updated

    def is_task_cancel_requested(self, task_id: str) -> bool:
        task = self.get_task(task_id)
        if not task:
            return False
        return bool(task.get("cancel_requested_at")) and str(task.get("task_status") or "") not in {
            "finished",
            "error",
            "suspended",
        }

    def append_sdk_record(
        self,
        *,
        task_id: str,
        topic_id: str,
        turn_index: int,
        record_type: str,
        event_type: str | None,
        data: dict[str, Any],
        envelope: dict[str, Any] | None = None,
    ) -> int:
        """Persist one record and return its id (the SSE ``seq_id``), with the producer envelope when one is supplied.

        The envelope is optional so the Claude writer and older callers keep
        working; a row without it is a legacy row, which the reader tells apart
        by contract_version being NULL.
        """
        self._ensure_ready()
        env = envelope or {}
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO da_agent_sdk_record
                        (topic_id, task_id, turn_index, record_type, event_type, data,
                         contract_version, engine_kind, event_id, run_id,
                         task_attempt_id, engine_sequence, occurred_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        topic_id,
                        task_id,
                        int(turn_index),
                        record_type,
                        event_type,
                        json.dumps(data, ensure_ascii=False, default=_json_default),
                        env.get("contract_version"),
                        env.get("engine_kind"),
                        env.get("event_id"),
                        env.get("run_id"),
                        env.get("task_attempt_id"),
                        env.get("engine_sequence"),
                        env.get("occurred_at"),
                    ),
                )
                seq_id = int(cur.lastrowid or 0)
            conn.commit()
        finally:
            conn.close()
        return seq_id

    def list_sdk_records(
        self,
        *,
        task_id: str,
        after_id: int = 0,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, turn_index, record_type, event_type, data, created_at
                    FROM da_agent_sdk_record
                    WHERE task_id = %s AND id > %s
                    ORDER BY id ASC
                    LIMIT %s
                    """,
                    (task_id, max(0, after_id), max(1, limit)),
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()
        result = []
        for row in rows:
            raw_data = row.get("data")
            if isinstance(raw_data, str):
                try:
                    raw_data = json.loads(raw_data)
                except Exception:
                    raw_data = {}
            data = raw_data or {}
            # Normalize here rather than at each consumer: this is the single
            # source every reader goes through — SSE, history and the block
            # projection alike — so a legacy {content, details} wrapper cannot
            # reach one of them unconverted.
            if str(row.get("event_type") or "") == "tool.completed":
                data = normalize_tool_output(data)
            result.append({
                "seq_id": int(row.get("id") or 0),
                "turn_index": int(row.get("turn_index") or 0),
                "record_type": str(row.get("record_type") or ""),
                "event_type": row.get("event_type"),
                "data": data,
                "created_at": to_rfc3339(row["created_at"]) if row.get("created_at") else None,
            })
        return result

    def get_message_queue(self, queue_id: str, context: dict[str, Any] | None = None) -> dict[str, Any] | None:
        self._ensure_ready()
        context_sql, context_params = self._topic_context_predicate(context, alias="t")
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT q.queue_id, q.topic_id, q.source_schedule_id, q.source_schedule_log_id,
                           q.message_type, q.message_content_json, q.status, q.last_task_id,
                           q.error_message, t.agent_id, t.agent_snapshot_json, q.created_at, q.updated_at
                    FROM da_agent_message_queue q
                    JOIN da_agent_topic t ON t.topic_id = q.topic_id
                    WHERE q.queue_id = %s
                      AND {context_sql}
                    LIMIT 1
                    """,
                    [queue_id, *context_params],
                )
                row = cur.fetchone()
        finally:
            conn.close()
        return self._normalize_queue_row(row) if row else None

    def query_message_queues(
        self,
        *,
        topic_id: str | None = None,
        page: int = 1,
        page_size: int = 50,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._ensure_ready()
        safe_page = max(1, int(page or 1))
        safe_page_size = max(1, min(500, int(page_size or 50)))
        offset = (safe_page - 1) * safe_page_size
        context_sql, context_params = self._topic_context_predicate(context, alias="t")
        filters = [context_sql]
        params: list[Any] = [*context_params]
        if topic_id:
            filters.append("q.topic_id = %s")
            params.append(topic_id)
        where_sql = f"WHERE {' AND '.join(filters)}"
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT COUNT(*) AS total
                    FROM da_agent_message_queue q
                    JOIN da_agent_topic t ON t.topic_id = q.topic_id
                    {where_sql}
                    """,
                    tuple(params),
                )
                total_row = cur.fetchone() or {}
                cur.execute(
                    f"""
                    SELECT q.queue_id, q.topic_id, q.source_schedule_id, q.source_schedule_log_id,
                           q.message_type, q.message_content_json, q.status, q.last_task_id,
                           q.error_message, t.agent_id, t.agent_snapshot_json, q.created_at, q.updated_at
                    FROM da_agent_message_queue q
                    JOIN da_agent_topic t ON t.topic_id = q.topic_id
                    {where_sql}
                    ORDER BY q.updated_at DESC, q.created_at DESC
                    LIMIT %s OFFSET %s
                    """,
                    tuple([*params, safe_page_size, offset]),
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()
        return {
            "page": safe_page,
            "page_size": safe_page_size,
            "total": int(total_row.get("total") or 0),
            "list": [self._normalize_queue_row(row) for row in rows],
        }

    def create_message_queue(
        self,
        *,
        topic_id: str,
        message_type: str,
        message_content: Any,
        source_schedule_id: str | None = None,
        source_schedule_log_id: str | None = None,
    ) -> dict[str, Any]:
        self._ensure_ready()
        queue_id = _new_id("queue")
        payload_json = json.dumps(message_content, ensure_ascii=False, default=_json_default)
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO da_agent_message_queue (
                        queue_id, topic_id, source_schedule_id, source_schedule_log_id,
                        message_type, message_content_json, status
                    ) VALUES (%s, %s, %s, %s, %s, %s, 'queued')
                    """,
                    (queue_id, topic_id, source_schedule_id, source_schedule_log_id, message_type, payload_json),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message_queue(queue_id) or {}

    def delete_message_queue(self, queue_id: str) -> bool:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM da_agent_message_queue WHERE queue_id = %s", (queue_id,))
                deleted = int(cur.rowcount or 0) > 0
            conn.commit()
        finally:
            conn.close()
        return deleted

    def mark_message_queue_submitted(self, *, queue_id: str, task_id: str) -> dict[str, Any] | None:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE da_agent_message_queue
                    SET status = 'running',
                        last_task_id = %s,
                        error_message = NULL,
                        consumed_at = COALESCE(consumed_at, CURRENT_TIMESTAMP),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE queue_id = %s
                    """,
                    (task_id, queue_id),
                )
                cur.execute(
                    """
                    UPDATE da_agent_message_schedule_log
                    SET task_id = %s
                    WHERE queue_id = %s
                    """,
                    (task_id, queue_id),
                )
                cur.execute(
                    """
                    UPDATE da_agent_message_schedule s
                    JOIN da_agent_message_queue q ON q.source_schedule_id = s.schedule_id
                    SET s.last_task_id = %s
                    WHERE q.queue_id = %s
                    """,
                    (task_id, queue_id),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message_queue(queue_id)

    def mark_message_queue_failed(self, *, queue_id: str, error_message: str) -> dict[str, Any] | None:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE da_agent_message_queue
                    SET status = 'failed',
                        error_message = %s,
                        consumed_at = COALESCE(consumed_at, CURRENT_TIMESTAMP),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE queue_id = %s
                    """,
                    (error_message, queue_id),
                )
                cur.execute(
                    """
                    UPDATE da_agent_message_schedule_log
                    SET status = 'failed',
                        error_message = %s,
                        finished_at = CURRENT_TIMESTAMP
                    WHERE queue_id = %s AND finished_at IS NULL
                    """,
                    (error_message, queue_id),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message_queue(queue_id)

    _SCHEDULE_SELECT_SQL = """
                    SELECT s.schedule_id, s.topic_id, s.name, s.message_type, s.message_content_json,
                           s.cron_expr, s.timezone, s.run_mode, s.enabled, s.last_task_id, s.last_queue_id,
                           s.last_run_at, s.next_run_at, s.last_error_message,
                           (SELECT l.status FROM da_agent_message_schedule_log l
                            WHERE l.schedule_id = s.schedule_id ORDER BY l.created_at DESC LIMIT 1) AS last_run_status,
                           (SELECT COALESCE(l.topic_id, s.topic_id) FROM da_agent_message_schedule_log l
                            WHERE l.schedule_id = s.schedule_id ORDER BY l.created_at DESC LIMIT 1) AS last_run_topic_id,
                           t.title AS topic_title, t.agent_id, t.agent_snapshot_json, s.created_at, s.updated_at
                    FROM da_agent_message_schedule s
                    JOIN da_agent_topic t ON t.topic_id = s.topic_id
    """

    _SCHEDULE_LOG_SELECT_SQL = """
                    SELECT l.schedule_log_id, l.schedule_id,
                           COALESCE(l.topic_id, s.topic_id) AS topic_id,
                           l.queue_id, l.task_id, l.status, l.error_message,
                           l.read_at, l.started_at, l.finished_at, l.created_at,
                           s.name AS schedule_name, s.run_mode,
                           COALESCE(lt.title, st.title) AS topic_title,
                           st.agent_id, st.agent_snapshot_json
                    FROM da_agent_message_schedule_log l
                    JOIN da_agent_message_schedule s ON s.schedule_id = l.schedule_id
                    JOIN da_agent_topic st ON st.topic_id = s.topic_id
                    LEFT JOIN da_agent_topic lt ON lt.topic_id = l.topic_id
    """

    def get_message_schedule(self, schedule_id: str, context: dict[str, Any] | None = None) -> dict[str, Any] | None:
        self._ensure_ready()
        context_sql, context_params = self._topic_context_predicate(context, alias="t")
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"{self._SCHEDULE_SELECT_SQL} WHERE s.schedule_id = %s AND {context_sql} LIMIT 1",
                    [schedule_id, *context_params],
                )
                row = cur.fetchone()
        finally:
            conn.close()
        return self._normalize_schedule_row(row) if row else None

    def query_message_schedules(
        self,
        *,
        topic_id: str | None = None,
        page: int = 1,
        page_size: int = 50,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._ensure_ready()
        safe_page = max(1, int(page or 1))
        safe_page_size = max(1, min(500, int(page_size or 50)))
        offset = (safe_page - 1) * safe_page_size
        context_sql, context_params = self._topic_context_predicate(context, alias="t")
        filters = [context_sql]
        params: list[Any] = [*context_params]
        if topic_id:
            filters.append("s.topic_id = %s")
            params.append(topic_id)
        where_sql = f"WHERE {' AND '.join(filters)}"
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT COUNT(*) AS total FROM da_agent_message_schedule s JOIN da_agent_topic t ON t.topic_id = s.topic_id {where_sql}",
                    tuple(params),
                )
                total_row = cur.fetchone() or {}
                cur.execute(
                    f"{self._SCHEDULE_SELECT_SQL} {where_sql} ORDER BY s.updated_at DESC, s.created_at DESC LIMIT %s OFFSET %s",
                    tuple([*params, safe_page_size, offset]),
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()
        return {
            "page": safe_page,
            "page_size": safe_page_size,
            "total": int(total_row.get("total") or 0),
            "list": [self._normalize_schedule_row(row) for row in rows],
        }

    def create_message_schedule(
        self,
        *,
        topic_id: str,
        name: str,
        message_type: str,
        message_content: Any,
        cron_expr: str,
        enabled: bool,
        timezone: str,
        next_run_at: datetime | None,
        run_mode: str = "current_topic",
    ) -> dict[str, Any]:
        self._ensure_ready()
        schedule_id = _new_id("schedule")
        payload_json = json.dumps(message_content, ensure_ascii=False, default=_json_default)
        normalized_mode = "new_topic" if str(run_mode or "").strip() == "new_topic" else "current_topic"
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO da_agent_message_schedule (
                        schedule_id, topic_id, name, message_type, message_content_json,
                        cron_expr, timezone, run_mode, enabled, next_run_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        schedule_id,
                        topic_id,
                        name,
                        message_type,
                        payload_json,
                        cron_expr,
                        timezone,
                        normalized_mode,
                        1 if enabled else 0,
                        next_run_at,
                    ),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message_schedule(schedule_id) or {}

    def update_message_schedule(
        self,
        *,
        schedule_id: str,
        topic_id: str,
        name: str,
        message_type: str,
        message_content: Any,
        cron_expr: str,
        enabled: bool,
        timezone: str,
        next_run_at: datetime | None,
        run_mode: str = "current_topic",
    ) -> dict[str, Any] | None:
        self._ensure_ready()
        payload_json = json.dumps(message_content, ensure_ascii=False, default=_json_default)
        normalized_mode = "new_topic" if str(run_mode or "").strip() == "new_topic" else "current_topic"
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE da_agent_message_schedule
                    SET topic_id = %s,
                        name = %s,
                        message_type = %s,
                        message_content_json = %s,
                        cron_expr = %s,
                        timezone = %s,
                        run_mode = %s,
                        enabled = %s,
                        next_run_at = %s,
                        last_error_message = NULL,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE schedule_id = %s
                    """,
                    (
                        topic_id,
                        name,
                        message_type,
                        payload_json,
                        cron_expr,
                        timezone,
                        normalized_mode,
                        1 if enabled else 0,
                        next_run_at,
                        schedule_id,
                    ),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message_schedule(schedule_id)

    def delete_message_schedule(self, schedule_id: str) -> bool:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM da_agent_message_schedule WHERE schedule_id = %s", (schedule_id,))
                deleted = int(cur.rowcount or 0) > 0
            conn.commit()
        finally:
            conn.close()
        return deleted

    def list_due_message_schedules(self, *, now_utc: datetime, limit: int = 20) -> list[dict[str, Any]]:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT schedule_id, topic_id, name, message_type, message_content_json,
                           cron_expr, timezone, run_mode, enabled, last_task_id, last_queue_id,
                           last_run_at, next_run_at, last_error_message, created_at, updated_at
                    FROM da_agent_message_schedule
                    WHERE enabled = 1
                      AND next_run_at IS NOT NULL
                      AND next_run_at <= %s
                    ORDER BY next_run_at ASC
                    LIMIT %s
                    """,
                    (now_utc, max(1, limit)),
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()
        return [self._normalize_schedule_row(row) for row in rows]

    def mark_message_schedule_triggered(
        self,
        *,
        schedule_id: str,
        queue_id: str | None,
        fired_at: datetime,
        next_run_at: datetime | None,
    ) -> dict[str, Any] | None:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE da_agent_message_schedule
                    SET last_queue_id = COALESCE(%s, last_queue_id),
                        last_run_at = %s,
                        next_run_at = %s,
                        last_error_message = NULL,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE schedule_id = %s
                    """,
                    (queue_id, fired_at, next_run_at, schedule_id),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message_schedule(schedule_id)

    def mark_message_schedule_failed(self, *, schedule_id: str, error_message: str) -> dict[str, Any] | None:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE da_agent_message_schedule
                    SET last_error_message = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE schedule_id = %s
                    """,
                    (error_message, schedule_id),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message_schedule(schedule_id)

    def create_message_schedule_log(
        self,
        *,
        schedule_id: str,
        topic_id: str | None = None,
        status: str = "running",
        started_at: datetime | None = None,
    ) -> dict[str, Any]:
        self._ensure_ready()
        log_id = _new_id("schedule_log")
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO da_agent_message_schedule_log (
                        schedule_log_id, schedule_id, topic_id, status, started_at
                    ) VALUES (%s, %s, %s, %s, %s)
                    """,
                    (log_id, schedule_id, topic_id, status, started_at),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message_schedule_log(log_id) or {}

    def get_message_schedule_log(self, schedule_log_id: str) -> dict[str, Any] | None:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(f"{self._SCHEDULE_LOG_SELECT_SQL} WHERE l.schedule_log_id = %s LIMIT 1", (schedule_log_id,))
                row = cur.fetchone()
        finally:
            conn.close()
        return self._normalize_schedule_log_row(row) if row else None

    def attach_queue_to_schedule_log(self, *, schedule_log_id: str, queue_id: str, topic_id: str | None = None) -> dict[str, Any] | None:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE da_agent_message_schedule_log SET queue_id = %s, topic_id = COALESCE(%s, topic_id) WHERE schedule_log_id = %s",
                    (queue_id, topic_id, schedule_log_id),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message_schedule_log(schedule_log_id)

    def finish_message_schedule_log(
        self,
        *,
        schedule_log_id: str,
        status: str,
        error_message: str | None = None,
        task_id: str | None = None,
    ) -> dict[str, Any] | None:
        self._ensure_ready()
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE da_agent_message_schedule_log
                    SET task_id = COALESCE(%s, task_id),
                        status = %s,
                        error_message = %s,
                        finished_at = CURRENT_TIMESTAMP
                    WHERE schedule_log_id = %s
                    """,
                    (task_id, status, error_message, schedule_log_id),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message_schedule_log(schedule_log_id)

    def list_message_schedule_logs(self, *, schedule_id: str, page: int = 1, page_size: int = 50) -> dict[str, Any]:
        self._ensure_ready()
        safe_page = max(1, int(page or 1))
        safe_page_size = max(1, min(500, int(page_size or 50)))
        offset = (safe_page - 1) * safe_page_size
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS total FROM da_agent_message_schedule_log WHERE schedule_id = %s", (schedule_id,))
                total_row = cur.fetchone() or {}
                cur.execute(
                    f"{self._SCHEDULE_LOG_SELECT_SQL} WHERE l.schedule_id = %s ORDER BY l.created_at DESC LIMIT %s OFFSET %s",
                    (schedule_id, safe_page_size, offset),
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()
        return {
            "schedule_id": schedule_id,
            "page": safe_page,
            "page_size": safe_page_size,
            "total": int(total_row.get("total") or 0),
            "list": [self._normalize_schedule_log_row(row) for row in rows],
        }

    def list_recent_message_schedule_logs(
        self,
        *,
        schedule_id: str | None = None,
        page: int = 1,
        page_size: int = 50,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._ensure_ready()
        safe_page = max(1, int(page or 1))
        safe_page_size = max(1, min(500, int(page_size or 50)))
        offset = (safe_page - 1) * safe_page_size
        context_sql, context_params = self._topic_context_predicate(context, alias="st")
        filters = [context_sql]
        params: list[Any] = [*context_params]
        if schedule_id:
            filters.append("l.schedule_id = %s")
            params.append(schedule_id)
        where_sql = f"WHERE {' AND '.join(filters)}"
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT COUNT(*) AS total, SUM(CASE WHEN l.read_at IS NULL THEN 1 ELSE 0 END) AS unread_count
                    FROM da_agent_message_schedule_log l
                    JOIN da_agent_message_schedule s ON s.schedule_id = l.schedule_id
                    JOIN da_agent_topic st ON st.topic_id = s.topic_id
                    {where_sql}
                    """,
                    tuple(params),
                )
                counts_row = cur.fetchone() or {}
                cur.execute(
                    f"{self._SCHEDULE_LOG_SELECT_SQL} {where_sql} ORDER BY l.created_at DESC LIMIT %s OFFSET %s",
                    tuple([*params, safe_page_size, offset]),
                )
                rows = cur.fetchall() or []
        finally:
            conn.close()
        return {
            "page": safe_page,
            "page_size": safe_page_size,
            "total": int(counts_row.get("total") or 0),
            "unread_count": int(counts_row.get("unread_count") or 0),
            "list": [self._normalize_schedule_log_row(row) for row in rows],
        }

    def mark_message_schedule_log_read(self, *, schedule_log_id: str, context: dict[str, Any] | None = None) -> dict[str, Any] | None:
        self._ensure_ready()
        context_sql, context_params = self._topic_context_predicate(context, alias="st")
        conn = self._connect(database=self._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT l.schedule_log_id
                    FROM da_agent_message_schedule_log l
                    JOIN da_agent_message_schedule s ON s.schedule_id = l.schedule_id
                    JOIN da_agent_topic st ON st.topic_id = s.topic_id
                    WHERE l.schedule_log_id = %s AND {context_sql}
                    LIMIT 1
                    """,
                    [schedule_log_id, *context_params],
                )
                if not cur.fetchone():
                    return None
                cur.execute(
                    "UPDATE da_agent_message_schedule_log SET read_at = COALESCE(read_at, CURRENT_TIMESTAMP) WHERE schedule_log_id = %s",
                    (schedule_log_id,),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_message_schedule_log(schedule_log_id)

    def _normalize_topic_row(self, row: dict[str, Any], *, include_messages: bool) -> dict[str, Any]:
        snapshot = normalize_agent_snapshot(row.get("agent_snapshot_json") or row.get("agent_snapshot") or default_agent_payload())
        raw_uid = row.get("user_id")
        user_id = int(raw_uid) if raw_uid is not None else None
        username = str(row.get("user_username") or "").strip()
        resolved_display = (
            str(row.get("user_display_name") or "").strip()
            or username
            or str(row.get("auth_username") or "").strip()
        )
        raw_digest_ctx = _safe_json_load(row.get("digest_context_json"))
        topic = {
            "topic_id": str(row.get("topic_id") or ""),
            "title": str(row.get("title") or "新话题"),
            "agent_id": str(row.get("agent_id") or snapshot.get("agent_id") or DEFAULT_AGENT_ID),
            "agent_snapshot": snapshot,
            "agent": agent_summary_from_snapshot(snapshot),
            "permission_mode": normalize_permission_mode(row.get("permission_mode")),
            "is_agent_preview": bool(row.get("is_agent_preview")),
            "digest_target_agent_id": str(row.get("digest_target_agent_id") or "") or None,
            "digest_context": raw_digest_ctx if isinstance(raw_digest_ctx, dict) else None,
            "parent_topic_id": str(row.get("parent_topic_id") or "") or None,
            "current_task_id": str(row.get("current_task_id") or "") or None,
            "current_task_status": str(row.get("current_task_status") or "") or None,
            "source": str(row.get("source") or "web"),
            "website_id": str(row.get("website_id") or ""),
            "user_id": user_id,
            "username": username,
            "display_name": resolved_display,
            "external_user_id": str(row.get("external_user_id") or ""),
            "visitor_id": str(row.get("visitor_id") or ""),
            "auth_user_id": str(row.get("auth_user_id") or ""),
            "auth_display_name": resolved_display,
            "message_count": int(row.get("message_count") or 0),
            "last_message_preview": str(row.get("last_message_preview") or ""),
            "created_at": to_rfc3339(row.get("created_at")),
            "updated_at": to_rfc3339(row.get("updated_at")),
        }
        if include_messages:
            topic["messages"] = self.list_topic_messages(topic["topic_id"])
        return topic

    def _assistant_task_ids_from_rows(self, rows: list[dict[str, Any]]) -> list[str]:
        task_ids: list[str] = []
        seen: set[str] = set()
        for row in rows:
            if str(row.get("sender_type") or "") != "assistant":
                continue
            task_id = str(row.get("task_id") or "").strip()
            if not task_id or task_id in seen:
                continue
            seen.add(task_id)
            task_ids.append(task_id)
        return task_ids

    def _load_task_history_views(self, conn, task_ids: list[str]) -> dict[str, dict[str, Any]]:
        task_ids = [str(task_id or "").strip() for task_id in task_ids if str(task_id or "").strip()]
        if not task_ids:
            return {}

        placeholders = ", ".join(["%s"] * len(task_ids))
        history_by_task_id: dict[str, dict[str, Any]] = {}
        sdk_records: dict[str, list[dict[str, Any]]] = {task_id: [] for task_id in task_ids}

        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT task_id, id, turn_index, record_type, event_type, data
                FROM da_agent_sdk_record
                WHERE task_id IN ({placeholders})
                ORDER BY task_id ASC, id ASC
                """,
                task_ids,
            )
            for row in cur.fetchall() or []:
                task_id = str(row.get("task_id") or "").strip()
                if not task_id:
                    continue
                raw_data = row.get("data")
                if isinstance(raw_data, str):
                    try:
                        raw_data = json.loads(raw_data)
                    except Exception:
                        raw_data = {}
                data = raw_data or {}
                # Same normalizer the live read path uses, so a legacy record
                # replays identically whether it arrives over SSE or in history.
                if str(row.get("event_type") or "") == "tool.completed":
                    data = normalize_tool_output(data)
                sdk_records.setdefault(task_id, []).append({
                    "seq_id": int(row.get("id") or 0),
                    "turn_index": int(row.get("turn_index") or 0),
                    "record_type": str(row.get("record_type") or ""),
                    "event_type": row.get("event_type"),
                    "data": data,
                })

        for task_id in task_ids:
            records = sdk_records.get(task_id) or []
            if records:
                view = _project_sdk_records(records)
            else:
                view = {"blocks": [], "resume_after_seq": 0}
            # Ship the raw records alongside the projected blocks. The frontend
            # is moving to replaying these through the same reducer the live
            # stream uses; until it has, blocks stay so the current UI keeps
            # working. Sending both is what makes that switch reversible.
            view["records"] = records
            history_by_task_id[task_id] = view
        return history_by_task_id

    def _normalize_message_row(self, row: dict[str, Any], *, history: dict[str, Any] | None = None) -> dict[str, Any]:
        normalized = {
            "message_id": str(row.get("message_id") or ""),
            "topic_id": str(row.get("topic_id") or ""),
            "task_id": str(row.get("task_id") or "") or None,
            "sender_type": str(row.get("sender_type") or ""),
            "type": str(row.get("type") or ""),
            "status": str(row.get("status") or "success"),
            "content": str(row.get("content") or ""),
            "seq_id": int(row.get("seq_id") or 0),
            "usage": _safe_json_load(row.get("usage_json")),
            "attachments": _safe_json_load(row.get("attachments_json")) or [],
            "feedback": str(row.get("feedback") or ""),
            "show_in_ui": bool(row.get("show_in_ui")),
            "quoted_topic_id": str(row.get("quoted_topic_id") or "") or None,
            "error": _safe_json_load(row.get("error_json")),
            "created_at": to_rfc3339(row.get("created_at")),
            "updated_at": to_rfc3339(row.get("updated_at")),
        }
        if normalized["sender_type"] == "assistant":
            fork_blocks = (
                _safe_json_load(row.get("fork_blocks_json"))
                if normalized["task_id"] is None and row.get("fork_blocks_json")
                else None
            )
            if history:
                normalized["blocks"] = list(history.get("blocks") or [])
                normalized["records"] = list(history.get("records") or [])
                normalized["resume_after_seq"] = int(history.get("resume_after_seq") or 0)
            elif isinstance(fork_blocks, list) and fork_blocks:
                normalized["blocks"] = fork_blocks
                normalized["records"] = []
                normalized["resume_after_seq"] = 0
            else:
                normalized["blocks"] = []
                normalized["records"] = []
                normalized["resume_after_seq"] = 0
            normalized["finished_at"] = to_rfc3339(row.get("finished_at")) or None
        return normalized

    def _normalize_task_row(self, row: dict[str, Any]) -> dict[str, Any]:
        snapshot = normalize_agent_snapshot(row.get("agent_snapshot_json") or row.get("agent_snapshot") or default_agent_payload())
        return {
            "task_id": str(row.get("task_id") or ""),
            "topic_id": str(row.get("topic_id") or ""),
            "agent_id": str(row.get("agent_id") or snapshot.get("agent_id") or DEFAULT_AGENT_ID),
            "agent_snapshot": snapshot,
            "agent": agent_summary_from_snapshot(snapshot),
            "source_queue_id": str(row.get("source_queue_id") or "") or None,
            "source_schedule_id": str(row.get("source_schedule_id") or "") or None,
            "source_schedule_log_id": str(row.get("source_schedule_log_id") or "") or None,
            "task_status": str(row.get("task_status") or "waiting"),
            "interactive": bool(row.get("interactive", 1)),
            "request_key": str(row.get("request_key") or "") or None,
            "parent_task_id": str(row.get("parent_task_id") or "") or None,
            "delegation_no": int(row["delegation_no"]) if row.get("delegation_no") is not None else None,
            "routing": _safe_json_load(row.get("routing_json")),
            "prompt": str(row.get("prompt") or ""),
            "provider_id": str(row.get("provider_id") or ""),
            "model": str(row.get("model_name") or ""),
            "timeout_seconds": int(row.get("timeout_seconds") or 0),
            "sql_read_timeout_seconds": int(row.get("sql_read_timeout_seconds") or 0),
            "sql_write_timeout_seconds": int(row.get("sql_write_timeout_seconds") or 0),
            "cancel_requested_at": to_rfc3339(row.get("cancel_requested_at")) or None,
            "started_at": to_rfc3339(row.get("started_at")) or None,
            "heartbeat_at": to_rfc3339(row.get("heartbeat_at")) or None,
            "finished_at": to_rfc3339(row.get("finished_at")) or None,
            "error": _safe_json_load(row.get("error_json")),
            "created_at": to_rfc3339(row.get("created_at")),
            "updated_at": to_rfc3339(row.get("updated_at")),
        }

    def _normalize_queue_row(self, row: dict[str, Any]) -> dict[str, Any]:
        snapshot = normalize_agent_snapshot(row.get("agent_snapshot_json") or row.get("agent_snapshot") or default_agent_payload())
        return {
            "queue_id": str(row.get("queue_id") or ""),
            "topic_id": str(row.get("topic_id") or ""),
            "agent_id": str(row.get("agent_id") or snapshot.get("agent_id") or DEFAULT_AGENT_ID),
            "agent": agent_summary_from_snapshot(snapshot),
            "source_schedule_id": str(row.get("source_schedule_id") or "") or None,
            "source_schedule_log_id": str(row.get("source_schedule_log_id") or "") or None,
            "message_type": str(row.get("message_type") or ""),
            "message_content": _safe_json_load(row.get("message_content_json")),
            "status": str(row.get("status") or "queued"),
            "last_task_id": str(row.get("last_task_id") or "") or None,
            "error_message": str(row.get("error_message") or "") or None,
            "created_at": to_rfc3339(row.get("created_at")),
            "updated_at": to_rfc3339(row.get("updated_at")),
        }

    def _normalize_schedule_row(self, row: dict[str, Any]) -> dict[str, Any]:
        snapshot = normalize_agent_snapshot(row.get("agent_snapshot_json") or row.get("agent_snapshot") or default_agent_payload())
        run_mode = "new_topic" if str(row.get("run_mode") or "").strip() == "new_topic" else "current_topic"
        return {
            "schedule_id": str(row.get("schedule_id") or ""),
            "topic_id": str(row.get("topic_id") or ""),
            "topic_title": str(row.get("topic_title") or ""),
            "agent_id": str(row.get("agent_id") or snapshot.get("agent_id") or DEFAULT_AGENT_ID),
            "agent": agent_summary_from_snapshot(snapshot),
            "name": str(row.get("name") or ""),
            "message_type": str(row.get("message_type") or ""),
            "message_content": _safe_json_load(row.get("message_content_json")),
            "cron_expr": str(row.get("cron_expr") or ""),
            "timezone": str(row.get("timezone") or "Asia/Shanghai"),
            "run_mode": run_mode,
            "enabled": bool(row.get("enabled")),
            "last_task_id": str(row.get("last_task_id") or "") or None,
            "last_queue_id": str(row.get("last_queue_id") or "") or None,
            "last_run_at": to_rfc3339(row.get("last_run_at")) or None,
            "last_run_status": str(row.get("last_run_status") or "") or None,
            "last_run_topic_id": str(row.get("last_run_topic_id") or "") or None,
            "next_run_at": to_rfc3339(row.get("next_run_at")) or None,
            "last_error_message": str(row.get("last_error_message") or "") or None,
            "created_at": to_rfc3339(row.get("created_at")),
            "updated_at": to_rfc3339(row.get("updated_at")),
        }

    def _normalize_schedule_log_row(self, row: dict[str, Any]) -> dict[str, Any]:
        snapshot = normalize_agent_snapshot(row.get("agent_snapshot_json") or row.get("agent_snapshot") or default_agent_payload())
        run_mode = "new_topic" if str(row.get("run_mode") or "").strip() == "new_topic" else "current_topic"
        read_at = to_rfc3339(row.get("read_at")) or None
        return {
            "schedule_log_id": str(row.get("schedule_log_id") or ""),
            "schedule_id": str(row.get("schedule_id") or ""),
            "schedule_name": str(row.get("schedule_name") or ""),
            "run_mode": run_mode,
            "topic_id": str(row.get("topic_id") or "") or None,
            "topic_title": str(row.get("topic_title") or ""),
            "agent_id": str(row.get("agent_id") or snapshot.get("agent_id") or DEFAULT_AGENT_ID),
            "agent": agent_summary_from_snapshot(snapshot),
            "queue_id": str(row.get("queue_id") or "") or None,
            "task_id": str(row.get("task_id") or "") or None,
            "status": str(row.get("status") or "running"),
            "error_message": str(row.get("error_message") or "") or None,
            "is_read": bool(read_at),
            "read_at": read_at,
            "started_at": to_rfc3339(row.get("started_at")) or None,
            "finished_at": to_rfc3339(row.get("finished_at")) or None,
            "created_at": to_rfc3339(row.get("created_at")),
        }


_STORE: TopicTaskStore | None = None
_STORE_LOCK = threading.Lock()


def get_topic_task_store() -> TopicTaskStore:
    global _STORE
    if _STORE is None:
        with _STORE_LOCK:
            if _STORE is None:
                _STORE = TopicTaskStore()
    return _STORE
