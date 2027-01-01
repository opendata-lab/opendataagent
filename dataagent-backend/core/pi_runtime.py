"""Protocol-v2 supervisor for one Pi SDK execution segment over stdio.

The backend owns provider configuration, events, checkpoints and scheduling.
A card commits session.entries atomically with its waiting state, then releases
this process; a reply starts another segment from that checkpoint. Approved
MCP operation results are acknowledged only after durable storage. Each segment
owns one lazily started tools-only sandbox, cleaned here if the Cell is killed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional
from core.logging_config import log_runtime_line
from config import get_settings

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 3

# Grace period for the Cell to stop command process groups and flush its checkpoint.
CANCEL_GRACE_SECONDS = 4.0
# How often the cancel flag is polled while events stream.
CANCEL_POLL_INTERVAL_SECONDS = 1.0
LEASE_RENEW_INTERVAL_SECONDS = 15.0

TERMINAL_EVENT_TYPES = frozenset({"run.completed", "run.failed", "run.cancelled", "run.suspended"})
_RUN_TIMEOUT_CODES = frozenset({"PI_RUN_TIMEOUT", "PI_RUN_IDLE_TIMEOUT"})


class PiRuntimeUnavailable(RuntimeError):
    """The Pi Cell entrypoint or its Node runtime is missing."""


@dataclass
class PiRunContext:
    """Everything the Cell needs for one run, assembled by the control plane."""

    task_id: str
    topic_id: str
    provider_id: str
    api_format: str
    model: str
    system_prompt: str
    messages: list[dict[str, str]]
    project_cwd: Path
    # Effective budgets are required; config.py owns defaults and inheritance.
    total_timeout_seconds: int
    idle_timeout_seconds: int
    max_turns: int
    max_tool_calls: int
    bash_timeout_seconds: int
    history: list[dict[str, str]] = field(default_factory=list)
    prompt: str = ""
    runtime_env: dict[str, str] = field(default_factory=dict)
    provider_env: dict[str, str] = field(default_factory=dict)
    skills: list[dict[str, str]] = field(default_factory=list)
    mcp_servers: list[dict[str, Any]] = field(default_factory=list)
    # The model's configured output ceiling per reply; None lets the Cell use its default.
    max_output_tokens: int | None = None
    # The model's context window; None lets governance_settings.max_context_tokens decide.
    context_window: int | None = None
    # "plan" exposes ExitPlanMode and gates writes until approval.
    permission_mode: str = "default"
    # Context governance, assembled by core.context_governance so the wire
    # contract has one producer. Field names mirror ``governance_settings`` in
    # ``src/protocol/frames.ts``; a rename on either side has to move in
    # lockstep or the Cell silently falls back to its own defaults.
    governance_settings: dict[str, Any] = field(default_factory=dict)
    run_id: str = ""
    sandbox: dict[str, Any] = field(default_factory=dict)
    results_dir: str = ""
    session_checkpoint: dict[str, Any] | None = None
    plan_approved: bool = False
    turn_offset: int = 0
    allow_questions: bool = True
    interactive: bool = True
    resume_operation: dict[str, Any] | None = None
    approved_tools: list[str] = field(default_factory=list)
    sandbox_tools: list[str] = field(default_factory=list)
    mcp_tool_selection: dict[str, list[str]] = field(default_factory=dict)
    delegation: dict[str, Any] | None = None

    def to_init_payload(self) -> dict[str, Any]:
        """Serialize for the ``cell.init`` frame.

        Provider credentials are deliberately absent: they travel through the
        child's environment instead, so they never appear on stdio, in a log
        line, or in any persisted record.
        """
        prompt_val = self.prompt
        history_val = list(self.history)
        if not prompt_val and self.messages:
            prompt_val = str(self.messages[-1].get("content") or "").strip()
            if not history_val:
                history_val = self.messages[:-1]

        return {
            "run_id": self.run_id or self.task_id,
            "task_id": self.task_id,
            "topic_id": self.topic_id,
            "system_prompt": self.system_prompt,
            "messages": self.messages,
            "history": history_val,
            "prompt": prompt_val,
            "model": {
                "provider_id": self.provider_id,
                "api_format": self.api_format,
                "model_id": self.model,
                **({"max_output_tokens": self.max_output_tokens} if self.max_output_tokens else {}),
                **({"context_window": self.context_window} if self.context_window else {}),
            },
            "workspace": {"project_cwd": str(self.project_cwd)},
            "sandbox": self.sandbox,
            "results_dir": self.results_dir,
            "session_checkpoint": self.session_checkpoint,
            "plan_approved": self.plan_approved,
            "turn_offset": self.turn_offset,
            "allow_questions": self.allow_questions,
            "interactive": self.interactive,
            "resume_operation": self.resume_operation,
            "sandbox_tools": self.sandbox_tools,
            "mcp_tool_selection": self.mcp_tool_selection,
            "skills": self.skills,
            "mcp_servers": self.mcp_servers,
            "runtime_env": self.runtime_env,
            "limits": {
                "total_timeout_seconds": self.total_timeout_seconds,
                "idle_timeout_seconds": self.idle_timeout_seconds,
                "max_turns": self.max_turns,
                "max_tool_calls": self.max_tool_calls,
                "bash_timeout_seconds": self.bash_timeout_seconds,
            },
            "governance_settings": dict(self.governance_settings),
            "permission_mode": self.permission_mode,
            "approved_tools": list(self.approved_tools),
            **({"delegation": dict(self.delegation)} if self.delegation else {}),
        }


def resolve_cell_command(cfg: Any = None) -> list[str]:
    """Locate the Node binary and the built Cell entrypoint.

    Raises :class:`PiRuntimeUnavailable` with an actionable message rather than
    letting a spawn failure surface as an opaque OSError, mirroring how the SDK
    path reports ``sdk_not_installed``.
    """
    cfg = cfg if cfg is not None else get_settings()
    node_bin = str(getattr(cfg, "dataagent_node_bin", "") or "").strip()
    node_bin = node_bin or shutil.which("node") or ""
    if not node_bin:
        raise PiRuntimeUnavailable("找不到 Node 运行时：请设置 DATAAGENT_NODE_BIN 或将 node 加入 PATH")

    pi_dir = str(getattr(cfg, "dataagent_runtime_pi_dir", "") or "").strip()
    if pi_dir:
        root = Path(pi_dir)
    else:
        # dataagent-backend/core/pi_runtime.py -> dataagent-runtime-pi
        root = Path(__file__).resolve().parents[2] / "dataagent-runtime-pi"

    entrypoint = root / "dist" / "src" / "main.js"
    if not entrypoint.exists():
        raise PiRuntimeUnavailable(
            f"Pi Cell 入口不存在：{entrypoint}（请先在 {root} 执行 npm ci && npm run build）"
        )
    return [node_bin, str(entrypoint)]


def resolve_mcp_probe_command(cfg: Any = None) -> list[str]:
    """Locate the MCP probe built alongside the Pi Cell."""
    cell_command = resolve_cell_command(cfg)
    entrypoint = Path(cell_command[1]).parent / "mcp" / "probe-cli.js"
    if not entrypoint.exists():
        raise PiRuntimeUnavailable(
            f"MCP 检测入口不存在：{entrypoint}（请重新构建 dataagent-runtime-pi）"
        )
    return [cell_command[0], str(entrypoint)]


def _frame(frame_type: str, payload: dict[str, Any] | None = None) -> str:
    return json.dumps(
        {"protocol_version": PROTOCOL_VERSION, "type": frame_type, "payload": payload or {}},
        separators=(",", ":"),
        ensure_ascii=False,
    )


class _CellChannel:
    """stdio framing for one Cell child process."""

    def __init__(self, process: asyncio.subprocess.Process, task_id: str) -> None:
        self._process = process
        self._task_id = task_id

    async def send(self, frame_type: str, payload: dict[str, Any] | None = None) -> None:
        stdin = self._process.stdin
        if stdin is None or stdin.is_closing():
            return
        try:
            stdin.write((_frame(frame_type, payload) + "\n").encode("utf-8"))
            await stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            # The child is gone; the stdout reader will surface the loss.
            logger.warning("pi_cell.stdin_closed task_id=%s frame=%s", self._task_id, frame_type)

    async def read_frame(self) -> Optional[dict[str, Any]]:
        """Next protocol frame, or ``None`` at end of stream.

        A blank line is skipped rather than treated as EOF, and a line that is
        not valid JSON is logged and skipped rather than tearing the channel
        down: the child is still alive and its next line may well be fine.
        Losing the channel on one stray line would strand a healthy run.
        """
        stdout = self._process.stdout
        if stdout is None:
            return None
        while True:
            raw = await stdout.readline()
            if not raw:
                return None
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("pi_cell.non_json_line task_id=%s line=%.200s", self._task_id, line)
                continue
            if not isinstance(parsed, dict):
                logger.warning("pi_cell.non_object_frame task_id=%s line=%.200s", self._task_id, line)
                continue
            return parsed


# Node prints this when the V8 heap is exhausted, then ~45 native stack lines and
# aborts (SIGABRT, exit -6), so the marker must be caught as it streams past.
_HEAP_OOM_MARKER = "heap out of memory"
# Codes raised in this module; anything else is reported as PI_EXECUTION_ERROR
# with the original text as the message.
_KNOWN_ERROR_CODES = frozenset({
    "CELL_LOSS", "PI_RUN_TIMEOUT", "PI_RUN_IDLE_TIMEOUT", "PI_PROTOCOL_VERSION_MISMATCH",
    "PI_PROTOCOL_ERROR", "PI_SETTLED_WITHOUT_TERMINAL_EVENT",
})
_ERROR_MESSAGES = {
    "PI_RUN_TIMEOUT": "单轮执行超时",
    "PI_RUN_IDLE_TIMEOUT": "单轮等待超时",
}
# Shown to users for any internal failure without a message of its own; the
# code and the original text stay in error_code and detail for administrators.
_SERVICE_ERROR_MESSAGE = "后台服务异常，请联系管理员"
_STDERR_TAIL_LINES = 20


@dataclass
class _StderrDiagnostics:
    heap_oom: bool = False
    tail: deque[str] = field(default_factory=lambda: deque(maxlen=_STDERR_TAIL_LINES))


async def _drain_stderr(
    process: asyncio.subprocess.Process, task_id: str, diagnostics: _StderrDiagnostics | None = None
) -> None:
    """Mirror the child's stderr into runtime.log; never touches the protocol."""
    stderr = process.stderr
    if stderr is None:
        return
    try:
        while True:
            raw = await stderr.readline()
            if not raw:
                return
            line = raw.decode("utf-8", errors="replace").rstrip()
            if diagnostics is not None:
                diagnostics.tail.append(line)
                if _HEAP_OOM_MARKER in line.lower():
                    diagnostics.heap_oom = True
            log_runtime_line(line, task_id=task_id)
    except Exception:
        logger.debug("pi_cell.stderr_reader_stopped task_id=%s", task_id, exc_info=True)


