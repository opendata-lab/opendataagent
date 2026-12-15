"""Knowledge library: daily digest, admin management, semantic catalog & two-layer injection.

See docs/design/2026-12-09-knowledge-digest-design.md. The digest is an ordinary
conversation of the built-in 经验总结 agent: the backend writes session records
and the active knowledge snapshot into its workspace, the agent reads them with
its skill and writes structured proposals to output/experience_candidates.json,
and the backend stores those as pending knowledge when the task ends. Nothing
takes effect until an admin approves it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pymysql

from core.time_utils import business_day_bounds, get_business_tz, to_rfc3339, utc_now
from core.topic_task_store import _new_id, _safe_json_load, get_topic_task_store

logger = logging.getLogger(__name__)

DIGEST_AGENT_ID = "agent_experience_digest"
DIGEST_SKILL = "experience-digest"
CANDIDATES_FILE = "output/experience_candidates.json"
EXISTING_KNOWLEDGE_FILE = "existing_knowledge.json"

MAX_TASKS_PER_DIGEST = 40
MAX_ERROR_TASKS_PER_DIGEST = 5
MAX_CANDIDATES = 10
MAX_CONTENT_CHARS = 20000
MAX_DIGEST_CONTENT_CHARS = 1200
MAX_EVIDENCE_CHARS = 800
MAX_INDEX_LINES = 100
MAX_CATALOG_CHARS = 4000
MAX_CATALOG_BYTES = 12 * 1024
INJECTION_FOLDER = "_knowledge_memory"
INJECTION_ROOT = f"/opt/skills/{INJECTION_FOLDER}"
MAX_TASK_CHARS = 6500
MAX_STEP_INPUT_CHARS = 1200
MAX_STEP_OUTPUT_CHARS = 400
SDK_RECORD_PAGE_SIZE = 500
SDK_RECORD_MAX_PAGES = 20

STATUSES = ("pending", "active", "disabled")
SCOPES = ("agent", "global")
OPERATIONS = ("add", "update", "deprecate")
REVIEW_DECISIONS = ("applied", "retired", "rejected")
VERIFIED_BY_VALUES = ("user", "tool", "authoritative_doc", "both")
FEEDBACK_SIGNALS = ("none", "like", "dislike")


# 6 top-level entry types -> allowed subtypes and allowed verified_by values.
ENTRY_TYPE_SPEC: dict[str, dict[str, Any]] = {
    "procedure": {
        "subtypes": frozenset({"workflow", "analysis_method"}),
        "verified_by": frozenset({"tool", "user", "authoritative_doc", "both"}),
    },
    "troubleshooting": {
        "subtypes": frozenset(),
        "verified_by": frozenset({"tool", "both"}),
    },
    "fact": {
        "subtypes": frozenset({
            "system_fact",
            "datasource_routing",
            "table_location",
            "field_semantics",
            "enum_mapping",
            "join_relationship",
            "data_trap",
            "verified_query",
        }),
        "verified_by": frozenset({"tool", "authoritative_doc", "user", "both"}),
    },
    "business": {
        "subtypes": frozenset({"glossary", "metric_definition", "rule", "process"}),
        "verified_by": frozenset({"user", "authoritative_doc", "both"}),
    },
    "pitfall": {
        "subtypes": frozenset(),
        "verified_by": frozenset({"tool", "user", "authoritative_doc", "both"}),
    },
    "preference": {
        "subtypes": frozenset(),
        "verified_by": frozenset({"user"}),
    },
}

ENTRY_TYPES = tuple(ENTRY_TYPE_SPEC.keys())


def digest_agent_payload() -> dict[str, Any]:
    return {
        "agent_id": DIGEST_AGENT_ID,
        "name": "经验总结",
        "description": "内置：每天读取前一天的会话记录，提炼候选知识，供管理员在知识页面审核。",
        "system_prompt": "",
        "mcp_server_ids": [],
        "skill_folders": [DIGEST_SKILL],
        "max_turns": 0,
        "env_vars": {},
        "is_default": False,
        "is_builtin": True,
        # Admins always see every agent; nobody else needs this one.
        "visibility": {"mode": "selected"},
    }


def digest_title(agent_name: str, agent_id: str, day: date) -> str:
    # The agent id makes the title unique: display names may repeat.
    return f"经验总结 · {agent_name}（{agent_id}）· {day.isoformat()}"


def manual_digest_title(
    agent_name: str,
    agent_id: str,
    *,
    day: date | None = None,
    topic_count: int | None = None,
    run_id: str | None = None,
) -> str:
    """Manual digest title — never includes source conversation titles or content."""
    label = str(agent_name or agent_id).strip() or agent_id
    short_id = str(run_id or uuid.uuid4().hex[:6]).strip()[:8]
    if day is not None:
        return f"经验总结 · {label} · 手动 {day.isoformat()} · {short_id}"
    count = max(1, int(topic_count or 1))
    return f"经验总结 · {label} · 手动 指定会话 {count} 段 · {short_id}"


# ---- taxonomy & dedup helpers --------------------------------------------

def _norm_key_part(value: str | None) -> str:
    return " ".join(str(value or "").strip().lower().split())


def compute_dedup_key(
    scope: str,
    agent_id: str | None,
    canonical_subject: str | None,
    claim_key: str | None,
) -> str | None:
    """Identity key = sha256(scope_key | canonical_subject | claim_key).

    Domain and targets are intentionally excluded so re-filing an entry into a
    different business domain or adding technical anchors never drifts identity.
    """
    norm_subject = _norm_key_part(canonical_subject)
    norm_claim = _norm_key_part(claim_key)
    if not norm_subject or not norm_claim:
        return None
    scope_key = "global" if scope == "global" else f"agent:{str(agent_id or '').strip()}"
    raw = f"{scope_key}|{norm_subject}|{norm_claim}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _validate_taxonomy_and_meta(
    *,
    entry_type: str | None,
    subtype: str | None,
    meta: dict[str, Any] | None,
    strict: bool,
) -> tuple[str | None, str | None, dict[str, Any] | None]:
    """Validate entry_type, subtype, and structured meta.

    ``strict=True`` is used by digest candidate collection (enforces full
    contract from design §1-§2). ``strict=False`` is used by admin API writes
    so legacy/minimal manual entries remain backward compatible while still
    enforcing validity whenever new fields are provided.
    """
    norm_type = str(entry_type or "").strip() or None
    norm_subtype = str(subtype or "").strip() or None

    if strict and not norm_type:
        raise ValueError("entry_type is required")
    if norm_type is not None and norm_type not in ENTRY_TYPE_SPEC:
        raise ValueError(f"invalid entry_type: {norm_type}")

    if norm_type is not None:
        spec = ENTRY_TYPE_SPEC[norm_type]
        if norm_type == "fact" and norm_subtype is None and strict:
            norm_subtype = "system_fact"
        if norm_subtype is not None:
            allowed_subtypes = spec["subtypes"]
            if allowed_subtypes and norm_subtype not in allowed_subtypes:
                raise ValueError(f"invalid subtype {norm_subtype!r} for entry_type {norm_type!r}")
            if not allowed_subtypes:
                raise ValueError(f"entry_type {norm_type!r} does not accept subtype {norm_subtype!r}")
    elif norm_subtype is not None:
        raise ValueError("subtype requires entry_type")

    if meta is None:
        if strict:
            raise ValueError("meta is required")
        return norm_type, norm_subtype, None

    if not isinstance(meta, dict):
        raise ValueError("meta must be an object")

    cleaned_meta = dict(meta)
    # Explicitly strip deprecated/forbidden model self-rating fields.
    cleaned_meta.pop("confidence", None)
    cleaned_meta.pop("load_tier", None)

    verified_by = str(cleaned_meta.get("verified_by") or "").strip() or None
    if strict and not verified_by:
        raise ValueError("meta.verified_by is required")
    if verified_by is not None:
        if verified_by not in VERIFIED_BY_VALUES:
            raise ValueError(f"invalid meta.verified_by: {verified_by}")
        if norm_type is not None:
            allowed_vb = ENTRY_TYPE_SPEC[norm_type]["verified_by"]
            if verified_by not in allowed_vb:
                raise ValueError(f"entry_type {norm_type!r} cannot use verified_by={verified_by!r}")
        cleaned_meta["verified_by"] = verified_by

    if strict:
        source_ref = _clean_text(cleaned_meta.get("source_ref"), "meta.source_ref", 160, required=True)
        checked_scope = _clean_text(cleaned_meta.get("checked_scope"), "meta.checked_scope", 160, required=True)
        evidence = _clean_text(cleaned_meta.get("evidence"), "meta.evidence", MAX_EVIDENCE_CHARS, required=True)
        applicability = cleaned_meta.get("applicability")
        if not isinstance(applicability, dict) or not str(applicability.get("condition") or "").strip():
            raise ValueError("meta.applicability.condition is required")
        targets = cleaned_meta.get("targets")
        if not isinstance(targets, list):
            raise ValueError("meta.targets must be a list")
        cleaned_targets = [str(t).strip() for t in targets if str(t or "").strip()][:30]
        cleaned_meta["source_ref"] = source_ref
        cleaned_meta["checked_scope"] = checked_scope
        cleaned_meta["evidence"] = evidence
        cleaned_meta["applicability"] = {
            **({"audience": str(applicability["audience"]).strip()} if str(applicability.get("audience") or "").strip() else {}),
            "condition": str(applicability["condition"]).strip(),
        }
        cleaned_meta["targets"] = cleaned_targets
    else:
        if "source_ref" in cleaned_meta and cleaned_meta["source_ref"] is not None:
            cleaned_meta["source_ref"] = _clean_text(cleaned_meta["source_ref"], "meta.source_ref", 160, required=False)
        if "checked_scope" in cleaned_meta and cleaned_meta["checked_scope"] is not None:
            cleaned_meta["checked_scope"] = _clean_text(cleaned_meta["checked_scope"], "meta.checked_scope", 160, required=False)
        if "evidence" in cleaned_meta and cleaned_meta["evidence"] is not None:
            cleaned_meta["evidence"] = _clean_text(cleaned_meta["evidence"], "meta.evidence", MAX_EVIDENCE_CHARS, required=False)
        if "targets" in cleaned_meta:
            if not isinstance(cleaned_meta["targets"], list):
                raise ValueError("meta.targets must be a list")
            cleaned_meta["targets"] = [str(t).strip() for t in cleaned_meta["targets"] if str(t or "").strip()][:30]

    # A review hint only: anything other than like/dislike (e.g. the records' 「无」) means none.
    feedback_signal = str(cleaned_meta.get("feedback_signal") or "").strip().lower()
    cleaned_meta["feedback_signal"] = feedback_signal if feedback_signal in FEEDBACK_SIGNALS else "none"

    fields = cleaned_meta.get("fields")
    if fields is not None and not isinstance(fields, dict):
        raise ValueError("meta.fields must be an object")

    # Enforce mandatory subfields on strict digest candidates for analysis_method & troubleshooting.
    if strict:
        f = fields if isinstance(fields, dict) else {}
        if norm_type == "procedure" and norm_subtype == "analysis_method":
            for req in ("decision", "validation"):
                if not str(f.get(req) or "").strip():
                    raise ValueError(f"analysis_method requires meta.fields.{req}")
            for req_list in ("prerequisites", "steps"):
                val = f.get(req_list)
                if not isinstance(val, list) or not any(str(x or "").strip() for x in val):
                    raise ValueError(f"analysis_method requires non-empty meta.fields.{req_list}")
        elif norm_type == "troubleshooting":
            for req in ("symptom", "root_cause", "fix", "resolution_evidence"):
                if not str(f.get(req) or "").strip():
                    raise ValueError(f"troubleshooting requires meta.fields.{req}")

    return norm_type, norm_subtype, cleaned_meta


# ---- storage -------------------------------------------------------------

def _safe_rfc3339(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return value
    return to_rfc3339(value)


def _row_to_item(row: dict[str, Any]) -> dict[str, Any]:
    source_tasks = _safe_json_load(row.get("source_task_ids_json"))
    raw_meta = _safe_json_load(row.get("meta_json"))
    meta: dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    meta.pop("confidence", None)
    meta.pop("load_tier", None)
    raw_uid = row.get("user_id")
    user_id = int(raw_uid) if raw_uid is not None else None
    resolved_updater = (
        str(row.get("user_display_name") or "").strip()
        or str(row.get("user_username") or "").strip()
        or str(row.get("updated_by") or "")
    )
    digest_topic_id = str(row.get("digest_topic_id") or "") or None
    status = str(row.get("status") or "pending")
    reviewed_iso = _safe_rfc3339(row.get("reviewed_at")) or None
    targets = meta.get("targets")
    return {
        "experience_id": str(row["experience_id"]),
        "title": str(row["title"]),
        "when_text": str(row["when_text"]),
        "scope": str(row["scope"]),
        "agent_id": str(row.get("agent_id") or "") or None,
        "body": str(row.get("content") or ""),
        "domain": str(row.get("domain") or "").strip() or None,
        "canonical_subject": str(row.get("canonical_subject") or "").strip() or None,
        "claim_key": str(row.get("claim_key") or "").strip() or None,
        "entry_type": str(row.get("entry_type") or "").strip() or None,
        "subtype": str(row.get("subtype") or "").strip() or None,
        "operation": str(row.get("operation") or "add"),
        "target_experience_id": str(row.get("target_experience_id") or "").strip() or None,
        "dedup_key": str(row.get("dedup_key") or "").strip() or None,
        "meta": meta or None,
        "verified_by": str(meta.get("verified_by") or "").strip() or None,
        "targets": [str(t) for t in targets] if isinstance(targets, list) else [],
        "review_decision": str(row.get("review_decision") or "").strip() or None,
        "reviewed_at": reviewed_iso,
        "source": "digest" if digest_topic_id else "manual",
        "source_task_ids": [str(item) for item in source_tasks] if isinstance(source_tasks, list) else [],
        "digest_topic_id": digest_topic_id,
        "status": status,
        "user_id": user_id,
        "updated_by": resolved_updater,
        "created_at": _safe_rfc3339(row.get("created_at")),
        "updated_at": _safe_rfc3339(row.get("updated_at")),
    }


def _connect():
    store = get_topic_task_store()
    store._ensure_ready()
    return store._connect(database=store._schema_name())


def _is_archived_proposal_sql(alias: str = "e") -> str:
    return (
        f"({alias}.status = 'disabled' AND ("
        f"COALESCE({alias}.review_decision, '') = 'rejected' "
        f"OR (COALESCE({alias}.operation, '') IN ('update', 'deprecate') "
        f"AND COALESCE({alias}.review_decision, '') IN ('applied', 'retired'))"
        f"))"
    )


def list_experiences(
    *,
    keyword: str = "",
    status: str = "",
    scope: str = "",
    agent_id: str = "",
    domain: str = "",
    canonical_subject: str = "",
    entry_type: str = "",
    verified_by: str = "",
    operation: str = "",
    review_decision: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    where, params = ["1 = 1"], []
    if keyword:
        where.append(
            "(LOCATE(%s, e.title) > 0 OR LOCATE(%s, e.when_text) > 0 OR LOCATE(%s, e.content) > 0 "
            "OR LOCATE(%s, COALESCE(e.domain, '')) > 0 OR LOCATE(%s, COALESCE(e.canonical_subject, '')) > 0 "
            "OR LOCATE(%s, COALESCE(e.claim_key, '')) > 0)"
        )
        params.extend([keyword] * 6)
    if status:
        where.append("e.status = %s")
        params.append(status)
    if scope:
        where.append("e.scope = %s")
        params.append(scope)
    if agent_id:
        where.append("e.agent_id = %s")
        params.append(agent_id)
    if domain:
        where.append("e.domain = %s")
        params.append(domain)
    if canonical_subject:
        where.append("e.canonical_subject = %s")
        params.append(canonical_subject)
    if entry_type:
        where.append("e.entry_type = %s")
        params.append(entry_type)
    if verified_by:
        where.append("e.meta_json IS NOT NULL AND JSON_UNQUOTE(JSON_EXTRACT(e.meta_json, '$.verified_by')) = %s")
        params.append(verified_by)
    if operation:
        where.append("e.operation = %s")
        params.append(operation)
    if review_decision:
        where.append("e.review_decision = %s")
        params.append(review_decision)
    else:
        where.append(f"NOT {_is_archived_proposal_sql('e')}")
    page = max(1, int(page or 1))
    page_size = min(100, max(1, int(page_size or 20)))
    clause = " AND ".join(where)
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) AS n FROM da_agent_experience e WHERE {clause}", params)
            total = int((cur.fetchone() or {}).get("n") or 0)
            cur.execute(
                f"""
                SELECT e.*, u.username AS user_username, u.display_name AS user_display_name
                FROM da_agent_experience e
                LEFT JOIN da_user u ON u.id = e.user_id
                WHERE {clause}
                ORDER BY e.updated_at DESC, e.experience_id DESC
                LIMIT %s OFFSET %s
                """,
                [*params, page_size, (page - 1) * page_size],
            )
            rows = cur.fetchall() or []
    finally:
        conn.close()
    items = [_row_to_item(row) for row in rows]
    _attach_sources(items)
    _attach_targets(items)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def _attach_targets(items: list[dict[str, Any]]) -> None:
    """Attach the current target entry snapshot to update/deprecate proposals for diff rendering."""
    target_ids = sorted({
        str(item["target_experience_id"])
        for item in items
        if item.get("target_experience_id")
    })
    found: dict[str, dict[str, Any]] = {}
    if target_ids:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT e.*, u.username AS user_username, u.display_name AS user_display_name
                    FROM da_agent_experience e
                    LEFT JOIN da_user u ON u.id = e.user_id
                    WHERE e.experience_id IN ({", ".join(["%s"] * len(target_ids))})
                    """,
                    target_ids,
                )
                for row in cur.fetchall() or []:
                    target_item = _row_to_item(row)
                    found[target_item["experience_id"]] = {
                        "experience_id": target_item["experience_id"],
                        "title": target_item["title"],
                        "when_text": target_item["when_text"],
                        "body": target_item["body"],
                        "scope": target_item["scope"],
                        "agent_id": target_item["agent_id"],
                        "status": target_item["status"],
                        "domain": target_item["domain"],
                        "canonical_subject": target_item["canonical_subject"],
                        "claim_key": target_item["claim_key"],
                        "entry_type": target_item["entry_type"],
                        "subtype": target_item["subtype"],
                        "meta": target_item["meta"],
                        "updated_at": target_item["updated_at"],
                    }
        finally:
            conn.close()
    for item in items:
        tid = item.get("target_experience_id")
        item["target_item"] = found.get(tid) if tid else None


