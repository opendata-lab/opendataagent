from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from croniter import croniter

from config import get_settings
from core.main_assistant import resolve_delivery_routing
from core.skill_admin_service import resolve_runtime_provider_selection
from core.time_utils import utc_now
from core.topic_task_store import TopicTaskStore, get_topic_task_store

logger = logging.getLogger(__name__)


def resolve_task_timeouts() -> dict[str, int]:
    """Budgets persisted on the task so a later config change cannot shrink a queued run."""
    cfg = get_settings()
    return {
        "timeout_seconds": int(cfg.agent_timeout_seconds),
        "sql_read_timeout_seconds": int(cfg.agent_sql_read_timeout_seconds),
        "sql_write_timeout_seconds": int(cfg.agent_sql_write_timeout_seconds),
    }


def normalize_message_prompt(message_type: str, message_content: Any) -> str:
    message_kind = str(message_type or "").strip().lower()
    if isinstance(message_content, str):
        return message_content.strip()
    if isinstance(message_content, dict):
        if message_kind in {"text", "chat", "plain_text"}:
            for key in ("content", "text", "value", "question"):
                text = str(message_content.get(key) or "").strip()
                if text:
                    return text
        return json.dumps(message_content, ensure_ascii=False)
    if isinstance(message_content, list):
        return json.dumps(message_content, ensure_ascii=False)
    return str(message_content or "").strip()


def compute_next_run_at(cron_expr: str, timezone_name: str, *, base_utc: datetime | None = None) -> datetime:
    base = base_utc or utc_now()
    if base.tzinfo is None or base.utcoffset() is None:
        raise TypeError(f"base_utc must be timezone-aware: {base!r}")
    local_tz = ZoneInfo(timezone_name or "Asia/Shanghai")
    localized = base.astimezone(local_tz)
    next_local = croniter(cron_expr, localized).get_next(datetime)
    if next_local.tzinfo is None:
        next_local = next_local.replace(tzinfo=local_tz)
    return next_local.astimezone(timezone.utc)