def _cell_loss_message(returncode: int | None, diagnostics: _StderrDiagnostics) -> str:
    if diagnostics.heap_oom:
        return "后台服务内存不足：本次处理的数据量过大，请缩小范围后重试；持续出现请联系管理员"
    if returncode in (-9, 137):
        # SIGKILL is usually the kernel OOM killer, but an operator can send it too.
        return "后台服务被系统终止，可能是内存超出上限，请稍后重试；持续出现请联系管理员"
    return "后台服务异常中断，请稍后重试；持续出现请联系管理员"


def _cell_loss_detail(returncode: int | None, diagnostics: _StderrDiagnostics) -> str:
    return "\n".join([f"CELL_LOSS exit={returncode}", *diagnostics.tail])


async def _terminate(process: asyncio.subprocess.Process, task_id: str) -> None:
    """Ensure the child is gone.

    Always called, including on the success path: a Cell that has settled its
    run but not exited would otherwise linger as an orphan holding the
    workspace open.
    """
    if process.returncode is not None:
        return
    try:
        process.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), timeout=CANCEL_GRACE_SECONDS)
    except asyncio.TimeoutError:
        logger.warning("pi_cell.kill_after_grace task_id=%s", task_id)
        try:
            process.kill()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(process.wait(), timeout=CANCEL_GRACE_SECONDS)
        except asyncio.TimeoutError:
            logger.error("pi_cell.kill_timeout task_id=%s", task_id)


