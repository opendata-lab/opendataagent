"""Knowledge library: daily digest, admin management, semantic catalog & two-layer injection.

See docs/design/2026-12-09-knowledge-digest-design.md. The digest is an ordinary
conversation of the built-in 经验总结 agent: the backend writes sanitized session
records and the active knowledge snapshot into its workspace, the agent reads
them with its skill and writes structured proposals to
output/experience_candidates.json, and the backend stores those as pending
knowledge when the task ends. Nothing takes effect until an admin approves it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from core.time_utils import business_day_bounds, get_business_tz, to_rfc3339, utc_now
from core.topic_task_store import _new_id, _safe_json_load, get_topic_task_store

logger = logging.getLogger(__name__)

DIGEST_AGENT_ID = "agent_experience_digest"
DIGEST_SKILL = "experience-digest"
CANDIDATES_FILE = "output/experience_candidates.json"
EXISTING_KNOWLEDGE_FILE = "existing_knowledge.json"

MAX_TASKS_PER_DIGEST = 40
MAX_ERROR_TASKS_PER_DIGEST = 5
MAX_MANUAL_DIGEST_TOPICS = 20
MAX_MANUAL_DIGEST_ASSISTANTS = 10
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
MAX_STEP_ERROR_OR_SCHEMA_OUTPUT_CHARS = 1000
MAX_ANSWER_TEMPLATE_CHARS = 1200
DIGEST_ARTIFACT_RETENTION_DAYS = 14
SDK_RECORD_PAGE_SIZE = 500
SDK_RECORD_MAX_PAGES = 20

STATUSES = ("pending", "active", "disabled")
SCOPES = ("agent", "global")
OPERATIONS = ("add", "update", "deprecate")
REVIEW_DECISIONS = ("applied", "retired", "rejected", "quarantined")
VERIFIED_BY_VALUES = ("user", "tool", "authoritative_doc", "both")
FEEDBACK_SIGNALS = ("none", "like", "dislike")

UNCLASSIFIED_DOMAIN = "未分类"
UNCLASSIFIED_SUBJECT = "未分类"

# 6 top-level entry types -> allowed subtypes, allowed verified_by, default recheck_days.
ENTRY_TYPE_SPEC: dict[str, dict[str, Any]] = {
    "procedure": {
        "subtypes": frozenset({"workflow", "analysis_method"}),
        "verified_by": frozenset({"tool", "user", "authoritative_doc", "both"}),
        "default_recheck_days": 180,
    },
    "troubleshooting": {
        "subtypes": frozenset(),
        "verified_by": frozenset({"tool", "both"}),
        "default_recheck_days": 90,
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
        "default_recheck_days": 90,
        "subtype_recheck_days": {
            "data_trap": 60,
            "datasource_routing": 60,
        },
    },
    "business": {
        "subtypes": frozenset({"glossary", "metric_definition", "rule", "process"}),
        "verified_by": frozenset({"user", "authoritative_doc", "both"}),
        "default_recheck_days": 180,
    },
    "pitfall": {
        "subtypes": frozenset(),
        "verified_by": frozenset({"tool", "user", "authoritative_doc", "both"}),
        "default_recheck_days": 60,
    },
    "preference": {
        "subtypes": frozenset(),
        "verified_by": frozenset({"user"}),
        "default_recheck_days": 180,
    },
}

ENTRY_TYPES = tuple(ENTRY_TYPE_SPEC.keys())


class ExperienceConflictError(ValueError):
    """Raised when an optimistic-lock version or target state check fails (maps to HTTP 409)."""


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


# ---- sanitization & publish validation -----------------------------------

_PEM_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.S,
)
_DSN_RE = re.compile(
    r"\b(?:mysql|postgres(?:ql)?|redis|rediss|mongodb(?:\+srv)?|amqp|amqps|jdbc:[a-z0-9_+-]+)://[^\s'\"`<>]+",
    re.I,
)
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.I)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
_API_KEY_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
)
_SECRET_KV_RE = re.compile(
    r"(?i)(\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|"
    r"refresh[_-]?token|private[_-]?key|client[_-]?secret)\s*[:=]\s*)(['\"]?)([^\s'\",;}\]`]+)\2"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CN_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_CN_ID_CARD_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)
_LONG_ACCOUNT_RE = re.compile(r"(?<!\d)\d{16,19}(?!\d)")
_PRIVATE_IP_RE = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
)

_ISO_DATETIME_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?\b")
_SINGLE_QUOTED_STR_RE = re.compile(r"'(?:[^'\\]|\\.|'')*'")
_LONG_INT_ID_RE = re.compile(r"(?<![A-Za-z0-9_])\d{6,}(?![A-Za-z0-9_])")
_TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEP_LINE = re.compile(r"^\s*\|[\s:\-|]+\|\s*$")
_FENCE_WITH_LANG = re.compile(r"```([A-Za-z0-9_+-]*)\n(.*?)```", re.S)
_FENCE = re.compile(r"```.*?```", re.S)
_SCHEMA_HINT_RE = re.compile(
    r"\b(?:SHOW\s+(?:CREATE\s+TABLE|TABLES|DATABASES|COLUMNS|FULL\s+COLUMNS|INDEX)|"
    r"DESCRIBE\s+|DESC\s+[`A-Za-z0-9_.]+|EXPLAIN\s+|INFORMATION_SCHEMA|CREATE\s+TABLE\s+)",
    re.I,
)
_ERROR_HINT_RE = re.compile(
    r"(?:error|exception|traceback|errno|sqlstate|syntax error|unknown column|doesn't exist|permission denied|timeout|failed)",
    re.I,
)
_PII_COLUMN_HINT_RE = re.compile(
    r"(?:phone|mobile|tel|email|mail|id_card|idcard|ssn|passport|bank|card_no|"
    r"customer_name|user_name|username|real_name|realname|address|ip_addr|account_no|password|token|secret)",
    re.I,
)
_CODE_INPUT_KEYS = frozenset({"sql", "query", "command", "cmd", "script", "yaml", "code"})
_ALLOWED_TEMPLATE_LANGS = frozenset({"sql", "bash", "sh", "shell", "yaml", "yml"})
_JSON_RECORD_ARRAY_RE = re.compile(r"\[\s*\{[^\]]*\}\s*,\s*\{[^\]]*\}\s*\]", re.S)


def _redact_credentials_and_pii(text: str) -> str:
    value = _PEM_PRIVATE_KEY_RE.sub("<private_key>", text)
    value = _DSN_RE.sub("<dsn>", value)
    value = _BEARER_RE.sub("Bearer <token>", value)
    value = _JWT_RE.sub("<jwt>", value)
    value = _API_KEY_RE.sub("<api_key>", value)
    value = _SECRET_KV_RE.sub(r"\1<secret>", value)
    value = _EMAIL_RE.sub("<email>", value)
    value = _CN_ID_CARD_RE.sub("<id_card>", value)
    value = _CN_PHONE_RE.sub("<phone>", value)
    value = _LONG_ACCOUNT_RE.sub("<account_no>", value)
    value = _PRIVATE_IP_RE.sub("<internal_ip>", value)
    return value


def _parameterize_code(text: str) -> str:
    """Replace concrete string/date/ID literals in SQL/shell/YAML templates with placeholders."""
    value = _redact_credentials_and_pii(text)
    value = _ISO_DATETIME_RE.sub(":date", value)

    def _replace_quoted(match: re.Match[str]) -> str:
        raw = match.group(0)
        inner = raw[1:-1]
        if inner in (":param", ":date", ":id", "<param>", "<id>"):
            return raw
        # Keep short SQL date format tokens like '%Y-%m-%d'.
        if re.fullmatch(r"[%YmdHMS_/:.-]{2,16}", inner) and "%" in inner:
            return raw
        return "':param'"

    value = _SINGLE_QUOTED_STR_RE.sub(_replace_quoted, value)
    value = _LONG_INT_ID_RE.sub(":id", value)
    return value


def _looks_like_csv_detail(lines: list[str]) -> bool:
    non_empty = [ln.strip() for ln in lines if ln.strip()]
    if len(non_empty) < 3:
        return False
    first_commas = non_empty[0].count(",")
    if first_commas < 2:
        return False
    matching = sum(1 for ln in non_empty[1:] if ln.count(",") == first_commas)
    return matching >= 2


def _strip_markdown_tables(text: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    idx = 0
    while idx < len(lines):
        if _TABLE_LINE.match(lines[idx]):
            start = idx
            while idx < len(lines) and _TABLE_LINE.match(lines[idx]):
                idx += 1
            block = lines[start:idx]
            if len(block) >= 2:
                out.append("[明细表已省略]")
            else:
                out.extend(block)
        else:
            out.append(lines[idx])
            idx += 1
    return "\n".join(out)


def _strip_json_record_arrays(text: str) -> str:
    return _JSON_RECORD_ARRAY_RE.sub("[明细记录已省略]", text)


def _is_scalar_aggregate(val: Any) -> bool:
    return val is None or isinstance(val, (int, float, bool))


def _sanitize_structured_output(obj: Any, *, allow_schema: bool) -> str | None:
    """Summarize tabular/JSON query results without leaking business detail rows."""
    if isinstance(obj, list):
        if obj and all(isinstance(item, dict) for item in obj):
            cols = list(obj[0].keys())
            if allow_schema and not any(_PII_COLUMN_HINT_RE.search(str(c)) for c in cols):
                return _redact_credentials_and_pii(json.dumps(obj[:30], ensure_ascii=False, default=str))
            if len(obj) == 1 and cols and not any(_PII_COLUMN_HINT_RE.search(str(c)) for c in cols):
                if all(_is_scalar_aggregate(v) for v in obj[0].values()):
                    return _redact_credentials_and_pii(json.dumps(obj[0], ensure_ascii=False, default=str))
            col_list = ", ".join(str(c) for c in cols[:20])
            return f"[已脱敏查询结果：共 {len(obj)} 行，列：{col_list}]"
        return None
    if isinstance(obj, dict):
        rows = obj.get("rows")
        if isinstance(rows, list):
            columns = obj.get("columns")
            if isinstance(columns, list):
                col_names = [str(c.get("name") if isinstance(c, dict) else c) for c in columns]
            elif rows and isinstance(rows[0], dict):
                col_names = [str(k) for k in rows[0].keys()]
            else:
                col_names = []
            if allow_schema and not any(_PII_COLUMN_HINT_RE.search(c) for c in col_names):
                return _redact_credentials_and_pii(json.dumps(obj, ensure_ascii=False, default=str))
            # Single-row pure numeric/boolean aggregate check is safe to keep.
            if (
                len(rows) == 1
                and col_names
                and not any(_PII_COLUMN_HINT_RE.search(c) for c in col_names)
            ):
                row0 = rows[0]
                if isinstance(row0, dict) and all(_is_scalar_aggregate(v) for v in row0.values()):
                    return _redact_credentials_and_pii(
                        json.dumps({"row_count": 1, "aggregate": row0}, ensure_ascii=False, default=str)
                    )
                if isinstance(row0, list) and len(row0) == len(col_names) and all(_is_scalar_aggregate(v) for v in row0):
                    agg = dict(zip(col_names, row0))
                    return _redact_credentials_and_pii(
                        json.dumps({"row_count": 1, "aggregate": agg}, ensure_ascii=False, default=str)
                    )
            total = obj.get("row_count", len(rows))
            col_text = ", ".join(col_names[:20]) if col_names else "未知"
            return f"[已脱敏查询结果：共 {total} 行，列：{col_text}]"
    return None


def sanitize_for_knowledge(value: Any, *, mode: str = "text") -> Any:
    """Unified pre-upload & pre-export whitelist/redaction pipeline.

    Modes:
    - ``text``: redacts credentials/DSNs/PII and strips markdown tables & JSON record arrays.
    - ``code``: parameterizes SQL/shell/YAML literals and redacts credentials/PII.
    - ``tool_input``: recursively sanitizes structured tool inputs (code-like keys parameterized).
    """
    if value is None:
        return None
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    if isinstance(value, list):
        return [sanitize_for_knowledge(item, mode=mode) for item in value]
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if mode == "tool_input" and key_str.lower() in _CODE_INPUT_KEYS:
                sanitized[key_str] = sanitize_for_knowledge(v, mode="code")
            else:
                sanitized[key_str] = sanitize_for_knowledge(v, mode=mode)
        return sanitized

    text = str(value)
    if mode == "code":
        return _parameterize_code(text)
    if mode == "tool_input":
        return _parameterize_code(text)
    # Default: prose text
    cleaned = _redact_credentials_and_pii(text)
    cleaned = _strip_markdown_tables(cleaned)
    cleaned = _strip_json_record_arrays(cleaned)
    return cleaned


def _sanitize_tool_output(
    *,
    tool_input: Any,
    output: Any,
    is_error: bool,
) -> tuple[str, int]:
    """Sanitize a tool output and choose its character budget (1000 for errors/schema, 400 otherwise)."""
    input_str = tool_input if isinstance(tool_input, str) else json.dumps(tool_input, ensure_ascii=False, default=str)
    raw_str = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False, default=str)
    is_schema = bool(_SCHEMA_HINT_RE.search(input_str) or _SCHEMA_HINT_RE.search(raw_str[:600]))
    has_error = is_error or bool(_ERROR_HINT_RE.search(raw_str[:400]))
    limit = MAX_STEP_ERROR_OR_SCHEMA_OUTPUT_CHARS if (has_error or is_schema) else MAX_STEP_OUTPUT_CHARS

    # Parse JSON string outputs so we can intercept row payloads cleanly.
    parsed: Any = output if isinstance(output, (dict, list)) else None
    if parsed is None and isinstance(output, str):
        stripped = output.strip()
        if stripped and stripped[0] in "[{":
            try:
                parsed = json.loads(stripped)
            except ValueError:
                parsed = None

    if parsed is not None:
        summarized = _sanitize_structured_output(parsed, allow_schema=is_schema)
        if summarized is not None:
            return summarized, limit

    # String / non-tabular output
    cleaned = _redact_credentials_and_pii(raw_str)
    if not is_schema:
        cleaned = _strip_markdown_tables(cleaned)
        cleaned = _strip_json_record_arrays(cleaned)
        lines = cleaned.splitlines()
        if _looks_like_csv_detail(lines):
            cleaned = f"[已脱敏明细数据：共 {len([ln for ln in lines if ln.strip()])} 行]"
    return cleaned, limit


def find_sensitive_violations(value: Any, *, path: str = "") -> list[str]:
    """Detect credentials, PII, or detail-row samples that must never be published into knowledge."""
    violations: list[str] = []
    if value is None or isinstance(value, (bool, int, float)):
        return violations
    if isinstance(value, list):
        if len(value) >= 2 and all(isinstance(item, dict) and len(item) >= 2 for item in value):
            violations.append(f"{path or 'value'}: contains tabular JSON record rows")
            return violations
        for idx, item in enumerate(value):
            violations.extend(find_sensitive_violations(item, path=f"{path}[{idx}]"))
        return violations
    if isinstance(value, dict):
        for k, v in value.items():
            sub_path = f"{path}.{k}" if path else str(k)
            violations.extend(find_sensitive_violations(v, path=sub_path))
        return violations

    text = str(value)
    label = path or "content"
    if _PEM_PRIVATE_KEY_RE.search(text):
        violations.append(f"{label}: private key")
    if _DSN_RE.search(text):
        violations.append(f"{label}: connection DSN")
    if _BEARER_RE.search(text) or _JWT_RE.search(text):
        violations.append(f"{label}: auth token/JWT")
    if _API_KEY_RE.search(text):
        violations.append(f"{label}: API key")
    if _SECRET_KV_RE.search(text):
        violations.append(f"{label}: plaintext secret")
    if _EMAIL_RE.search(text):
        violations.append(f"{label}: email address")
    if _CN_ID_CARD_RE.search(text):
        violations.append(f"{label}: ID card number")
    if _CN_PHONE_RE.search(text):
        violations.append(f"{label}: phone number")
    if _LONG_ACCOUNT_RE.search(text):
        violations.append(f"{label}: account/card number")
    if _PRIVATE_IP_RE.search(text):
        violations.append(f"{label}: internal IP address")
    if _JSON_RECORD_ARRAY_RE.search(text):
        violations.append(f"{label}: embedded JSON detail rows")

    # Reject markdown tables with >= 2 data rows (4+ table lines including header & separator).
    lines = text.splitlines()
    table_run = 0
    has_sep = False
    for line in lines:
        if _TABLE_LINE.match(line):
            table_run += 1
            if _TABLE_SEP_LINE.match(line):
                has_sep = True
            if has_sep and table_run >= 4:
                violations.append(f"{label}: embedded markdown detail table")
                break
        else:
            table_run = 0
            has_sep = False
    if _looks_like_csv_detail(lines):
        violations.append(f"{label}: embedded CSV detail rows")
    return violations


def assert_publishable_knowledge(payload: dict[str, Any]) -> None:
    """Unified publish-time privacy gate used by both digest collection and admin writes."""
    violations = find_sensitive_violations(payload)
    if violations:
        raise ValueError(f"sensitive content blocked: {'; '.join(violations[:5])}")


# ---- taxonomy, dedup & fingerprint helpers -------------------------------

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


def compute_content_fingerprint(
    dedup_key: str | None,
    body: str,
    evidence: str = "",
) -> str:
    """Idempotency fingerprint for cross-day / retry duplicate proposal suppression."""
    norm_body = " ".join(str(body or "").strip().split())
    norm_evidence = " ".join(str(evidence or "").strip().split())
    raw = f"{dedup_key or ''}|{norm_body}|{norm_evidence}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _default_recheck_days(entry_type: str | None, subtype: str | None) -> int | None:
    spec = ENTRY_TYPE_SPEC.get(str(entry_type or ""))
    if not spec:
        return None
    sub_map = spec.get("subtype_recheck_days") or {}
    if subtype and subtype in sub_map:
        return int(sub_map[subtype])
    return int(spec["default_recheck_days"])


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

    feedback_signal = str(cleaned_meta.get("feedback_signal") or "none").strip()
    if feedback_signal not in FEEDBACK_SIGNALS:
        raise ValueError(f"invalid meta.feedback_signal: {feedback_signal}")
    cleaned_meta["feedback_signal"] = feedback_signal

    if "recheck_days" in cleaned_meta and cleaned_meta["recheck_days"] is not None:
        try:
            recheck_days = int(cleaned_meta["recheck_days"])
        except (TypeError, ValueError) as exc:
            raise ValueError("meta.recheck_days must be an integer") from exc
        if recheck_days < 7 or recheck_days > 365:
            raise ValueError("meta.recheck_days must be between 7 and 365")
        cleaned_meta["recheck_days"] = recheck_days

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


def _compute_recheck_after(
    *,
    entry_type: str | None,
    subtype: str | None,
    meta: dict[str, Any] | None,
    now: datetime | None = None,
) -> datetime | None:
    days: int | None = None
    if isinstance(meta, dict) and meta.get("recheck_days") is not None:
        days = int(meta["recheck_days"])
    else:
        days = _default_recheck_days(entry_type, subtype)
    if days is None:
        return None
    base = now or utc_now()
    return base + timedelta(days=days)


# ---- storage -------------------------------------------------------------

def _safe_rfc3339(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return value
    return to_rfc3339(value)


def _needs_recheck(recheck_after: Any, status: str, *, now: datetime | None = None) -> bool:
    if status != "active" or recheck_after is None or recheck_after == "":
        return False
    dt: datetime | None = None
    if isinstance(recheck_after, datetime):
        dt = recheck_after if recheck_after.tzinfo else recheck_after.replace(tzinfo=UTC)
    elif isinstance(recheck_after, str):
        try:
            dt = datetime.fromisoformat(recheck_after.replace("Z", "+00:00"))
        except ValueError:
            return False
    if dt is None:
        return False
    return dt <= (now or utc_now())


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
    recheck_raw = row.get("recheck_after")
    recheck_iso = _safe_rfc3339(recheck_raw) or None
    reviewed_iso = _safe_rfc3339(row.get("reviewed_at")) or None
    raw_target_ver = row.get("target_version")
    targets = meta.get("targets")
    return {
        "experience_id": str(row["experience_id"]),
        "version": int(row.get("version") or 1),
        "title": str(row["title"]),
        "when_text": str(row["when_text"]),
        "scope": str(row["scope"]),
        "agent_id": str(row.get("agent_id") or "") or None,
        "body": str(row.get("content") or ""),
        "domain": str(row.get("domain") or "").strip() or None,
        "canonical_subject": str(row.get("canonical_subject") or "").strip() or None,
        "ontology_object_id": str(row.get("ontology_object_id") or "").strip() or None,
        "claim_key": str(row.get("claim_key") or "").strip() or None,
        "entry_type": str(row.get("entry_type") or "").strip() or None,
        "subtype": str(row.get("subtype") or "").strip() or None,
        "operation": str(row.get("operation") or "add"),
        "target_experience_id": str(row.get("target_experience_id") or "").strip() or None,
        "target_version": int(raw_target_ver) if raw_target_ver is not None else None,
        "dedup_key": str(row.get("dedup_key") or "").strip() or None,
        "content_fingerprint": str(row.get("content_fingerprint") or "").strip() or None,
        "meta": meta or None,
        "verified_by": str(meta.get("verified_by") or "").strip() or None,
        "targets": [str(t) for t in targets] if isinstance(targets, list) else [],
        "recheck_after": recheck_iso,
        "needs_recheck": _needs_recheck(recheck_raw, status),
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


def _snapshot_for_audit(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "experience_id": item["experience_id"],
        "version": item.get("version", 1),
        "title": item["title"],
        "when_text": item["when_text"],
        "body": item["body"],
        "scope": item["scope"],
        "agent_id": item["agent_id"],
        "status": item["status"],
        "domain": item.get("domain"),
        "canonical_subject": item.get("canonical_subject"),
        "ontology_object_id": item.get("ontology_object_id"),
        "claim_key": item.get("claim_key"),
        "entry_type": item.get("entry_type"),
        "subtype": item.get("subtype"),
        "operation": item.get("operation", "add"),
        "target_experience_id": item.get("target_experience_id"),
        "target_version": item.get("target_version"),
        "dedup_key": item.get("dedup_key"),
        "content_fingerprint": item.get("content_fingerprint"),
        "meta": item.get("meta"),
        "source_task_ids": item.get("source_task_ids", []),
        "recheck_after": item.get("recheck_after"),
        "review_decision": item.get("review_decision"),
    }


def _connect():
    store = get_topic_task_store()
    store._ensure_ready()
    return store._connect(database=store._schema_name())


def _is_archived_proposal_sql(alias: str = "e") -> str:
    return (
        f"({alias}.status = 'disabled' AND ("
        f"{alias}.review_decision IN ('rejected', 'quarantined') "
        f"OR ({alias}.operation IN ('update', 'deprecate') AND {alias}.review_decision IN ('applied', 'retired'))"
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
    include_archived_proposals: bool = False,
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
    elif not include_archived_proposals:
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
                        "version": target_item["version"],
                        "title": target_item["title"],
                        "when_text": target_item["when_text"],
                        "body": target_item["body"],
                        "scope": target_item["scope"],
                        "agent_id": target_item["agent_id"],
                        "status": target_item["status"],
                        "domain": target_item["domain"],
                        "canonical_subject": target_item["canonical_subject"],
                        "ontology_object_id": target_item["ontology_object_id"],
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


def _insert_review_record(
    cur,
    *,
    proposal_id: str | None,
    target_experience_id: str | None,
    operation: str,
    decision: str,
    target_version_before: int | None,
    target_version_after: int | None,
    before_item: dict[str, Any] | None,
    after_item: dict[str, Any] | None,
    reviewer_user_id: int | None,
) -> str:
    review_id = _new_id("exprev")
    cur.execute(
        """
        INSERT INTO da_agent_experience_review
            (review_id, proposal_id, target_experience_id, operation, decision,
             target_version_before, target_version_after, before_json, after_json,
             reviewer_user_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            review_id,
            proposal_id,
            target_experience_id,
            operation,
            decision,
            target_version_before,
            target_version_after,
            json.dumps(_snapshot_for_audit(before_item), ensure_ascii=False) if before_item else None,
            json.dumps(_snapshot_for_audit(after_item), ensure_ascii=False) if after_item else None,
            int(reviewer_user_id) if reviewer_user_id is not None else None,
        ),
    )
    return review_id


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
    ontology_object_id: str | None = None,
    claim_key: str | None = None,
    entry_type: str | None = None,
    subtype: str | None = None,
    operation: str = "add",
    target_experience_id: str | None = None,
    target_version: int | None = None,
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
    clean_ontology_id = _clean_optional_text(ontology_object_id, "ontology_object_id", 128)
    clean_claim_key = _clean_optional_text(claim_key, "claim_key", 80)
    clean_target_id = _clean_optional_text(target_experience_id, "target_experience_id", 64)
    if operation in ("update", "deprecate") and not clean_target_id:
        raise ValueError(f"operation {operation!r} requires target_experience_id")
    if operation == "add":
        clean_target_id = None
        target_version = None

    clean_entry_type, clean_subtype, clean_meta = _validate_taxonomy_and_meta(
        entry_type=entry_type,
        subtype=subtype,
        meta=meta,
        strict=strict_meta,
    )

    assert_publishable_knowledge({
        "title": title,
        "when_text": when_text,
        "body": body,
        "domain": clean_domain,
        "canonical_subject": clean_subject,
        "claim_key": clean_claim_key,
        "meta": clean_meta,
    })

    dedup_key = compute_dedup_key(scope, agent_id, clean_subject, clean_claim_key)
    evidence_str = str((clean_meta or {}).get("evidence") or "")
    content_fp = compute_content_fingerprint(dedup_key, body, evidence_str)
    recheck_after = _compute_recheck_after(
        entry_type=clean_entry_type,
        subtype=clean_subtype,
        meta=clean_meta,
    ) if status == "active" else None

    experience_id = _new_id("exp")
    original_proposal_json: str | None = None
    if capture_original_proposal:
        original_proposal_json = json.dumps(
            {
                "proposal_id": experience_id,
                "operation": operation,
                "target_experience_id": clean_target_id,
                "target_version": int(target_version) if target_version is not None else None,
                "scope": scope,
                "agent_id": agent_id,
                "domain": clean_domain,
                "canonical_subject": clean_subject,
                "ontology_object_id": clean_ontology_id,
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
                    (experience_id, version, title, when_text, scope, agent_id, content,
                     domain, canonical_subject, ontology_object_id, claim_key,
                     entry_type, subtype, operation, target_experience_id, target_version,
                     dedup_key, content_fingerprint, meta_json, recheck_after,
                     original_proposal_json,
                     source_task_ids_json, digest_topic_id, status, user_id, updated_by)
                VALUES (%s, 1, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s,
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
                    clean_ontology_id,
                    clean_claim_key,
                    clean_entry_type,
                    clean_subtype,
                    operation,
                    clean_target_id,
                    int(target_version) if target_version is not None else None,
                    dedup_key,
                    content_fp,
                    json.dumps(clean_meta, ensure_ascii=False) if clean_meta is not None else None,
                    recheck_after,
                    original_proposal_json,
                    json.dumps(source_task_ids or [], ensure_ascii=False),
                    normalized_digest_topic_id,
                    status,
                    int(user_id) if user_id is not None else None,
                    updated_by,
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return get_experience(experience_id) or {}


def _is_archived_proposal_item(item: dict[str, Any]) -> bool:
    if item.get("status") != "disabled":
        return False
    decision = item.get("review_decision")
    if decision in ("rejected", "quarantined"):
        return True
    if item.get("operation") in ("update", "deprecate") and decision in ("applied", "retired"):
        return True
    return False


def _merge_source_task_ids(existing: list[str], incoming: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for tid in [*existing, *incoming]:
        val = str(tid or "").strip()
        if val and val not in seen:
            seen.add(val)
            merged.append(val)
    return merged[:20]


def update_experience(
    experience_id: str,
    *,
    user_id: int | None = None,
    updated_by: str = "",
    **changes: Any,
) -> dict[str, Any] | None:
    allowed_fields = {
        "status",
        "scope",
        "agent_id",
        "title",
        "when_text",
        "body",
        "domain",
        "canonical_subject",
        "ontology_object_id",
        "claim_key",
        "entry_type",
        "subtype",
        "meta",
        "expected_target_version",
        "expected_version",
        "review_decision",
    }
    unknown = set(changes) - allowed_fields
    if unknown:
        raise ValueError(f"unsupported fields: {', '.join(sorted(unknown))}")

    expected_target_version = changes.pop("expected_target_version", None)
    expected_version = changes.pop("expected_version", None)
    requested_decision = changes.pop("review_decision", None)
    if requested_decision is not None and requested_decision not in REVIEW_DECISIONS:
        raise ValueError(f"invalid review_decision: {requested_decision}")

    conn = _connect()
    try:
        with conn.cursor() as cur:
            # Lock the row before reading so a stale PATCH cannot overwrite concurrent approvals.
            cur.execute(
                "SELECT * FROM da_agent_experience WHERE experience_id = %s FOR UPDATE",
                (experience_id,),
            )
            row = cur.fetchone()
            if not row:
                conn.rollback()
                return None
            current = _row_to_item(row)
            current_op = current["operation"]

            if _is_archived_proposal_item(current):
                raise ValueError("archived proposal cannot be modified")

            if expected_version is not None and int(expected_version) != int(current["version"]):
                raise ExperienceConflictError(
                    f"version conflict: expected {expected_version}, actual {current['version']}"
                )

            # Determine intended action on pending proposals.
            is_pending = current["status"] == "pending"
            next_status = changes["status"] if "status" in changes else current["status"]
            if is_pending and current_op == "deprecate" and requested_decision == "retired":
                next_status = "disabled"
            _check_status(next_status, current=current["status"])

            # Resolve proposed field values (validated below when changed or approving).
            next_scope = changes["scope"] if "scope" in changes else current["scope"]
            next_agent_id = changes["agent_id"] if "agent_id" in changes else current["agent_id"]
            if "scope" in changes or "agent_id" in changes:
                next_scope, next_agent_id = _check_scope(next_scope, next_agent_id)

            next_title = (
                _clean_text(changes["title"], "title", 40)
                if "title" in changes
                else current["title"]
            )
            next_domain = (
                _clean_optional_text(changes["domain"], "domain", 64)
                if "domain" in changes
                else current["domain"]
            )
            next_subject = (
                _clean_optional_text(changes["canonical_subject"], "canonical_subject", 80)
                if "canonical_subject" in changes
                else current["canonical_subject"]
            )
            next_ontology_id = (
                _clean_optional_text(changes["ontology_object_id"], "ontology_object_id", 128)
                if "ontology_object_id" in changes
                else current["ontology_object_id"]
            )
            next_claim_key = (
                _clean_optional_text(changes["claim_key"], "claim_key", 80)
                if "claim_key" in changes
                else current["claim_key"]
            )

            next_entry_type = changes["entry_type"] if "entry_type" in changes else current["entry_type"]
            next_subtype = changes["subtype"] if "subtype" in changes else current["subtype"]
            next_meta = changes["meta"] if "meta" in changes else current["meta"]
            if any(k in changes for k in ("entry_type", "subtype", "meta")):
                next_entry_type, next_subtype, next_meta = _validate_taxonomy_and_meta(
                    entry_type=next_entry_type,
                    subtype=next_subtype,
                    meta=next_meta,
                    strict=False,
                )

            # ---- Pending proposal: apply update / retire deprecate / reject ----
            applying_update = is_pending and current_op == "update" and next_status == "active"
            applying_deprecate = (
                is_pending
                and current_op == "deprecate"
                and (next_status == "active" or requested_decision == "retired")
            )
            rejecting_pending = (
                is_pending
                and not applying_deprecate
                and next_status == "disabled"
            )
            approving_add = is_pending and current_op == "add" and next_status == "active"

            if applying_update or applying_deprecate:
                target_id = current.get("target_experience_id")
                if not target_id:
                    raise ValueError(f"proposal {experience_id} is missing target_experience_id")
                if target_id == experience_id:
                    raise ValueError(f"proposal {experience_id} cannot target itself")
                cur.execute(
                    "SELECT * FROM da_agent_experience WHERE experience_id = %s FOR UPDATE",
                    (target_id,),
                )
                target_row = cur.fetchone()
                if not target_row:
                    raise ExperienceConflictError(f"target experience {target_id} does not exist")
                target = _row_to_item(target_row)
                if target["status"] != "active":
                    raise ExperienceConflictError(
                        f"target experience {target_id} is not active (status={target['status']})"
                    )
                if target["scope"] != next_scope or target["agent_id"] != next_agent_id:
                    raise ExperienceConflictError(
                        f"target experience {target_id} scope/agent mismatch"
                    )
                expected_ver = (
                    int(expected_target_version)
                    if expected_target_version is not None
                    else current.get("target_version")
                )
                if expected_ver is not None and int(target["version"]) != int(expected_ver):
                    raise ExperienceConflictError(
                        f"target version conflict: expected {expected_ver}, actual {target['version']}"
                    )

                now_dt = utc_now()
                uid = int(user_id) if user_id is not None else None
                if applying_update:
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
                    assert_publishable_knowledge({
                        "title": next_title,
                        "when_text": cleaned_when,
                        "body": cleaned_body,
                        "domain": next_domain,
                        "canonical_subject": next_subject,
                        "claim_key": next_claim_key,
                        "meta": next_meta,
                    })
                    new_dedup = compute_dedup_key(next_scope, next_agent_id, next_subject, next_claim_key)
                    new_fp = compute_content_fingerprint(
                        new_dedup,
                        cleaned_body,
                        str((next_meta or {}).get("evidence") or ""),
                    )
                    merged_sources = _merge_source_task_ids(
                        target["source_task_ids"],
                        current["source_task_ids"],
                    )
                    new_recheck = _compute_recheck_after(
                        entry_type=next_entry_type,
                        subtype=next_subtype,
                        meta=next_meta,
                        now=now_dt,
                    )
                    next_target_ver = int(target["version"]) + 1
                    cur.execute(
                        """
                        UPDATE da_agent_experience
                        SET title = %s, when_text = %s, content = %s,
                            domain = %s, canonical_subject = %s, ontology_object_id = %s,
                            claim_key = %s, entry_type = %s, subtype = %s,
                            dedup_key = %s, content_fingerprint = %s, meta_json = %s,
                            recheck_after = %s, source_task_ids_json = %s,
                            version = %s, user_id = %s, updated_by = %s,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE experience_id = %s
                        """,
                        (
                            next_title,
                            cleaned_when,
                            cleaned_body,
                            next_domain,
                            next_subject,
                            next_ontology_id,
                            next_claim_key,
                            next_entry_type,
                            next_subtype,
                            new_dedup,
                            new_fp,
                            json.dumps(next_meta, ensure_ascii=False) if next_meta is not None else None,
                            new_recheck,
                            json.dumps(merged_sources, ensure_ascii=False),
                            next_target_ver,
                            uid,
                            updated_by,
                            target_id,
                        ),
                    )
                    # Archive the proposal row instead of deleting it.
                    cur.execute(
                        """
                        UPDATE da_agent_experience
                        SET status = 'disabled', review_decision = 'applied',
                            reviewed_at = %s, user_id = %s, updated_by = %s,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE experience_id = %s
                        """,
                        (now_dt, uid, updated_by, experience_id),
                    )
                    after_target = {
                        **target,
                        "version": next_target_ver,
                        "title": next_title,
                        "when_text": cleaned_when,
                        "body": cleaned_body,
                        "domain": next_domain,
                        "canonical_subject": next_subject,
                        "ontology_object_id": next_ontology_id,
                        "claim_key": next_claim_key,
                        "entry_type": next_entry_type,
                        "subtype": next_subtype,
                        "dedup_key": new_dedup,
                        "content_fingerprint": new_fp,
                        "meta": next_meta,
                        "source_task_ids": merged_sources,
                        "recheck_after": to_rfc3339(new_recheck) if new_recheck else None,
                    }
                    _insert_review_record(
                        cur,
                        proposal_id=experience_id,
                        target_experience_id=target_id,
                        operation="update",
                        decision="applied",
                        target_version_before=int(target["version"]),
                        target_version_after=next_target_ver,
                        before_item=target,
                        after_item=after_target,
                        reviewer_user_id=uid,
                    )
                else:
                    # applying_deprecate: retire target + archive proposal with review_decision='retired'
                    next_target_ver = int(target["version"]) + 1
                    cur.execute(
                        """
                        UPDATE da_agent_experience
                        SET status = 'disabled', version = %s,
                            user_id = %s, updated_by = %s, updated_at = CURRENT_TIMESTAMP
                        WHERE experience_id = %s
                        """,
                        (next_target_ver, uid, updated_by, target_id),
                    )
                    cur.execute(
                        """
                        UPDATE da_agent_experience
                        SET status = 'disabled', review_decision = 'retired',
                            reviewed_at = %s, user_id = %s, updated_by = %s,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE experience_id = %s
                        """,
                        (now_dt, uid, updated_by, experience_id),
                    )
                    after_target = {**target, "status": "disabled", "version": next_target_ver}
                    _insert_review_record(
                        cur,
                        proposal_id=experience_id,
                        target_experience_id=target_id,
                        operation="deprecate",
                        decision="retired",
                        target_version_before=int(target["version"]),
                        target_version_after=next_target_ver,
                        before_item=target,
                        after_item=after_target,
                        reviewer_user_id=uid,
                    )
                conn.commit()
                return get_experience(experience_id)

            # ---- Standard row update (add approval, pending rejection/edit, or active/disabled edit) ----
            updates: list[str] = []
            params: list[Any] = []
            uid = int(user_id) if user_id is not None else None
            now_dt = utc_now()

            if "status" in changes:
                updates.append("status = %s")
                params.append(next_status)

            if "scope" in changes or "agent_id" in changes:
                updates.extend(["scope = %s", "agent_id = %s"])
                params.extend([next_scope, next_agent_id])

            if "title" in changes:
                updates.append("title = %s")
                params.append(next_title)

            # Legacy migrated entries have no condition. Require one when edited/approved,
            # but still allow them to be disabled or restored without changing their text.
            next_when = current["when_text"]
            if "when_text" in changes or approving_add:
                raw_when = changes["when_text"] if "when_text" in changes else current["when_text"]
                next_when = _clean_text(raw_when, "when_text", 120, required=True)
                if "when_text" in changes:
                    updates.append("when_text = %s")
                    params.append(next_when)

            # Status-only PATCHes do not re-validate body length or emptiness.
            next_body = current["body"]
            if "body" in changes:
                next_body = _clean_text(changes["body"], "body", MAX_CONTENT_CHARS)
                updates.append("content = %s")
                params.append(next_body)

            if "domain" in changes:
                updates.append("domain = %s")
                params.append(next_domain)
            if "canonical_subject" in changes:
                updates.append("canonical_subject = %s")
                params.append(next_subject)
            if "ontology_object_id" in changes:
                updates.append("ontology_object_id = %s")
                params.append(next_ontology_id)
            if "claim_key" in changes:
                updates.append("claim_key = %s")
                params.append(next_claim_key)
            if "entry_type" in changes:
                updates.append("entry_type = %s")
                params.append(next_entry_type)
            if "subtype" in changes:
                updates.append("subtype = %s")
                params.append(next_subtype)
            if "meta" in changes:
                updates.append("meta_json = %s")
                params.append(json.dumps(next_meta, ensure_ascii=False) if next_meta is not None else None)

            # Publish sanitization gate whenever content/metadata is edited or a pending add is approved.
            content_fields_touched = any(
                k in changes
                for k in ("title", "when_text", "body", "domain", "canonical_subject", "claim_key", "meta")
            )
            if content_fields_touched or approving_add:
                assert_publishable_knowledge({
                    "title": next_title,
                    "when_text": next_when,
                    "body": next_body if ("body" in changes or approving_add) else "",
                    "domain": next_domain,
                    "canonical_subject": next_subject,
                    "claim_key": next_claim_key,
                    "meta": next_meta,
                })

            # Recompute dedup_key whenever scope, agent_id, canonical_subject, or claim_key changed.
            dedup_changed = any(k in changes for k in ("scope", "agent_id", "canonical_subject", "claim_key"))
            next_dedup = (
                compute_dedup_key(next_scope, next_agent_id, next_subject, next_claim_key)
                if dedup_changed
                else current["dedup_key"]
            )
            if dedup_changed:
                updates.append("dedup_key = %s")
                params.append(next_dedup)

            if dedup_changed or "body" in changes or "meta" in changes:
                next_fp = compute_content_fingerprint(
                    next_dedup,
                    next_body,
                    str((next_meta or {}).get("evidence") or ""),
                )
                updates.append("content_fingerprint = %s")
                params.append(next_fp)

            review_decision: str | None = None
            if approving_add:
                review_decision = "applied"
                new_recheck = _compute_recheck_after(
                    entry_type=next_entry_type,
                    subtype=next_subtype,
                    meta=next_meta,
                    now=now_dt,
                )
                updates.extend(["review_decision = %s", "reviewed_at = %s", "recheck_after = %s"])
                params.extend([review_decision, now_dt, new_recheck])
            elif rejecting_pending:
                review_decision = requested_decision if requested_decision in ("rejected", "quarantined") else "rejected"
                updates.extend(["review_decision = %s", "reviewed_at = %s"])
                params.extend([review_decision, now_dt])

            next_version = int(current["version"]) + 1
            updates.extend(["version = %s", "user_id = %s", "updated_by = %s", "updated_at = CURRENT_TIMESTAMP"])
            params.extend([next_version, uid, updated_by, experience_id])
            cur.execute(
                f"UPDATE da_agent_experience SET {', '.join(updates)} WHERE experience_id = %s",
                params,
            )

            if approving_add or rejecting_pending:
                after_item = {
                    **current,
                    "version": next_version,
                    "status": next_status,
                    "scope": next_scope,
                    "agent_id": next_agent_id,
                    "title": next_title,
                    "when_text": next_when,
                    "body": next_body,
                    "domain": next_domain,
                    "canonical_subject": next_subject,
                    "ontology_object_id": next_ontology_id,
                    "claim_key": next_claim_key,
                    "entry_type": next_entry_type,
                    "subtype": next_subtype,
                    "dedup_key": next_dedup,
                    "meta": next_meta,
                    "review_decision": review_decision,
                }
                _insert_review_record(
                    cur,
                    proposal_id=experience_id,
                    target_experience_id=current.get("target_experience_id") or experience_id,
                    operation=current_op,
                    decision=str(review_decision),
                    target_version_before=int(current["version"]),
                    target_version_after=next_version,
                    before_item=current,
                    after_item=after_item,
                    reviewer_user_id=uid,
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return get_experience(experience_id)


def list_experience_reviews(
    *,
    target_experience_id: str = "",
    proposal_id: str = "",
    limit: int = 50,
) -> list[dict[str, Any]]:
    where, params = ["1 = 1"], []
    if target_experience_id:
        where.append("target_experience_id = %s")
        params.append(target_experience_id)
    if proposal_id:
        where.append("proposal_id = %s")
        params.append(proposal_id)
    clause = " AND ".join(where)
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT * FROM da_agent_experience_review
                WHERE {clause}
                ORDER BY reviewed_at DESC, review_id DESC
                LIMIT %s
                """,
                [*params, max(1, min(200, int(limit or 50)))],
            )
            rows = cur.fetchall() or []
    finally:
        conn.close()
    return [
        {
            "review_id": str(row["review_id"]),
            "proposal_id": str(row.get("proposal_id") or "") or None,
            "target_experience_id": str(row.get("target_experience_id") or "") or None,
            "operation": str(row["operation"]),
            "decision": str(row["decision"]),
            "target_version_before": row.get("target_version_before"),
            "target_version_after": row.get("target_version_after"),
            "before": _safe_json_load(row.get("before_json")),
            "after": _safe_json_load(row.get("after_json")),
            "reviewer_user_id": int(row["reviewer_user_id"]) if row.get("reviewer_user_id") is not None else None,
            "reviewed_at": _safe_rfc3339(row.get("reviewed_at")),
        }
        for row in rows
    ]


def delete_experience(experience_id: str) -> bool:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM da_agent_experience WHERE experience_id = %s", (experience_id,))
            deleted = cur.rowcount > 0
        conn.commit()
        return deleted
    finally:
        conn.close()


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


# ---- retention cleanup & deletion propagation ----------------------------

def _remove_digest_workspace_artifacts(topic_id: str) -> int:
    """Remove uploaded session files, existing_knowledge.json, and candidates JSON from a digest workspace."""
    from core.topic_workspace import resolve_topic_workspace

    workspace = resolve_topic_workspace(topic_id)
    if not workspace.is_dir():
        return 0
    removed = 0
    uploads = workspace / "uploads"
    if uploads.is_dir():
        for candidate in list(uploads.glob("sessions-*.md")) + [uploads / EXISTING_KNOWLEDGE_FILE]:
            if candidate.is_file():
                try:
                    candidate.unlink()
                    removed += 1
                except OSError:
                    logger.warning("experience.cleanup.unlink_failed path=%s", candidate, exc_info=True)
    cand_file = workspace / CANDIDATES_FILE
    if cand_file.is_file():
        try:
            cand_file.unlink()
            removed += 1
        except OSError:
            logger.warning("experience.cleanup.unlink_failed path=%s", cand_file, exc_info=True)
    return removed


def cleanup_expired_digest_artifacts(
    *,
    retention_days: int = DIGEST_ARTIFACT_RETENTION_DAYS,
    now: datetime | None = None,
) -> dict[str, int]:
    """Delete digest workspace files older than `retention_days` while keeping sanitized DB entries."""
    cutoff = (now or utc_now()) - timedelta(days=max(1, int(retention_days)))
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT topic_id FROM da_agent_topic
                WHERE agent_id = %s AND created_at < %s
                """,
                (DIGEST_AGENT_ID, cutoff),
            )
            topic_ids = [str(row["topic_id"]) for row in cur.fetchall() or [] if row.get("topic_id")]
    finally:
        conn.close()

    files_removed = 0
    topics_cleaned = 0
    for tid in topic_ids:
        n = _remove_digest_workspace_artifacts(tid)
        if n > 0:
            topics_cleaned += 1
            files_removed += n
    return {"topics_scanned": len(topic_ids), "topics_cleaned": topics_cleaned, "files_removed": files_removed}


def _scrub_source_ref(source_ref: str, deleted_ids: set[str]) -> str:
    if not source_ref or not deleted_ids:
        return source_ref
    parts = [p.strip() for p in re.split(r"[;,]", source_ref) if p.strip()]
    kept = [p for p in parts if not any(tid in p for tid in deleted_ids)]
    return "; ".join(kept)


def propagate_source_deletion(
    *,
    task_ids: list[str] | None = None,
    topic_id: str | None = None,
) -> dict[str, int]:
    """Scrub dangling source_task_ids / source_ref references and remove stale digest workspace copies."""
    from core.topic_workspace import resolve_topic_workspace

    deleted_tasks = {str(t).strip() for t in (task_ids or []) if str(t or "").strip()}
    deleted_topic = str(topic_id or "").strip() or None
    if not deleted_tasks and not deleted_topic:
        return {"entries_updated": 0, "upload_files_removed": 0}

    entries_updated = 0
    digest_topics_to_check: set[str] = set()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            if deleted_tasks:
                like_clauses = []
                params: list[Any] = []
                for tid in sorted(deleted_tasks):
                    like_clauses.append("LOCATE(%s, COALESCE(source_task_ids_json, '')) > 0")
                    params.append(tid)
                    like_clauses.append("LOCATE(%s, COALESCE(meta_json, '')) > 0")
                    params.append(tid)
                    like_clauses.append("LOCATE(%s, COALESCE(original_proposal_json, '')) > 0")
                    params.append(tid)
                cur.execute(
                    f"""
                    SELECT experience_id, source_task_ids_json, meta_json, original_proposal_json, digest_topic_id
                    FROM da_agent_experience
                    WHERE {' OR '.join(like_clauses)}
                    """,
                    params,
                )
                rows = cur.fetchall() or []
                for row in rows:
                    raw_ids = _safe_json_load(row.get("source_task_ids_json"))
                    orig_ids = [str(x) for x in raw_ids] if isinstance(raw_ids, list) else []
                    new_ids = [x for x in orig_ids if x not in deleted_tasks]

                    raw_meta = _safe_json_load(row.get("meta_json"))
                    meta = dict(raw_meta) if isinstance(raw_meta, dict) else None
                    meta_changed = False
                    if meta and isinstance(meta.get("source_ref"), str):
                        scrubbed = _scrub_source_ref(meta["source_ref"], deleted_tasks)
                        if scrubbed != meta["source_ref"]:
                            meta["source_ref"] = scrubbed
                            meta_changed = True

                    raw_orig = _safe_json_load(row.get("original_proposal_json"))
                    orig_prop = dict(raw_orig) if isinstance(raw_orig, dict) else None
                    orig_changed = False
                    if orig_prop:
                        op_ids = orig_prop.get("source_task_ids")
                        if isinstance(op_ids, list):
                            new_op_ids = [str(x) for x in op_ids if str(x) not in deleted_tasks]
                            if new_op_ids != op_ids:
                                orig_prop["source_task_ids"] = new_op_ids
                                orig_changed = True
                        op_meta = orig_prop.get("meta")
                        if isinstance(op_meta, dict) and isinstance(op_meta.get("source_ref"), str):
                            scrubbed_op = _scrub_source_ref(op_meta["source_ref"], deleted_tasks)
                            if scrubbed_op != op_meta["source_ref"]:
                                orig_prop["meta"] = {**op_meta, "source_ref": scrubbed_op}
                                orig_changed = True

                    if new_ids != orig_ids or meta_changed or orig_changed:
                        cur.execute(
                            """
                            UPDATE da_agent_experience
                            SET source_task_ids_json = %s, meta_json = %s, original_proposal_json = %s
                            WHERE experience_id = %s
                            """,
                            (
                                json.dumps(new_ids, ensure_ascii=False),
                                json.dumps(meta, ensure_ascii=False) if meta is not None else row.get("meta_json"),
                                (
                                    json.dumps(orig_prop, ensure_ascii=False)
                                    if orig_prop is not None
                                    else row.get("original_proposal_json")
                                ),
                                row["experience_id"],
                            ),
                        )
                        entries_updated += 1
                    if row.get("digest_topic_id"):
                        digest_topics_to_check.add(str(row["digest_topic_id"]))

            # Scan digest topics: scrub deleted source_task_ids / source_topic_ids from digest_context_json
            # and collect digest topic ids to check workspace copies.
            cur.execute(
                "SELECT topic_id, digest_context_json FROM da_agent_topic WHERE agent_id = %s",
                (DIGEST_AGENT_ID,),
            )
            for row in cur.fetchall() or []:
                dtid = str(row.get("topic_id") or "").strip()
                if not dtid:
                    continue
                digest_topics_to_check.add(dtid)
                raw_ctx = _safe_json_load(row.get("digest_context_json"))
                if not isinstance(raw_ctx, dict):
                    continue
                ctx = dict(raw_ctx)
                ctx_changed = False
                if deleted_tasks and isinstance(ctx.get("source_task_ids"), list):
                    orig_ct = [str(x) for x in ctx["source_task_ids"]]
                    new_ct = [x for x in orig_ct if x not in deleted_tasks]
                    if new_ct != orig_ct:
                        ctx["source_task_ids"] = new_ct
                        ctx_changed = True
                if deleted_topic and isinstance(ctx.get("source_topic_ids"), list):
                    orig_tp = [str(x) for x in ctx["source_topic_ids"]]
                    new_tp = [x for x in orig_tp if x != deleted_topic]
                    if new_tp != orig_tp:
                        ctx["source_topic_ids"] = new_tp
                        ctx_changed = True
                if ctx_changed:
                    cur.execute(
                        "UPDATE da_agent_topic SET digest_context_json = %s WHERE topic_id = %s",
                        (json.dumps(ctx, ensure_ascii=False), dtid),
                    )
        conn.commit()
    finally:
        conn.close()

    tokens = set(deleted_tasks)
    if deleted_topic:
        tokens.add(deleted_topic)
    upload_files_removed = 0
    for dtid in digest_topics_to_check:
        workspace = resolve_topic_workspace(dtid)
        uploads = workspace / "uploads"
        candidates_to_check: list[Path] = []
        if uploads.is_dir():
            candidates_to_check.extend(uploads.glob("sessions-*.md"))
        cand_file = workspace / CANDIDATES_FILE
        if cand_file.is_file():
            candidates_to_check.append(cand_file)
        for artifact_file in candidates_to_check:
            try:
                content = artifact_file.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if any(tok in content for tok in tokens):
                try:
                    artifact_file.unlink()
                    upload_files_removed += 1
                except OSError:
                    logger.warning("experience.propagate.unlink_failed path=%s", artifact_file, exc_info=True)
    return {"entries_updated": entries_updated, "upload_files_removed": upload_files_removed}


# ---- semantic catalog & two-layer injection ------------------------------

def experience_filename(experience_id: str) -> str:
    return hashlib.sha256(str(experience_id).encode("utf-8")).hexdigest() + ".md"


def experience_file_path(experience_id: str) -> str:
    return f"{INJECTION_ROOT}/{experience_filename(experience_id)}"


def entry_text(item: dict[str, Any]) -> str:
    """Body layer file content: only sanitized shareable fields, technical anchors, and recheck hint.

    Never includes raw source_task_ids, source_ref trajectories, digest_topic_id, or user identifiers.
    """
    title = str(item.get("title") or "").strip()
    when_text = str(item.get("when_text") or "").strip()
    domain = str(item.get("domain") or "").strip() or UNCLASSIFIED_DOMAIN
    subject = str(item.get("canonical_subject") or "").strip() or UNCLASSIFIED_SUBJECT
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
    meta_parts = [f"业务域：{domain}", f"业务对象：{subject}"]
    if type_desc:
        meta_parts.append(f"类型：{type_desc}")
    lines.append(" | ".join(meta_parts))
    if condition and condition != when_text:
        lines.append(f"适用条件：{sanitize_for_knowledge(condition, mode='text')}")
    if checked_scope:
        lines.append(f"验证范围：{sanitize_for_knowledge(checked_scope, mode='text')}")
    if clean_targets:
        lines.append(f"技术锚点：{', '.join(clean_targets)}")
    if item.get("needs_recheck") or _needs_recheck(item.get("recheck_after"), str(item.get("status") or "active")):
        recheck_str = _safe_rfc3339(item.get("recheck_after"))
        lines.append(f"复核提示：该条目已超过建议复核日期（{recheck_str}），引用前请结合当前事实核验。")

    body = _redact_credentials_and_pii(str(item.get("body") or ""))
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
    """Group items by domain -> canonical_subject (never by entry_type or table name)."""
    if not items and omitted <= 0:
        return ""
    # Preserve deterministic order: named domains/subjects before 未分类, then newest entry desc.
    domain_groups: dict[str, dict[str, list[dict[str, Any]]]] = {}
    domain_rank: dict[str, tuple[int, str]] = {}
    subject_rank: dict[tuple[str, str], tuple[int, str]] = {}

    for idx, item in enumerate(items):
        dom = str(item.get("domain") or "").strip() or UNCLASSIFIED_DOMAIN
        subj = str(item.get("canonical_subject") or "").strip() or UNCLASSIFIED_SUBJECT
        domain_groups.setdefault(dom, {}).setdefault(subj, []).append(item)
        if dom not in domain_rank:
            domain_rank[dom] = (1 if dom == UNCLASSIFIED_DOMAIN else 0, f"{idx:06d}:{dom}")
        if (dom, subj) not in subject_rank:
            subject_rank[(dom, subj)] = (1 if subj == UNCLASSIFIED_SUBJECT else 0, f"{idx:06d}:{subj}")

    lines: list[str] = []
    for dom in sorted(domain_groups.keys(), key=lambda d: domain_rank[d]):
        lines.append(f"### {dom}")
        subjects = domain_groups[dom]
        for subj in sorted(subjects.keys(), key=lambda s: subject_rank[(dom, s)]):
            lines.append(f"#### {subj}")
            for item in subjects[subj]:
                lines.append(_catalog_entry_line(item))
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

def _clip(text: Any, limit: int) -> str:
    value = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, default=str)
    value = value.strip()
    return value if len(value) <= limit else value[:limit] + "…（已截断）"


def _answer_summary(content: str) -> str:
    """Keep parameterized sql/bash/yaml template blocks (<=1200 chars), drop tables/charts/other code."""
    raw = content or ""
    template_budget = MAX_ANSWER_TEMPLATE_CHARS

    def _replace_fence(match: re.Match[str]) -> str:
        nonlocal template_budget
        lang = str(match.group(1) or "").strip().lower()
        body = str(match.group(2) or "").strip()
        if lang in _ALLOWED_TEMPLATE_LANGS and body and template_budget > 0:
            sanitized = sanitize_for_knowledge(body, mode="code")
            clipped = _clip(sanitized, template_budget)
            template_budget = max(0, template_budget - len(clipped))
            return f"```{lang}\n{clipped}\n```"
        return "[代码或图表已省略]"

    with_templates = _FENCE_WITH_LANG.sub(_replace_fence, raw)
    # Catch any fence without newline after ```
    with_templates = _FENCE.sub(
        lambda m: m.group(0) if any(m.group(0).lower().startswith(f"```{lang}\n") for lang in _ALLOWED_TEMPLATE_LANGS) else "[代码或图表已省略]",
        with_templates,
    )
    kept = [line for line in with_templates.splitlines() if not _TABLE_LINE.match(line)]
    # Sanitize prose outside allowed template blocks.
    cleaned_parts: list[str] = []
    pos = 0
    joined = "\n".join(kept)
    for m in _FENCE_WITH_LANG.finditer(joined):
        if m.start() > pos:
            cleaned_parts.append(sanitize_for_knowledge(joined[pos:m.start()], mode="text"))
        cleaned_parts.append(m.group(0))
        pos = m.end()
    if pos < len(joined):
        cleaned_parts.append(sanitize_for_knowledge(joined[pos:], mode="text"))
    return _clip("".join(cleaned_parts), 1800)


def _fetch_all_sdk_records(store, task_id: str) -> list[dict[str, Any]]:
    """Paginate through all SDK records for a task so records past 500 are never dropped."""
    all_records: list[dict[str, Any]] = []
    cursor = 0
    for _ in range(SDK_RECORD_MAX_PAGES):
        try:
            batch = store.list_sdk_records(task_id=task_id, after_id=cursor, limit=SDK_RECORD_PAGE_SIZE)
        except TypeError:
            # Compatibility for simple test stubs that don't accept after_id.
            return list(store.list_sdk_records(task_id=task_id, limit=SDK_RECORD_PAGE_SIZE) or [])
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


def _structured_steps(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build sanitized step entries, excluding awaiting_approval/not_executed from success & retry-fix pairing."""
    steps: list[dict[str, Any]] = []
    started: dict[str, dict[str, Any]] = {}
    had_prior_error = False
    for record in records:
        event = str(record.get("event_type") or "")
        data = record.get("data") or {}
        if event == "tool.started":
            started[str(data.get("tool_call_id") or "")] = data
        elif event in ("tool.completed", "tool.denied"):
            call = started.get(str(data.get("tool_call_id") or ""), {})
            name = str(data.get("tool_name") or call.get("tool_name") or "tool")
            sanitized_input = sanitize_for_knowledge(call.get("input"), mode="tool_input")
            input_text = _clip(sanitized_input, MAX_STEP_INPUT_CHARS)

            if event == "tool.completed" and (bool(data.get("awaiting_approval")) or bool(data.get("not_executed"))):
                # Explicitly excluded from success evidence and [重试修复] pairing.
                steps.append({
                    "kind": "not_executed",
                    "text": f"- {name}（待审批/未执行）输入：{input_text}",
                })
                continue

            failed = event == "tool.denied" or bool(data.get("is_error"))
            raw_output = data.get("reason") if event == "tool.denied" else data.get("output")
            output_sanitized, output_limit = _sanitize_tool_output(
                tool_input=call.get("input"),
                output=raw_output,
                is_error=failed,
            )
            output_text = _clip(output_sanitized, output_limit)

            if failed:
                had_prior_error = True
                steps.append({
                    "kind": "error",
                    "text": (
                        f"- {name}（失败）输入：{input_text}\n"
                        f"  输出开头：{output_text}"
                    ),
                })
            else:
                tag = " [重试修复]" if had_prior_error else ""
                kind = "retry_fix" if had_prior_error else "ok"
                had_prior_error = False
                steps.append({
                    "kind": kind,
                    "text": (
                        f"- {name}（成功）{tag}输入：{input_text}\n"
                        f"  输出开头：{output_text}"
                    ),
                })
        elif event == "run.retrying":
            had_prior_error = True
            msg = sanitize_for_knowledge(data.get("error_message"), mode="text")
            steps.append({
                "kind": "error",
                "text": f"- 模型调用重试：{_clip(msg, 200)}",
            })
        elif event == "run.failed":
            had_prior_error = True
            detail = sanitize_for_knowledge(data.get("detail") or data.get("message"), mode="text")
            steps.append({
                "kind": "error",
                "text": f"- 运行失败：{data.get('error_code') or ''} {_clip(detail, 400)}",
            })
    return steps


def _steps(records: list[dict[str, Any]]) -> list[str]:
    return [step["text"] for step in _structured_steps(records)]


def _format_task_section(index: int, task: dict[str, Any], records: list[dict[str, Any]]) -> str:
    """Assemble one task with reserved budget for question, decisive verification/last fix, answer, and feedback.

    When total length exceeds MAX_TASK_CHARS, middle exploratory steps are dropped
    first so final fixes, answers, and user corrections at the tail are never clipped away.
    """
    status_label = "完成" if str(task.get("task_status") or "finished") == "finished" else "失败"
    raw_feedback = str(task.get("feedback") or "").strip().lower()
    feedback_label = raw_feedback if raw_feedback in ("like", "dislike") else "无"
    question_clean = _clip(sanitize_for_knowledge(str(task.get("question") or ""), mode="text"), 800)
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

    # Identify protected indices: last retry_fix (and its preceding error), or last error + last real step.
    protected: set[int] = set()
    last_fix_idx = max((i for i, s in enumerate(steps) if s["kind"] == "retry_fix"), default=-1)
    if last_fix_idx >= 0:
        protected.add(last_fix_idx)
        prev_err = max((i for i in range(last_fix_idx) if steps[i]["kind"] == "error"), default=-1)
        if prev_err >= 0:
            protected.add(prev_err)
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


_ERROR_SIGNAL_SQL = """(
    (k.error_json IS NOT NULL AND k.error_json <> '' AND k.error_json <> '{}')
    OR EXISTS (
        SELECT 1 FROM da_agent_sdk_record r
        WHERE r.task_id = k.task_id
          AND (
              r.event_type IN ('tool.denied', 'run.failed')
              OR (
                  r.event_type = 'tool.completed'
                  AND (r.data LIKE '%%"is_error": true%%' OR r.data LIKE '%%"is_error":true%%')
              )
          )
    )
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
                       EXISTS (
                           SELECT 1 FROM da_agent_sdk_record re
                           WHERE re.task_id = k.task_id
                             AND (
                                 re.event_type IN ('tool.denied', 'run.failed')
                                 OR (
                                     re.event_type = 'tool.completed'
                                     AND (re.data LIKE '%%"is_error": true%%' OR re.data LIKE '%%"is_error":true%%')
                                 )
                             )
                       ) AS has_error_signal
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
    """Select, group, and render sanitized session records for one assistant.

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
    """Sanitized markdown of one assistant's eligible tasks on `day`, grouped by conversation."""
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
    """Build sanitized existing active knowledge snapshot for incremental digest deduplication."""
    items = active_experiences_for(agent_id)
    snapshot: list[dict[str, Any]] = []
    for item in items:
        meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
        body_sanitized = sanitize_for_knowledge(str(item.get("body") or ""), mode="text")
        snapshot.append({
            "experience_id": item["experience_id"],
            "version": int(item.get("version") or 1),
            "scope": item["scope"],
            "domain": item.get("domain"),
            "canonical_subject": item.get("canonical_subject"),
            "ontology_object_id": item.get("ontology_object_id"),
            "claim_key": item.get("claim_key"),
            "entry_type": item.get("entry_type"),
            "subtype": item.get("subtype"),
            "targets": list(item.get("targets") or []),
            "title": sanitize_for_knowledge(item["title"], mode="text"),
            "when_text": sanitize_for_knowledge(item["when_text"], mode="text"),
            "verified_by": meta.get("verified_by"),
            "body_preview": _clip(body_sanitized, 300),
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


def digest_exists(title: str) -> bool:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM da_agent_topic WHERE agent_id = %s AND user_id IS NULL AND title = %s LIMIT 1",
                (DIGEST_AGENT_ID, title),
            )
            return cur.fetchone() is not None
    finally:
        conn.close()


async def _launch_digest_for_tasks(
    store,
    *,
    digest_agent: dict[str, Any],
    agent_id: str,
    tasks: list[dict[str, Any]],
    mode: str,
    selector: str,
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
        "selector": selector,
        "day": day.isoformat() if day is not None else None,
        "run_day": run_day,
        "source_task_ids": selected_task_ids,
        "source_topic_ids": selected_topic_ids,
        "source_task_count": len(selected_task_ids),
    }

    existing_snapshot = build_existing_knowledge_snapshot(agent_id)
    topic = store.create_topic(
        title=resolved_title,
        agent_snapshot=digest_agent,
        context={"source": "web", "user_id": None, "system_digest": True},
        digest_target_agent_id=agent_id,
        digest_context=digest_context,
    )
    topic_id = str(topic["topic_id"])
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
        message_content=(
            f"请按 {DIGEST_SKILL} 技能先阅读 uploads/{EXISTING_KNOWLEDGE_FILE} 存量知识快照，"
            f"再分段阅读 uploads/{filename} 中助手「{agent_name}」"
            f"（agent_id: {agent_id}）{scope_desc}，将候选写入 {CANDIDATES_FILE}。"
        ),
    )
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
    from core.agent_profile_service import get_agent_profile

    profile = get_agent_profile(agent_id) or {}
    title = digest_title(str(profile.get("name") or agent_id), agent_id, day)
    if digest_exists(title):
        return None
    eligible = eligible_digest_tasks(day, agent_id=agent_id)
    if not eligible:
        return None
    launched = await _launch_digest_for_tasks(
        store,
        digest_agent=digest_agent,
        agent_id=agent_id,
        tasks=eligible,
        mode="daily",
        selector="day",
        day=day,
        title=title,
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
    grouped_tasks: dict[str, list[dict[str, Any]]] = {}

    if day is not None:
        clean_agent_id = str(agent_id or "").strip() or None
        tasks = eligible_digest_tasks(day=day, agent_id=clean_agent_id, cutoff=snapshot_cutoff)
        for task in tasks:
            eff_agent = str(task.get("agent_id") or "").strip()
            if eff_agent and eff_agent != DIGEST_AGENT_ID:
                grouped_tasks.setdefault(eff_agent, []).append(task)

        if clean_agent_id is not None:
            if clean_agent_id not in grouped_tasks:
                skipped.append({"agent_id": clean_agent_id, "reason": "no_eligible_tasks"})
                return {"runs": runs, "skipped": skipped, "digest_agent_id": DIGEST_AGENT_ID}
            candidate_agents = [clean_agent_id]
        else:
            all_agents = sorted(grouped_tasks.keys())
            candidate_agents = all_agents[:MAX_MANUAL_DIGEST_ASSISTANTS]
            for overflow_aid in all_agents[MAX_MANUAL_DIGEST_ASSISTANTS:]:
                skipped.append({"agent_id": overflow_aid, "reason": "cap_exceeded"})
        selector = "day"
    else:
        normalized_topics = normalize_topic_ids(topic_ids or [])
        if not normalized_topics:
            raise ValueError("topic_ids must contain at least one topic_id")
        if len(normalized_topics) > MAX_MANUAL_DIGEST_TOPICS:
            raise ValueError(f"topic_ids cannot exceed {MAX_MANUAL_DIGEST_TOPICS}")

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

        for task in tasks:
            eff_agent = str(task.get("agent_id") or "").strip()
            if eff_agent and eff_agent != DIGEST_AGENT_ID:
                grouped_tasks.setdefault(eff_agent, []).append(task)

        all_agents = sorted(grouped_tasks.keys())
        candidate_agents = all_agents[:MAX_MANUAL_DIGEST_ASSISTANTS]
        for overflow_aid in all_agents[MAX_MANUAL_DIGEST_ASSISTANTS:]:
            skipped.append({"agent_id": overflow_aid, "reason": "cap_exceeded"})
        selector = "topic_ids"

    for aid in candidate_agents:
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
                selector=selector,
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


def _existing_fingerprints_for_agent(agent_id: str) -> set[str]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT content_fingerprint FROM da_agent_experience
                WHERE content_fingerprint IS NOT NULL
                  AND (scope = 'global' OR (scope = 'agent' AND agent_id = %s))
                """,
                (agent_id,),
            )
            return {str(row["content_fingerprint"]) for row in cur.fetchall() or [] if row.get("content_fingerprint")}
    finally:
        conn.close()


def _contents_from_digest(topic_id: str) -> set[str]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT content FROM da_agent_experience WHERE digest_topic_id = %s", (topic_id,))
            return {str(row["content"]) for row in cur.fetchall() or []}
    finally:
        conn.close()


def _record_digest_collection_counts(
    topic_id: str,
    *,
    generated: int,
    stored: int,
    validation_dropped: int,
    deduplicated: int,
) -> None:
    """Persist per-run candidate collection stats onto the digest topic's digest_context_json."""
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT digest_context_json FROM da_agent_topic WHERE topic_id = %s",
                (topic_id,),
            )
            row = cur.fetchone()
            if not row:
                return
            raw_ctx = _safe_json_load(row.get("digest_context_json"))
            ctx = dict(raw_ctx) if isinstance(raw_ctx, dict) else {}
            prev = ctx.get("counts") if isinstance(ctx.get("counts"), dict) else {}
            ctx["counts"] = {
                "generated": int(prev.get("generated") or 0) + int(generated),
                "stored": int(prev.get("stored") or 0) + int(stored),
                "validation_dropped": int(prev.get("validation_dropped") or 0) + int(validation_dropped),
                "deduplicated": int(prev.get("deduplicated") or 0) + int(deduplicated),
            }
            cur.execute(
                "UPDATE da_agent_topic SET digest_context_json = %s WHERE topic_id = %s",
                (json.dumps(ctx, ensure_ascii=False), topic_id),
            )
        conn.commit()
    except Exception:
        logger.warning("experience.digest.record_counts_failed topic_id=%s", topic_id, exc_info=True)
    finally:
        conn.close()


def collect_candidates(topic_id: str, task_id: str) -> int:
    """Store validated digest proposals as `pending` (never auto-promoted/auto-applied).

    Captures a sanitized original proposal snapshot per stored entry and records
    per-run generated / validation-dropped / deduplicated counts on the digest topic.
    """
    from core.topic_files import safe_workspace_file

    store = get_topic_task_store()
    topic = store.get_topic(topic_id) or {}
    if str(topic.get("agent_id") or "") != DIGEST_AGENT_ID:
        return 0
    try:
        path = safe_workspace_file(topic_id, CANDIDATES_FILE)
        payload = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except (OSError, ValueError):
        logger.warning("experience.digest.unreadable topic_id=%s task_id=%s", topic_id, task_id, exc_info=True)
        return 0
    items = payload.get("candidates") if isinstance(payload, dict) else payload
    target_agent = _digest_target_agent(topic)
    if not target_agent:
        logger.warning("experience.digest.missing_target_agent topic_id=%s task_id=%s", topic_id, task_id)
        return 0

    raw_items = items if isinstance(items, list) else []
    generated = len(raw_items)
    validation_dropped = max(0, generated - MAX_CANDIDATES)
    deduplicated = 0
    seen_contents = _contents_from_digest(topic_id)
    seen_fps = _existing_fingerprints_for_agent(target_agent)
    stored = 0
    for item in raw_items[:MAX_CANDIDATES]:
        if not isinstance(item, dict):
            validation_dropped += 1
            continue
        content = str(item.get("body") or "").strip()
        if not content or len(content) > MAX_DIGEST_CONTENT_CHARS:
            validation_dropped += 1
            continue
        if content in seen_contents:
            deduplicated += 1
            continue

        operation = str(item.get("operation") or "").strip()
        if operation not in OPERATIONS:
            validation_dropped += 1
            continue

        domain = str(item.get("domain") or "").strip()
        canonical_subject = str(item.get("canonical_subject") or "").strip()
        claim_key = str(item.get("claim_key") or "").strip()
        if not domain or not canonical_subject or not claim_key:
            validation_dropped += 1
            continue

        sources = item.get("source_task_ids")
        if not isinstance(sources, list):
            validation_dropped += 1
            continue
        source_ids = [str(s).strip() for s in sources if str(s or "").strip()][:20]
        if not source_ids:
            validation_dropped += 1
            continue

        meta = item.get("meta")
        if not isinstance(meta, dict):
            validation_dropped += 1
            continue

        proposal_scope = "agent"
        proposal_agent_id: str | None = target_agent
        target_exp_id: str | None = None
        target_ver: int | None = None
        if operation in ("update", "deprecate"):
            target_exp_id = str(item.get("target_experience_id") or "").strip() or None
            if not target_exp_id:
                validation_dropped += 1
                continue
            target_row = get_experience(target_exp_id)
            if not target_row or target_row.get("status") != "active":
                validation_dropped += 1
                continue
            if target_row["scope"] == "agent" and target_row.get("agent_id") != target_agent:
                validation_dropped += 1
                continue
            proposal_scope = target_row["scope"]
            proposal_agent_id = target_row["agent_id"]
            raw_ver = item.get("target_version")
            target_ver = int(raw_ver) if isinstance(raw_ver, int) else int(target_row.get("version") or 1)

        dedup_key = compute_dedup_key(proposal_scope, proposal_agent_id, canonical_subject, claim_key)
        fp = compute_content_fingerprint(dedup_key, content, str(meta.get("evidence") or ""))
        if fp in seen_fps:
            deduplicated += 1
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
                # Phase 1 reserves ontology_object_id for OntoFoundry; digest leaves it empty.
                ontology_object_id=None,
                claim_key=claim_key,
                entry_type=item.get("entry_type"),
                subtype=item.get("subtype"),
                operation=operation,
                target_experience_id=target_exp_id,
                target_version=target_ver,
                meta=meta,
                strict_meta=True,
                capture_original_proposal=True,
            )
            stored += 1
            seen_contents.add(content)
            seen_fps.add(fp)
        except ValueError:
            validation_dropped += 1
            continue

    _record_digest_collection_counts(
        topic_id,
        generated=generated,
        stored=stored,
        validation_dropped=validation_dropped,
        deduplicated=deduplicated,
    )
    logger.info(
        "experience.digest.collected topic_id=%s task_id=%s generated=%s stored=%s validation_dropped=%s deduplicated=%s",
        topic_id,
        task_id,
        generated,
        stored,
        validation_dropped,
        deduplicated,
    )
    return stored


def _digest_target_agent(topic: dict[str, Any]) -> str | None:
    """The assistant a digest conversation summarizes, from structured topic metadata."""
    return str(topic.get("digest_target_agent_id") or "").strip() or None


# ---- post-launch evaluation export ---------------------------------------

_TITLE_DAY_RE = re.compile(r"·\s*(?:手动\s+)?(\d{4}-\d{2}-\d{2})\b")
_ALLOWED_EXPORT_META_KEYS = frozenset({
    "verified_by",
    "source_ref",
    "checked_scope",
    "applicability",
    "targets",
    "evidence",
    "feedback_signal",
    "recheck_days",
    "fields",
})
_ALLOWED_EXPORT_SNAPSHOT_KEYS = (
    "experience_id",
    "proposal_id",
    "version",
    "operation",
    "target_experience_id",
    "target_version",
    "scope",
    "agent_id",
    "status",
    "domain",
    "canonical_subject",
    "ontology_object_id",
    "claim_key",
    "entry_type",
    "subtype",
    "title",
    "when_text",
    "body",
    "source_task_ids",
    "meta",
    "recheck_after",
    "review_decision",
)


def _allowlist_export_meta(meta: Any) -> dict[str, Any] | None:
    if not isinstance(meta, dict):
        return None
    cleaned = {k: meta[k] for k in _ALLOWED_EXPORT_META_KEYS if k in meta}
    return cleaned or None


def _allowlist_export_snapshot(snapshot: Any) -> dict[str, Any] | None:
    if not isinstance(snapshot, dict):
        return None
    out: dict[str, Any] = {}
    for key in _ALLOWED_EXPORT_SNAPSHOT_KEYS:
        if key not in snapshot:
            continue
        if key == "meta":
            out["meta"] = _allowlist_export_meta(snapshot.get("meta"))
        elif key == "source_task_ids":
            raw_ids = snapshot.get("source_task_ids")
            out["source_task_ids"] = [str(x) for x in raw_ids] if isinstance(raw_ids, list) else []
        else:
            out[key] = snapshot[key]
    return out


def _resolve_digest_topic_day(
    row: dict[str, Any],
    ctx: dict[str, Any] | None,
) -> tuple[date | None, str | None, str]:
    """Resolve ``(effective_run_date, digest_day_str, mode)`` without relying on topic creation time."""
    mode = str((ctx or {}).get("mode") or "").strip()
    raw_day = str((ctx or {}).get("day") or "").strip() or None
    raw_run_day = str((ctx or {}).get("run_day") or "").strip() or None

    if not mode:
        title = str(row.get("title") or "")
        mode = "manual" if "· 手动 " in title else "daily"

    if raw_day:
        try:
            return date.fromisoformat(raw_day), raw_day, mode
        except ValueError:
            pass
    if raw_run_day:
        try:
            return date.fromisoformat(raw_run_day), None, mode
        except ValueError:
            pass

    title = str(row.get("title") or "")
    match = _TITLE_DAY_RE.search(title)
    if match:
        parsed_str = match.group(1)
        try:
            return date.fromisoformat(parsed_str), parsed_str, mode
        except ValueError:
            pass

    created = row.get("created_at")
    if isinstance(created, datetime):
        aware = created if created.tzinfo else created.replace(tzinfo=UTC)
        fallback = aware.astimezone(get_business_tz()).date()
        return fallback, None, mode
    if isinstance(created, str) and created.strip():
        try:
            dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
            aware = dt if dt.tzinfo else dt.replace(tzinfo=UTC)
            fallback = aware.astimezone(get_business_tz()).date()
            return fallback, None, mode
        except ValueError:
            pass
    return None, None, mode


def export_digest_runs(
    *,
    from_day: date | None = None,
    to_day: date | None = None,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """Export digest runs, original proposals, review edits, and collection counts for post-launch evaluation.

    Selects digest topics by their digest day / run day (not topic creation time),
    applies a strict field allowlist, and omits raw session records and reviewer identities.
    """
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
                SELECT t.topic_id, t.title, t.digest_target_agent_id,
                       t.current_task_status, t.digest_context_json, t.created_at
                FROM da_agent_topic t
                WHERE {' AND '.join(where)}
                ORDER BY t.created_at DESC, t.topic_id DESC
                """,
                params,
            )
            topic_rows = list(cur.fetchall() or [])

            selected_topics: list[tuple[date, dict[str, Any], dict[str, Any] | None, str | None, str]] = []
            for row in topic_rows:
                raw_ctx = _safe_json_load(row.get("digest_context_json"))
                ctx = raw_ctx if isinstance(raw_ctx, dict) else None
                eff_date, day_str, mode = _resolve_digest_topic_day(row, ctx)
                if eff_date is None:
                    if from_day is not None or to_day is not None:
                        continue
                    eff_date = date.min
                if from_day is not None and eff_date < from_day:
                    continue
                if to_day is not None and eff_date > to_day:
                    continue
                selected_topics.append((eff_date, row, ctx, day_str, mode))

            selected_topics.sort(key=lambda item: (item[0], str(item[1].get("topic_id") or "")), reverse=True)
            topic_ids = [str(item[1]["topic_id"]) for item in selected_topics]

            proposals_by_topic: dict[str, list[dict[str, Any]]] = {}
            proposal_ids: list[str] = []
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
                    proposal_ids.append(str(row["experience_id"]))

            reviews_by_proposal: dict[str, list[dict[str, Any]]] = {}
            if proposal_ids:
                placeholders = ", ".join(["%s"] * len(proposal_ids))
                cur.execute(
                    f"""
                    SELECT review_id, proposal_id, target_experience_id, operation, decision,
                           target_version_before, target_version_after, before_json, after_json, reviewed_at
                    FROM da_agent_experience_review
                    WHERE proposal_id IN ({placeholders})
                    ORDER BY reviewed_at ASC, review_id ASC
                    """,
                    proposal_ids,
                )
                for rrow in cur.fetchall() or []:
                    pid = str(rrow.get("proposal_id") or "")
                    reviews_by_proposal.setdefault(pid, []).append({
                        "review_id": str(rrow["review_id"]),
                        "operation": str(rrow["operation"]),
                        "decision": str(rrow["decision"]),
                        "target_experience_id": str(rrow.get("target_experience_id") or "") or None,
                        "target_version_before": rrow.get("target_version_before"),
                        "target_version_after": rrow.get("target_version_after"),
                        "before": _allowlist_export_snapshot(_safe_json_load(rrow.get("before_json"))),
                        "after": _allowlist_export_snapshot(_safe_json_load(rrow.get("after_json"))),
                        "reviewed_at": _safe_rfc3339(rrow.get("reviewed_at")) or None,
                    })
    finally:
        conn.close()

    exported_runs: list[dict[str, Any]] = []
    for eff_date, row, ctx, day_str, mode in selected_topics:
        topic_id = str(row["topic_id"])
        ctx_dict = ctx or {}
        raw_counts = ctx_dict.get("counts") if isinstance(ctx_dict.get("counts"), dict) else {}
        topic_prop_rows = proposals_by_topic.get(topic_id, [])

        exported_proposals: list[dict[str, Any]] = []
        for prow in topic_prop_rows:
            item = _row_to_item(prow)
            pid = item["experience_id"]
            reviews = reviews_by_proposal.get(pid, [])
            raw_original = _safe_json_load(prow.get("original_proposal_json"))
            if isinstance(raw_original, dict):
                original_proposal = _allowlist_export_snapshot(raw_original)
            elif reviews and item.get("operation") == "add" and reviews[0].get("before"):
                original_proposal = reviews[0]["before"]
            else:
                original_proposal = _allowlist_export_snapshot({**item, "proposal_id": pid})

            final_state = _allowlist_export_snapshot({
                "status": item["status"],
                "version": item["version"],
                "scope": item["scope"],
                "agent_id": item["agent_id"],
                "domain": item["domain"],
                "canonical_subject": item["canonical_subject"],
                "ontology_object_id": item["ontology_object_id"],
                "claim_key": item["claim_key"],
                "entry_type": item["entry_type"],
                "subtype": item["subtype"],
                "title": item["title"],
                "when_text": item["when_text"],
                "body": item["body"],
                "source_task_ids": item["source_task_ids"],
                "meta": item["meta"],
                "recheck_after": item["recheck_after"],
            })
            exported_proposals.append({
                "proposal_id": pid,
                "operation": item["operation"],
                "target_experience_id": item["target_experience_id"],
                "original_proposal": original_proposal,
                "final_state": final_state,
                "review_decision": item["review_decision"],
                "reviewed_at": item["reviewed_at"],
                "reviews": reviews,
            })

        stored_count = int(raw_counts.get("stored")) if "stored" in raw_counts else len(exported_proposals)
        validation_dropped = int(raw_counts.get("validation_dropped") or 0)
        deduplicated = int(raw_counts.get("deduplicated") or 0)
        generated = (
            int(raw_counts.get("generated"))
            if "generated" in raw_counts
            else (stored_count + validation_dropped + deduplicated)
        )
        source_task_count = ctx_dict.get("source_task_count")
        if source_task_count is None and isinstance(ctx_dict.get("source_task_ids"), list):
            source_task_count = len(ctx_dict["source_task_ids"])

        exported_runs.append({
            "topic_id": topic_id,
            "target_agent_id": str(row.get("digest_target_agent_id") or "") or None,
            "mode": mode,
            "selector": str(ctx_dict.get("selector") or ("day" if day_str else "topic_ids")),
            "day": day_str,
            "run_day": eff_date.isoformat() if eff_date != date.min else None,
            "source_task_count": int(source_task_count) if source_task_count is not None else None,
            "status": str(row.get("current_task_status") or "unknown"),
            "counts": {
                "generated": generated,
                "stored": stored_count,
                "validation_dropped": validation_dropped,
                "deduplicated": deduplicated,
            },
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
