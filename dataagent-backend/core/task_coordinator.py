from __future__ import annotations

import asyncio
import logging
import os
import socket
import uuid
from contextlib import suppress
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import redis.asyncio as redis

from config import get_settings
from core.accounts import AgentAccessDeniedError, get_account_store, require_agent_access
from core.agent_profile_service import build_agent_snapshot
from core.experience import DIGEST_AGENT_ID, candidates_changed, collect_candidates, run_daily_digest
from core.logging_config import task_id_var, topic_id_var
from core.main_assistant import (
    MAX_AUTO_DELEGATIONS,
    NO_AVAILABLE_AGENT_MESSAGE,
    DelegationBudgetExhaustedError,
    DelegationDeniedError,
    DelegationError,
    is_main_assistant_topic,
    list_accessible_specialists,
    specialist_candidates_for_model,
)
from core.task_control import PARKED_TASK_STATUSES, CancelReason
from core.task_submission_service import compute_next_run_at, submit_message_task
from core.task_executor import TaskExecutionInput, execute_task_stream
from core.time_utils import get_business_tz, utc_now
from core.topic_files import diff_generated_files, snapshot_workspace_state
from core.topic_task_store import TopicTaskStore, get_topic_task_store

logger = logging.getLogger(__name__)


def _execution_user_id(topic: dict) -> int | None:
    raw = (topic or {}).get("user_id")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
        return raw
    return None


def _verify_topic_execution_access(topic: dict, agent_id: str) -> int | None:
    """Enforce active account + agent access for user-owned topics before execution."""
    resolved_agent_id = str(agent_id or (topic or {}).get("agent_id") or "").strip()
    uid = _execution_user_id(topic)
    if resolved_agent_id == DIGEST_AGENT_ID and uid is None:
        return None
    if uid is None:
        raise AgentAccessDeniedError("会话缺少有效用户归属，无法执行任务")
    if (topic or {}).get("is_agent_preview"):
        # Draft previews run the topic's draft snapshot, which may have no
        # published profile yet; the owner must still be able to manage agents.
        user = get_account_store().get_user(uid)
        if user is None or not user.is_active or not user.is_admin:
            raise AgentAccessDeniedError("账号不存在、已停用或无助手管理权限")
        return uid
    require_agent_access(uid, resolved_agent_id)
    return uid