@dataclass
class PiRunOutcome:
    """Engine-level result, translated to TaskExecutionResult by the caller."""

    terminal_status: str  # "success" | "failed" | "cancelled" | "parked"
    answer: str = ""
    last_turn_answer: str = ""
    error_code: str = ""
    error_message: str = ""
    usage: dict[str, Any] | None = None
    last_sequence: int = 0


def _last_turn_text(answer_parts: list[tuple[str, str]]) -> str:
    """Return text from the last non-empty turn only, excluding earlier turns."""
    last_turn_id = None
    for turn_id, text in reversed(answer_parts):
        if text.strip():
            last_turn_id = turn_id
            break
    if last_turn_id is None:
        return ""
    return "".join(text for turn_id, text in answer_parts if turn_id == last_turn_id)


def _stdio_frame_limit() -> int:
    """Bytes a single NDJSON frame may occupy on the way back from the Cell.

    One frame must fit in the reader's buffer or readline() raises "Separator is
    not found, and chunk exceed the limit" and takes the whole run with it —
    every completed turn lost, and nothing in the failed message to say why. The
    Cell may send a UI copy of a tool result up to STRUCTURED_OUTPUT_MAX_BYTES
    (512 KiB) in one frame, so asyncio's 64 KiB default is far too small.

    Uses agent_max_buffer_size_bytes (10 MiB by default), which also covers
    the bounded 8 MiB session snapshot and protocol envelope.
    """
    configured = int(getattr(get_settings(), "agent_max_buffer_size_bytes", 0) or 0)
    return max(1024 * 1024, configured)


