from __future__ import annotations

import logging
import secrets
import shutil
from pathlib import Path
from typing import Any

import pymysql

from core.accounts import AgentAccessDeniedError, User, can_user_access_agent, require_agent_access
from core.agent_profile_service import build_agent_snapshot, get_agent_profile, normalize_permission_mode
from core.task_status import ACTIVE_TASK_STATUSES
from core.time_utils import to_rfc3339
from core.topic_files import list_files
from core.topic_task_store import _json_dump, _new_id, _safe_json_load, get_topic_task_store
from core.topic_workspace import (
    delete_share_root,
    delete_topic_workspace,
    resolve_share_root,
    resolve_topic_workspace,
)

logger = logging.getLogger(__name__)

MAX_SHARE_FILES = 200
MAX_SHARE_BYTES = 100 * 1024 * 1024
FORK_TITLE_PREFIX = "来自分享 · "
MAX_TITLE_LENGTH = 255


class TopicShareError(Exception):
    def __init__(self, detail: str, *, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _sanitize_error(raw_error: Any) -> dict[str, str] | None:
    if not raw_error:
        return None
    if isinstance(raw_error, str):
        msg = raw_error.strip()
        return {"message": msg[:500]} if msg else None
    if isinstance(raw_error, dict):
        msg = str(raw_error.get("message") or raw_error.get("detail") or "").strip()
        return {"message": msg[:500]} if msg else {"message": "会话执行失败"}
    return {"message": "会话执行失败"}


def _sanitize_attachment(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    rel_path = str(item.get("rel_path") or "").strip()
    if not rel_path:
        return None
    return {
        "name": str(item.get("name") or Path(rel_path).name),
        "rel_path": rel_path,
        "size": int(item.get("size") or 0),
        "modified_at": str(item.get("modified_at") or ""),
        "content_type": str(item.get("content_type") or "application/octet-stream"),
        "kind": str(item.get("kind") or "output"),
    }


def sanitize_blocks_for_share(blocks: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Allowlist-sanitize projected display blocks for immutable shares and forks.

    Field names strictly match SDK ``buildV2StateFromStoredBlocks``.
    """
    if not isinstance(blocks, list):
        return []

    approval_tool_ids = {
        str(b.get("tool_call_id") or "").strip()
        for b in blocks
        if isinstance(b, dict) and b.get("type") == "permission_request" and b.get("tool_call_id")
    }

    sanitized: list[dict[str, Any]] = []
    for raw in blocks:
        if not isinstance(raw, dict):
            continue
        btype = str(raw.get("type") or "")
        if btype in {"main_text", "thinking"}:
            text = str(raw.get("text") if raw.get("text") is not None else raw.get("content") or "")
            if text:
                sanitized.append({"type": btype, "text": text})
        elif btype == "tool_use":
            tool_id = str(raw.get("tool_id") or "").strip()
            is_approval = bool(
                raw.get("awaiting_approval")
                or raw.get("approval_status")
                or (tool_id and tool_id in approval_tool_ids)
            )
            block: dict[str, Any] = {
                "type": "tool_use",
                "tool_name": str(raw.get("tool_name") or "Tool"),
                "output": raw.get("output"),
                "is_error": bool(raw.get("is_error")),
            }
            if tool_id:
                block["tool_id"] = tool_id
            if isinstance(raw.get("tool_title"), str) and raw["tool_title"]:
                block["tool_title"] = raw["tool_title"]
            if not is_approval and "input" in raw:
                block["input"] = raw.get("input")
            if raw.get("output_meta"):
                block["output_meta"] = raw.get("output_meta")
            approval_status = str(raw.get("approval_status") or "").strip()
            if not approval_status and raw.get("awaiting_approval"):
                approval_status = "not_executed"
            if approval_status:
                block["approval_status"] = approval_status
            sanitized.append(block)
        elif btype == "permission_request":
            block = {
                "type": "permission_request",
                "title": str(raw.get("title") or ""),
                "summary": str(raw.get("summary") or ""),
                "tool_name": str(raw.get("tool_name") or ""),
                "risk_level": str(raw.get("risk_level") or "high"),
                "decision": str(raw.get("decision") or "pending"),
            }
            if isinstance(raw.get("tool_title"), str) and raw["tool_title"]:
                block["tool_title"] = raw["tool_title"]
            if "destructive" in raw:
                block["destructive"] = bool(raw.get("destructive"))
            if isinstance(raw.get("note"), str) and raw["note"]:
                block["note"] = raw["note"]
            if isinstance(raw.get("remember"), str) and raw["remember"]:
                block["remember"] = raw["remember"]
            if isinstance(raw.get("decided_at"), str) and raw["decided_at"]:
                block["decided_at"] = raw["decided_at"]
            sanitized.append(block)
        elif btype == "question_request":
            block = {
                "type": "question_request",
                "questions": raw.get("questions") if isinstance(raw.get("questions"), list) else [],
                "answers": raw.get("answers") if isinstance(raw.get("answers"), list) else [],
                "answered": bool(raw.get("answered")),
            }
            if isinstance(raw.get("answered_at"), str) and raw["answered_at"]:
                block["answered_at"] = raw["answered_at"]
            sanitized.append(block)
    return sanitized


def sanitize_messages_for_share(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sanitized: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages or [], start=1):
        if not isinstance(msg, dict) or msg.get("show_in_ui") is False:
            continue
        sender = str(msg.get("sender_type") or "")
        if sender not in {"user", "assistant"}:
            continue
        attachments = [
            clean for item in (msg.get("attachments") or []) if (clean := _sanitize_attachment(item)) is not None
        ]
        item: dict[str, Any] = {
            "sender_type": sender,
            "type": str(msg.get("type") or ("chat" if sender == "user" else "assistant")),
            "status": str(msg.get("status") or "success"),
            "content": str(msg.get("content") or ""),
            "seq_id": int(msg.get("seq_id") or idx),
            "attachments": attachments,
            "feedback": "",
            "created_at": str(msg.get("created_at") or ""),
            "finished_at": msg.get("finished_at") or None,
        }
        error = _sanitize_error(msg.get("error"))
        if error is not None:
            item["error"] = error
        if sender == "assistant":
            item["blocks"] = sanitize_blocks_for_share(msg.get("blocks"))
            item["records"] = []
        sanitized.append(item)
    return sanitized


def _format_answer_value(answer: Any) -> str:
    if isinstance(answer, str):
        return answer.strip()
    if isinstance(answer, list):
        return "、".join(str(x).strip() for x in answer if str(x).strip())
    if isinstance(answer, dict):
        parts: list[str] = []
        selected = answer.get("selected")
        if isinstance(selected, list):
            parts.extend(str(x).strip() for x in selected if str(x).strip())
        elif selected:
            parts.append(str(selected).strip())
        for key in ("text", "custom_text", "answer", "value"):
            val = str(answer.get(key) or "").strip()
            if val and val not in parts:
                parts.append(val)
        return "、".join(parts)
    return str(answer or "").strip()


def _append_clarification_summary(content: str, blocks: list[dict[str, Any]]) -> str:
    notes: list[str] = []
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") != "question_request" or not block.get("answered"):
            continue
        questions = block.get("questions") if isinstance(block.get("questions"), list) else []
        answers = block.get("answers") if isinstance(block.get("answers"), list) else []
        if not answers:
            continue
        ans_by_id = {
            str(a.get("question_id") or a.get("id") or ""): a
            for a in answers
            if isinstance(a, dict) and (a.get("question_id") or a.get("id"))
        }
        pairs: list[str] = []
        if questions:
            for i, q in enumerate(questions):
                q_dict = q if isinstance(q, dict) else {}
                qid = str(q_dict.get("id") or q_dict.get("question_id") or "")
                q_label = str(q_dict.get("question") or q_dict.get("header") or q_dict.get("title") or f"问题{i + 1}").strip()
                ans = ans_by_id.get(qid) if qid and qid in ans_by_id else (answers[i] if i < len(answers) else None)
                ans_text = _format_answer_value(ans)
                if ans_text:
                    pairs.append(f"{q_label}: {ans_text}")
        else:
            for i, ans in enumerate(answers):
                ans_text = _format_answer_value(ans)
                if ans_text:
                    pairs.append(f"问题{i + 1}: {ans_text}")
        if pairs:
            notes.append("[澄清确认] " + "；".join(pairs))
    if not notes:
        return content
    base = content.rstrip()
    suffix = "\n".join(notes)
    return f"{base}\n\n{suffix}" if base else suffix


def _build_fork_title(title: str) -> str:
    clean = str(title or "").strip() or "新话题"
    full = f"{FORK_TITLE_PREFIX}{clean}" if not clean.startswith(FORK_TITLE_PREFIX) else clean
    return full[:MAX_TITLE_LENGTH]


def _normalize_share_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "share_id": str(row["share_id"]),
        "source_topic_id": str(row["source_topic_id"]),
        "owner_user_id": int(row["owner_user_id"]),
        "owner_display_name": str(row.get("owner_display_name") or ""),
        "agent_id": str(row.get("agent_id") or ""),
        "agent_name": str(row.get("agent_name") or ""),
        "title": str(row.get("title") or ""),
        "created_at": to_rfc3339(row.get("created_at")),
    }


def _select_share_by_id(conn, share_id: str) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT share_id, source_topic_id, owner_user_id, owner_display_name,
                   agent_id, agent_name, title, messages_json, files_json, created_at
            FROM da_agent_topic_share
            WHERE share_id = %s
            LIMIT 1
            """,
            (share_id,),
        )
        return cur.fetchone()


def _select_share_by_topic(conn, topic_id: str) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT share_id, source_topic_id, owner_user_id, owner_display_name,
                   agent_id, agent_name, title, messages_json, files_json, created_at
            FROM da_agent_topic_share
            WHERE source_topic_id = %s
            LIMIT 1
            """,
            (topic_id,),
        )
        return cur.fetchone()


def _copy_files(src_root: Path, dst_root: Path, files: list[dict[str, Any]]) -> None:
    if not files:
        return
    src_resolved = src_root.resolve()
    dst_root.mkdir(parents=True, exist_ok=True)
    for item in files:
        rel = str(item.get("rel_path") or "").strip()
        if not rel:
            continue
        src = (src_resolved / rel).resolve()
        if not src.is_file() or src.is_symlink() or src_resolved not in src.parents:
            continue
        dst = dst_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def _require_owned_topic(topic_id: str, user: User) -> dict[str, Any]:
    store = get_topic_task_store()
    topic = store.get_topic(topic_id)
    if not topic or int(topic.get("user_id") or 0) != int(user.id):
        raise TopicShareError("Topic not found", status_code=404)
    return topic


def _open_store_conn(store):
    store._ensure_ready()
    return store._connect(database=store._schema_name())


def get_active_share_for_topic(topic_id: str, user: User) -> dict[str, Any] | None:
    _require_owned_topic(topic_id, user)
    store = get_topic_task_store()
    conn = _open_store_conn(store)
    try:
        row = _select_share_by_topic(conn, topic_id)
    finally:
        conn.close()
    return _normalize_share_summary(row) if row else None


def create_or_get_share(topic_id: str, user: User) -> dict[str, Any]:
    topic = _require_owned_topic(topic_id, user)
    if topic.get("is_agent_preview"):
        raise TopicShareError("调试预览会话不支持分享", status_code=400)

    store = get_topic_task_store()
    conn = _open_store_conn(store)
    try:
        existing = _select_share_by_topic(conn, topic_id)
        if existing:
            return _normalize_share_summary(existing)
    finally:
        conn.close()

    if str(topic.get("current_task_status") or "") in ACTIVE_TASK_STATUSES:
        raise TopicShareError("当前会话有进行中的任务，请等待完成后再分享", status_code=400)

    raw_messages = store.list_topic_messages(topic_id)
    has_completed = any(
        m.get("sender_type") == "assistant"
        and str(m.get("status") or "") not in ACTIVE_TASK_STATUSES
        and (str(m.get("content") or "").strip() or m.get("blocks"))
        for m in raw_messages
    )
    if not has_completed:
        raise TopicShareError("当前会话暂无已完成消息，无法分享", status_code=400)

    files = list_files(topic_id)
    if len(files) > MAX_SHARE_FILES or sum(int(f.get("size") or 0) for f in files) > MAX_SHARE_BYTES:
        raise TopicShareError(
            f"工作区文件超出分享上限（最多 {MAX_SHARE_FILES} 个文件且总大小不超过 100 MB）",
            status_code=400,
        )

    sanitized_messages = sanitize_messages_for_share(raw_messages)
    share_id = f"shr_{secrets.token_urlsafe(16)}"
    share_root = resolve_share_root(share_id)
    agent = topic.get("agent") if isinstance(topic.get("agent"), dict) else {}
    agent_id = str(topic.get("agent_id") or agent.get("agent_id") or "")
    agent_name = str(agent.get("name") or "")
    title = str(topic.get("title") or "")[:MAX_TITLE_LENGTH]
    owner_display_name = str(user.display_name or user.username or "")[:128]

    try:
        _copy_files(resolve_topic_workspace(topic_id), share_root, files)
        conn = _open_store_conn(store)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO da_agent_topic_share (
                        share_id, source_topic_id, owner_user_id, owner_display_name,
                        agent_id, agent_name, title, messages_json, files_json
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        share_id,
                        topic_id,
                        int(user.id),
                        owner_display_name,
                        agent_id,
                        agent_name[:128],
                        title,
                        _json_dump(sanitized_messages),
                        _json_dump(files),
                    ),
                )
            conn.commit()
            created = _select_share_by_id(conn, share_id)
            return _normalize_share_summary(created)
        except pymysql.err.IntegrityError:
            conn.rollback()
            delete_share_root(share_id)
            existing = _select_share_by_topic(conn, topic_id)
            if existing:
                return _normalize_share_summary(existing)
            raise
        finally:
            conn.close()
    except Exception:
        delete_share_root(share_id)
        raise


def get_share_detail(share_id: str, user: User) -> dict[str, Any]:
    store = get_topic_task_store()
    conn = _open_store_conn(store)
    try:
        row = _select_share_by_id(conn, share_id)
    finally:
        conn.close()
    if not row:
        raise TopicShareError("Share not found", status_code=404)

    agent_id = str(row.get("agent_id") or "")
    profile = get_agent_profile(agent_id)
    if not profile:
        can_fork = False
        cannot_fork_reason = "agent_deleted"
    elif not can_user_access_agent(user, profile):
        can_fork = False
        cannot_fork_reason = "no_agent_access"
    else:
        can_fork = True
        cannot_fork_reason = None

    messages = _safe_json_load(row.get("messages_json")) or []
    files = _safe_json_load(row.get("files_json")) or []
    summary = _normalize_share_summary(row)
    return {
        **summary,
        "messages": messages,
        "files": files,
        "can_fork": can_fork,
        "cannot_fork_reason": cannot_fork_reason,
        "can_revoke": bool(user.is_admin or int(row["owner_user_id"]) == int(user.id)),
    }


def revoke_share(share_id: str, user: User) -> None:
    store = get_topic_task_store()
    conn = _open_store_conn(store)
    try:
        row = _select_share_by_id(conn, share_id)
        if not row:
            raise TopicShareError("Share not found", status_code=404)
        if not (user.is_admin or int(row["owner_user_id"]) == int(user.id)):
            raise TopicShareError("无权撤销该分享", status_code=403)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM da_agent_topic_share WHERE share_id = %s", (share_id,))
        conn.commit()
    finally:
        conn.close()

    try:
        delete_share_root(share_id)
    except Exception as exc:
        logger.warning("Failed to delete share root share_id=%s error=%s", share_id, exc)


def resolve_share_file(share_id: str, rel_path: str) -> Path:
    raw = str(rel_path or "").strip().lstrip("/")
    if not raw:
        raise TopicShareError("File not found", status_code=404)
    parts = [seg for seg in raw.replace("\\", "/").split("/") if seg]
    if not parts or any(seg in {".", ".."} or seg.startswith(".") for seg in parts):
        raise TopicShareError("File not found", status_code=404)
    normalized_rel = "/".join(parts)

    store = get_topic_task_store()
    conn = _open_store_conn(store)
    try:
        row = _select_share_by_id(conn, share_id)
    finally:
        conn.close()
    if not row:
        raise TopicShareError("File not found", status_code=404)

    files = _safe_json_load(row.get("files_json")) or []
    allowed_paths = {str(item.get("rel_path") or "") for item in files if isinstance(item, dict)}
    if normalized_rel not in allowed_paths:
        raise TopicShareError("File not found", status_code=404)

    share_root = resolve_share_root(share_id).resolve()
    walk = share_root
    for seg in parts:
        walk = walk / seg
        if walk.is_symlink():
            raise TopicShareError("File not found", status_code=404)
    candidate = walk.resolve()
    if share_root not in candidate.parents or not candidate.is_file():
        raise TopicShareError("File not found", status_code=404)
    return candidate


def fork_share(share_id: str, user: User) -> dict[str, Any]:
    store = get_topic_task_store()
    conn = _open_store_conn(store)
    try:
        row = _select_share_by_id(conn, share_id)
    finally:
        conn.close()
    if not row:
        raise TopicShareError("Share not found", status_code=404)

    agent_id = str(row.get("agent_id") or "")
    profile = get_agent_profile(agent_id)
    if not profile:
        raise TopicShareError("原智能体已下线，无法继续提问", status_code=409)
    try:
        profile = require_agent_access(user.id, agent_id)
    except AgentAccessDeniedError as exc:
        raise TopicShareError("你暂无该智能体的使用权限", status_code=403) from exc

    snapshot = build_agent_snapshot(profile)
    messages = _safe_json_load(row.get("messages_json")) or []
    files = _safe_json_load(row.get("files_json")) or []
    new_topic_id = _new_id("topic")
    new_title = _build_fork_title(str(row.get("title") or ""))
    permission_mode = normalize_permission_mode(snapshot.get("permission_mode"))

    try:
        _copy_files(resolve_share_root(share_id), resolve_topic_workspace(new_topic_id), files)
        conn = _open_store_conn(store)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO da_agent_topic (
                        topic_id, title,
                        current_task_id, current_task_status, last_message_seq,
                        agent_id, agent_snapshot_json, permission_mode,
                        source, website_id, user_id, external_user_id, visitor_id,
                        auth_user_id, auth_username, is_agent_preview, digest_target_agent_id,
                        digest_context_json, daily_digest_key
                    ) VALUES (%s, %s, NULL, NULL, %s, %s, %s, %s, 'web', '', %s, '', '', '', '', 0, NULL, NULL, NULL)
                    """,
                    (
                        new_topic_id,
                        new_title,
                        len(messages),
                        str(snapshot.get("agent_id") or agent_id),
                        _json_dump(snapshot),
                        permission_mode,
                        int(user.id),
                    ),
                )
                for seq_idx, msg in enumerate(messages, start=1):
                    if not isinstance(msg, dict):
                        continue
                    sender = str(msg.get("sender_type") or "")
                    if sender not in {"user", "assistant"}:
                        continue
                    msg_type = str(msg.get("type") or ("chat" if sender == "user" else "assistant"))
                    content = str(msg.get("content") or "")
                    blocks = msg.get("blocks") if sender == "assistant" and isinstance(msg.get("blocks"), list) else None
                    if sender == "assistant" and blocks:
                        content = _append_clarification_summary(content, blocks)
                        fork_blocks_json = _json_dump(blocks)
                    else:
                        fork_blocks_json = None
                    attachments_json = _json_dump(msg.get("attachments")) if msg.get("attachments") else None
                    error_json = _json_dump(msg.get("error")) if msg.get("error") else None
                    cur.execute(
                        """
                        INSERT INTO da_agent_message (
                            message_id, topic_id, task_id, sender_type, type, status, content,
                            seq_id, usage_json, feedback, error_json, attachments_json, fork_blocks_json, show_in_ui
                        ) VALUES (%s, %s, NULL, %s, %s, 'success', %s, %s, NULL, '', %s, %s, %s, 1)
                        """,
                        (
                            _new_id("msg"),
                            new_topic_id,
                            sender,
                            msg_type,
                            content,
                            seq_idx,
                            error_json,
                            attachments_json,
                            fork_blocks_json,
                        ),
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    except Exception:
        delete_topic_workspace(new_topic_id)
        raise

    return store.get_topic(
        new_topic_id,
        context={"source": "web", "user_id": user.id, "is_admin": user.is_admin},
    ) or {}