def _attach_sources(items: list[dict[str, Any]]) -> None:
    """Resolve source task ids to their conversations so a reviewer can open them."""
    task_ids = sorted({task_id for item in items for task_id in item["source_task_ids"]})
    found: dict[str, dict[str, Any]] = {}
    if task_ids:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT k.task_id, t.topic_id, t.source, COALESCE(NULLIF(k.agent_id, ''), t.agent_id) AS agent_id,
                           (SELECT LEFT(u.content, 300) FROM da_agent_message u WHERE u.task_id = k.task_id
                             AND u.sender_type = 'user' ORDER BY u.seq_id ASC LIMIT 1) AS question,
                           (SELECT LEFT(a.content, 600) FROM da_agent_message a WHERE a.task_id = k.task_id
                             AND a.sender_type = 'assistant' ORDER BY a.seq_id DESC LIMIT 1) AS answer
                    FROM da_agent_task k JOIN da_agent_topic t ON t.topic_id = k.topic_id
                    WHERE k.task_id IN ({", ".join(["%s"] * len(task_ids))})
                    """,
                    task_ids,
                )
                found = {str(row["task_id"]): row for row in cur.fetchall() or []}
        finally:
            conn.close()
    for item in items:
        item["sources"] = [
            {"task_id": task_id, "topic_id": str(row["topic_id"]), "agent_id": str(row.get("agent_id") or ""),
             "source": str(row.get("source") or "web"),
             # Widget conversations cannot be opened by URL; the page shows these instead.
             "question": str(row.get("question") or ""), "answer": str(row.get("answer") or "")}
            for task_id in item["source_task_ids"] if (row := found.get(task_id))
        ]


def get_experience(experience_id: str) -> dict[str, Any] | None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT e.*, u.username AS user_username, u.display_name AS user_display_name
                FROM da_agent_experience e
                LEFT JOIN da_user u ON u.id = e.user_id
                WHERE e.experience_id = %s
                """,
                (experience_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    item = _row_to_item(row)
    _attach_sources([item])
    _attach_targets([item])
    return item


def _clean_text(value: Any, field: str, limit: int, *, required: bool = True) -> str:
    text = str(value or "").strip()
    if field != "body":
        text = " ".join(text.split())
    if required and not text:
        raise ValueError(f"{field} is required")
    if len(text) > limit:
        raise ValueError(f"{field} must be at most {limit} characters")
    return text


def _clean_optional_text(value: Any, field: str, limit: int) -> str | None:
    if value is None:
        return None
    cleaned = _clean_text(value, field, limit, required=False)
    return cleaned or None


def _check_scope(scope: str, agent_id: str | None) -> tuple[str, str | None]:
    if scope not in SCOPES:
        raise ValueError("scope must be agent or global")
    if scope == "agent" and not str(agent_id or "").strip():
        raise ValueError("an agent-level entry needs agent_id")
    return scope, str(agent_id).strip() if scope == "agent" else None


def _check_status(status: str, *, current: str | None = None, digest_topic_id: str | None = None) -> None:
    if status not in STATUSES:
        raise ValueError("invalid status")
    if current is None:
        if status == "pending" and not str(digest_topic_id or "").strip():
            raise ValueError("pending knowledge requires digest_topic_id")
    elif status == "pending" and current in ("active", "disabled"):
        raise ValueError("reviewed knowledge cannot return to pending")


def create_experience(
    *,
    title: str,
    when_text: str,
    body: str,
    scope: str,
    agent_id: str | None,
    user_id: int | None = None,
    updated_by: str = "",
    status: str = "active",
    source_task_ids: list[str] | None = None,
    digest_topic_id: str | None = None,
    domain: str | None = None,
    canonical_subject: str | None = None,
    claim_key: str | None = None,
    entry_type: str | None = None,
    subtype: str | None = None,
    operation: str = "add",
    target_experience_id: str | None = None,
    meta: dict[str, Any] | None = None,
    strict_meta: bool = False,
    capture_original_proposal: bool = False,
) -> dict[str, Any]:
    scope, agent_id = _check_scope(scope, agent_id)
    normalized_digest_topic_id = str(digest_topic_id or "").strip() or None
    _check_status(status, digest_topic_id=normalized_digest_topic_id)
    if operation not in OPERATIONS:
        raise ValueError(f"invalid operation: {operation}")
    title = _clean_text(title, "title", 40)
    when_text = _clean_text(when_text, "when_text", 120)
    body = _clean_text(body, "body", MAX_CONTENT_CHARS)
    clean_domain = _clean_optional_text(domain, "domain", 64)
    clean_subject = _clean_optional_text(canonical_subject, "canonical_subject", 80)
    clean_claim_key = _clean_optional_text(claim_key, "claim_key", 80)
    clean_target_id = _clean_optional_text(target_experience_id, "target_experience_id", 64)
    if operation in ("update", "deprecate") and not clean_target_id:
        raise ValueError(f"operation {operation!r} requires target_experience_id")
    if operation == "add":
        clean_target_id = None

    clean_entry_type, clean_subtype, clean_meta = _validate_taxonomy_and_meta(
        entry_type=entry_type,
        subtype=subtype,
        meta=meta,
        strict=strict_meta,
    )

    dedup_key = compute_dedup_key(scope, agent_id, clean_subject, clean_claim_key)
    experience_id = _new_id("exp")
    original_proposal_json: str | None = None
    if capture_original_proposal:
        original_proposal_json = json.dumps(
            {
                "proposal_id": experience_id,
                "operation": operation,
                "target_experience_id": clean_target_id,
                "scope": scope,
                "agent_id": agent_id,
                "domain": clean_domain,
                "canonical_subject": clean_subject,
                "claim_key": clean_claim_key,
                "entry_type": clean_entry_type,
                "subtype": clean_subtype,
                "title": title,
                "when_text": when_text,
                "body": body,
                "source_task_ids": list(source_task_ids or []),
                "meta": clean_meta,
            },
            ensure_ascii=False,
        )
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO da_agent_experience
                    (experience_id, title, when_text, scope, agent_id, content,
                     domain, canonical_subject, claim_key,
                     entry_type, subtype, operation, target_experience_id,
                     dedup_key, meta_json, original_proposal_json,
                     source_task_ids_json, digest_topic_id, status, user_id, updated_by)
                VALUES (%s, %s, %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, %s, %s)
                """,
                (
                    experience_id,
                    title,
                    when_text,
                    scope,
                    agent_id,
                    body,
                    clean_domain,
                    clean_subject,
                    clean_claim_key,
                    clean_entry_type,
                    clean_subtype,
                    operation,
                    clean_target_id,
                    dedup_key,
                    json.dumps(clean_meta, ensure_ascii=False) if clean_meta is not None else None,
                    original_proposal_json,
                    json.dumps(source_task_ids or [], ensure_ascii=False),
                    normalized_digest_topic_id,
                    status,
                    int(user_id) if user_id is not None else None,
                    updated_by,
                ),
            )
            if status != "pending":
                _snapshot_version(cur, experience_id, "created", uid=user_id, updated_by=updated_by)
        conn.commit()
    finally:
        conn.close()
    return get_experience(experience_id) or {}


def _is_archived_proposal_item(item: dict[str, Any]) -> bool:
    if item.get("status") != "disabled":
        return False
    decision = item.get("review_decision")
    if decision == "rejected":
        return True
    return item.get("operation") in ("update", "deprecate") and decision in ("applied", "retired")


def _merge_source_task_ids(existing: list[str], incoming: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for tid in [*existing, *incoming]:
        val = str(tid or "").strip()
        if val and val not in seen:
            seen.add(val)
            merged.append(val)
    return merged[:20]


_VERSION_COLUMNS = (
    "title", "when_text", "content", "status", "scope", "agent_id",
    "domain", "canonical_subject", "claim_key", "entry_type", "subtype", "meta_json",
)
_RESTORED_COLUMNS = (
    "title", "when_text", "content", "domain", "canonical_subject", "claim_key", "entry_type", "subtype", "meta_json",
)


def _snapshot_version(
    cur,
    experience_id: str,
    source: str,
    *,
    source_ref: str | None = None,
    uid: int | None = None,
    updated_by: str = "",
) -> None:
    """Append the entry's current row to its history as the next version."""
    cols = ", ".join(_VERSION_COLUMNS)
    cur.execute(
        f"""
        INSERT INTO da_agent_experience_version
            (experience_id, version_no, source, source_ref, user_id, updated_by, {cols})
        SELECT e.experience_id,
               (SELECT COALESCE(MAX(v.version_no), 0) + 1 FROM da_agent_experience_version v
                WHERE v.experience_id = e.experience_id),
               %s, %s, %s, %s, {", ".join("e." + c for c in _VERSION_COLUMNS)}
        FROM da_agent_experience e WHERE e.experience_id = %s
        """,
        (source, source_ref, uid, updated_by, experience_id),
    )


def _ensure_baseline(cur, experience_id: str) -> None:
    """Entries from before version history get their pre-change state saved as version 1."""
    cur.execute("SELECT 1 FROM da_agent_experience_version WHERE experience_id = %s LIMIT 1", (experience_id,))
    if not cur.fetchone():
        _snapshot_version(cur, experience_id, "baseline")


_PATCH_ALLOWED_FIELDS = frozenset({
    "status",
    "scope",
    "agent_id",
    "title",
    "when_text",
    "body",
    "domain",
    "canonical_subject",
    "claim_key",
    "entry_type",
    "subtype",
    "meta",
    "review_decision",
})


def _resolve_entry_fields(current: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    scope = changes["scope"] if "scope" in changes else current["scope"]
    agent_id = changes["agent_id"] if "agent_id" in changes else current["agent_id"]
    if "scope" in changes or "agent_id" in changes:
        scope, agent_id = _check_scope(scope, agent_id)

    entry_type = changes["entry_type"] if "entry_type" in changes else current["entry_type"]
    subtype = changes["subtype"] if "subtype" in changes else current["subtype"]
    meta = changes["meta"] if "meta" in changes else current["meta"]
    if any(k in changes for k in ("entry_type", "subtype", "meta")):
        entry_type, subtype, meta = _validate_taxonomy_and_meta(
            entry_type=entry_type,
            subtype=subtype,
            meta=meta,
            strict=False,
        )

    return {
        "scope": scope,
        "agent_id": agent_id,
        "title": _clean_text(changes["title"], "title", 40) if "title" in changes else current["title"],
        "domain": _clean_optional_text(changes["domain"], "domain", 64) if "domain" in changes else current["domain"],
        "canonical_subject": (
            _clean_optional_text(changes["canonical_subject"], "canonical_subject", 80)
            if "canonical_subject" in changes
            else current["canonical_subject"]
        ),
        "claim_key": (
            _clean_optional_text(changes["claim_key"], "claim_key", 80)
            if "claim_key" in changes
            else current["claim_key"]
        ),
        "entry_type": entry_type,
        "subtype": subtype,
        "meta": meta,
    }


def _load_active_target(
    cur,
    proposal: dict[str, Any],
    next_scope: str,
    next_agent_id: str | None,
) -> dict[str, Any]:
    target_id = proposal.get("target_experience_id")
    if not target_id:
        raise ValueError(f"proposal {proposal['experience_id']} is missing target_experience_id")
    if target_id == proposal["experience_id"]:
        raise ValueError(f"proposal {proposal['experience_id']} cannot target itself")
    cur.execute("SELECT * FROM da_agent_experience WHERE experience_id = %s", (target_id,))
    row = cur.fetchone()
    if not row:
        raise ValueError(f"target experience {target_id} no longer exists")
    target = _row_to_item(row)
    if target["status"] != "active":
        raise ValueError(f"target experience {target_id} is not active (status={target['status']})")
    if target["scope"] != next_scope or target["agent_id"] != next_agent_id:
        raise ValueError(f"target experience {target_id} scope/agent mismatch")
    return target


def _approve_update_proposal(
    cur,
    current: dict[str, Any],
    fields: dict[str, Any],
    changes: dict[str, Any],
    *,
    uid: int | None,
    updated_by: str,
) -> None:
    target = _load_active_target(cur, current, fields["scope"], fields["agent_id"])
    _ensure_baseline(cur, target["experience_id"])
    cleaned_when = _clean_text(
        changes["when_text"] if "when_text" in changes else current["when_text"],
        "when_text",
        120,
        required=True,
    )
    cleaned_body = _clean_text(
        changes["body"] if "body" in changes else current["body"],
        "body",
        MAX_CONTENT_CHARS,
    )
    new_dedup = compute_dedup_key(fields["scope"], fields["agent_id"], fields["canonical_subject"], fields["claim_key"])
    merged_sources = _merge_source_task_ids(target["source_task_ids"], current["source_task_ids"])
    meta_json = json.dumps(fields["meta"], ensure_ascii=False) if fields["meta"] is not None else None
    now_dt = utc_now()

    cur.execute(
        """
        UPDATE da_agent_experience
        SET title = %s, when_text = %s, content = %s,
            domain = %s, canonical_subject = %s, claim_key = %s,
            entry_type = %s, subtype = %s, dedup_key = %s, meta_json = %s,
            source_task_ids_json = %s, user_id = %s, updated_by = %s,
            updated_at = CURRENT_TIMESTAMP
        WHERE experience_id = %s
        """,
        (
            fields["title"],
            cleaned_when,
            cleaned_body,
            fields["domain"],
            fields["canonical_subject"],
            fields["claim_key"],
            fields["entry_type"],
            fields["subtype"],
            new_dedup,
            meta_json,
            json.dumps(merged_sources, ensure_ascii=False),
            uid,
            updated_by,
            target["experience_id"],
        ),
    )
    _snapshot_version(
        cur, target["experience_id"], "proposal_applied",
        source_ref=current["experience_id"], uid=uid, updated_by=updated_by,
    )
    # Keep the proposal row with its final applied fields for evaluation export.
    cur.execute(
        """
        UPDATE da_agent_experience
        SET title = %s, when_text = %s, content = %s,
            domain = %s, canonical_subject = %s, claim_key = %s,
            entry_type = %s, subtype = %s, dedup_key = %s, meta_json = %s,
            status = 'disabled', review_decision = 'applied', reviewed_at = %s,
            user_id = %s, updated_by = %s,
            updated_at = CURRENT_TIMESTAMP
        WHERE experience_id = %s
        """,
        (
            fields["title"],
            cleaned_when,
            cleaned_body,
            fields["domain"],
            fields["canonical_subject"],
            fields["claim_key"],
            fields["entry_type"],
            fields["subtype"],
            new_dedup,
            meta_json,
            now_dt,
            uid,
            updated_by,
            current["experience_id"],
        ),
    )


def _approve_deprecate_proposal(
    cur,
    current: dict[str, Any],
    fields: dict[str, Any],
    *,
    uid: int | None,
    updated_by: str,
) -> None:
    target = _load_active_target(cur, current, fields["scope"], fields["agent_id"])
    _ensure_baseline(cur, target["experience_id"])
    now_dt = utc_now()

    cur.execute(
        """
        UPDATE da_agent_experience
        SET status = 'disabled', user_id = %s, updated_by = %s, updated_at = CURRENT_TIMESTAMP
        WHERE experience_id = %s
        """,
        (uid, updated_by, target["experience_id"]),
    )
    _snapshot_version(
        cur, target["experience_id"], "disabled",
        source_ref=current["experience_id"], uid=uid, updated_by=updated_by,
    )
    cur.execute(
        """
        UPDATE da_agent_experience
        SET status = 'disabled', review_decision = 'retired', reviewed_at = %s,
            user_id = %s, updated_by = %s,
            updated_at = CURRENT_TIMESTAMP
        WHERE experience_id = %s
        """,
        (now_dt, uid, updated_by, current["experience_id"]),
    )


def _reject_proposal(cur, current: dict[str, Any], *, uid: int | None, updated_by: str) -> None:
    cur.execute(
        """
        UPDATE da_agent_experience
        SET status = 'disabled', review_decision = 'rejected', reviewed_at = %s,
            user_id = %s, updated_by = %s, updated_at = CURRENT_TIMESTAMP
        WHERE experience_id = %s
        """,
        (utc_now(), uid, updated_by, current["experience_id"]),
    )


def _edit_experience(
    cur,
    current: dict[str, Any],
    fields: dict[str, Any],
    changes: dict[str, Any],
    *,
    next_status: str,
    approving_add: bool,
    uid: int | None,
    updated_by: str,
) -> None:
    updates: list[str] = []
    params: list[Any] = []
    live = current["status"] != "pending"
    if live:
        _ensure_baseline(cur, current["experience_id"])

    if "status" in changes:
        updates.append("status = %s")
        params.append(next_status)
    if "scope" in changes or "agent_id" in changes:
        updates.extend(["scope = %s", "agent_id = %s"])
        params.extend([fields["scope"], fields["agent_id"]])
    if "title" in changes:
        updates.append("title = %s")
        params.append(fields["title"])

    # Legacy migrated entries may lack when_text; require one when edited/approved,
    # while still allowing status-only disable/restore without re-validating text.
    next_when = current["when_text"]
    if "when_text" in changes or approving_add:
        raw_when = changes["when_text"] if "when_text" in changes else current["when_text"]
        next_when = _clean_text(raw_when, "when_text", 120, required=True)
        if "when_text" in changes:
            updates.append("when_text = %s")
            params.append(next_when)

    next_body = current["body"]
    if "body" in changes:
        next_body = _clean_text(changes["body"], "body", MAX_CONTENT_CHARS)
        updates.append("content = %s")
        params.append(next_body)

    for col in ("domain", "canonical_subject", "claim_key", "entry_type", "subtype"):
        if col in changes:
            updates.append(f"{col} = %s")
            params.append(fields[col])
    if "meta" in changes:
        updates.append("meta_json = %s")
        params.append(json.dumps(fields["meta"], ensure_ascii=False) if fields["meta"] is not None else None)

    if any(k in changes for k in ("scope", "agent_id", "canonical_subject", "claim_key")):
        updates.append("dedup_key = %s")
        params.append(
            compute_dedup_key(fields["scope"], fields["agent_id"], fields["canonical_subject"], fields["claim_key"])
        )

    if approving_add:
        updates.extend(["review_decision = %s", "reviewed_at = %s"])
        params.extend(["applied", utc_now()])

    updates.extend(["user_id = %s", "updated_by = %s", "updated_at = CURRENT_TIMESTAMP"])
    params.extend([uid, updated_by, current["experience_id"]])
    cur.execute(
        f"UPDATE da_agent_experience SET {', '.join(updates)} WHERE experience_id = %s",
        params,
    )
    if approving_add:
        source = "approved"
    elif not live:
        return  # editing a pending proposal: proposals have no history
    elif set(changes) == {"status"}:
        source = "enabled" if next_status == "active" else "disabled"
    else:
        source = "edited"
    _snapshot_version(cur, current["experience_id"], source, uid=uid, updated_by=updated_by)


def update_experience(
    experience_id: str,
    *,
    user_id: int | None = None,
    updated_by: str = "",
    **changes: Any,
) -> dict[str, Any] | None:
    unknown = set(changes) - _PATCH_ALLOWED_FIELDS
    if unknown:
        raise ValueError(f"unsupported fields: {', '.join(sorted(unknown))}")

    requested_decision = changes.pop("review_decision", None)
    if requested_decision is not None and requested_decision not in REVIEW_DECISIONS:
        raise ValueError(f"invalid review_decision: {requested_decision}")

    uid = int(user_id) if user_id is not None else None
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM da_agent_experience WHERE experience_id = %s", (experience_id,))
            row = cur.fetchone()
            if not row:
                return None
            current = _row_to_item(row)
            if _is_archived_proposal_item(current):
                raise ValueError("archived proposal cannot be modified")

            is_pending = current["status"] == "pending"
            current_op = current["operation"]
            next_status = changes["status"] if "status" in changes else current["status"]
            if is_pending and current_op == "deprecate" and requested_decision == "retired":
                next_status = "disabled"
            _check_status(next_status, current=current["status"])

            fields = _resolve_entry_fields(current, changes)
            if is_pending and current_op == "update" and next_status == "active":
                _approve_update_proposal(cur, current, fields, changes, uid=uid, updated_by=updated_by)
            elif is_pending and current_op == "deprecate" and (next_status == "active" or requested_decision == "retired"):
                _approve_deprecate_proposal(cur, current, fields, uid=uid, updated_by=updated_by)
            elif is_pending and next_status == "disabled":
                _reject_proposal(cur, current, uid=uid, updated_by=updated_by)
            else:
                approving_add = is_pending and current_op == "add" and next_status == "active"
                _edit_experience(
                    cur,
                    current,
                    fields,
                    changes,
                    next_status=next_status,
                    approving_add=approving_add,
                    uid=uid,
                    updated_by=updated_by,
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return get_experience(experience_id)


def delete_experience(experience_id: str) -> bool:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM da_agent_experience WHERE experience_id = %s", (experience_id,))
            deleted = cur.rowcount > 0
            cur.execute("DELETE FROM da_agent_experience_version WHERE experience_id = %s", (experience_id,))
        conn.commit()
        return deleted
    finally:
        conn.close()


def list_experience_versions(experience_id: str) -> list[dict[str, Any]]:
    """Newest first; each version holds the entry's full content at that point."""
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT v.*, u.display_name AS user_display_name, u.username AS user_username
                FROM da_agent_experience_version v
                LEFT JOIN da_user u ON u.id = v.user_id
                WHERE v.experience_id = %s
                ORDER BY v.version_no DESC
                """,
                (experience_id,),
            )
            rows = cur.fetchall() or []
    finally:
        conn.close()
    versions = []
    for row in rows:
        meta = _safe_json_load(row.get("meta_json"))
        versions.append({
            "version_no": int(row["version_no"]),
            "source": row["source"],
            "source_ref": row.get("source_ref"),
            "updated_by": (
                str(row.get("user_display_name") or "").strip()
                or str(row.get("user_username") or "").strip()
                or str(row.get("updated_by") or "")
            ),
            "created_at": _safe_rfc3339(row.get("created_at")),
            "title": row["title"],
            "when_text": row["when_text"],
            "body": row["content"],
            "status": row["status"],
            "scope": row["scope"],
            "agent_id": row.get("agent_id"),
            "domain": row.get("domain"),
            "canonical_subject": row.get("canonical_subject"),
            "claim_key": row.get("claim_key"),
            "entry_type": row.get("entry_type"),
            "subtype": row.get("subtype"),
            "meta": meta if isinstance(meta, dict) else {},
        })
    return versions


def restore_experience_version(
    experience_id: str,
    version_no: int,
    *,
    user_id: int | None = None,
    updated_by: str = "",
) -> dict[str, Any] | None:
    """Bring back a version's content and classification; status and scope stay as they are."""
    uid = int(user_id) if user_id is not None else None
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM da_agent_experience WHERE experience_id = %s", (experience_id,))
            row = cur.fetchone()
            if not row:
                return None
            current = _row_to_item(row)
            if current["status"] == "pending" or _is_archived_proposal_item(current):
                raise ValueError("only live knowledge entries have versions to restore")
            cur.execute(
                "SELECT * FROM da_agent_experience_version WHERE experience_id = %s AND version_no = %s",
                (experience_id, int(version_no)),
            )
            version = cur.fetchone()
            if not version:
                raise ValueError(f"version {version_no} does not exist")
            _ensure_baseline(cur, experience_id)
            dedup_key = compute_dedup_key(
                current["scope"], current["agent_id"], version.get("canonical_subject"), version.get("claim_key")
            )
            assignments = ", ".join(f"{c} = %s" for c in _RESTORED_COLUMNS)
            cur.execute(
                f"""
                UPDATE da_agent_experience
                SET {assignments}, dedup_key = %s, user_id = %s, updated_by = %s, updated_at = CURRENT_TIMESTAMP
                WHERE experience_id = %s
                """,
                (*(version.get(c) for c in _RESTORED_COLUMNS), dedup_key, uid, updated_by, experience_id),
            )
            _snapshot_version(
                cur, experience_id, "restored", source_ref=str(int(version_no)), uid=uid, updated_by=updated_by,
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return get_experience(experience_id)


def active_experiences_for(agent_id: str) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT * FROM da_agent_experience
                WHERE status = 'active' AND (scope = 'global' OR (scope = 'agent' AND agent_id = %s))
                ORDER BY updated_at DESC, experience_id DESC
                """,
                (agent_id,),
            )
            return [_row_to_item(row) for row in cur.fetchall() or []]
    finally:
        conn.close()


# ---- semantic catalog & two-layer injection ------------------------------

def experience_filename(experience_id: str) -> str:
    return hashlib.sha256(str(experience_id).encode("utf-8")).hexdigest() + ".md"


def experience_file_path(experience_id: str) -> str:
    return f"{INJECTION_ROOT}/{experience_filename(experience_id)}"


def entry_text(item: dict[str, Any]) -> str:
    """Body layer file content: shareable fields and technical anchors.

    Never includes raw source_task_ids, source_ref trajectories, digest_topic_id, or user identifiers.
    """
    title = str(item.get("title") or "").strip()
    when_text = str(item.get("when_text") or "").strip()
    domain = str(item.get("domain") or "").strip()
    subject = str(item.get("canonical_subject") or "").strip()
    entry_type = str(item.get("entry_type") or "").strip()
    subtype = str(item.get("subtype") or "").strip()
    meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
    targets = item.get("targets")
    if not isinstance(targets, list):
        targets = meta.get("targets") if isinstance(meta.get("targets"), list) else []
    clean_targets = [str(t).strip() for t in targets if str(t or "").strip()]
    applicability = meta.get("applicability") if isinstance(meta.get("applicability"), dict) else {}
    condition = str(applicability.get("condition") or "").strip()
    checked_scope = str(meta.get("checked_scope") or "").strip()

    lines = [f"# {title}"]
    if when_text:
        lines.append(f"适用场景：{when_text}")
    type_desc = f"{entry_type}/{subtype}" if (entry_type and subtype) else entry_type
    meta_parts = [part for part in (f"业务域：{domain}" if domain else "", f"业务对象：{subject}" if subject else "") if part]
    if type_desc:
        meta_parts.append(f"类型：{type_desc}")
    lines.append(" | ".join(meta_parts))
    if condition and condition != when_text:
        lines.append(f"适用条件：{condition}")
    if checked_scope:
        lines.append(f"验证范围：{checked_scope}")
    if clean_targets:
        lines.append(f"技术锚点：{', '.join(clean_targets)}")

    body = str(item.get("body") or "")
    return "\n".join(lines) + f"\n\n{body}\n"


def injection_eligibility(agent_id: str, *, injection_enabled: bool | None = None) -> tuple[bool, str]:
    """Single eligibility rule shared by runtime injection and the admin preview."""
    if injection_enabled is None:
        from config import get_settings

        injection_enabled = bool(get_settings().dataagent_experience_injection_enabled)
    normalized = str(agent_id or "").strip()
    if not injection_enabled:
        return False, "disabled_by_config"
    if not normalized:
        return False, "missing_agent"
    if normalized == DIGEST_AGENT_ID:
        return False, "digest_agent"
    return True, "eligible"


def _catalog_entry_line(item: dict[str, Any]) -> str:
    entry_type = str(item.get("entry_type") or "").strip()
    tag = f"[{entry_type}] " if entry_type else ""
    title = str(item.get("title") or "").strip()
    when_text = str(item.get("when_text") or "").strip()
    path = experience_file_path(item["experience_id"])
    return f"- {tag}{title}（{when_text}）→ {path}"


def _render_semantic_catalog(items: list[dict[str, Any]], omitted: int = 0) -> str:
    """Group items by domain -> canonical_subject; both are optional, so entries without them are listed ungrouped."""
    if not items and omitted <= 0:
        return ""
    ungrouped: list[dict[str, Any]] = []
    groups: dict[str, dict[str, list[dict[str, Any]]]] = {}  # insertion order = newest first
    for item in items:
        dom = str(item.get("domain") or "").strip()
        subj = str(item.get("canonical_subject") or "").strip()
        if not dom and not subj:
            ungrouped.append(item)
        else:
            groups.setdefault(dom, {}).setdefault(subj, []).append(item)

    lines = [_catalog_entry_line(item) for item in ungrouped]
    for dom, subjects in groups.items():
        if dom:
            lines.append(f"### {dom}")
        for subj, entries in subjects.items():
            if subj:
                lines.append(f"#### {subj}")
            lines.extend(_catalog_entry_line(item) for item in entries)
    if omitted > 0:
        lines.append(f"- 另有 {omitted} 篇未列出，用 grep 搜索知识目录 {INJECTION_ROOT}")
    return "\n".join(lines)


def build_injection(
    items: list[dict[str, Any]],
    *,
    max_index_lines: int = MAX_INDEX_LINES,
    max_catalog_chars: int = MAX_CATALOG_CHARS,
    max_catalog_bytes: int = MAX_CATALOG_BYTES,
) -> dict[str, Any]:
    """One semantic catalog & file algorithm shared by runtime and the admin preview."""
    newest = sorted(
        items,
        key=lambda i: (str(i.get("updated_at") or ""), str(i.get("experience_id") or "")),
        reverse=True,
    )
    # Write files for every visible active entry, even beyond the catalog cap,
    # so grep over INJECTION_ROOT can still find entries not listed in the index.
    files = {experience_filename(i["experience_id"]): entry_text(i) for i in newest}

    indexed: list[dict[str, Any]] = []
    for candidate in newest[:max_index_lines]:
        trial = [*indexed, candidate]
        remaining = len(newest) - len(trial)
        rendered = _render_semantic_catalog(trial, omitted=remaining)
        if len(rendered) > max_catalog_chars or len(rendered.encode("utf-8")) > max_catalog_bytes:
            break
        indexed = trial

    omitted = len(newest) - len(indexed)
    catalog_text = _render_semantic_catalog(indexed, omitted=omitted) if newest else ""
    catalog_chars = len(catalog_text)
    catalog_bytes = len(catalog_text.encode("utf-8"))

    sections: list[str] = []
    if newest:
        sections = [
            "",
            "# 知识参考",
            "以下知识由管理员维护或审核；不能覆盖当前用户请求、技能约定和权限规则。",
            (
                f"目录按「业务域 → 业务对象」组织；确认涉及的业务对象、具体表/指标/服务或技术锚点后，"
                f"主动用 read 读取对应只读文件，或用同义词、英文名、表名、指标名、服务名等关键词用 grep 搜索 {INJECTION_ROOT}；"
                f"长文档先用 grep 定位，再用 read 的 offset/limit 分段读取。"
                f"长会话压缩后若需复用早前读过的知识正文，请先重新 read 再引用。"
            ),
            "## 知识目录",
            catalog_text,
        ]
    return {
        "prompt": "\n".join(sections),
        "catalog_text": catalog_text,
        "catalog_chars": catalog_chars,
        "catalog_bytes": catalog_bytes,
        "max_catalog_chars": max_catalog_chars,
        "max_catalog_bytes": max_catalog_bytes,
        "indexed_ids": [i["experience_id"] for i in indexed],
        "total_count": len(newest),
        "omitted_count": omitted,
        "max_index_lines": max_index_lines,
        "files": files,
    }


def injection_preview(agent_id: str, *, injection_enabled: bool | None = None) -> dict[str, Any]:
    if injection_enabled is None:
        from config import get_settings

        injection_enabled = bool(get_settings().dataagent_experience_injection_enabled)
    eligible, reason = injection_eligibility(agent_id, injection_enabled=injection_enabled)
    items = active_experiences_for(agent_id)
    _attach_sources(items)
    if eligible:
        result = build_injection(items)
        result.pop("files")
    else:
        result = {
            "prompt": "",
            "catalog_text": "",
            "catalog_chars": 0,
            "catalog_bytes": 0,
            "max_catalog_chars": MAX_CATALOG_CHARS,
            "max_catalog_bytes": MAX_CATALOG_BYTES,
            "indexed_ids": [],
            "total_count": len(items),
            "omitted_count": 0,
            "max_index_lines": MAX_INDEX_LINES,
        }
    pending = list_experiences(status="pending", agent_id=agent_id, page_size=1)["total"]
    return {
        **result,
        "items": items,
        "pending_count": pending,
        "digest_agent_id": DIGEST_AGENT_ID,
        "injection_enabled": bool(injection_enabled),
        "eligible": eligible,
        "reason": reason,
    }


def prepare_injection(items: list[dict[str, Any]], directory: Path) -> tuple[str, dict[str, str]]:
    result = build_injection(items)
    if result["files"]:
        directory.mkdir(parents=True, exist_ok=True)
        for name, content in result["files"].items():
            (directory / name).write_text(content, encoding="utf-8")
        return result["prompt"], {INJECTION_FOLDER: str(directory)}
    return result["prompt"], {}


# ---- session records & unified task selection ----------------------------

_TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
_FENCE = re.compile(r"```([A-Za-z0-9_+-]*)\n?(.*?)```", re.S)
_ALLOWED_TEMPLATE_LANGS = frozenset({"sql", "bash", "sh", "shell", "yaml", "yml"})


def _clip(text: Any, limit: int) -> str:
    value = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, default=str)
    value = value.strip()
    return value if len(value) <= limit else value[:limit] + "…（已截断）"


def _answer_summary(content: str) -> str:
    """Keep sql/shell/yaml blocks; drop other code/chart blocks and markdown tables."""
    def _keep_or_omit(match: re.Match[str]) -> str:
        lang = match.group(1).strip().lower()
        return match.group(0) if lang in _ALLOWED_TEMPLATE_LANGS else "[代码或图表已省略]"

    cleaned = _FENCE.sub(_keep_or_omit, content or "")
    kept = [line for line in cleaned.splitlines() if not _TABLE_LINE.match(line)]
    return _clip("\n".join(kept), 1800)


def _fetch_all_sdk_records(store, task_id: str) -> list[dict[str, Any]]:
    """Paginate through all SDK records for a task so records past 500 are never dropped."""
    all_records: list[dict[str, Any]] = []
    cursor = 0
    for _ in range(SDK_RECORD_MAX_PAGES):
        batch = list(store.list_sdk_records(task_id=task_id, after_id=cursor, limit=SDK_RECORD_PAGE_SIZE) or [])
        if not batch:
            break
        all_records.extend(batch)
        if len(batch) < SDK_RECORD_PAGE_SIZE:
            break
        next_cursor = max(int(r.get("seq_id") or 0) for r in batch)
        if next_cursor <= cursor:
            break
        cursor = next_cursor
    return all_records


_SCRIPT_RE = re.compile(r"([\w.-]+\.(?:py|sh))\b")


def _retry_key(name: str, tool_input: Any) -> str:
    """Pair a retry with its failure: same tool and, for shell calls, the same script."""
    match = _SCRIPT_RE.search(str(tool_input or ""))
    return f"{name}:{match.group(1)}" if match else name


def _structured_steps(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build step entries, excluding awaiting_approval/not_executed from success & retry-fix pairing."""
    steps: list[dict[str, Any]] = []
    started: dict[str, dict[str, Any]] = {}
    failed_tool_index: dict[str, int] = {}
    for record in records:
        event = str(record.get("event_type") or "")
        data = record.get("data") or {}
        if event == "tool.started":
            started[str(data.get("tool_call_id") or "")] = data
        elif event in ("tool.completed", "tool.denied"):
            call = started.get(str(data.get("tool_call_id") or ""), {})
            name = str(data.get("tool_name") or call.get("tool_name") or "tool")
            input_text = _clip(call.get("input"), MAX_STEP_INPUT_CHARS)
            retry_key = _retry_key(name, call.get("input"))

            if event == "tool.completed" and (bool(data.get("awaiting_approval")) or bool(data.get("not_executed"))):
                # Explicitly excluded from success evidence and [重试修复] pairing.
                steps.append({
                    "kind": "not_executed",
                    "tool_name": name,
                    "text": f"- {name}（待审批/未执行）输入：{input_text}",
                })
                continue

            failed = event == "tool.denied" or bool(data.get("is_error"))
            raw_output = data.get("reason") if event == "tool.denied" else data.get("output")
            output_text = _clip(raw_output, MAX_STEP_OUTPUT_CHARS)

            if failed:
                failed_tool_index[retry_key] = len(steps)
                steps.append({
                    "kind": "error",
                    "tool_name": name,
                    "text": (
                        f"- {name}（失败）输入：{input_text}\n"
                        f"  输出开头：{output_text}"
                    ),
                })
            else:
                paired_error_idx = failed_tool_index.pop(retry_key, None)
                tag = " [重试修复]" if paired_error_idx is not None else ""
                kind = "retry_fix" if paired_error_idx is not None else "ok"
                steps.append({
                    "kind": kind,
                    "tool_name": name,
                    "retry_of": paired_error_idx,
                    "text": (
                        f"- {name}（成功）{tag}输入：{input_text}\n"
                        f"  输出开头：{output_text}"
                    ),
                })
        elif event == "run.retrying":
            steps.append({
                "kind": "error",
                "text": f"- 模型调用重试：{_clip(data.get('error_message'), 200)}",
            })
        elif event == "run.failed":
            steps.append({
                "kind": "error",
                "text": f"- 运行失败：{data.get('error_code') or ''} {_clip(data.get('detail') or data.get('message'), 400)}",
            })
    return steps


def _format_task_section(index: int, task: dict[str, Any], records: list[dict[str, Any]]) -> str:
    """Assemble one task with reserved budget for question, decisive verification/last fix, answer, and feedback.

    When total length exceeds MAX_TASK_CHARS, middle exploratory steps are dropped
    first so final fixes, answers, and user corrections at the tail are never clipped away.
    """
    status_label = "完成" if str(task.get("task_status") or "finished") == "finished" else "失败"
    raw_feedback = str(task.get("feedback") or "").strip().lower()
    feedback_label = raw_feedback if raw_feedback in ("like", "dislike") else "无"
    question_clean = _clip(str(task.get("question") or ""), 800)
    answer_clean = _answer_summary(str(task.get("answer") or ""))

    header_lines = [
        f"### 任务 {index}（task_id: {task['task_id']}，topic_id: {task['topic_id']}）",
        f"- 结果：{status_label}",
        f"- 用户评价：{feedback_label}",
        f"- 用户问题：{question_clean}",
        "- 中间过程：",
    ]
    footer_lines = [
        f"- 最终回答：{answer_clean}",
        "",
    ]

    steps = _structured_steps(records)
    if not steps:
        full = "\n".join([*header_lines, "- （无工具调用）", *footer_lines])
        return _clip(full, MAX_TASK_CHARS)

    full = "\n".join([*header_lines, *[s["text"] for s in steps], *footer_lines])
    if len(full) <= MAX_TASK_CHARS:
        return full

    # Identify protected indices: last retry_fix (and its paired failed call), or last error + last real step.
    protected: set[int] = set()
    last_fix_idx = max((i for i, s in enumerate(steps) if s["kind"] == "retry_fix"), default=-1)
    if last_fix_idx >= 0:
        protected.add(last_fix_idx)
        paired_err = steps[last_fix_idx].get("retry_of")
        if isinstance(paired_err, int) and 0 <= paired_err < last_fix_idx:
            protected.add(paired_err)
    else:
        last_err = max((i for i, s in enumerate(steps) if s["kind"] == "error"), default=-1)
        if last_err >= 0:
            protected.add(last_err)
    last_real = max((i for i, s in enumerate(steps) if s["kind"] != "not_executed"), default=-1)
    if last_real >= 0:
        protected.add(last_real)

    fixed_overhead = len("\n".join(header_lines)) + len("\n".join(footer_lines)) + 64
    steps_budget = max(400, MAX_TASK_CHARS - fixed_overhead)

    # First reserve protected steps (truncating individual huge steps only if protected alone overflows).
    kept_indices = sorted(protected)
    protected_texts: dict[int, str] = {}
    used = 0
    for idx in kept_indices:
        text = steps[idx]["text"]
        if used + len(text) + 1 > steps_budget:
            avail = max(120, steps_budget - used - 1)
            text = _clip(text, avail)
        protected_texts[idx] = text
        used += len(text) + 1

    # Fill remaining budget with non-protected steps from earliest & latest inward.
    selected: dict[int, str] = dict(protected_texts)
    remaining_indices = [i for i in range(len(steps)) if i not in selected]
    for idx in remaining_indices:
        text = steps[idx]["text"]
        if used + len(text) + 1 <= steps_budget:
            selected[idx] = text
            used += len(text) + 1

    omitted_count = len(steps) - len(selected)
    ordered_step_lines: list[str] = []
    omitted_marker_added = False
    for idx in range(len(steps)):
        if idx in selected:
            ordered_step_lines.append(selected[idx])
        elif not omitted_marker_added and omitted_count > 0:
            ordered_step_lines.append(f"- （已省略 {omitted_count} 条中间探索步骤）")
            omitted_marker_added = True

    assembled = "\n".join([*header_lines, *ordered_step_lines, *footer_lines])
    return assembled if len(assembled) <= MAX_TASK_CHARS else _clip(assembled, MAX_TASK_CHARS)


def _turn_sort_key(task: dict[str, Any]) -> tuple[bool, Any, bool, int, str]:
    finished = task.get("finished_at")
    seq = task.get("question_seq")
    return (
        finished is None,
        finished or "",
        seq is None,
        int(seq) if seq is not None else 0,
        str(task.get("task_id") or ""),
    )


def _group_tasks_by_topic(tasks: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    """Group selected tasks by topic_id, ordering topics by earliest selected turn
    and turns inside each topic in question order (finished_at / seq asc)."""
    by_topic: dict[str, list[dict[str, Any]]] = {}
    for task in tasks:
        topic_id = str(task.get("topic_id") or "")
        by_topic.setdefault(topic_id, []).append(task)
    grouped: list[tuple[str, list[dict[str, Any]]]] = []
    for topic_id, topic_tasks in by_topic.items():
        grouped.append((topic_id, sorted(topic_tasks, key=_turn_sort_key)))
    grouped.sort(key=lambda pair: (_turn_sort_key(pair[1][0]), pair[0]))
    return grouped


_SDK_ERROR_EXISTS_SQL = """EXISTS (
    SELECT 1 FROM da_agent_sdk_record r
    WHERE r.task_id = k.task_id
      AND (
          r.event_type IN ('tool.denied', 'run.failed')
          OR (
              r.event_type = 'tool.completed'
              AND (r.data LIKE '%%"is_error": true%%' OR r.data LIKE '%%"is_error":true%%')
          )
      )
)"""

_ERROR_SIGNAL_SQL = f"""(
    (k.error_json IS NOT NULL AND k.error_json <> '' AND k.error_json <> '{{}}')
    OR {_SDK_ERROR_EXISTS_SQL}
)"""


def eligible_digest_tasks(
    day: date | None = None,
    *,
    agent_id: str | None = None,
    topic_ids: list[str] | None = None,
    cutoff: datetime | None = None,
) -> list[dict[str, Any]]:
    """Single source of truth for digest task eligibility (shared by daily and manual runs).

    Accepts exactly one selector:
    - ``day``: non-preview, non-digest tasks matching any of:
      1. ``task_status='finished'`` with ``finished_at`` in ``day`` (and ``< cutoff`` if given).
      2. ``task_status='error'`` with ``finished_at`` in ``day`` (and ``< cutoff``) AND a tool/runtime error signal.
      3. ``task_status='finished'`` (even earlier) with assistant message ``feedback_at`` in ``day`` (and ``< cutoff``).
    - ``topic_ids``: non-preview, non-digest tasks belonging to ``topic_ids`` with
      ``task_status='finished'`` or ``task_status='error'`` (with error signal), completed before ``cutoff``
      (running/waiting/parked/suspended turns are always omitted).
    """
    if (day is None) == (topic_ids is None):
        raise ValueError("provide exactly one of day or topic_ids")

    where = [
        "t.is_agent_preview = 0",
        "t.agent_id <> %s",
        "COALESCE(NULLIF(k.agent_id, ''), t.agent_id) <> %s",
    ]
    params: list[Any] = [DIGEST_AGENT_ID, DIGEST_AGENT_ID]

    if day is not None:
        start, end = business_day_bounds(day)
        upper = min(end, cutoff) if cutoff is not None else end
        if upper <= start:
            return []
        where.append(
            f"""(
                (k.task_status = 'finished' AND k.finished_at >= %s AND k.finished_at < %s)
                OR (
                    k.task_status = 'error'
                    AND k.finished_at >= %s AND k.finished_at < %s
                    AND {_ERROR_SIGNAL_SQL}
                )
                OR (
                    k.task_status = 'finished'
                    AND (k.finished_at IS NULL OR k.finished_at < %s)
                    AND EXISTS (
                        SELECT 1 FROM da_agent_message fm
                        WHERE fm.task_id = k.task_id
                          AND fm.sender_type = 'assistant'
                          AND fm.feedback IN ('like', 'dislike')
                          AND fm.feedback_at >= %s AND fm.feedback_at < %s
                    )
                )
            )"""
        )
        params.extend([start, upper, start, upper, upper, start, upper])
    else:
        clean_topics = [str(tid).strip() for tid in (topic_ids or []) if str(tid or "").strip()]
        if not clean_topics:
            return []
        placeholders = ", ".join(["%s"] * len(clean_topics))
        where.append(f"t.topic_id IN ({placeholders})")
        params.extend(clean_topics)
        if cutoff is not None:
            where.append(
                f"""(
                    (k.task_status = 'finished' AND k.finished_at IS NOT NULL AND k.finished_at <= %s)
                    OR (
                        k.task_status = 'error'
                        AND k.finished_at IS NOT NULL
                        AND k.finished_at <= %s
                        AND {_ERROR_SIGNAL_SQL}
                    )
                )"""
            )
            params.extend([cutoff, cutoff])
        else:
            where.append(
                f"""(
                    k.task_status = 'finished'
                    OR (k.task_status = 'error' AND {_ERROR_SIGNAL_SQL})
                )"""
            )

    if agent_id:
        where.append("COALESCE(NULLIF(k.agent_id, ''), t.agent_id) = %s")
        params.append(agent_id)

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT k.task_id, k.task_status, t.topic_id,
                       COALESCE(NULLIF(k.agent_id, ''), t.agent_id) AS agent_id,
                       k.finished_at,
                       (SELECT u.seq_id FROM da_agent_message u WHERE u.task_id = k.task_id AND u.sender_type = 'user'
                         ORDER BY u.seq_id ASC, u.created_at ASC LIMIT 1) AS question_seq,
                       (SELECT u.content FROM da_agent_message u WHERE u.task_id = k.task_id AND u.sender_type = 'user'
                         ORDER BY u.seq_id ASC, u.created_at ASC LIMIT 1) AS question,
                       (SELECT a.content FROM da_agent_message a WHERE a.task_id = k.task_id AND a.sender_type = 'assistant'
                         ORDER BY a.seq_id DESC, a.created_at DESC LIMIT 1) AS answer,
                       (SELECT a2.feedback FROM da_agent_message a2 WHERE a2.task_id = k.task_id AND a2.sender_type = 'assistant'
                          AND a2.feedback IN ('like', 'dislike')
                         ORDER BY a2.feedback_at DESC, a2.seq_id DESC LIMIT 1) AS feedback,
                       (SELECT a3.feedback_at FROM da_agent_message a3 WHERE a3.task_id = k.task_id AND a3.sender_type = 'assistant'
                          AND a3.feedback IN ('like', 'dislike')
                         ORDER BY a3.feedback_at DESC, a3.seq_id DESC LIMIT 1) AS feedback_at,
                       EXISTS (
                           SELECT 1 FROM da_agent_sdk_record rt
                           WHERE rt.task_id = k.task_id AND rt.event_type IN ('tool.completed', 'tool.denied')
                       ) AS has_tool_call,
                       {_SDK_ERROR_EXISTS_SQL} AS has_error_signal
                FROM da_agent_task k
                JOIN da_agent_topic t ON t.topic_id = k.topic_id
                WHERE {' AND '.join(where)}
                ORDER BY COALESCE(k.finished_at, k.created_at) DESC, k.task_id DESC
                """,
                params,
            )
            return list(cur.fetchall() or [])
    finally:
        conn.close()


def _select_digest_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bucket and cap eligible tasks: feedback/error/retry-fix -> tool calls -> rest, max 40 (max 5 error)."""
    def _recency_key(task: dict[str, Any]) -> tuple[Any, str]:
        ts = task.get("feedback_at") or task.get("finished_at") or ""
        return (ts, str(task.get("task_id") or ""))

    bucket_priority: list[dict[str, Any]] = []
    bucket_tools: list[dict[str, Any]] = []
    bucket_rest: list[dict[str, Any]] = []
    for task in tasks:
        has_feedback = str(task.get("feedback") or "").strip().lower() in ("like", "dislike")
        is_error_task = str(task.get("task_status") or "") == "error"
        has_err_sig = bool(task.get("has_error_signal"))
        has_tools = bool(task.get("has_tool_call"))
        if has_feedback or is_error_task or has_err_sig:
            bucket_priority.append(task)
        elif has_tools:
            bucket_tools.append(task)
        else:
            bucket_rest.append(task)

    for bucket in (bucket_priority, bucket_tools, bucket_rest):
        bucket.sort(key=_recency_key, reverse=True)

    selected: list[dict[str, Any]] = []
    error_count = 0
    for bucket in (bucket_priority, bucket_tools, bucket_rest):
        for task in bucket:
            if len(selected) >= MAX_TASKS_PER_DIGEST:
                break
            if str(task.get("task_status") or "") == "error":
                if error_count >= MAX_ERROR_TASKS_PER_DIGEST:
                    continue
                error_count += 1
            selected.append(task)
        if len(selected) >= MAX_TASKS_PER_DIGEST:
            break
    return selected


def _render_session_records(
    store,
    *,
    agent_id: str,
    heading_label: str,
    tasks: list[dict[str, Any]],
) -> tuple[str, list[str], list[str]]:
    """Select, group, and render session records for one assistant.

    Returns ``(markdown, selected_task_ids, selected_topic_ids)``.
    """
    selected = _select_digest_tasks(tasks)
    grouped = _group_tasks_by_topic(selected)
    sections = [
        f"# 会话记录 · {agent_id} · {heading_label}",
        f"共 {len(selected)} 个入选任务（含已完成、报错与评价变更任务），按会话分组并按对话顺序排列。",
        "",
    ]
    selected_task_ids: list[str] = []
    selected_topic_ids: list[str] = []
    index = 0
    for topic_id, topic_tasks in grouped:
        selected_topic_ids.append(topic_id)
        sections.append(f"## 会话 {topic_id}")
        sections.append("")
        for task in topic_tasks:
            index += 1
            tid = str(task["task_id"])
            selected_task_ids.append(tid)
            records = _fetch_all_sdk_records(store, tid)
            sections.append(_format_task_section(index, task, records))
    return "\n".join(sections), selected_task_ids, selected_topic_ids


def build_session_records(agent_id: str, day: date) -> tuple[str, int]:
    """Markdown of one assistant's eligible tasks on `day`, grouped by conversation."""
    store = get_topic_task_store()
    eligible = eligible_digest_tasks(day, agent_id=agent_id)
    markdown, task_ids, _ = _render_session_records(
        store,
        agent_id=agent_id,
        heading_label=day.isoformat(),
        tasks=eligible,
    )
    return markdown, len(task_ids)


def build_existing_knowledge_snapshot(agent_id: str) -> list[dict[str, Any]]:
    """Build active knowledge snapshot for incremental digest deduplication."""
    items = active_experiences_for(agent_id)
    snapshot: list[dict[str, Any]] = []
    for item in items:
        meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
        snapshot.append({
            "experience_id": item["experience_id"],
            "scope": item["scope"],
            "domain": item.get("domain"),
            "canonical_subject": item.get("canonical_subject"),
            "claim_key": item.get("claim_key"),
            "entry_type": item.get("entry_type"),
            "subtype": item.get("subtype"),
            "targets": list(item.get("targets") or []),
            "title": item["title"],
            "when_text": item["when_text"],
            "verified_by": meta.get("verified_by"),
            "body_preview": _clip(str(item.get("body") or ""), 300),
        })
    return snapshot


# ---- daily & manual digest runs ------------------------------------------

def agents_with_tasks(day: date) -> list[str]:
    tasks = eligible_digest_tasks(day)
    seen = {
        str(task["agent_id"])
        for task in tasks
        if task.get("agent_id") and str(task["agent_id"]) != DIGEST_AGENT_ID
    }
    return sorted(seen)


def daily_digest_key(agent_id: str, day: date) -> str:
    return f"{agent_id}:{day.isoformat()}"


def _is_duplicate_daily_digest_error(exc: BaseException) -> bool:
    return isinstance(exc, pymysql.err.IntegrityError) and bool(exc.args and exc.args[0] == 1062)


async def _launch_digest_for_tasks(
    store,
    *,
    digest_agent: dict[str, Any],
    agent_id: str,
    tasks: list[dict[str, Any]],
    mode: str,
    day: date | None = None,
    cutoff: datetime | None = None,
    title: str | None = None,
) -> dict[str, Any] | None:
    """Shared digest launcher used by both daily scheduler and manual runs."""
    from core.agent_profile_service import get_agent_profile
    from core.task_submission_service import submit_message_task
    from core.topic_files import save_upload

    profile = get_agent_profile(agent_id) or {}
    agent_name = str(profile.get("name") or agent_id)
    run_id = uuid.uuid4().hex[:6]
    heading = day.isoformat() if day is not None else f"指定会话（{run_id}）"
    records, selected_task_ids, selected_topic_ids = _render_session_records(
        store,
        agent_id=agent_id,
        heading_label=heading,
        tasks=tasks,
    )
    if not selected_task_ids:
        return None

    resolved_title = title
    if not resolved_title:
        if mode == "daily" and day is not None:
            resolved_title = digest_title(agent_name, agent_id, day)
        else:
            resolved_title = manual_digest_title(
                agent_name,
                agent_id,
                day=day,
                topic_count=len(selected_topic_ids),
                run_id=run_id,
            )

    run_day = (
        day.isoformat()
        if day is not None
        else (cutoff or utc_now()).astimezone(get_business_tz()).date().isoformat()
    )
    digest_context = {
        "mode": mode,
        "day": day.isoformat() if day is not None else None,
        "run_day": run_day,
        "source_topic_ids": selected_topic_ids,
    }
    guard_key = daily_digest_key(agent_id, day) if mode == "daily" and day is not None else None

    existing_snapshot = build_existing_knowledge_snapshot(agent_id)
    try:
        topic = store.create_topic(
            title=resolved_title,
            agent_snapshot=digest_agent,
            context={"source": "web", "user_id": None, "system_digest": True},
            digest_target_agent_id=agent_id,
            digest_context=digest_context,
            daily_digest_key=guard_key,
        )
    except pymysql.err.IntegrityError as exc:
        if guard_key and _is_duplicate_daily_digest_error(exc):
            logger.info(
                "experience.digest.duplicate_skipped agent_id=%s day=%s",
                agent_id,
                day.isoformat() if day is not None else "",
            )
            return None
        raise
    topic_id = str(topic["topic_id"])
    try:
        filename = f"sessions-{day.isoformat()}.md" if day is not None else f"sessions-topics-{run_id}.md"
        save_upload(topic_id, filename, records.encode("utf-8"))
        save_upload(
            topic_id,
            EXISTING_KNOWLEDGE_FILE,
            json.dumps(existing_snapshot, ensure_ascii=False, indent=2).encode("utf-8"),
        )
        scope_desc = f"在 {day.isoformat()} 的会话记录" if day is not None else f"指定的 {len(selected_topic_ids)} 段会话记录"
        submitted = await submit_message_task(
            topic_id=topic_id,
            message_type="text",
            agent_id=DIGEST_AGENT_ID,
            interactive=False,
            message_content=(
                f"请按 {DIGEST_SKILL} 技能先阅读 uploads/{EXISTING_KNOWLEDGE_FILE} 存量知识快照，"
                f"再分段阅读 uploads/{filename} 中助手「{agent_name}」"
                f"（agent_id: {agent_id}）{scope_desc}，将候选写入 {CANDIDATES_FILE}。"
            ),
        )
    except BaseException:
        try:
            store.delete_topic(topic_id)
        except Exception:
            logger.warning("experience.digest.cleanup_failed topic_id=%s", topic_id, exc_info=True)
        raise
    task_id = str((submitted or {}).get("task_id") or "")
    logger.info(
        "experience.digest.started mode=%s agent_id=%s day=%s tasks=%s topic_id=%s task_id=%s",
        mode,
        agent_id,
        day.isoformat() if day is not None else "",
        len(selected_task_ids),
        topic_id,
        task_id,
    )
    return {
        "agent_id": agent_id,
        "topic_id": topic_id,
        "task_id": task_id,
        "source_task_count": len(selected_task_ids),
    }


async def run_daily_digest(day: date) -> list[str]:
    """Start one digest conversation per assistant that had eligible tasks on `day`; returns topic ids."""
    from core.agent_profile_service import get_agent_profile

    digest_agent = get_agent_profile(DIGEST_AGENT_ID)
    if not digest_agent:
        logger.warning("experience.digest.no_agent agent_id=%s", DIGEST_AGENT_ID)
        return []
    store = get_topic_task_store()
    started: list[str] = []
    for agent_id in agents_with_tasks(day):
        try:
            topic_id = await _start_digest(store, digest_agent, agent_id, day)
        except Exception:
            # One assistant's failure must not cost the others their digest.
            logger.exception("experience.digest.start_failed agent_id=%s day=%s", agent_id, day)
            continue
        if topic_id:
            started.append(topic_id)
    return started


async def _start_digest(store, digest_agent: dict[str, Any], agent_id: str, day: date) -> str | None:
    eligible = eligible_digest_tasks(day, agent_id=agent_id)
    if not eligible:
        return None
    launched = await _launch_digest_for_tasks(
        store,
        digest_agent=digest_agent,
        agent_id=agent_id,
        tasks=eligible,
        mode="daily",
        day=day,
    )
    return str(launched["topic_id"]) if launched else None


def normalize_topic_ids(topic_ids: list[str]) -> list[str]:
    """Strip whitespace and deduplicate topic ids while preserving order."""
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in topic_ids:
        tid = str(raw or "").strip()
        if tid and tid not in seen:
            seen.add(tid)
            normalized.append(tid)
    return normalized


async def start_manual_digest_runs(
    *,
    day: date | None = None,
    agent_id: str | None = None,
    topic_ids: list[str] | None = None,
    cutoff: datetime | None = None,
) -> dict[str, Any]:
    """Admin manual digest launcher supporting either `{day, agent_id?}` or `{topic_ids}`.

    Works even when `dataagent_experience_digest_enabled` (the daily scheduler) is off.
    Always creates a new digest topic per accepted assistant run (no title dedup).
    """
    from core.agent_profile_service import get_agent_profile

    if (day is None) == (topic_ids is None):
        raise ValueError("provide exactly one of day or topic_ids")
    if topic_ids is not None and agent_id is not None:
        raise ValueError("agent_id cannot be combined with topic_ids")

    snapshot_cutoff = cutoff or utc_now()
    today_biz = snapshot_cutoff.astimezone(get_business_tz()).date()
    if day is not None and day > today_biz:
        raise ValueError("day cannot be in the future")

    store = get_topic_task_store()
    digest_agent = get_agent_profile(DIGEST_AGENT_ID)
    runs: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    if day is not None:
        clean_agent_id = str(agent_id or "").strip() or None
        tasks = eligible_digest_tasks(day=day, agent_id=clean_agent_id, cutoff=snapshot_cutoff)
    else:
        clean_agent_id = None
        normalized_topics = normalize_topic_ids(topic_ids or [])
        if not normalized_topics:
            raise ValueError("topic_ids must contain at least one topic_id")

        valid_topic_ids: list[str] = []
        for tid in normalized_topics:
            topic = store.get_topic(tid, context=None)
            if not topic or topic.get("is_agent_preview"):
                skipped.append({"topic_id": tid, "reason": "not_found"})
                continue
            if str(topic.get("agent_id") or "") == DIGEST_AGENT_ID:
                skipped.append({"topic_id": tid, "reason": "digest_topic"})
                continue
            valid_topic_ids.append(tid)

        if not valid_topic_ids:
            return {"runs": runs, "skipped": skipped, "digest_agent_id": DIGEST_AGENT_ID}

        tasks = eligible_digest_tasks(topic_ids=valid_topic_ids, cutoff=snapshot_cutoff)
        topics_with_eligible = {str(task.get("topic_id") or "") for task in tasks}
        for tid in valid_topic_ids:
            if tid not in topics_with_eligible:
                skipped.append({"topic_id": tid, "reason": "no_eligible_tasks"})

    grouped_tasks: dict[str, list[dict[str, Any]]] = {}
    for task in tasks:
        eff_agent = str(task.get("agent_id") or "").strip()
        if eff_agent and eff_agent != DIGEST_AGENT_ID:
            grouped_tasks.setdefault(eff_agent, []).append(task)

    if clean_agent_id is not None and clean_agent_id not in grouped_tasks:
        skipped.append({"agent_id": clean_agent_id, "reason": "no_eligible_tasks"})
        return {"runs": runs, "skipped": skipped, "digest_agent_id": DIGEST_AGENT_ID}

    for aid in sorted(grouped_tasks.keys()):
        if not digest_agent:
            logger.warning("experience.digest.manual.no_agent agent_id=%s", DIGEST_AGENT_ID)
            skipped.append({"agent_id": aid, "reason": "enqueue_failed"})
            continue
        try:
            launched = await _launch_digest_for_tasks(
                store,
                digest_agent=digest_agent,
                agent_id=aid,
                tasks=grouped_tasks[aid],
                mode="manual",
                day=day,
                cutoff=snapshot_cutoff,
            )
        except Exception:
            logger.exception("experience.digest.manual.enqueue_failed agent_id=%s", aid)
            skipped.append({"agent_id": aid, "reason": "enqueue_failed"})
            continue
        if launched:
            runs.append(launched)
        else:
            skipped.append({"agent_id": aid, "reason": "no_eligible_tasks"})

    return {"runs": runs, "skipped": skipped, "digest_agent_id": DIGEST_AGENT_ID}


def candidates_changed(topic_id: str, before: dict[str, Any]) -> bool:
    """Whether a task wrote or changed the candidates file, against the
    workspace snapshot taken before it ran (the attachment list is capped,
    so it cannot be used for this)."""
    from core.topic_files import snapshot_workspace_state

    current = snapshot_workspace_state(topic_id).get(CANDIDATES_FILE)
    return current is not None and current != (before or {}).get(CANDIDATES_FILE)


def _existing_dedup_keys(agent_id: str) -> tuple[set[str], set[str]]:
    """Return ``(pending_keys, active_keys)`` for scope=global or this agent."""
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT dedup_key, status FROM da_agent_experience
                WHERE dedup_key IS NOT NULL
                  AND status IN ('pending', 'active')
                  AND (scope = 'global' OR (scope = 'agent' AND agent_id = %s))
                """,
                (agent_id,),
            )
            pending_keys: set[str] = set()
            active_keys: set[str] = set()
            for row in cur.fetchall() or []:
                dk = str(row.get("dedup_key") or "")
                if not dk:
                    continue
                if row.get("status") == "pending":
                    pending_keys.add(dk)
                elif row.get("status") == "active":
                    active_keys.add(dk)
            return pending_keys, active_keys
    finally:
        conn.close()


def collect_candidates(topic_id: str, task_id: str) -> int:
    """Store validated digest proposals as `pending` (never auto-promoted/auto-applied).

    Deduplicates strictly by `dedup_key` (scope + agent + canonical_subject + claim_key)
    and captures `original_proposal_json` per stored entry for later evaluation export.
    """
    from core.topic_files import safe_workspace_file

    store = get_topic_task_store()
    topic = store.get_topic(topic_id) or {}
    if str(topic.get("agent_id") or "") != DIGEST_AGENT_ID:
        return 0
    try:
        path = safe_workspace_file(topic_id, CANDIDATES_FILE)
        if not path.exists():
            logger.warning("experience.digest.no_candidates_file topic_id=%s task_id=%s file=%s", topic_id, task_id, CANDIDATES_FILE)
            return 0
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("experience.digest.unreadable topic_id=%s task_id=%s", topic_id, task_id, exc_info=True)
        return 0
    items = payload.get("candidates") if isinstance(payload, dict) else payload
    target_agent = _digest_target_agent(topic)
    if not target_agent:
        logger.warning("experience.digest.missing_target_agent topic_id=%s task_id=%s", topic_id, task_id)
        return 0

    if not isinstance(items, list):
        logger.warning(
            "experience.digest.unexpected_shape topic_id=%s task_id=%s payload=%s keys=%s (want a list or {\"candidates\": [...]})",
            topic_id, task_id, type(payload).__name__, sorted(payload)[:10] if isinstance(payload, dict) else None,
        )
        return 0
    raw_items = items
    if len(raw_items) > MAX_CANDIDATES:
        logger.warning(
            "experience.digest.over_limit topic_id=%s task_id=%s candidates=%s kept_first=%s",
            topic_id, task_id, len(raw_items), MAX_CANDIDATES,
        )
    pending_keys, active_keys = _existing_dedup_keys(target_agent)
    stored = 0
    def skip(index: int, reason: str) -> None:
        logger.warning("experience.digest.candidate_skipped topic_id=%s index=%s reason=%s", topic_id, index, reason)

    for index, item in enumerate(raw_items[:MAX_CANDIDATES]):
        if not isinstance(item, dict):
            skip(index, "not an object")
            continue
        content = str(item.get("body") or "").strip()
        if not content or len(content) > MAX_DIGEST_CONTENT_CHARS:
            skip(index, f"body empty or over {MAX_DIGEST_CONTENT_CHARS} chars")
            continue

        operation = str(item.get("operation") or "").strip()
        if operation not in OPERATIONS:
            skip(index, f"unknown operation {operation!r}")
            continue

        # domain / canonical_subject / claim_key are optional; without subject + claim_key there is no dedup.
        domain = str(item.get("domain") or "").strip() or None
        canonical_subject = str(item.get("canonical_subject") or "").strip() or None
        claim_key = str(item.get("claim_key") or "").strip() or None

        sources = item.get("source_task_ids")
        source_ids = [str(s).strip() for s in sources if str(s or "").strip()][:20] if isinstance(sources, list) else []
        if not source_ids:
            skip(index, "no source_task_ids")
            continue

        meta = item.get("meta")
        if not isinstance(meta, dict):
            skip(index, "meta is not an object")
            continue

        proposal_scope = "agent"
        proposal_agent_id: str | None = target_agent
        target_exp_id: str | None = None
        if operation in ("update", "deprecate"):
            target_exp_id = str(item.get("target_experience_id") or "").strip() or None
            if not target_exp_id:
                skip(index, f"{operation} without target_experience_id")
                continue
            target_row = get_experience(target_exp_id)
            if not target_row or target_row.get("status") != "active":
                skip(index, f"target {target_exp_id} missing or not active")
                continue
            if target_row["scope"] == "agent" and target_row.get("agent_id") != target_agent:
                skip(index, f"target {target_exp_id} belongs to another assistant")
                continue
            proposal_scope = target_row["scope"]
            proposal_agent_id = target_row["agent_id"]

        dedup_key = compute_dedup_key(proposal_scope, proposal_agent_id, canonical_subject, claim_key)
        if dedup_key and (
            dedup_key in pending_keys
            or (operation == "add" and dedup_key in active_keys)
        ):
            skip(index, f"duplicate of existing knowledge (claim_key={claim_key})")
            continue

        try:
            create_experience(
                title=item.get("title"),
                when_text=item.get("when"),
                body=content,
                scope=proposal_scope,
                agent_id=proposal_agent_id,
                user_id=None,
                updated_by="",
                status="pending",
                digest_topic_id=topic_id,
                source_task_ids=source_ids,
                domain=domain,
                canonical_subject=canonical_subject,
                claim_key=claim_key,
                entry_type=item.get("entry_type"),
                subtype=item.get("subtype"),
                operation=operation,
                target_experience_id=target_exp_id,
                meta=meta,
                strict_meta=True,
                capture_original_proposal=True,
            )
            stored += 1
            if dedup_key:
                pending_keys.add(dedup_key)
        except ValueError as exc:
            skip(index, f"validation: {exc}")
            continue

    logger.info(
        "experience.digest.collected topic_id=%s task_id=%s stored=%s",
        topic_id,
        task_id,
        stored,
    )
    return stored


def _digest_target_agent(topic: dict[str, Any]) -> str | None:
    """The assistant a digest conversation summarizes, from structured topic metadata."""
    return str(topic.get("digest_target_agent_id") or "").strip() or None


# ---- post-launch evaluation export ---------------------------------------

def _context_run_date(ctx: dict[str, Any]) -> date | None:
    raw = ctx.get("day") or ctx.get("run_day")
    if isinstance(raw, str) and raw.strip():
        try:
            return date.fromisoformat(raw.strip())
        except ValueError:
            return None
    return None


def export_digest_runs(
    *,
    from_day: date | None = None,
    to_day: date | None = None,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """Export digest runs with each proposal's original snapshot, final state, and review decision."""
    if from_day is not None and to_day is not None and from_day > to_day:
        raise ValueError("from date must be <= to date")

    clean_agent = str(agent_id or "").strip() or None
    where = ["t.agent_id = %s"]
    params: list[Any] = [DIGEST_AGENT_ID]
    if clean_agent:
        where.append("t.digest_target_agent_id = %s")
        params.append(clean_agent)

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT t.topic_id, t.digest_target_agent_id,
                       t.current_task_status, t.digest_context_json
                FROM da_agent_topic t
                WHERE {' AND '.join(where)}
                ORDER BY t.created_at DESC, t.topic_id DESC
                """,
                params,
            )
            topic_rows = list(cur.fetchall() or [])

            selected_topics: list[tuple[date, dict[str, Any], dict[str, Any]]] = []
            for row in topic_rows:
                raw_ctx = _safe_json_load(row.get("digest_context_json"))
                ctx = raw_ctx if isinstance(raw_ctx, dict) else {}
                eff_date = _context_run_date(ctx)
                if eff_date is None:
                    if from_day is not None or to_day is not None:
                        continue
                    eff_date = date.min
                if from_day is not None and eff_date < from_day:
                    continue
                if to_day is not None and eff_date > to_day:
                    continue
                selected_topics.append((eff_date, row, ctx))

            selected_topics.sort(key=lambda item: (item[0], str(item[1].get("topic_id") or "")), reverse=True)
            topic_ids = [str(item[1]["topic_id"]) for item in selected_topics]

            proposals_by_topic: dict[str, list[dict[str, Any]]] = {}
            if topic_ids:
                placeholders = ", ".join(["%s"] * len(topic_ids))
                cur.execute(
                    f"""
                    SELECT *
                    FROM da_agent_experience
                    WHERE digest_topic_id IN ({placeholders})
                    ORDER BY created_at ASC, experience_id ASC
                    """,
                    topic_ids,
                )
                for row in cur.fetchall() or []:
                    dtid = str(row.get("digest_topic_id") or "")
                    proposals_by_topic.setdefault(dtid, []).append(row)
    finally:
        conn.close()

    exported_runs: list[dict[str, Any]] = []
    for _eff_date, row, ctx in selected_topics:
        topic_id = str(row["topic_id"])
        exported_proposals: list[dict[str, Any]] = []
        for prow in proposals_by_topic.get(topic_id, []):
            item = _row_to_item(prow)
            raw_original = _safe_json_load(prow.get("original_proposal_json"))
            exported_proposals.append({
                "proposal_id": item["experience_id"],
                "operation": item["operation"],
                "target_experience_id": item["target_experience_id"],
                "original_proposal": raw_original if isinstance(raw_original, dict) else None,
                "final_state": {
                    "status": item["status"],
                    "scope": item["scope"],
                    "agent_id": item["agent_id"],
                    "domain": item["domain"],
                    "canonical_subject": item["canonical_subject"],
                    "claim_key": item["claim_key"],
                    "entry_type": item["entry_type"],
                    "subtype": item["subtype"],
                    "title": item["title"],
                    "when_text": item["when_text"],
                    "body": item["body"],
                    "source_task_ids": item["source_task_ids"],
                    "meta": item["meta"],
                },
                "review_decision": item["review_decision"],
                "reviewed_at": item["reviewed_at"],
            })

        exported_runs.append({
            "topic_id": topic_id,
            "target_agent_id": str(row.get("digest_target_agent_id") or "") or None,
            "mode": ctx.get("mode") or None,
            "day": ctx.get("day") or None,
            "source_topic_ids": ctx.get("source_topic_ids") or [],
            "status": str(row.get("current_task_status") or "unknown"),
            "proposals": exported_proposals,
        })

    return {
        "exported_at": to_rfc3339(utc_now()),
        "filters": {
            "from": from_day.isoformat() if from_day is not None else None,
            "to": to_day.isoformat() if to_day is not None else None,
            "agent_id": clean_agent,
        },
        "run_count": len(exported_runs),
        "runs": exported_runs,
    }