# Keys that describe the latest model call rather than a running total.
_LATEST_USAGE_KEYS = frozenset({"context_tokens"})


def context_tokens(usage: dict[str, Any] | None) -> int | None:
    """Tokens one model call sent as context: fresh input plus cached prompt."""
    if not isinstance(usage, dict):
        return None
    parts = [usage.get(key) for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
    numbers = [value for value in parts if isinstance(value, (int, float)) and not isinstance(value, bool)]
    return int(sum(numbers)) if numbers else None


def accumulate_usage(previous: dict[str, Any] | None, current: dict[str, Any] | None) -> dict[str, Any]:
    total = dict(previous or {})
    for key, value in (current or {}).items():
        if key in _LATEST_USAGE_KEYS:
            total[key] = value
        elif isinstance(value, dict):
            total[key] = accumulate_usage(total.get(key), value)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            total[key] = (total.get(key) or 0) + value
        else:
            total[key] = value
    return total


async def execute_pi_run(
    ctx: PiRunContext, *, writer: Any,
    cancel_reason: Callable[[], Awaitable[Any]] | None = None,
    cell_command: list[str] | None = None,
    child_env: dict[str, str] | None = None,
    segment_handler: Callable[..., Awaitable[None]] | None = None,
    operation_handler: Callable[..., Awaitable[None]] | None = None,
    lease_handler: Any = None,
) -> PiRunOutcome:
    command = cell_command or resolve_cell_command()
    env = dict(child_env) if child_env is not None else dict(os.environ)
    env.update(ctx.provider_env)
    env.setdefault("NODE_ENV", "production")
    # Pi writes large MCP previews to os.tmpdir(). Reclaim them even if the Cell is killed.
    with tempfile.TemporaryDirectory(prefix="oda-pi-") as scratch:
        env["TMPDIR"] = scratch
        process = await asyncio.create_subprocess_exec(*command, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            cwd=str(ctx.project_cwd), env=env, limit=_stdio_frame_limit())
        return await _drive_cell(ctx, process, writer, cancel_reason, segment_handler, operation_handler, lease_handler)


async def _drive_cell(ctx: PiRunContext, process: asyncio.subprocess.Process, writer: Any,
                      cancel_reason: Callable[[], Awaitable[Any]] | None,
                      segment_handler: Callable[..., Awaitable[None]] | None,
                      operation_handler: Callable[..., Awaitable[None]] | None,
                      lease_handler: Any = None) -> PiRunOutcome:
    channel = _CellChannel(process, ctx.task_id)
    stderr_diagnostics = _StderrDiagnostics()
    stderr_task = asyncio.create_task(_drain_stderr(process, ctx.task_id, stderr_diagnostics))
    started = time.monotonic()
    last_activity = started
    stop_reason = None
    stop_deadline = None
    next_cancel_check = started
    next_lease_renew = started + LEASE_RENEW_INTERVAL_SECONDS
    snapshot = None
    highest_sequence = 0
    # (turn_id, text) so a retried model call can take back its partial text.
    answer_parts: list[tuple[str, str]] = []
    usage = None
    cell_settled = False
    try:
        await channel.send("cell.init", ctx.to_init_payload())
        while True:
            now = time.monotonic()
            # Poll on the interval, not per frame: a streaming reply sends many
            # frames per second and each check may reach Redis or MySQL.
            if stop_deadline is None:
                if cancel_reason and now >= next_cancel_check:
                    next_cancel_check = now + CANCEL_POLL_INTERVAL_SECONDS
                    reason = await cancel_reason()
                    if reason:
                        stop_reason = str(reason)
                if not stop_reason:
                    if now - started >= ctx.total_timeout_seconds:
                        stop_reason = "PI_RUN_TIMEOUT"
                    elif ctx.idle_timeout_seconds > 0 and now - last_activity >= ctx.idle_timeout_seconds:
                        stop_reason = "PI_RUN_IDLE_TIMEOUT"
                if stop_reason:
                    stop_deadline = now + CANCEL_GRACE_SECONDS
                    await channel.send("run.cancel", {"reason": stop_reason})
            elif now >= stop_deadline:
                raise TimeoutError("PI_CANCEL_GRACE_EXPIRED")
            if lease_handler is not None and now >= next_lease_renew:
                next_lease_renew = now + LEASE_RENEW_INTERVAL_SECONDS
                await lease_handler.renew()
            try:
                frame = await asyncio.wait_for(channel.read_frame(), timeout=CANCEL_POLL_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                # EOF alone is not enough: a killed Cell's orphaned `docker exec`
                # can inherit its stdout and hold the stream open until the
                # sandboxed command ends. A quiet stream from an exited Cell is loss.
                if process.returncode is not None:
                    raise RuntimeError("CELL_LOSS")
                continue
            if frame is None:
                raise RuntimeError("CELL_LOSS")
            if frame.get("protocol_version") != PROTOCOL_VERSION:
                raise RuntimeError("PI_PROTOCOL_VERSION_MISMATCH")
            last_activity = time.monotonic()
            ftype = frame.get("type")
            payload = frame.get("payload") or {}
            event_type = payload.get("type") if ftype == "run.event" else None
            if ftype == "run.parked" or event_type in TERMINAL_EVENT_TYPES:
                cell_settled = True  # Sent only after Cell.run finally has closed the sandbox.
                timed_out = stop_reason in _RUN_TIMEOUT_CODES
                parked = ftype == "run.parked" and not timed_out
                completed = event_type == "run.completed" and not timed_out
                if (parked or completed) and (snapshot is None or segment_handler is None):
                    state = "Parked" if parked else "Completed"
                    raise ValueError(f"{state} segment has no persistent snapshot")
                if snapshot is not None and segment_handler is not None:
                    elapsed = time.monotonic() - started
                    if event_type == "run.cancelled" and not timed_out:
                        if stop_reason != "runner_stop":
                            await segment_handler(snapshot, None, elapsed, usage, allow_cancel_requested=True)
                    elif timed_out or parked or event_type in {"run.completed", "run.failed"}:
                        request = payload.get("interaction") if parked else None
                        await segment_handler(snapshot, request, elapsed, usage)
                if timed_out:
                    # A timeout uses the Cell's abort path, but the task still failed.
                    raise TimeoutError(stop_reason)
                if parked:
                    return PiRunOutcome(terminal_status="parked", answer="".join(text for _, text in answer_parts),
                        last_turn_answer=_last_turn_text(answer_parts), usage=usage, last_sequence=highest_sequence)

            if ftype == "session.entries":
                if snapshot is not None:
                    raise ValueError("Duplicate session snapshot")
                snapshot = payload
            elif ftype == "operation.result":
                if operation_handler is None:
                    raise ValueError("Operation persistence unavailable")
                await operation_handler(payload)
                await channel.send("operation.saved", {"request_id": payload["request_id"]})
            elif ftype == "sandbox.lease.request":
                req_id = str(payload.get("request_id") or "")
                if lease_handler is None:
                    resp = {"request_id": req_id, "ok": False, "error_code": "SANDBOX_LEASE_UNAVAILABLE", "error": "Sandbox lease handler unavailable"}
                else:
                    remaining = max(0.0, ctx.total_timeout_seconds - (time.monotonic() - started))
                    resp = await lease_handler.request(payload, remaining_seconds=remaining, cancel_reason=cancel_reason)
                await channel.send("sandbox.lease.granted", resp)
            elif ftype == "sandbox.lease.confirm":
                req_id = str(payload.get("request_id") or "")
                if lease_handler is None:
                    resp = {"request_id": req_id, "ok": False, "error_code": "SANDBOX_LEASE_UNAVAILABLE", "error": "Sandbox lease handler unavailable"}
                else:
                    resp = await lease_handler.confirm(payload)
                await channel.send("sandbox.lease.confirmed", resp)
            elif ftype == "run.event":
                event_data = payload.get("payload") or {}
                highest_sequence = max(highest_sequence, int(payload.get("sequence") or 0))
                writer.ingest(payload)
                if event_type == "content.delta" and event_data.get("kind") != "reasoning":
                    answer_parts.append((str(event_data.get("turn_id") or ""), str(event_data.get("delta") or "")))
                elif event_type == "run.retrying" and event_data.get("discard_turn_id"):
                    discard = str(event_data["discard_turn_id"])
                    answer_parts = [part for part in answer_parts if part[0] != discard]
                elif event_type == "usage.updated":
                    call_usage = event_data.get("usage")
                    usage = accumulate_usage(usage, call_usage)
                    latest_context = context_tokens(call_usage)
                    if latest_context is not None:
                        usage["context_tokens"] = latest_context
                elif event_type in TERMINAL_EVENT_TYPES:
                    return _outcome_from_terminal_event(
                        event_type,
                        event_data,
                        "".join(text for _, text in answer_parts),
                        usage,
                        highest_sequence,
                        last_turn_answer=_last_turn_text(answer_parts),
                    )
            elif ftype == "protocol.error":
                raise RuntimeError(str(payload.get("error") or "PI_PROTOCOL_ERROR"))
            elif ftype == "run.settled":
                raise RuntimeError("PI_SETTLED_WITHOUT_TERMINAL_EVENT")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        # A cancel that lands between polls makes the segment commit refuse
        # ("no longer running"); that is still the user's cancel, not a failure.
        if stop_reason is None and cancel_reason:
            reason = await cancel_reason()
            stop_reason = str(reason) if reason else None
        raw_exc = str(exc)
        detail = ""
        cancelled = bool(stop_reason and stop_reason not in _RUN_TIMEOUT_CODES)
        if cancelled:
            code = "task_cancelled"
            message = "任务已取消"
        elif stop_reason in _RUN_TIMEOUT_CODES:
            code = detail = stop_reason
            message = _ERROR_MESSAGES[code]
            if raw_exc != code:
                detail = f"{code}: {raw_exc}"
        elif raw_exc == "CELL_LOSS":
            code = "CELL_LOSS"
            # Wait briefly for the exit status and the last stderr lines; a
            # grandchild may hold stderr open, so never wait unbounded.
            for pending in (process.wait(), asyncio.shield(stderr_task)):
                try:
                    await asyncio.wait_for(pending, timeout=1)
                except Exception:
                    pass
            message = _cell_loss_message(process.returncode, stderr_diagnostics)
            detail = _cell_loss_detail(process.returncode, stderr_diagnostics)
        elif raw_exc in _KNOWN_ERROR_CODES:
            code = raw_exc
            message = _ERROR_MESSAGES.get(raw_exc, _SERVICE_ERROR_MESSAGE)
            detail = raw_exc
        else:
            code = "PI_EXECUTION_ERROR"
            message = _SERVICE_ERROR_MESSAGE
            detail = raw_exc
        if code != "task_cancelled":
            logger.warning("pi_cell.failed task_id=%s code=%s detail=%s", ctx.task_id, code, detail)
        run_id = ctx.run_id or ctx.task_id
        writer.ingest({"event_id": f"ev-{run_id}-terminal", "run_id":run_id,
            "task_id":ctx.task_id,"task_attempt_id":run_id,"sequence":highest_sequence+1,
            "type":"run.cancelled" if cancelled else "run.failed",
            "payload":{"error_code":code,"message":message,"detail":detail}})
        return PiRunOutcome(terminal_status="cancelled" if cancelled else "failed",
            answer="".join(text for _, text in answer_parts), error_code=code, error_message=message, usage=usage,last_sequence=highest_sequence)
    finally:
        # Exits that skip the terminal event (outer cancellation) still keep the unfinished text.
        writer.flush_open_blocks()
        await _terminate(process,ctx.task_id)
        stderr_task.cancel()
        try:
            await stderr_task
        except (asyncio.CancelledError,Exception):
            pass
        if lease_handler is not None:
            await lease_handler.release(cell_settled=cell_settled)


def _outcome_from_terminal_event(
    event_type: str,
    payload: dict[str, Any],
    answer: str,
    usage: dict[str, Any] | None,
    last_sequence: int,
    *,
    last_turn_answer: str = "",
) -> PiRunOutcome:
    if event_type == "run.completed":
        resolved_answer = str(payload.get("answer") or answer)
        return PiRunOutcome(
            terminal_status="success",
            answer=resolved_answer,
            last_turn_answer=str(payload.get("answer") or last_turn_answer or resolved_answer),
            usage=usage,
            last_sequence=last_sequence,
        )
    if event_type == "run.cancelled":
        return PiRunOutcome(
            terminal_status="cancelled",
            answer=answer,
            last_turn_answer=last_turn_answer,
            usage=usage,
            last_sequence=last_sequence,
        )
    return PiRunOutcome(
        terminal_status="failed",
        answer=answer,
        last_turn_answer=last_turn_answer,
        error_code=str(payload.get("error_code") or "PI_EXECUTION_ERROR"),
        error_message=str(payload.get("message") or "Pi 运行时执行失败"),
        usage=usage,
        last_sequence=last_sequence,
    )