class TaskCoordinator:
    def __init__(self, *, store: TopicTaskStore | None = None):
        self.store = store or get_topic_task_store()
        self.settings = get_settings()
        self.instance_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._redis: redis.Redis | None = None
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._queue_task: asyncio.Task | None = None
        self._recovery_task: asyncio.Task | None = None
        self._schedule_task: asyncio.Task | None = None
        self._experience_task: asyncio.Task | None = None
        self._active_tasks: dict[str, asyncio.Task] = {}
        self._queued_task_ids: set[str] = set()
        self._closing = False
        self._semaphore = asyncio.Semaphore(max(1, int(self.settings.task_max_concurrency or 8)))

    async def start(self) -> None:
        if self._redis is not None:
            return
        self._redis = redis.Redis(
            host=self.settings.redis_host,
            port=int(self.settings.redis_port or 6379),
            password=self.settings.redis_password or None,
            db=int(self.settings.redis_db or 0),
            decode_responses=True,
        )
        await self._redis.ping()
        self._queue_task = asyncio.create_task(self._queue_loop(), name="dataagent-task-queue")
        self._recovery_task = asyncio.create_task(self._recovery_loop(), name="dataagent-task-recovery")
        self._schedule_task = asyncio.create_task(self._schedule_loop(), name="dataagent-task-schedule")
        if self.settings.dataagent_experience_digest_enabled:
            self._experience_task = asyncio.create_task(self._experience_loop(), name="dataagent-experience-digest")

    async def stop(self) -> None:
        self._closing = True
        loops = (self._queue_task, self._recovery_task, self._schedule_task, self._experience_task)
        for task in (*loops, *self._active_tasks.values()):
            if task is not None:
                task.cancel()
        for task in (*loops, *self._active_tasks.values()):
            if task is not None:
                with suppress(asyncio.CancelledError):
                    await task
        self._active_tasks.clear()
        self._queued_task_ids.clear()
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    async def submit_task(self, task_id: str) -> dict[str, Any] | None:
        task = await asyncio.to_thread(self.store.get_task, task_id)
        if not task:
            logger.warning("task.queue.missing task_id=%s", task_id)
            return None
        if str(task.get("task_status") or "") != "waiting":
            logger.info(
                "task.queue.skip_status task_id=%s topic_id=%s task_status=%s",
                task_id,
                str(task.get("topic_id") or ""),
                str(task.get("task_status") or ""),
            )
            return task
        if task_id in self._queued_task_ids or task_id in self._active_tasks:
            logger.info(
                "task.queue.skip_duplicate task_id=%s topic_id=%s queued=%s active=%s",
                task_id,
                str(task.get("topic_id") or ""),
                task_id in self._queued_task_ids,
                task_id in self._active_tasks,
            )
            return task
        if not await self._acquire_lease(task_id):
            logger.warning(
                "task.queue.lease_unavailable task_id=%s topic_id=%s",
                task_id,
                str(task.get("topic_id") or ""),
            )
            return task
        self._queued_task_ids.add(task_id)
        await self._queue.put(task_id)
        logger.info(
            "task.queue.enqueued task_id=%s topic_id=%s provider=%s model=%s agent_id=%s",
            task_id,
            str(task.get("topic_id") or ""),
            str(task.get("provider_id") or ""),
            str(task.get("model") or ""),
            str(task.get("agent_id") or ""),
        )
        return await asyncio.to_thread(self.store.get_task, task_id) or task

    async def request_cancel(self, task_id: str) -> None:
        if self._redis is None:
            return
        await self._redis.set(self._cancel_key(task_id), "1", ex=max(60, int(self.settings.task_lease_ttl_seconds or 30) * 10))

    async def is_cancel_requested(self, task_id: str) -> bool:
        if self._redis is not None and await self._redis.exists(self._cancel_key(task_id)):
            return True
        return await asyncio.to_thread(self.store.is_task_cancel_requested, task_id)

    async def _queue_loop(self) -> None:
        while not self._closing:
            task_id = await self._queue.get()
            self._queued_task_ids.discard(task_id)
            if task_id in self._active_tasks:
                continue
            worker = asyncio.create_task(self._run_task(task_id), name=f"dataagent-task-{task_id}")
            self._active_tasks[task_id] = worker
            worker.add_done_callback(lambda done, current_task_id=task_id: self._task_done(current_task_id))

    def _task_done(self, task_id: str) -> None:
        self._active_tasks.pop(task_id, None)
        # A fast card answer can arrive before the parked segment releases its
        # lease. Queue it as soon as the preceding segment is fully gone.
        if self._closing:
            return
        asyncio.create_task(self.submit_task(task_id), name=f"dataagent-task-resume-{task_id}")

    async def _run_task(self, task_id: str) -> None:
        # Every log line of this run, and of the asyncio tasks it starts,
        # carries the task id (this coroutine runs in its own task context).
        task_id_var.set(task_id)
        topic_id = ""
        current_task_row: dict[str, Any] | None = None
        next_submit_task_id: str | None = None
        stop_heartbeat = asyncio.Event()
        lease_lost = asyncio.Event()
        running = asyncio.Event()
        # Keep the Redis lease renewed from the moment the task is queued, not only
        # once it starts executing. A task that waits behind the concurrency
        # semaphore longer than the lease TTL would otherwise lose its lease while
        # still queued and be wrongly treated as cancelled/expired the instant it
        # starts. While queued (running not set) the loop only renews the lease;
        # the DB heartbeat is written once the task is actually running.
        heartbeat_task = asyncio.create_task(
            self._heartbeat_loop(task_id, stop_event=stop_heartbeat, lease_lost=lease_lost, running=running),
            name=f"dataagent-task-heartbeat-{task_id}",
        )
        try:
            async with self._semaphore:
                task = self.store.get_task(task_id)
                current_task_row = task
                if not task:
                    logger.warning("task.run.skip_missing task_id=%s", task_id)
                    return
                topic_id_var.set(str(task.get("topic_id") or "") or None)
                if str(task.get("task_status") or "") not in {"waiting", "running"}:
                    logger.info(
                        "task.run.skip_status task_id=%s topic_id=%s task_status=%s",
                        task_id,
                        str(task.get("topic_id") or ""),
                        str(task.get("task_status") or ""),
                    )
                    return
                if lease_lost.is_set():
                    # Lease was lost while queued; let the recovery loop re-pick the
                    # task up instead of running without a valid lease.
                    logger.warning(
                        "task.run.skip_lease_lost task_id=%s topic_id=%s",
                        task_id,
                        str(task.get("topic_id") or ""),
                    )
                    return

                topic_id = str(task.get("topic_id") or "")
                topic = self.store.get_topic(topic_id) or {}
                exec_user_id = _verify_topic_execution_access(topic, str(task.get("agent_id") or ""))
                logger.info(
                    "task.run.start task_id=%s topic_id=%s provider=%s model=%s agent_id=%s timeout=%s sql_read_timeout=%s",
                    task_id,
                    topic_id,
                    str(task.get("provider_id") or ""),
                    str(task.get("model") or ""),
                    str(task.get("agent_id") or ""),
                    int(task.get("timeout_seconds") or 0),
                    int(task.get("sql_read_timeout_seconds") or 0),
                )
                self.store.mark_task_running(task_id)
                running.set()
                self.store.ensure_assistant_message(topic_id=topic_id, task_id=task_id, status="running")

                routing = task.get("routing") if isinstance(task.get("routing"), dict) else None
                is_parent_main = is_main_assistant_topic(topic) and not task.get("parent_task_id")
                if (
                    is_parent_main
                    and routing
                    and str(routing.get("mode") or "") in {"directed", "quote"}
                    and int(routing.get("delegation_count") or 0) == 0
                    and not routing.get("pending_result")
                ):
                    try:
                        handoff = await asyncio.to_thread(
                            self.store.accept_delegation,
                            parent_task_id=task_id,
                            target_agent_id=str(routing.get("target_agent_id") or ""),
                            sub_prompt=str(routing.get("sub_prompt") or task.get("prompt") or ""),
                            quoted_topic_id=str(routing.get("quoted_topic_id") or "") or None,
                            checkpoint=None,
                        )
                        next_submit_task_id = str(handoff.get("child_task_id") or "") or None
                        logger.info(
                            "task.run.routed_delegated mode=%s task_id=%s topic_id=%s child_task_id=%s",
                            str(routing.get("mode") or ""),
                            task_id,
                            topic_id,
                            next_submit_task_id or "",
                        )
                        return
                    except DelegationDeniedError:
                        err = {"code": "agent_access_denied", "message": NO_AVAILABLE_AGENT_MESSAGE}
                        self.store.update_assistant_message(
                            topic_id=topic_id, task_id=task_id, status="error",
                            content=NO_AVAILABLE_AGENT_MESSAGE, usage=None, error=err,
                        )
                        self.store.finish_task(task_id=task_id, task_status="error", error=err)
                        return
                    except DelegationBudgetExhaustedError:
                        err = {"code": "PI_RUN_TIMEOUT", "message": "单轮执行超时"}
                        self.store.update_assistant_message(
                            topic_id=topic_id, task_id=task_id, status="error",
                            content="单轮执行超时", usage=None, error=err,
                        )
                        self.store.finish_task(task_id=task_id, task_status="error", error=err)
                        return
                    except DelegationError as exc:
                        err = {"code": "delegation_invalid", "message": str(exc)}
                        self.store.update_assistant_message(
                            topic_id=topic_id, task_id=task_id, status="error",
                            content=str(exc), usage=None, error=err,
                        )
                        self.store.finish_task(task_id=task_id, task_status="error", error=err)
                        return

                delegation_config: dict[str, Any] | None = None
                if is_parent_main:
                    candidates = specialist_candidates_for_model(list_accessible_specialists(exec_user_id))
                    max_d = int((routing or {}).get("max_delegations") or MAX_AUTO_DELEGATIONS)
                    used_d = int((routing or {}).get("delegation_count") or 0)
                    delegation_config = {
                        "enabled": True,
                        "remaining": max(0, max_d - used_d),
                        "candidates": candidates,
                    }
                parent_budget = (
                    routing.get("parent_budget")
                    if task.get("parent_task_id") and isinstance(routing, dict) and isinstance(routing.get("parent_budget"), dict)
                    else None
                )

                history = self._build_history(topic_id=topic_id, task_id=task_id)
                saved = self.store.get_session_checkpoint(topic_id)
                baseline = (saved["state"].get("workspace_before")
                    if saved and saved["task_id"] == task_id else None)
                workspace_before = ({name: tuple(meta) for name, meta in baseline.items()}
                    if baseline is not None else self._snapshot_workspace(topic_id))
                result = await execute_task_stream(
                    TaskExecutionInput(
                        task_id=task_id,
                        topic_id=topic_id,
                        question=str(task.get("prompt") or ""),
                        history=history,
                        workspace_before=workspace_before,
                        provider_id=str(task.get("provider_id") or ""),
                        model=str(task.get("model") or ""),
                        timeout_seconds=int(task.get("timeout_seconds") or 0),
                        sql_read_timeout_seconds=int(task.get("sql_read_timeout_seconds") or 0),
                        sql_write_timeout_seconds=int(task.get("sql_write_timeout_seconds") or 0),
                        agent_snapshot=task.get("agent_snapshot"),
                        user_id=exec_user_id,
                        # Deliberately read the topic's current permission mode at
                        # execution time (latest-mode-wins), not a submission-time
                        # snapshot: a single-user topic should honor the user's most
                        # recent choice. The mode is then stable for the whole run.
                        permission_mode=self.store.get_topic_permission_mode(topic_id),
                        interactive=bool(task.get("interactive", True)),
                        delegation_config=delegation_config,
                        routing=routing if is_parent_main else None,
                        parent_budget=parent_budget,
                    ),
                    is_cancel_requested=lambda: self._task_stop_reason(task_id, lease_lost),
                )
                logger.info(
                    "task.run.result task_id=%s topic_id=%s provider=%s model=%s task_status=%s error_code=%s content_len=%s usage_set=%s",
                    task_id,
                    topic_id,
                    str(task.get("provider_id") or ""),
                    str(task.get("model") or ""),
                    result.task_status,
                    str((result.error or {}).get("code") or ""),
                    len(str(result.content or "")),
                    bool(result.usage),
                )
                if result.task_status == "parked":
                    if result.delegated_child_task_id:
                        next_submit_task_id = result.delegated_child_task_id
                    logger.info(
                        "task.run.left_parked task_id=%s topic_id=%s result_status=%s error_code=%s delegated_child=%s",
                        task_id,
                        topic_id,
                        result.task_status,
                        str((result.error or {}).get("code") or ""),
                        next_submit_task_id or "",
                    )
                    return
                attachments = self._collect_generated_files(topic_id, task_id, workspace_before)
                self.store.update_assistant_message(
                    topic_id=topic_id, task_id=task_id, status=result.task_status,
                    content=result.content, usage=result.usage, error=result.error, attachments=attachments,
                )
                logger.info(
                    "task.run.message_updated task_id=%s topic_id=%s status=%s content_len=%s attachments=%s error_code=%s",
                    task_id,
                    topic_id,
                    result.task_status,
                    len(str(result.content or "")),
                    len(attachments),
                    str((result.error or {}).get("code") or ""),
                )
                finished = self.store.finish_task(task_id=task_id, task_status=result.task_status, error=result.error)
                if finished and finished.get("wake_parent_task_id"):
                    next_submit_task_id = str(finished["wake_parent_task_id"])
                if str(task.get("agent_id") or "") == DIGEST_AGENT_ID and result.task_status == "finished":
                    try:
                        if candidates_changed(topic_id, workspace_before):
                            collect_candidates(topic_id, task_id)
                    except Exception:
                        logger.exception("experience.digest.collect_failed topic_id=%s task_id=%s", topic_id, task_id)
                logger.info(
                    "task.run.finished task_id=%s topic_id=%s provider=%s model=%s task_status=%s error_code=%s",
                    task_id,
                    topic_id,
                    str(task.get("provider_id") or ""),
                    str(task.get("model") or ""),
                    result.task_status,
                    str((result.error or {}).get("code") or ""),
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Task execution crashed task_id=%s", task_id)
            if topic_id and self._is_parked_waiting(task_id):
                logger.info(
                    "task.run.crash_left_parked task_id=%s topic_id=%s error_type=%s",
                    task_id,
                    topic_id,
                    exc.__class__.__name__,
                )
                return
            is_child = bool((current_task_row or {}).get("parent_task_id"))
            if isinstance(exc, AgentAccessDeniedError) and is_child:
                terminal_status = "error"
                error = {"code": "agent_access_denied", "message": NO_AVAILABLE_AGENT_MESSAGE}
                content = NO_AVAILABLE_AGENT_MESSAGE
            elif "OPERATION_RESULT_UNKNOWN" in str(exc):
                terminal_status = "suspended"
                error = {
                    "code": "OPERATION_RESULT_UNKNOWN",
                    "message": "外部写入结果未知，请核对外部状态后再决定是否重试。",
                }
                content = error["message"]
            else:
                terminal_status = "error"
                error = {"code": "task_execution_failed", "message": str(exc)}
                content = str(exc)
            if topic_id:
                self.store.update_assistant_message(
                    topic_id=topic_id,
                    task_id=task_id,
                    status=terminal_status,
                    content=content,
                    usage=None,
                    error=error,
                )
                logger.info(
                    "task.run.crash_message_updated task_id=%s topic_id=%s error_code=%s",
                    task_id,
                    topic_id,
                    error["code"],
                )
            finished = self.store.finish_task(task_id=task_id, task_status=terminal_status, error=error)
            if finished and finished.get("wake_parent_task_id"):
                next_submit_task_id = str(finished["wake_parent_task_id"])
            logger.info(
                "task.run.crash_finished task_id=%s topic_id=%s task_status=%s error_code=%s",
                task_id,
                topic_id,
                terminal_status,
                error["code"],
            )
        finally:
            stop_heartbeat.set()
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task
            await self._release_lease(task_id)
            if self._redis is not None:
                await self._redis.delete(self._cancel_key(task_id))
            if next_submit_task_id and not self._closing:
                await self.submit_task(next_submit_task_id)

    # Attachment detection is a filesystem diff around the run, so it works the
    # same for local and sandbox-runner execution (shared workspace volume) and
    # never depends on the model mentioning the files it wrote. Best-effort:
    # detection failures must not fail the run.
    def _snapshot_workspace(self, topic_id: str) -> dict[str, tuple[int, str]]:
        try:
            return snapshot_workspace_state(topic_id)
        except Exception:
            logger.warning("Workspace snapshot failed topic_id=%s", topic_id, exc_info=True)
            return {}

    def _collect_generated_files(
        self, topic_id: str, task_id: str, before: dict[str, tuple[int, str]]
    ) -> list[dict[str, Any]]:
        try:
            return diff_generated_files(topic_id, before)
        except Exception:
            logger.warning(
                "Generated-file diff failed topic_id=%s task_id=%s", topic_id, task_id, exc_info=True
            )
            return []

    async def _heartbeat_loop(
        self,
        task_id: str,
        *,
        stop_event: asyncio.Event,
        lease_lost: asyncio.Event,
        running: asyncio.Event,
    ) -> None:
        interval = max(1, int(self.settings.task_heartbeat_seconds or 5))
        while not stop_event.is_set():
            await asyncio.sleep(interval)
            if not await self._heartbeat_tick(task_id, running=running):
                lease_lost.set()
                return

    async def _heartbeat_tick(self, task_id: str, *, running: asyncio.Event) -> bool:
        # Persist a DB heartbeat only once the task is actually executing. While it
        # is still queued behind the concurrency limit we only keep the Redis lease
        # alive so the task is not mistaken for an expired/abandoned run.
        if running.is_set():
            self.store.heartbeat_task(task_id)
        return await self._renew_lease(task_id)

    async def _task_stop_reason(self, task_id: str, lease_lost: asyncio.Event) -> CancelReason | None:
        if lease_lost.is_set():
            return "runner_stop"
        if await self.is_cancel_requested(task_id):
            return "user_cancel"
        return None

    def _is_parked_waiting(self, task_id: str) -> bool:
        task = self.store.get_task(task_id)
        return str((task or {}).get("task_status") or "") in PARKED_TASK_STATUSES

    def _build_history(self, *, topic_id: str, task_id: str) -> list[dict[str, str]]:
        messages = self.store.list_topic_messages(topic_id)
        history: list[dict[str, str]] = []
        for message in messages:
            sender = str(message.get("sender_type") or "")
            content = str(message.get("content") or "").strip()
            if not content:
                continue
            if str(message.get("task_id") or "") == task_id:
                if sender == "assistant":
                    continue
                if sender == "user":
                    continue
            if sender == "user":
                history.append({"role": "user", "content": content})
            elif sender == "assistant":
                history.append({"role": "assistant", "content": content})
        return history

    async def _recovery_loop(self) -> None:
        interval = max(1, int(self.settings.task_recovery_scan_interval_seconds or 2))
        batch_size = max(1, int(self.settings.task_recovery_batch_size or 20))
        next_sandbox_sweep = 0.0
        while not self._closing:
            try:
                if await self._acquire_recovery_lock():
                    try:
                        await self._recover_waiting_tasks(batch_size=batch_size)
                        await self._recover_expired_tasks(batch_size=batch_size)
                        await self._recover_parked_tasks(batch_size=batch_size)
                        now = asyncio.get_running_loop().time()
                        if now >= next_sandbox_sweep:
                            next_sandbox_sweep = now + 15.0
                            from core.sandbox_lifecycle import sweep_docker_sandboxes
                            await asyncio.to_thread(sweep_docker_sandboxes)
                    finally:
                        await self._release_recovery_lock()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Task recovery loop failed")
            await asyncio.sleep(interval)

    async def _recover_waiting_tasks(self, *, batch_size: int) -> None:
        for task in self.store.list_waiting_tasks(limit=batch_size):
            logger.info(
                "task.recovery.waiting_resubmit task_id=%s topic_id=%s updated_at=%s",
                str(task.get("task_id") or ""),
                str(task.get("topic_id") or ""),
                str(task.get("updated_at") or ""),
            )
            await self.submit_task(str(task.get("task_id") or ""))

    async def _recover_expired_tasks(self, *, batch_size: int) -> None:
        for task in self.store.list_running_tasks(limit=batch_size):
            task_id = str(task.get("task_id") or "")
            if not task_id:
                continue
            if await self._lease_exists(task_id):
                continue
            logger.warning(
                "task.recovery.expired_running task_id=%s topic_id=%s heartbeat_at=%s",
                task_id,
                str(task.get("topic_id") or ""),
                str(task.get("heartbeat_at") or ""),
            )
            # Never replay in-flight work with unknown external side effects.
            error = {"code":"run_interrupted","message":"运行进程中断，外部操作结果可能未知；请核对状态后重新发起。"}
            self.store.update_assistant_message(topic_id=str(task.get("topic_id") or ""),task_id=task_id,
                status="suspended",content="",usage=None,error=error)
            finished = self.store.finish_task(task_id=task_id,task_status="suspended",error=error)
            if finished and finished.get("wake_parent_task_id"):
                await self.submit_task(str(finished["wake_parent_task_id"]))

    async def _recover_parked_tasks(self, *, batch_size: int) -> None:
        for task in self.store.list_parked_tasks(limit=batch_size):
            task_id = str(task.get("task_id") or "")
            topic_id = str(task.get("topic_id") or "")
            if not task_id:
                continue
            if await self._lease_exists(task_id):
                continue
            error: dict[str, Any] | None = None
            checkpoint = self.store.get_session_checkpoint(topic_id)
            if self.store.is_task_cancel_requested(task_id):
                error = {"code":"task_cancelled","message":"任务已取消"}
            elif not checkpoint or checkpoint["task_id"] != task_id:
                error = {"code":"session_checkpoint_missing","message":"等待任务缺少会话快照，请重新发送请求。"}
            else:
                interaction = checkpoint["state"].get("interaction") or {}
                if interaction.get("result"):
                    self.store.set_task_status(task_id,"waiting")
                    await self.submit_task(task_id)
                    continue
                deadline = interaction.get("deadline_at")
                if deadline:
                    from datetime import datetime, timezone
                    from core.interaction_policy import recommended_answers, AUTO_TIMEOUT_SOURCE
                    if datetime.now(timezone.utc) >= datetime.fromisoformat(deadline):
                        if interaction["kind"] == "question":
                            self.store.append_question_answer_if_waiting(task_id=task_id,request_id=interaction["request_id"],
                                answers=recommended_answers(interaction["payload"]["questions"]),source=AUTO_TIMEOUT_SOURCE)
                        elif interaction["kind"] == "plan":
                            self.store.append_permission_decision_if_waiting(task_id=task_id,request_id=interaction["request_id"],decision="allow",source=AUTO_TIMEOUT_SOURCE)
                        await self.submit_task(task_id)
            if not error:
                continue
            logger.warning(
                "task.recovery.parked_suspend task_id=%s topic_id=%s task_status=%s error_code=%s",
                task_id,
                topic_id,
                str(task.get("task_status") or ""),
                str(error.get("code") or ""),
            )
            if topic_id:
                self.store.update_assistant_message(
                    topic_id=topic_id,
                    task_id=task_id,
                    status="suspended",
                    content="",
                    usage=None,
                    error=error,
                )
            finished = self.store.finish_task(task_id=task_id, task_status="suspended", error=error)
            if finished and finished.get("wake_parent_task_id"):
                await self.submit_task(str(finished["wake_parent_task_id"]))

    async def _experience_loop(self) -> None:
        """Once a day after the configured hour, start digests for the previous day.

        Starting is idempotent (one digest conversation per assistant and day,
        enforced by a unique key on da_agent_topic), and a Redis key keeps several instances from racing.
        """
        while not self._closing:
            try:
                now = datetime.now(get_business_tz())
                if now.hour >= int(self.settings.dataagent_experience_digest_hour):
                    day = (now - timedelta(days=1)).date()
                    claimed = await self._redis.set(f"da:experience:digest:{day.isoformat()}", self.instance_id, ex=86400, nx=True)
                    if claimed:
                        await run_daily_digest(day)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Experience digest loop failed")
            await asyncio.sleep(600)

    async def _schedule_loop(self) -> None:
        interval = max(5, int(self.settings.schedule_scan_interval_seconds or 10))
        batch_size = max(1, int(self.settings.schedule_scan_batch_size or 10))
        while not self._closing:
            try:
                if await self._acquire_schedule_lock():
                    try:
                        for schedule in self.store.list_due_message_schedules(now_utc=utc_now(), limit=batch_size):
                            await self._fire_schedule(schedule)
                    finally:
                        await self._release_schedule_lock()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Task schedule loop failed")
            await asyncio.sleep(interval)

    async def _fire_schedule(self, schedule: dict[str, Any]) -> None:
        schedule_id = str(schedule.get("schedule_id") or "")
        if not schedule_id:
            return
        source_topic_id = str(schedule.get("topic_id") or "")
        run_mode = "new_topic" if str(schedule.get("run_mode") or "").strip() == "new_topic" else "current_topic"
        tz_name = str(schedule.get("timezone") or "Asia/Shanghai")
        fired_at = utc_now()
        schedule_log = None
        queue = None
        try:
            logger.info(
                "task.schedule.fire_start schedule_id=%s topic_id=%s run_mode=%s message_type=%s",
                schedule_id,
                source_topic_id,
                run_mode,
                str(schedule.get("message_type") or "text"),
            )
            next_run_at = compute_next_run_at(
                str(schedule.get("cron_expr") or ""),
                tz_name,
                base_utc=fired_at,
            )
            schedule_log = self.store.create_message_schedule_log(
                schedule_id=schedule_id,
                topic_id=source_topic_id or None,
                status="running",
                started_at=fired_at,
            )
            log_id = str(schedule_log.get("schedule_log_id") or "")
            self.store.mark_message_schedule_triggered(
                schedule_id=schedule_id,
                queue_id=None,
                fired_at=fired_at,
                next_run_at=next_run_at,
            )
            schedule_topic = self.store.get_topic(source_topic_id)
            if not schedule_topic:
                raise ValueError("topic not found")
            if str(schedule_topic.get("parent_topic_id") or "").strip():
                raise ValueError("子会话不能配置定时任务")
            agent_id = str(schedule_topic.get("agent_id") or "")
            target_topic_id = source_topic_id
            if run_mode == "new_topic":
                exec_user_id = _execution_user_id(schedule_topic)
                if exec_user_id is None:
                    raise AgentAccessDeniedError("会话缺少有效用户归属，无法执行任务")
                try:
                    profile = require_agent_access(exec_user_id, agent_id)
                except AgentAccessDeniedError as exc:
                    if str(exc) == "agent not found":
                        raise AgentAccessDeniedError("智能体已删除、未发布或当前用户已无访问权限") from exc
                    raise
                fired_local = fired_at.astimezone(ZoneInfo(tz_name))
                schedule_name = str(schedule.get("name") or "").strip() or "定时任务"
                new_topic = self.store.create_topic(
                    title=f"{schedule_name} · {fired_local.strftime('%m-%d %H:%M')}",
                    agent_snapshot=build_agent_snapshot(profile),
                    permission_mode=schedule_topic.get("permission_mode"),
                    context={
                        "source": str(schedule_topic.get("source") or "web"),
                        "website_id": str(schedule_topic.get("website_id") or ""),
                        "user_id": exec_user_id,
                    },
                )
                target_topic_id = str(new_topic.get("topic_id") or "")
                if not target_topic_id:
                    raise RuntimeError("failed to create topic for scheduled run")
            else:
                _verify_topic_execution_access(schedule_topic, agent_id)
            queue = self.store.create_message_queue(
                topic_id=target_topic_id,
                message_type=str(schedule.get("message_type") or "text"),
                message_content=schedule.get("message_content"),
                source_schedule_id=schedule_id,
                source_schedule_log_id=log_id,
            )
            queue_id = str(queue.get("queue_id") or "")
            self.store.attach_queue_to_schedule_log(
                schedule_log_id=log_id,
                queue_id=queue_id,
                topic_id=target_topic_id,
            )
            self.store.mark_message_schedule_triggered(
                schedule_id=schedule_id,
                queue_id=queue_id,
                fired_at=fired_at,
                next_run_at=next_run_at,
            )
            logger.info(
                "task.schedule.queue_created schedule_id=%s schedule_log_id=%s queue_id=%s target_topic_id=%s next_run_at=%s",
                schedule_id,
                log_id,
                queue_id,
                target_topic_id,
                next_run_at,
            )
            await submit_message_task(
                topic_id=target_topic_id,
                message_type=str(schedule.get("message_type") or "text"),
                message_content=schedule.get("message_content"),
                source_queue_id=queue_id,
                source_schedule_id=schedule_id,
                source_schedule_log_id=log_id,
                store=self.store,
                coordinator=self,
            )
        except Exception as exc:
            error_message = str(exc)
            logger.exception("Schedule fire failed schedule_id=%s", schedule_id)
            if queue:
                self.store.mark_message_queue_failed(queue_id=str(queue.get("queue_id") or ""), error_message=error_message)
            if schedule_log:
                self.store.finish_message_schedule_log(
                    schedule_log_id=str(schedule_log.get("schedule_log_id") or ""),
                    status="failed",
                    error_message=error_message,
                )
            self.store.mark_message_schedule_failed(schedule_id=schedule_id, error_message=error_message)

    async def _lease_exists(self, task_id: str) -> bool:
        if self._redis is None:
            return False
        return bool(await self._redis.exists(self._lease_key(task_id)))

    async def _acquire_lease(self, task_id: str) -> bool:
        if self._redis is None:
            raise RuntimeError("TaskCoordinator is not started")
        return bool(
            await self._redis.set(
                self._lease_key(task_id),
                self.instance_id,
                ex=max(5, int(self.settings.task_lease_ttl_seconds or 30)),
                nx=True,
            )
        )

    async def _renew_lease(self, task_id: str) -> bool:
        if self._redis is None:
            return False
        current = await self._redis.get(self._lease_key(task_id))
        if current != self.instance_id:
            return False
        await self._redis.expire(self._lease_key(task_id), max(5, int(self.settings.task_lease_ttl_seconds or 30)))
        return True

    async def _release_lease(self, task_id: str) -> None:
        if self._redis is None:
            return
        current = await self._redis.get(self._lease_key(task_id))
        if current == self.instance_id:
            await self._redis.delete(self._lease_key(task_id))

    async def _acquire_recovery_lock(self) -> bool:
        if self._redis is None:
            return False
        return bool(
            await self._redis.set(
                self._recovery_key(),
                self.instance_id,
                ex=max(5, int(self.settings.task_recovery_scan_interval_seconds or 2) * 3),
                nx=True,
            )
        )

    async def _release_recovery_lock(self) -> None:
        if self._redis is None:
            return
        current = await self._redis.get(self._recovery_key())
        if current == self.instance_id:
            await self._redis.delete(self._recovery_key())

    async def _acquire_schedule_lock(self) -> bool:
        if self._redis is None:
            return False
        return bool(
            await self._redis.set(
                self._schedule_key(),
                self.instance_id,
                ex=max(10, int(self.settings.schedule_lock_ttl_seconds or 60)),
                nx=True,
            )
        )

    async def _release_schedule_lock(self) -> None:
        if self._redis is None:
            return
        current = await self._redis.get(self._schedule_key())
        if current == self.instance_id:
            await self._redis.delete(self._schedule_key())

    def _lease_key(self, task_id: str) -> str:
        return f"da:task:lease:{task_id}"

    def _cancel_key(self, task_id: str) -> str:
        return f"da:task:cancel:{task_id}"

    def _recovery_key(self) -> str:
        return "da:task:recovery:lock"

    def _schedule_key(self) -> str:
        return "da:task:schedule:lock"


_COORDINATOR: TaskCoordinator | None = None


def get_task_coordinator() -> TaskCoordinator:
    global _COORDINATOR
    if _COORDINATOR is None:
        _COORDINATOR = TaskCoordinator()
    return _COORDINATOR