async def submit_message_task(
    *,
    topic_id: str,
    message_type: str,
    message_content: Any,
    agent_id: str | None = None,
    provider_id: str | None = None,
    model: str | None = None,
    source_queue_id: str | None = None,
    source_schedule_id: str | None = None,
    source_schedule_log_id: str | None = None,
    interactive: bool = True,
    request_key: str | None = None,
    target_agent_id: str | None = None,
    quoted_topic_id: str | None = None,
    allow_directed: bool = False,
    context: dict[str, Any] | None = None,
    store: TopicTaskStore | None = None,
    coordinator: Any | None = None,
) -> dict[str, Any]:
    store = store or get_topic_task_store()
    if coordinator is None:
        from core.task_coordinator import get_task_coordinator

        coordinator = get_task_coordinator()
    prompt = normalize_message_prompt(message_type, message_content)
    if not prompt:
        raise ValueError("message_content is required")
    topic = store.get_topic(topic_id, context=context) if context is not None else store.get_topic(topic_id)
    if not topic:
        raise ValueError("topic not found")
    bound_agent_id = str(topic.get("agent_id") or "").strip()
    requested_agent_id = str(agent_id or "").strip()
    if requested_agent_id and bound_agent_id and requested_agent_id != bound_agent_id:
        raise ValueError("agent_id does not match topic agent")

    routing = resolve_delivery_routing(
        topic=topic,
        user_id=topic.get("user_id"),
        content=prompt,
        target_agent_id=target_agent_id,
        quoted_topic_id=quoted_topic_id,
        allow_directed=allow_directed,
    )

    runtime_target = resolve_runtime_provider_selection(provider_id, model)
    timeouts = resolve_task_timeouts()
    if isinstance(routing, dict) and routing.get("mode") == "quote":
        created = store.create_quoted_task_turn(
            parent_topic_id=topic_id,
            quoted_topic_id=str(routing.get("quoted_topic_id") or ""),
            prompt=prompt,
            provider_id=str(runtime_target.get("provider_id") or ""),
            model=str(runtime_target.get("model") or ""),
            timeout_seconds=int(timeouts["timeout_seconds"]),
            sql_read_timeout_seconds=int(timeouts["sql_read_timeout_seconds"]),
            sql_write_timeout_seconds=int(timeouts["sql_write_timeout_seconds"]),
            source_queue_id=source_queue_id,
            source_schedule_id=source_schedule_id,
            source_schedule_log_id=source_schedule_log_id,
            interactive=interactive,
            request_key=request_key,
            context=context,
        )
        task = created["task"]
        task_id = str(task.get("task_id") or "")
        user_message = created["user_message"]
        assistant_message = created["assistant_message"]
    else:
        create_kwargs: dict[str, Any] = {
            "topic_id": topic_id,
            "prompt": prompt,
            "provider_id": str(runtime_target.get("provider_id") or ""),
            "model": str(runtime_target.get("model") or ""),
            "timeout_seconds": int(timeouts["timeout_seconds"]),
            "sql_read_timeout_seconds": int(timeouts["sql_read_timeout_seconds"]),
            "sql_write_timeout_seconds": int(timeouts["sql_write_timeout_seconds"]),
            "source_queue_id": source_queue_id,
            "source_schedule_id": source_schedule_id,
            "source_schedule_log_id": source_schedule_log_id,
            "interactive": interactive,
            "request_key": request_key,
        }
        if routing is not None:
            create_kwargs["routing"] = routing
        task = store.create_task(**create_kwargs)
        task_id = str(task.get("task_id") or "")
        user_message = store.append_user_message(topic_id=topic_id, task_id=task_id, content=prompt)
        assistant_message = store.ensure_assistant_message(topic_id=topic_id, task_id=task_id, status="waiting")
    logger.info(
        "task.submit.created task_id=%s topic_id=%s agent_id=%s provider=%s model=%s prompt_len=%s timeout=%s sql_read_timeout=%s sql_write_timeout=%s",
        task_id,
        topic_id,
        str(task.get("agent_id") or ""),
        str(runtime_target.get("provider_id") or ""),
        str(runtime_target.get("model") or ""),
        len(prompt),
        int(timeouts["timeout_seconds"]),
        int(timeouts["sql_read_timeout_seconds"]),
        int(timeouts["sql_write_timeout_seconds"]),
    )
    if source_queue_id:
        store.mark_message_queue_submitted(queue_id=source_queue_id, task_id=task_id)
    task = await coordinator.submit_task(task_id) or task
    logger.info(
        "task.submit.enqueued task_id=%s topic_id=%s provider=%s model=%s task_status=%s user_message_id=%s assistant_message_id=%s",
        task_id,
        topic_id,
        str(runtime_target.get("provider_id") or ""),
        str(runtime_target.get("model") or ""),
        str(task.get("task_status") or "waiting"),
        str(user_message.get("message_id") or ""),
        str(assistant_message.get("message_id") or ""),
    )
    return {
        "accepted": True,
        "topic_id": topic_id,
        "task_id": task_id,
        "task_status": str(task.get("task_status") or "waiting"),
        "user_message_id": str(user_message.get("message_id") or ""),
        "assistant_message_id": str(assistant_message.get("message_id") or ""),
    }


async def cancel_task(
    task_id: str,
    *,
    context: dict[str, Any] | None = None,
    store: TopicTaskStore | None = None,
    coordinator: Any | None = None,
) -> dict[str, Any] | None:
    store = store or get_topic_task_store()
    if coordinator is None:
        from core.task_coordinator import get_task_coordinator

        coordinator = get_task_coordinator()
    task = await asyncio.to_thread(store.request_task_cancel, task_id, context=context)
    if not task:
        return None
    notify_ids = task.get("cancel_notify_task_ids") or [task_id]
    for notify_id in notify_ids:
        await coordinator.request_cancel(str(notify_id))
    return await asyncio.to_thread(store.get_task, task_id, context=context) or task
