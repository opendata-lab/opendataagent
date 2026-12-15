"""Reusable real-model release smoke script.

Calls a paid model provider — run only with the user's explicit approval for this run.

Starts `dataagent-backend` from this repo against a throwaway MySQL schema (refuses
`dataagent`), throwaway Redis, and a built sandbox image, creates a throwaway admin,
and runs five real-model scenarios:
  1. Liveness ("你好，请直接回复 smoke-ok。")
  2. Sandbox + chart-visualization skill on sample monthly sales
  3. MCP tool selection before/after unchecking `smoke_write_rejected` using
     `tests/fixtures/runtime_smoke_mcp.py`, plus fixture log/state verification
  4. MCP on-demand (deferred) loading via `tool_search` against a `deferred: true`
     MCP server pointing at the same fixture
  5. MCP write approval (`waiting_permission` -> `allow`) and write-state verification

Topics are kept by default so evidence can be inspected; pass `--cleanup` to delete
the created topics, agents, and MCP server registrations on exit.

Usage:
    MYSQL_PASSWORD=... \\
    DATAAGENT_SMOKE_SCHEMA=dataagent_rel_smoke \\
    REDIS_PORT=6398 \\
    DATAAGENT_SANDBOX_IMAGE=oda-sandbox:latest \\
    DATAAGENT_SMOKE_PROVIDER_ID=<provider_id> \\
    DATAAGENT_SMOKE_MODEL=<model> \\
    python tests/real_model_smoke.py [--port 8905] [--log-dir /tmp/smoke] [--cleanup]
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Iterable, Mapping, Sequence
import uuid

import httpx


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "dataagent-backend"
API = "/api/v1/nl2sql"
AGENTS = "/api/v1/dataagent"

MAX_SDK_EVENTS_LIMIT = 500
FORBIDDEN_SCHEMAS = frozenset({"dataagent"})
TERMINAL_TASK_STATUSES = frozenset({"finished", "error", "suspended", "failed", "cancelled"})
TERMINAL_SSE_EVENTS = frozenset({"run.completed", "run.failed", "run.cancelled", "run.suspended"})

LIVENESS_PROMPT = "你好，请直接回复 smoke-ok。"
SANDBOX_CHART_PROMPT = (
    "请在沙箱里用 Python 计算 2026 年 1 到 6 月的示例销量："
    "1月120，2月135，3月150，4月160，5月170，6月190，"
    "算出环比增长率，并用图表技能画一张月度销量柱状图，最后用一句话总结趋势。"
)
MCP_LIST_PROMPT = "请原样列出你当前可以调用的全部 MCP 工具名称（每行一个，只列工具名）。不要调用任何工具。"
MCP_READ_PROMPT = "请调用只读的那个 MCP 工具（查询类），告诉我返回结果里的 total 是多少。不要调用写入类工具。"
MCP_DEFERRED_PROMPT = (
    "请先使用工具搜索找到按需加载的只读 MCP 工具 smoke_read_large 并调用它，"
    "告诉我返回结果里的 total 是多少。不要调用写入类工具。"
)
MCP_WRITE_APPROVED_PROMPT = (
    '请调用一次 MCP 写入工具 smoke_write_record（参数 value="smoke-approved-write"，不要传 hold=true），'
    "执行成功后回复「写入成功」及返回结果。"
)

MCP_ALL_TOOLS = ("smoke_read_large", "smoke_write_record", "smoke_write_rejected")
MCP_SELECTED_TOOLS = ("smoke_read_large", "smoke_write_record")
MCP_UNSELECTED_TOOL = "smoke_write_rejected"
MCP_FIXTURE_URL = "http://127.0.0.1:8920/mcp"


@dataclass(frozen=True)
class SmokeConfig:
    port: int
    schema: str
    mysql_host: str
    mysql_port: int
    mysql_user: str
    mysql_password: str
    redis_host: str
    redis_port: int
    sandbox_image: str
    provider_id: str
    model: str
    log_dir: Path | None = None
    node_bin: str = ""
    cleanup: bool = False


@dataclass
class ToolCall:
    tool_call_id: str
    tool_name: str
    tool_title: str = ""
    input: Any = None
    output: Any = None
    output_meta: Any = None
    completed: bool = False
    is_error: bool = False
    awaiting_approval: bool = False
    not_executed: bool = False


@dataclass
class RunResult:
    label: str
    topic_id: str
    task_id: str
    statuses: list[str]
    final_status: str
    terminal_sse: str | None
    answer: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    detail: str = ""


def _parse_port(raw: str | None, name: str) -> int:
    text = str(raw or "").strip()
    if not text:
        raise ValueError(f"Missing required {name}.")
    try:
        port = int(text)
    except ValueError as exc:
        raise ValueError(f"Invalid {name}: {raw!r} (expected integer port).") from exc
    if not (1 <= port <= 65535):
        raise ValueError(f"Invalid {name}: {port} (must be between 1 and 65535).")
    return port


def parse_args(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> SmokeConfig:
    environ = os.environ if env is None else env
    default_node = (
        environ.get("DATAAGENT_NODE_BIN")
        or shutil.which("node")
        or str(Path.home() / ".nvm/versions/node/v22.22.0/bin/node")
    )
    parser = argparse.ArgumentParser(
        description="Run the real-model release smoke against a throwaway schema and Redis."
    )
    parser.add_argument("--port", default=environ.get("DATAAGENT_SMOKE_PORT", "8905"))
    parser.add_argument(
        "--schema",
        default=environ.get("DATAAGENT_SMOKE_SCHEMA") or environ.get("SESSION_MYSQL_DATABASE") or "",
        help="Throwaway MySQL schema name (must not be 'dataagent').",
    )
    parser.add_argument("--mysql-host", default=environ.get("MYSQL_HOST", "127.0.0.1"))
    parser.add_argument("--mysql-port", default=environ.get("MYSQL_PORT", "3326"))
    parser.add_argument("--mysql-user", default=environ.get("MYSQL_USER", "dataagent"))
    parser.add_argument("--mysql-password", default=environ.get("MYSQL_PASSWORD", ""))
    parser.add_argument("--redis-host", default=environ.get("REDIS_HOST", "127.0.0.1"))
    parser.add_argument("--redis-port", default=environ.get("REDIS_PORT", ""))
    parser.add_argument("--sandbox-image", default=environ.get("DATAAGENT_SANDBOX_IMAGE", ""))
    parser.add_argument("--provider-id", default=environ.get("DATAAGENT_SMOKE_PROVIDER_ID", ""))
    parser.add_argument("--model", default=environ.get("DATAAGENT_SMOKE_MODEL", ""))
    parser.add_argument("--log-dir", default=environ.get("SMOKE_LOG_DIR", ""))
    parser.add_argument("--node-bin", default=default_node)
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Delete created topics, throwaway agent, and MCP server registration on exit.",
    )
    ns = parser.parse_args(list(argv) if argv is not None else None)

    schema = str(ns.schema or "").strip()
    if not schema:
        raise ValueError("Missing required MySQL schema (--schema or DATAAGENT_SMOKE_SCHEMA).")
    if schema.lower() in FORBIDDEN_SCHEMAS:
        raise ValueError(
            f"Refusing to run against shared schema {schema!r}; "
            "use a throwaway schema via --schema or DATAAGENT_SMOKE_SCHEMA."
        )

    mysql_password = str(ns.mysql_password or "")
    if not mysql_password:
        raise ValueError("Missing required MySQL password (--mysql-password or MYSQL_PASSWORD).")

    sandbox_image = str(ns.sandbox_image or "").strip()
    if not sandbox_image:
        raise ValueError("Missing required sandbox image (--sandbox-image or DATAAGENT_SANDBOX_IMAGE).")

    provider_id = str(ns.provider_id or "").strip()
    if not provider_id:
        raise ValueError("Missing required provider_id (--provider-id or DATAAGENT_SMOKE_PROVIDER_ID).")

    model = str(ns.model or "").strip()
    if not model:
        raise ValueError("Missing required model (--model or DATAAGENT_SMOKE_MODEL).")

    port = _parse_port(ns.port, "backend port (--port / DATAAGENT_SMOKE_PORT)")
    mysql_port = _parse_port(ns.mysql_port, "MySQL port (--mysql-port / MYSQL_PORT)")
    redis_port = _parse_port(ns.redis_port, "Redis port (--redis-port / REDIS_PORT)")

    log_dir = Path(ns.log_dir) if str(ns.log_dir or "").strip() else None
    return SmokeConfig(
        port=port,
        schema=schema,
        mysql_host=str(ns.mysql_host or "127.0.0.1").strip(),
        mysql_port=mysql_port,
        mysql_user=str(ns.mysql_user or "dataagent").strip(),
        mysql_password=mysql_password,
        redis_host=str(ns.redis_host or "127.0.0.1").strip(),
        redis_port=redis_port,
        sandbox_image=sandbox_image,
        provider_id=provider_id,
        model=model,
        log_dir=log_dir,
        node_bin=str(ns.node_bin or "").strip(),
        cleanup=bool(ns.cleanup),
    )


def fetch_all_sdk_records(
    fetch_page: Callable[[str, int, int], Mapping[str, Any]],
    task_id: str,
    *,
    page_limit: int = MAX_SDK_EVENTS_LIMIT,
) -> list[dict[str, Any]]:
    """Page through GET /tasks/{task_id}/sdk-events with limit <= 500."""
    limit = max(1, min(MAX_SDK_EVENTS_LIMIT, int(page_limit)))
    after_id = 0
    all_records: list[dict[str, Any]] = []
    while True:
        page = fetch_page(task_id, after_id, limit)
        batch = list(page.get("records") or [])
        all_records.extend(batch)
        if not page.get("has_more"):
            break
        raw_next = page.get("next_after_id")
        if raw_next is None:
            if not batch:
                break
            raw_next = batch[-1].get("seq_id") or 0
        next_after_id = int(raw_next)
        if next_after_id <= after_id:
            break
        after_id = next_after_id
    return all_records


def extract_tool_calls(records: Sequence[Mapping[str, Any]]) -> list[ToolCall]:
    """Extract Pi tool calls from persisted `da_agent_sdk_record` rows.

    PiEventWriter persists neutral AgentEvents with `record_type='agent_event'`
    (legacy rows may use `'pi_event'`) and `event_type` in
    `{'tool.started', 'tool.completed', 'tool.denied'}`.
    """
    ordered: list[ToolCall] = []
    by_call_id: dict[str, ToolCall] = {}

    for record in records:
        if not isinstance(record, Mapping):
            continue
        record_type = str(record.get("record_type") or "")
        if record_type not in ("agent_event", "pi_event"):
            continue
        event_type = str(record.get("event_type") or "")
        if event_type not in ("tool.started", "tool.completed", "tool.denied"):
            continue
        raw_data = record.get("data")
        data = raw_data if isinstance(raw_data, Mapping) else {}
        tool_call_id = str(data.get("tool_call_id") or "")
        tool_name = str(data.get("tool_name") or "")
        tool_title = str(data.get("tool_title") or "")

        existing = by_call_id.get(tool_call_id) if tool_call_id else None
        if event_type == "tool.started":
            if existing is None:
                call = ToolCall(
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    tool_title=tool_title,
                    input=data.get("input"),
                )
                ordered.append(call)
                if tool_call_id:
                    by_call_id[tool_call_id] = call
            else:
                if tool_name:
                    existing.tool_name = tool_name
                if tool_title:
                    existing.tool_title = tool_title
                if "input" in data:
                    existing.input = data.get("input")
                existing.completed = False
                existing.is_error = False
                existing.awaiting_approval = False
                existing.not_executed = False
        elif event_type == "tool.completed":
            if existing is None:
                existing = ToolCall(
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    tool_title=tool_title,
                )
                ordered.append(existing)
                if tool_call_id:
                    by_call_id[tool_call_id] = existing
            elif tool_name and not existing.tool_name:
                existing.tool_name = tool_name

            awaiting = bool(data.get("awaiting_approval"))
            not_executed = bool(data.get("not_executed"))
            existing.awaiting_approval = awaiting
            existing.not_executed = not_executed
            existing.completed = not awaiting and not not_executed
            existing.is_error = bool(data.get("is_error"))
            existing.output = data.get("output")
            existing.output_meta = data.get("output_meta")
        elif event_type == "tool.denied":
            if existing is None:
                existing = ToolCall(
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    tool_title=tool_title,
                )
                ordered.append(existing)
                if tool_call_id:
                    by_call_id[tool_call_id] = existing
            elif tool_name and not existing.tool_name:
                existing.tool_name = tool_name
            existing.awaiting_approval = False
            existing.not_executed = True
            existing.completed = False
            existing.is_error = True
            existing.output = data.get("reason")

    return ordered


def extract_terminal_sse_event(sse_lines: Iterable[str]) -> str | None:
    """Return the last terminal `run.*` event_type from SSE `data:` lines."""
    terminal: str | None = None
    for line in sse_lines:
        if not line.startswith("data: "):
            continue
        raw = line[6:].strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        event_type = str(payload.get("event_type") or "")
        if event_type in TERMINAL_SSE_EVENTS:
            terminal = event_type
    return terminal


def extract_latest_permission_request(records: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """Return the latest `permission_request` record payload, or None."""
    for record in reversed(records):
        if not isinstance(record, Mapping):
            continue
        if record.get("record_type") == "permission_request":
            data = record.get("data")
            if isinstance(data, Mapping):
                return dict(data)
    return None


def has_chart_spec(tool_calls: Sequence[ToolCall]) -> bool:
    """Return True if any completed, non-error tool call emitted a `chart_spec`."""
    for call in tool_calls:
        if not call.completed or call.is_error or call.output is None:
            continue
        serialized = (
            call.output
            if isinstance(call.output, str)
            else json.dumps(call.output, ensure_ascii=False)
        )
        if "chart_spec" in serialized:
            return True
    return False


def count_mcp_call_tool_requests(log_text: str) -> int:
    """Count `CallToolRequest` dispatches logged by `runtime_smoke_mcp.py`."""
    count = 0
    for line in log_text.splitlines():
        if "CallToolRequest" in line and "Registering handler" not in line:
            count += 1
    return count


def read_mcp_write_count(state_path: Path) -> int:
    """Read the number of recorded writes from the MCP fixture state file."""
    if not state_path.exists():
        return 0
    raw = state_path.read_text(encoding="utf-8").strip()
    if not raw:
        return 0
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid MCP write-state JSON at {state_path}: {exc}") from exc
    if not isinstance(parsed, list):
        raise ValueError(f"Expected JSON list in MCP write-state file {state_path}, got {type(parsed).__name__}")
    return len(parsed)


def _is_run_finished(run: RunResult) -> bool:
    return run.final_status == "finished" and run.terminal_sse == "run.completed"


def evaluate_liveness(run: RunResult) -> list[CheckResult]:
    return [
        CheckResult(
            name="liveness: task finished",
            passed=_is_run_finished(run),
            detail=f"status={run.final_status} terminal_sse={run.terminal_sse}",
        ),
        CheckResult(
            name="liveness: answer contains smoke-ok",
            passed="smoke-ok" in run.answer.lower(),
            detail=f"answer={run.answer[:120]!r}",
        ),
    ]


def evaluate_sandbox_chart(run: RunResult) -> list[CheckResult]:
    tool_names = [call.tool_name for call in run.tool_calls]
    called_bash = any(call.tool_name.lower() == "bash" and call.completed for call in run.tool_calls)
    chart_ok = has_chart_spec(run.tool_calls)
    return [
        CheckResult(
            name="sandbox+chart: task finished",
            passed=_is_run_finished(run),
            detail=f"status={run.final_status} terminal_sse={run.terminal_sse}",
        ),
        CheckResult(
            name="sandbox+chart: executed sandbox bash tool",
            passed=called_bash,
            detail=f"tools={tool_names}",
        ),
        CheckResult(
            name="sandbox+chart: chart skill produced chart_spec",
            passed=chart_ok,
            detail=f"tools={tool_names}",
        ),
        CheckResult(
            name="sandbox+chart: answer non-empty",
            passed=bool(run.answer.strip()),
            detail=f"chars={len(run.answer.strip())}",
        ),
    ]


def evaluate_mcp_selection(
    all_run: RunResult,
    selected_list_run: RunResult,
    selected_read_run: RunResult,
    *,
    mcp_call_count: int,
    mcp_write_count: int,
) -> list[CheckResult]:
    read_tool_names = [call.tool_name for call in selected_read_run.tool_calls]
    called_read = any(
        "smoke_read_large" in call.tool_name and call.completed and not call.is_error
        for call in selected_read_run.tool_calls
    )
    other_mcp_calls = [
        call.tool_name
        for call in selected_read_run.tool_calls
        if ("smoke_write" in call.tool_name or call.tool_name.startswith("mcp__"))
        and "smoke_read_large" not in call.tool_name
    ]
    return [
        CheckResult(
            name="mcp-all: task finished",
            passed=_is_run_finished(all_run),
            detail=f"status={all_run.final_status} terminal_sse={all_run.terminal_sse}",
        ),
        CheckResult(
            name="mcp-all: lists all 3 tools",
            passed=all(name in all_run.answer for name in MCP_ALL_TOOLS),
            detail=f"expected={list(MCP_ALL_TOOLS)}",
        ),
        CheckResult(
            name="mcp-selected-list: task finished",
            passed=_is_run_finished(selected_list_run),
            detail=f"status={selected_list_run.final_status} terminal_sse={selected_list_run.terminal_sse}",
        ),
        CheckResult(
            name="mcp-selected-list: lists the 2 selected tools",
            passed=all(name in selected_list_run.answer for name in MCP_SELECTED_TOOLS),
            detail=f"expected={list(MCP_SELECTED_TOOLS)}",
        ),
        CheckResult(
            name="mcp-selected-list: unselected tool absent",
            passed=MCP_UNSELECTED_TOOL not in selected_list_run.answer,
            detail=f"absent={MCP_UNSELECTED_TOOL}",
        ),
        CheckResult(
            name="mcp-selected-read: task finished",
            passed=_is_run_finished(selected_read_run),
            detail=f"status={selected_read_run.final_status} terminal_sse={selected_read_run.terminal_sse}",
        ),
        CheckResult(
            name="mcp-selected-read: called smoke_read_large",
            passed=called_read,
            detail=f"tools={read_tool_names}",
        ),
        CheckResult(
            name="mcp-selected-read: no other MCP tool called",
            passed=not other_mcp_calls,
            detail=f"other_mcp_calls={other_mcp_calls}",
        ),
        CheckResult(
            name="mcp-selected-read: answer contains 1000",
            passed="1000" in selected_read_run.answer,
            detail=f"answer={selected_read_run.answer[:160]!r}",
        ),
        CheckResult(
            name="mcp-fixture: CallToolRequest logged (>= 1)",
            passed=mcp_call_count >= 1,
            detail=f"CallToolRequest_count={mcp_call_count}",
        ),
        CheckResult(
            name="mcp-fixture: write-state file has 0 writes",
            passed=mcp_write_count == 0,
            detail=f"write_count={mcp_write_count}",
        ),
    ]


def _answer_reports_success(answer: str) -> bool:
    lower = answer.strip().lower()
    if not lower:
        return False
    if any(m in lower for m in ("未成功", "没有成功", "不成功", "失败", "拒绝", "failed", "denied")):
        return False
    return any(m in lower for m in ("成功", "success", "succeeded"))


def evaluate_mcp_deferred(run: RunResult, *, mcp_call_count: int) -> list[CheckResult]:
    tool_names = [call.tool_name for call in run.tool_calls]
    first_search = next(
        (i for i, c in enumerate(run.tool_calls) if c.tool_name == "tool_search" and c.completed and not c.is_error),
        None,
    )
    first_mcp = next(
        (i for i, c in enumerate(run.tool_calls) if "smoke_read_large" in c.tool_name or c.tool_name.startswith("mcp__")),
        None,
    )
    called_read = any(
        "smoke_read_large" in c.tool_name and c.completed and not c.is_error for c in run.tool_calls
    )
    return [
        CheckResult(
            name="mcp-deferred: task finished",
            passed=_is_run_finished(run),
            detail=f"status={run.final_status} terminal_sse={run.terminal_sse}",
        ),
        CheckResult(
            name="mcp-deferred: tool_search called before MCP tool",
            passed=first_search is not None and first_mcp is not None and first_search < first_mcp,
            detail=f"tools={tool_names}",
        ),
        CheckResult(
            name="mcp-deferred: called smoke_read_large",
            passed=called_read,
            detail=f"tools={tool_names}",
        ),
        CheckResult(
            name="mcp-deferred: CallToolRequest increased (>= 1)",
            passed=mcp_call_count >= 1,
            detail=f"CallToolRequest_delta={mcp_call_count}",
        ),
    ]


def evaluate_write_approved(run: RunResult, *, mcp_write_count: int) -> list[CheckResult]:
    tool_names = [call.tool_name for call in run.tool_calls]
    called_write = any(
        "smoke_write_record" in c.tool_name and c.completed and not c.is_error for c in run.tool_calls
    )
    return [
        CheckResult(
            name="mcp-write-approved: permission card appeared",
            passed="waiting_permission" in run.statuses,
            detail=f"statuses={run.statuses}",
        ),
        CheckResult(
            name="mcp-write-approved: task finished",
            passed=_is_run_finished(run),
            detail=f"status={run.final_status} terminal_sse={run.terminal_sse}",
        ),
        CheckResult(
            name="mcp-write-approved: called smoke_write_record",
            passed=called_write,
            detail=f"tools={tool_names}",
        ),
        CheckResult(
            name="mcp-write-approved: fixture write count == 1",
            passed=mcp_write_count == 1,
            detail=f"write_delta={mcp_write_count}",
        ),
        CheckResult(
            name="mcp-write-approved: answer reports success",
            passed=_answer_reports_success(run.answer),
            detail=f"answer={run.answer[:160]!r}",
        ),
    ]


def format_check_line(check: CheckResult) -> str:
    status = "PASS" if check.passed else "FAIL"
    return f"{status} {check.name} ({check.detail})" if check.detail else f"{status} {check.name}"


def format_final_result(checks: Sequence[CheckResult]) -> tuple[str, int]:
    all_passed = bool(checks) and all(check.passed for check in checks)
    return ("RESULT PASS", 0) if all_passed else ("RESULT FAIL", 1)


def _stop_process(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _wait_http(url: str, timeout_seconds: float = 60.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=1.0).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise TimeoutError(f"Service did not become reachable within {timeout_seconds}s: {url}")


def run_smoke(cfg: SmokeConfig) -> int:
    suffix = uuid.uuid4().hex[:10]
    log_dir = cfg.log_dir or Path(tempfile.mkdtemp(prefix="dataagent-real-smoke-", dir="/tmp"))
    log_dir.mkdir(parents=True, exist_ok=True)
    base_url = f"http://127.0.0.1:{cfg.port}"
    admin_user = f"real_smoke_admin_{suffix}"
    admin_pass = f"RealSmoke!{secrets.token_hex(8)}"
    mcp_id = f"real-smoke-mcp-{suffix}"
    mcp_deferred_id = f"real-smoke-mcp-deferred-{suffix}"
    mcp_log_path = log_dir / "mcp.log"
    mcp_state_path = log_dir / "mcp-state.json"

    env = dict(os.environ)
    env.pop("DATAAGENT_CONFIG", None)
    env.update(
        MYSQL_HOST=cfg.mysql_host,
        MYSQL_PORT=str(cfg.mysql_port),
        MYSQL_USER=cfg.mysql_user,
        MYSQL_PASSWORD=cfg.mysql_password,
        SESSION_MYSQL_DATABASE=cfg.schema,
        REDIS_HOST=cfg.redis_host,
        REDIS_PORT=str(cfg.redis_port),
        DATAAGENT_SECRET_KEY=secrets.token_hex(24),
        DATAAGENT_DEFAULT_USER_PASSWORD=admin_pass,
        SKILLS_ROOT_DIR=str(ROOT / ".claude/skills"),
        DATAAGENT_HOST_ROOT=str(ROOT),
        DATAAGENT_RUNTIME_PI_DIR=str(ROOT / "dataagent-runtime-pi"),
        DATAAGENT_SANDBOX_IMAGE=cfg.sandbox_image,
        DATAAGENT_NODE_BIN=cfg.node_bin,
    )

    backend_proc: subprocess.Popen[Any] | None = None
    mcp_proc: subprocess.Popen[Any] | None = None
    backend_log_file = None
    mcp_log_file = None
    topics: list[str] = []
    agent_id: str | None = None
    deferred_agent_id: str | None = None
    mcp_registered = False
    mcp_deferred_registered = False

    client = httpx.Client(base_url=base_url, timeout=30.0)

    def req(method: str, path: str, **kwargs: Any) -> Any:
        resp = client.request(method, path, **kwargs)
        if resp.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {resp.status_code} {resp.text[:500]}")
        return resp.json() if resp.content else {}

    def fetch_page(task_id: str, after_id: int, limit: int) -> dict[str, Any]:
        return req("GET", f"{API}/tasks/{task_id}/sdk-events", params={"after_id": after_id, "limit": limit})

    def run_task(
        prompt: str,
        label: str,
        *,
        mode: str = "default",
        seconds: int = 300,
        agent: str = "agent_default",
        permission_policy: str = "deny",
    ) -> RunResult:
        topic = req("POST", f"{API}/topics", json={"title": f"REAL-SMOKE:{label}", "agent_id": agent, "permission_mode": mode})
        topic_id = topic["topic_id"]
        topics.append(topic_id)
        accepted = req(
            "POST",
            f"{API}/tasks/deliver-message",
            json={
                "topic_id": topic_id,
                "content": prompt,
                "provider_id": cfg.provider_id,
                "model": cfg.model,
                "agent_id": agent,
            },
        )
        task_id = accepted["task_id"]
        seen: list[str] = []
        decided_requests: set[str] = set()
        task: dict[str, Any] = {}
        deadline = time.monotonic() + seconds

        while time.monotonic() < deadline:
            task = req("GET", f"{API}/tasks/{task_id}")
            status = str(task.get("task_status") or "")
            if not seen or seen[-1] != status:
                seen.append(status)
            if status == "waiting_permission":
                recs = fetch_all_sdk_records(fetch_page, task_id)
                card = extract_latest_permission_request(recs)
                if card and card.get("request_id") and card["request_id"] not in decided_requests:
                    request_id = str(card["request_id"])
                    decided_requests.add(request_id)
                    req(
                        "POST",
                        f"{API}/tasks/{task_id}/permission-decision",
                        json={"request_id": request_id, "decision": permission_policy},
                    )
                    print(
                        f"  {label}: permission_decision={permission_policy} for {card.get('tool_name')}",
                        flush=True,
                    )
            if status in TERMINAL_TASK_STATUSES:
                break
            time.sleep(1.0)

        records = fetch_all_sdk_records(fetch_page, task_id)
        tool_calls = extract_tool_calls(records)
        answer = ""
        try:
            msg = req("GET", f"{API}/tasks/{task_id}/message")
            answer = str(msg.get("content") or "")
        except RuntimeError as exc:
            print(f"  {label}: message unavailable ({exc})", flush=True)

        terminal_sse: str | None = None
        try:
            with client.stream("GET", f"{API}/tasks/{task_id}/sdk-events/stream", timeout=15.0) as stream:
                stream.raise_for_status()
                terminal_sse = extract_terminal_sse_event(stream.iter_lines())
        except httpx.HTTPError as exc:
            print(f"  {label}: SSE stream error ({exc})", flush=True)

        usage_raw = task.get("usage") if isinstance(task.get("usage"), dict) else {}
        usage = {k: usage_raw.get(k) for k in ("input_tokens", "output_tokens", "turns")}
        final_status = seen[-1] if seen else "unknown"
        print(
            f"[{label}] topic={topic_id} task={task_id} status={seen} "
            f"terminal_sse={terminal_sse} tools={[c.tool_name for c in tool_calls]} usage={usage}",
            flush=True,
        )
        print(f"  answer: {answer[:400]!r}", flush=True)
        return RunResult(
            label=label,
            topic_id=topic_id,
            task_id=task_id,
            statuses=seen,
            final_status=final_status,
            terminal_sse=terminal_sse,
            answer=answer,
            tool_calls=tool_calls,
            usage=usage,
        )

    print(
        f"Starting real-model smoke: port={cfg.port} schema={cfg.schema} redis={cfg.redis_host}:{cfg.redis_port} "
        f"sandbox={cfg.sandbox_image} provider={cfg.provider_id} model={cfg.model} cleanup={cfg.cleanup} logs={log_dir}",
        flush=True,
    )

    try:
        backend_log_file = (log_dir / "backend.log").open("ab")
        backend_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(cfg.port)],
            cwd=BACKEND,
            env=env,
            stdout=backend_log_file,
            stderr=subprocess.STDOUT,
        )
        _wait_http(f"{base_url}{API}/health", timeout_seconds=60.0)

        subprocess.run(
            [
                sys.executable,
                "-m",
                "core.accounts",
                "create-user",
                "--username",
                admin_user,
                "--password",
                admin_pass,
                "--admin",
            ],
            cwd=BACKEND,
            env=env,
            check=True,
            capture_output=True,
        )
        req("POST", f"{API}/auth/login", json={"username": admin_user, "password": admin_pass})

        # Scenario 1: liveness
        run_liveness = run_task(LIVENESS_PROMPT, "liveness", mode="default", seconds=180, permission_policy="deny")

        # Scenario 2: sandbox + chart skill
        run_chart = run_task(
            SANDBOX_CHART_PROMPT,
            "sandbox-chart",
            mode="acceptEdits",
            seconds=420,
            permission_policy="allow",
        )

        # Scenario 3: MCP tool selection before/after
        mcp_env = dict(env, DATAAGENT_SMOKE_STATE=str(mcp_state_path), PYTHONUNBUFFERED="1")
        mcp_log_file = mcp_log_path.open("ab")
        mcp_proc = subprocess.Popen(
            [sys.executable, "tests/fixtures/runtime_smoke_mcp.py"],
            cwd=BACKEND,
            env=mcp_env,
            stdout=mcp_log_file,
            stderr=subprocess.STDOUT,
        )
        _wait_http(MCP_FIXTURE_URL, timeout_seconds=30.0)

        req(
            "POST",
            f"{AGENTS}/mcp/servers",
            json={
                "server_id": mcp_id,
                "name": f"Real smoke MCP {suffix}",
                "transport": "http",
                "url": MCP_FIXTURE_URL,
                "enabled": True,
            },
        )
        mcp_registered = True

        draft = req(
            "POST",
            f"{AGENTS}/agents",
            json={"name": f"Real smoke MCP selection {suffix}", "mcp_server_ids": [mcp_id]},
        )
        agent_id = draft["agent_id"]
        req("POST", f"{AGENTS}/agents/{agent_id}/publish", json={"expected_revision": draft["revision"]})

        def read_mcp_call_count() -> int:
            text = mcp_log_path.read_text(encoding="utf-8", errors="replace") if mcp_log_path.exists() else ""
            return count_mcp_call_tool_requests(text)

        s3_calls_before = read_mcp_call_count()
        s3_writes_before = read_mcp_write_count(mcp_state_path)

        run_mcp_all = run_task(MCP_LIST_PROMPT, "mcp-all", mode="default", seconds=180, agent=agent_id, permission_policy="deny")

        current_draft = req("GET", f"{AGENTS}/agents/{agent_id}/draft")
        saved_draft = req(
            "PUT",
            f"{AGENTS}/agents/{agent_id}",
            json={
                "expected_revision": current_draft["revision"],
                "mcp_tool_selection": {mcp_id: list(MCP_SELECTED_TOOLS)},
            },
        )
        req("POST", f"{AGENTS}/agents/{agent_id}/publish", json={"expected_revision": saved_draft["revision"]})

        run_mcp_selected = run_task(
            MCP_LIST_PROMPT,
            "mcp-selected-list",
            mode="default",
            seconds=180,
            agent=agent_id,
            permission_policy="deny",
        )
        run_mcp_read = run_task(
            MCP_READ_PROMPT,
            "mcp-selected-read",
            mode="default",
            seconds=300,
            agent=agent_id,
            permission_policy="deny",
        )

        s3_call_count = read_mcp_call_count() - s3_calls_before
        s3_write_count = read_mcp_write_count(mcp_state_path) - s3_writes_before

        # Scenario 4: MCP on-demand (deferred) loading
        req(
            "POST",
            f"{AGENTS}/mcp/servers",
            json={
                "server_id": mcp_deferred_id,
                "name": f"Real smoke MCP deferred {suffix}",
                "transport": "http",
                "url": MCP_FIXTURE_URL,
                "enabled": True,
                "deferred": True,
            },
        )
        mcp_deferred_registered = True

        deferred_draft = req(
            "POST",
            f"{AGENTS}/agents",
            json={"name": f"Real smoke MCP deferred {suffix}", "mcp_server_ids": [mcp_deferred_id]},
        )
        deferred_agent_id = deferred_draft["agent_id"]
        req("POST", f"{AGENTS}/agents/{deferred_agent_id}/publish", json={"expected_revision": deferred_draft["revision"]})

        s4_calls_before = read_mcp_call_count()
        run_mcp_deferred = run_task(
            MCP_DEFERRED_PROMPT,
            "mcp-deferred",
            mode="default",
            seconds=300,
            agent=deferred_agent_id,
            permission_policy="deny",
        )
        s4_call_count = read_mcp_call_count() - s4_calls_before

        # Scenario 5: write approved then executed
        s5_writes_before = read_mcp_write_count(mcp_state_path)
        run_write_approved = run_task(
            MCP_WRITE_APPROVED_PROMPT,
            "mcp-write-approved",
            mode="default",
            seconds=300,
            agent=agent_id,
            permission_policy="allow",
        )
        s5_write_count = read_mcp_write_count(mcp_state_path) - s5_writes_before

        checks: list[CheckResult] = [
            *evaluate_liveness(run_liveness),
            *evaluate_sandbox_chart(run_chart),
            *evaluate_mcp_selection(
                run_mcp_all,
                run_mcp_selected,
                run_mcp_read,
                mcp_call_count=s3_call_count,
                mcp_write_count=s3_write_count,
            ),
            *evaluate_mcp_deferred(run_mcp_deferred, mcp_call_count=s4_call_count),
            *evaluate_write_approved(run_write_approved, mcp_write_count=s5_write_count),
        ]
        for check in checks:
            print(format_check_line(check), flush=True)
        final_line, exit_code = format_final_result(checks)
        print(final_line, flush=True)
        return exit_code
    finally:
        if cfg.cleanup and backend_proc is not None and backend_proc.poll() is None:
            for topic_id in topics:
                try:
                    req("DELETE", f"{API}/topics/{topic_id}")
                except Exception as exc:
                    print(f"cleanup topic failed ({topic_id}): {exc}", file=sys.stderr, flush=True)
            cleanup_paths: list[str] = []
            if agent_id:
                cleanup_paths.append(f"{AGENTS}/agents/{agent_id}")
            if deferred_agent_id:
                cleanup_paths.append(f"{AGENTS}/agents/{deferred_agent_id}")
            if mcp_registered:
                cleanup_paths.append(f"{AGENTS}/mcp/servers/{mcp_id}")
            if mcp_deferred_registered:
                cleanup_paths.append(f"{AGENTS}/mcp/servers/{mcp_deferred_id}")
            for path in cleanup_paths:
                try:
                    req("DELETE", path)
                except Exception as exc:
                    print(f"cleanup resource failed ({path}): {exc}", file=sys.stderr, flush=True)
        elif topics:
            print(f"Kept topics for inspection (pass --cleanup to delete): {topics}", flush=True)

        _stop_process(mcp_proc)
        _stop_process(backend_proc)
        client.close()
        if mcp_log_file is not None:
            mcp_log_file.close()
        if backend_log_file is not None:
            backend_log_file.close()
        print(f"Logs: {log_dir}", flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    try:
        cfg = parse_args(argv)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return run_smoke(cfg)


if __name__ == "__main__":
    raise SystemExit(main())
