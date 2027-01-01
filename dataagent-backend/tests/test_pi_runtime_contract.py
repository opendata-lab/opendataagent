"""Cross-process contract tests for the Pi data plane adapter.

These drive a *real child process* over the *real stdio protocol*. That matters:
the failure mode this guards against is the two sides of a framed protocol
disagreeing on payload shape while each side's own unit tests stay green. A test
that mocks the channel away cannot see it.

The stub Cell is Python rather than Node so the suite has no toolchain
dependency; the Node implementation is held to the same frames by its own tests.
"""

from __future__ import annotations

import asyncio
import json
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.pi_runtime import (  # noqa: E402
    PiRunContext,
    PiRuntimeUnavailable,
    execute_pi_run as _execute_pi_run,
    resolve_cell_command,
)


async def execute_pi_run(*args, **kwargs):
    async def commit(*_): pass
    kwargs.setdefault("segment_handler",commit)
    return await _execute_pi_run(*args,**kwargs)


class _RecordingWriter:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

        self.flushes = 0

    def ingest(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    def flush_open_blocks(self) -> None:
        self.flushes += 1


def _context(tmp_path: Path, **overrides: Any) -> PiRunContext:
    defaults: dict[str, Any] = dict(
        task_id="task-1",
        topic_id="topic-1",
        provider_id="anthropic",
        api_format="/v1/messages",
        model="test-model",
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
        project_cwd=tmp_path,
        total_timeout_seconds=10,
        idle_timeout_seconds=5,
        max_turns=24,
        max_tool_calls=100,
        bash_timeout_seconds=3,
    )
    defaults.update(overrides)
    return PiRunContext(**defaults)


def _stub_cell(body: str) -> list[str]:
    """A child process speaking the Cell side of the protocol."""
    script = textwrap.dedent(
        """
        import json, sys, time

        def save_preview():
            from pathlib import Path
            import os
            scratch = Path(os.environ["TMPDIR"])
            (scratch / "preview").write_text("test")
            Path("scratch-path").write_text(str(scratch))

        def send(frame_type, payload=None):
            sys.stdout.write(json.dumps(
                {"protocol_version": 3, "type": frame_type, "payload": payload or {}}
            ) + "\\n")
            sys.stdout.flush()

        def event(sequence, event_type, payload=None):
            if event_type == "run.completed":
                send("session.entries", {"header":{},"entries":[],"leaf_id":None,"tool_calls":0,"turns":1})
            send("run.event", {
                "event_id": "ev-%s" % sequence,
                "run_id": "task-1",
                "task_id": "task-1",
                "task_attempt_id": "attempt-1",
                "sequence": sequence,
                "type": event_type,
                "payload": payload or {},
            })

        def read():
            line = sys.stdin.readline()
            if not line:
                return None
            return json.loads(line)

        """
    ) + textwrap.dedent(body)
    return [sys.executable, "-c", script]


@pytest.mark.asyncio
async def test_happy_path_streams_events_and_reports_success(tmp_path: Path):
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        save_preview()
        init = read()
        assert init["type"] == "cell.init", init
        # The init payload is the run spec itself, not a wrapper around it.
        assert init["payload"]["model"]["model_id"] == "test-model"
        assert init["payload"]["model"]["api_format"] == "/v1/messages"
        assert init["payload"]["system_prompt"] == "sys"
        assert init["payload"]["limits"]["total_timeout_seconds"] == 10
        assert init["payload"]["limits"]["max_tool_calls"] == 100
        assert init["payload"]["limits"]["bash_timeout_seconds"] == 3
        send("cell.ready", {"manifest": {"runtime_kind": "pi_agent_core"}})
        event(1, "run.started")
        event(2, "turn.started", {"turn_id": "turn-1"})
        event(3, "content.delta", {"content_id": "c-0", "kind": "answer", "delta": "he"})
        event(4, "content.delta", {"content_id": "c-0", "kind": "reasoning", "delta": "IGNORED"})
        event(5, "content.delta", {"content_id": "c-0", "kind": "answer", "delta": "llo"})
        event(6, "run.completed", {"terminal_status": "success"})
        send("run.settled", {"terminal_status": "success"})
        """
    )

    outcome = await execute_pi_run(_context(tmp_path), writer=writer, cell_command=cell)

    assert not Path((tmp_path / "scratch-path").read_text()).exists()
    assert outcome.terminal_status == "success"
    # Reasoning deltas must not leak into the user-visible answer.
    assert outcome.answer == "hello"
    assert outcome.last_sequence == 6
    # The exit path always offers unfinished text to storage.
    assert writer.flushes == 1
    assert [e["type"] for e in writer.events] == [
        "run.started",
        "turn.started",
        "content.delta",
        "content.delta",
        "content.delta",
        "run.completed",
    ]


@pytest.mark.asyncio
async def test_a_retried_attempt_leaves_no_text_in_the_answer(tmp_path: Path):
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        init = read()
        send("cell.ready", {"manifest": {"runtime_kind": "pi_agent_core"}})
        event(1, "run.started")
        event(2, "turn.started", {"turn_id": "turn-1"})
        event(3, "content.delta", {"turn_id": "turn-1", "content_id": "c-0", "kind": "answer", "delta": "half an"})
        event(4, "turn.completed", {"turn_id": "turn-1"})
        event(5, "run.retrying", {"attempt": 1, "max_attempts": 10, "delay_ms": 1000, "discard_turn_id": "turn-1"})
        event(6, "turn.started", {"turn_id": "turn-2"})
        event(7, "content.delta", {"turn_id": "turn-2", "content_id": "c-0", "kind": "answer", "delta": "hello"})
        event(8, "run.completed", {"terminal_status": "success"})
        send("run.settled", {"terminal_status": "success"})
        """
    )

    outcome = await execute_pi_run(_context(tmp_path), writer=writer, cell_command=cell)

    assert outcome.terminal_status == "success"
    # The cut-off attempt's text is taken back when the retry is announced.
    assert outcome.answer == "hello"


@pytest.mark.asyncio
async def test_run_event_payload_is_the_event_itself(tmp_path: Path):
    """Pins the exact shape both sides must agree on.

    A wrapper here (payload={"event": {...}}) is precisely the asymmetry that
    silently drops every event, so assert the unwrapped shape explicitly.
    """
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        read()
        event(1, "tool.started", {"tool_call_id": "t1", "tool_name": "run_sql", "tool_title": "查询数据", "input": {"sql": "select 1"}})
        event(2, "tool.completed", {"tool_call_id": "t1", "output": "rows: 1", "is_error": False})
        event(3, "run.completed", {"terminal_status": "success", "answer": "ok"})
        """
    )

    outcome = await execute_pi_run(_context(tmp_path), writer=writer, cell_command=cell)

    assert outcome.terminal_status == "success"
    assert outcome.answer == "ok"
    started = writer.events[0]
    assert started["type"] == "tool.started"
    assert started["payload"]["tool_name"] == "run_sql"
    assert started["payload"]["tool_title"] == "查询数据"
    assert "event" not in started["payload"]
    completed = writer.events[1]
    assert completed["payload"]["output"] == "rows: 1"
    assert completed["payload"]["is_error"] is False


@pytest.mark.asyncio
async def test_blank_and_non_json_lines_do_not_tear_down_the_channel(tmp_path: Path):
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        read()
        sys.stdout.write("\\n"); sys.stdout.flush()
        sys.stdout.write("this is not json\\n"); sys.stdout.flush()
        sys.stdout.write("   \\n"); sys.stdout.flush()
        sys.stdout.write("[1,2,3]\\n"); sys.stdout.flush()
        event(1, "content.delta", {"kind": "answer", "delta": "survived"})
        event(2, "run.completed", {"terminal_status": "success"})
        """
    )

    outcome = await execute_pi_run(_context(tmp_path), writer=writer, cell_command=cell)

    assert outcome.terminal_status == "success"
    assert outcome.answer == "survived"


@pytest.mark.asyncio
async def test_child_exit_without_terminal_event_yields_cell_loss(tmp_path: Path):
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        read()
        event(1, "content.delta", {"kind": "answer", "delta": "partial"})
        sys.exit(3)
        """
    )

    outcome = await execute_pi_run(_context(tmp_path), writer=writer, cell_command=cell)

    assert outcome.terminal_status == "failed"
    assert outcome.error_code == "CELL_LOSS"
    assert outcome.error_message == "后台服务异常中断，请稍后重试；持续出现请联系管理员"
    assert outcome.answer == "partial"
    # The record stream must still be terminated, or history replay shows a
    # turn that never ends.
    assert writer.events[-1]["type"] == "run.failed"
    assert writer.events[-1]["payload"]["error_code"] == "CELL_LOSS"
    assert writer.events[-1]["payload"]["message"] == "后台服务异常中断，请稍后重试；持续出现请联系管理员"
    assert writer.events[-1]["payload"]["detail"].startswith("CELL_LOSS exit=")


@pytest.mark.asyncio
async def test_cell_loss_stores_the_unfinished_text_before_run_failed(tmp_path: Path):
    """Deltas are not stored while streaming; a lost Cell must still keep its partial text."""
    from core.pi_event_writer import PiEventWriter

    class _Store:
        def __init__(self) -> None:
            self.records: list[dict[str, Any]] = []

        def append_sdk_record(self, **kwargs: Any) -> int:
            self.records.append(kwargs)
            return len(self.records)

    store = _Store()
    cell = _stub_cell(
        """
        read()
        event(1, "content.delta", {"turn_id": "t", "content_id": "c-0", "kind": "answer", "delta": "par"})
        event(2, "content.delta", {"turn_id": "t", "content_id": "c-0", "kind": "answer", "delta": "tial"})
        sys.exit(3)
        """
    )

    await execute_pi_run(_context(tmp_path), writer=PiEventWriter(store, "task-1", "topic-1"), cell_command=cell)

    rows = [(r["event_type"], r["data"].get("text")) for r in store.records if r["record_type"] == "agent_event"]
    assert rows == [("content.delta", "partial"), ("run.failed", None)]

@pytest.mark.asyncio
async def test_node_heap_oom_is_reported_even_after_a_long_stack_trace(tmp_path: Path):
    """Real Node heap OOM: the marker line, ~45 native stack lines, then SIGABRT (-6)."""
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        import os
        read()
        event(1, "run.started")
        sys.stderr.write("FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory\\n")
        for i in range(46):
            sys.stderr.write(" %d: 0x10529 v8::internal::Heap::CollectGarbage\\n" % i)
        sys.stderr.flush()
        os.abort()
        """
    )

    outcome = await execute_pi_run(_context(tmp_path), writer=writer, cell_command=cell)

    assert outcome.error_code == "CELL_LOSS"
    assert outcome.error_message.startswith("后台服务内存不足")
    assert writer.events[-1]["payload"]["message"] == outcome.error_message


@pytest.mark.asyncio
async def test_unknown_exception_text_is_not_stored_as_an_error_code(tmp_path: Path):
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        read()
        send("protocol.error", {"error": "UNSUPPORTED_THING_X"})
        time.sleep(5)
        """
    )

    outcome = await execute_pi_run(_context(tmp_path), writer=writer, cell_command=cell)

    assert outcome.error_code == "PI_EXECUTION_ERROR"
    assert outcome.error_message == "后台服务异常，请联系管理员"
    assert writer.events[-1]["payload"]["detail"] == "UNSUPPORTED_THING_X"


@pytest.mark.asyncio
async def test_total_timeout_terminates_a_wedged_cell(tmp_path: Path):
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        save_preview()
        read()
        time.sleep(60)
        """
    )

    async def commit(*_):
        pytest.fail("A wedged Cell sent no checkpoint")

    outcome = await execute_pi_run(
        _context(tmp_path, total_timeout_seconds=1, idle_timeout_seconds=0),
        writer=writer,
        cell_command=cell,
        segment_handler=commit,
    )

    assert not Path((tmp_path / "scratch-path").read_text()).exists()
    assert outcome.terminal_status == "failed"
    assert outcome.error_code == "PI_RUN_TIMEOUT"
    assert writer.events[-1]["type"] == "run.failed"


@pytest.mark.asyncio
async def test_idle_timeout_fires_while_the_cell_is_silent(tmp_path: Path):
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        read()
        event(1, "run.started")
        time.sleep(60)
        """
    )

    outcome = await execute_pi_run(
        _context(tmp_path, total_timeout_seconds=60, idle_timeout_seconds=1),
        writer=writer,
        cell_command=cell,
    )

    assert outcome.terminal_status == "failed"
    assert outcome.error_code == "PI_RUN_IDLE_TIMEOUT"


@pytest.mark.asyncio
@pytest.mark.parametrize(("total", "idle", "code", "cell_terminal"), [
    (1, 0, "PI_RUN_TIMEOUT", "run.cancelled"),
    (60, 1, "PI_RUN_IDLE_TIMEOUT", "run.parked"),
])
async def test_timeout_commits_cell_entries_without_publishing_cancel_or_card(
    tmp_path, total, idle, code, cell_terminal,
):
    writer = _RecordingWriter()
    checkpoint = {"header": {"type": "session"}, "entries": [{"id": "u1"}], "leaf_id": "u1"}
    cell = _stub_cell(f"""
        read()
        event(1, "run.started")
        frame = read()
        assert frame["type"] == "run.cancel" and frame["payload"]["reason"] == {code!r}, frame
        send("session.entries", {checkpoint!r})
        if {cell_terminal!r} == "run.parked":
            send("run.parked", {{"interaction": {{"request_id": "too-late"}}}})
        else:
            event(2, "run.cancelled")
    """)
    commits = []

    async def commit(snapshot, request, elapsed, usage):
        commits.append((snapshot, request))

    outcome = await execute_pi_run(
        _context(tmp_path, total_timeout_seconds=total, idle_timeout_seconds=idle),
        writer=writer, cell_command=cell, segment_handler=commit,
    )

    assert commits == [(checkpoint, None)]
    assert outcome.terminal_status == "failed"
    assert outcome.error_code == code
    assert [event["type"] for event in writer.events] == ["run.started", "run.failed"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["user_cancel", "runner_stop"])
async def test_cancel_flag_sends_run_cancel_frame(tmp_path: Path, reason: str):
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        save_preview()
        read()
        event(1, "run.started")
        frame = read()
        assert frame["type"] == "run.cancel", frame
        send("session.entries", {"header":{},"entries":[],"leaf_id":None})
        event(2, "run.cancelled", {"reason": frame["payload"].get("reason")})
        """
    )

    async def _cancelled() -> str:
        return reason

    commits = []

    async def commit(snapshot, request, elapsed, usage, *, allow_cancel_requested):
        commits.append((snapshot, request, allow_cancel_requested))

    outcome = await execute_pi_run(
        _context(tmp_path), writer=writer, cell_command=cell, cancel_reason=_cancelled, segment_handler=commit,
    )

    assert not Path((tmp_path / "scratch-path").read_text()).exists()
    assert outcome.terminal_status == "cancelled"
    assert writer.events[-1]["type"] == "run.cancelled"
    assert writer.events[-1]["payload"]["reason"] == reason
    assert commits == ([({"header": {}, "entries": [], "leaf_id": None}, None, True)] if reason == "user_cancel" else [])


@pytest.mark.asyncio
async def test_cancel_check_is_throttled_not_per_frame(tmp_path: Path):
    """A streaming reply must not trigger one cancel lookup per frame."""
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        read()
        event(1, "run.started")
        for i in range(500):
            event(i + 2, "content.delta", {"delta": "x"})
        event(502, "run.completed")
        """
    )
    calls = 0

    async def _cancelled() -> None:
        nonlocal calls
        calls += 1
        return None

    outcome = await execute_pi_run(
        _context(tmp_path), writer=writer, cell_command=cell, cancel_reason=_cancelled
    )

    assert outcome.terminal_status == "success"
    assert outcome.answer == "x" * 500
    assert 1 <= calls <= 5, f"cancel polled {calls} times for 502 frames"


@pytest.mark.asyncio
async def test_child_is_always_reaped(tmp_path: Path):
    """Even a Cell that settles but refuses to exit must not survive the run."""
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        read()
        event(1, "run.completed", {"terminal_status": "success"})
        time.sleep(120)
        """
    )

    before = asyncio.get_running_loop().time()
    outcome = await execute_pi_run(_context(tmp_path), writer=writer, cell_command=cell)
    elapsed = asyncio.get_running_loop().time() - before

    assert outcome.terminal_status == "success"
    # Terminate + grace, not the child's 120s sleep.
    assert elapsed < 15


@pytest.mark.asyncio
async def test_provider_credentials_travel_by_env_not_by_stdio(tmp_path: Path):
    """Secrets must never appear in a frame the child could log or echo."""
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        import os
        init = read()
        raw = json.dumps(init)
        assert "sk-secret-value" not in raw, "credential leaked into cell.init payload"
        assert os.environ.get("ANTHROPIC_API_KEY") == "sk-secret-value"
        event(1, "run.completed", {"terminal_status": "success", "answer": "ok"})
        """
    )

    ctx = _context(tmp_path, provider_env={"ANTHROPIC_API_KEY": "sk-secret-value"})
    outcome = await execute_pi_run(ctx, writer=writer, cell_command=cell)

    assert outcome.terminal_status == "success", outcome.error_message


@pytest.mark.asyncio
async def test_runtime_env_reaches_the_child(tmp_path: Path):
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        import os
        read_init = read()
        assert read_init["payload"]["runtime_env"]["DATAAGENT_PYTHON_BIN"] == "/usr/bin/python3"
        event(1, "run.completed", {"terminal_status": "success"})
        """
    )

    ctx = _context(tmp_path, runtime_env={"DATAAGENT_PYTHON_BIN": "/usr/bin/python3"})
    outcome = await execute_pi_run(ctx, writer=writer, cell_command=cell)

    assert outcome.terminal_status == "success"


def test_missing_cell_entrypoint_reports_actionable_error(tmp_path: Path):
    # Explicit settings: a developer .env must not mask the missing entrypoint.
    cfg = SimpleNamespace(dataagent_node_bin=sys.executable,
                          dataagent_runtime_pi_dir=str(tmp_path / "nonexistent"))

    with pytest.raises(PiRuntimeUnavailable, match="Pi Cell 入口不存在"):
        resolve_cell_command(cfg)


@pytest.mark.asyncio
async def test_cancel_is_bounded_when_the_cell_ignores_it(tmp_path: Path):
    """A cancel the Cell never honours must not wait out the run timeout.

    Without a cancel-specific deadline the loop keeps polling until
    total_timeout_seconds, so a user cancelling a 360s run at t=10s waits the
    remaining 350s -- and then sees it reported as a timeout failure rather
    than the cancellation it was.
    """
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        read()
        event(1, "run.started")
        # Receive the cancel frame and deliberately do nothing about it.
        read()
        time.sleep(60)
        """
    )

    async def _cancelled() -> str:
        return "user_cancel"

    started = asyncio.get_running_loop().time()
    outcome = await execute_pi_run(
        _context(tmp_path, total_timeout_seconds=60, idle_timeout_seconds=0),
        writer=writer,
        cell_command=cell,
        cancel_reason=_cancelled,
    )
    elapsed = asyncio.get_running_loop().time() - started

    assert outcome.terminal_status == "cancelled", "an ignored cancel is still a cancellation"
    assert elapsed < 20, f"cancel took {elapsed:.1f}s; it must be bounded by the grace period"
    assert writer.events[-1]["type"] == "run.cancelled", "grace expiry must still record a terminal event"


@pytest.mark.asyncio
async def test_idle_timeout_does_not_mislabel_a_pending_cancel(tmp_path: Path):
    """After a cancel is sent, silence is expected -- not an idle failure."""
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        read()
        event(1, "run.started")
        read()
        time.sleep(60)
        """
    )

    async def _cancelled() -> str:
        return "user_cancel"

    outcome = await execute_pi_run(
        _context(tmp_path, total_timeout_seconds=60, idle_timeout_seconds=1),
        writer=writer,
        cell_command=cell,
        cancel_reason=_cancelled,
    )

    assert outcome.terminal_status == "cancelled"
    assert outcome.error_code != "PI_RUN_IDLE_TIMEOUT"


_INTERACTION_REQUEST = """
read()
event(1, "run.started")
send("interaction.request", {"request_id": "q-1", "kind": "question", "payload": {"questions": []}})
"""


def test_cell_command_reads_dotenv_backed_settings(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import core.pi_runtime as runtime
    entry = tmp_path / "dist/src/main.js"
    entry.parent.mkdir(parents=True)
    entry.write_text("// fixture")
    monkeypatch.delenv("DATAAGENT_NODE_BIN", raising=False)
    monkeypatch.delenv("DATAAGENT_RUNTIME_PI_DIR", raising=False)
    monkeypatch.setattr(runtime, "get_settings", lambda: SimpleNamespace(
        dataagent_node_bin="/configured/node", dataagent_runtime_pi_dir=str(tmp_path)))
    assert runtime.resolve_cell_command() == ["/configured/node", str(entry)]


def test_cell_command_uses_only_resolved_settings(monkeypatch, tmp_path):
    from config import Settings
    import core.pi_runtime as runtime

    cfg = Settings(_env_file=None, dataagent_node_bin="", dataagent_runtime_pi_dir="")
    monkeypatch.setenv("DATAAGENT_NODE_BIN", "/stale/node")
    monkeypatch.setenv("DATAAGENT_RUNTIME_PI_DIR", "/stale/pi")
    monkeypatch.setattr(runtime.shutil, "which", lambda _: "/path/node")
    monkeypatch.setattr(runtime, "__file__", str(tmp_path / "dataagent-backend/core/pi_runtime.py"))
    entry = tmp_path / "dataagent-runtime-pi/dist/src/main.js"
    entry.parent.mkdir(parents=True)
    entry.touch()

    assert runtime.resolve_cell_command(cfg) == ["/path/node", str(entry)]


@pytest.mark.asyncio
@pytest.mark.parametrize('terminal', ['run.completed','run.failed','run.cancelled','run.suspended','run.parked',None])
async def test_backend_lease_release_tracks_cell_settled(tmp_path, terminal):
    releases = []
    class _Lease:
        async def request(self, payload, **kw): return {"request_id": payload["request_id"], "ok": True, "action": "create", "creation_id": "c1", "sandbox_id": None}
        async def confirm(self, payload): return {"request_id": payload["request_id"], "ok": True, "sandbox_id": payload["sandbox_id"]}
        async def renew(self): return True
        async def release(self, *, cell_settled): releases.append(cell_settled)
    script = 'read()\n'
    if terminal == 'run.parked':
        script += 'send("session.entries", {"header":{},"entries":[],"leaf_id":None})\nsend("run.parked", {})\n'
    elif terminal:
        script += f'event(1, {terminal!r})\n'
    ctx = _context(tmp_path, sandbox={'provider': 'docker', 'cli': 'docker', 'runId': 'test'})
    result = await execute_pi_run(ctx, writer=_RecordingWriter(), cell_command=_stub_cell(script), lease_handler=_Lease())
    assert releases == [bool(terminal)]
    if terminal == 'run.completed': assert result.terminal_status == 'success'
    if terminal == 'run.parked': assert result.terminal_status == 'parked'


@pytest.mark.asyncio
async def test_protocol_version_mismatch_fails_fast(tmp_path: Path):
    writer = _RecordingWriter()
    cell = _stub_cell("""
        read()
        sys.stdout.write(json.dumps({"protocol_version": 2, "type": "cell.ready", "payload": {}}) + "\\n")
        sys.stdout.flush()
    """)
    outcome = await execute_pi_run(_context(tmp_path), writer=writer, cell_command=cell)
    assert outcome.terminal_status == "failed"
    assert outcome.error_code == "PI_PROTOCOL_VERSION_MISMATCH"


@pytest.mark.asyncio
async def test_sandbox_lease_request_and_confirm_round_trip(tmp_path: Path):
    writer = _RecordingWriter()
    calls = []
    class _Lease:
        async def request(self, payload, **kw):
            calls.append(("request", payload))
            return {"request_id": payload["request_id"], "capability": "terminal", "ok": True, "action": "create", "creation_id": "cid-1", "sandbox_id": None}
        async def confirm(self, payload):
            calls.append(("confirm", payload))
            return {"request_id": payload["request_id"], "capability": "terminal", "ok": True, "sandbox_id": payload["sandbox_id"]}
        async def renew(self): return True
        async def release(self, *, cell_settled): calls.append(("release", cell_settled))
    cell = _stub_cell("""
        read()
        send("sandbox.lease.request", {"request_id": "r1", "capability": "terminal", "action": "acquire"})
        granted = read()
        assert granted["type"] == "sandbox.lease.granted" and granted["payload"]["ok"] is True
        assert granted["payload"]["creation_id"] == "cid-1"
        send("sandbox.lease.confirm", {"request_id": "r2", "capability": "terminal", "creation_id": "cid-1", "sandbox_id": "oda-sandbox-0123456789abcdef01234567"})
        confirmed = read()
        assert confirmed["type"] == "sandbox.lease.confirmed" and confirmed["payload"]["ok"] is True
        event(1, "run.completed", {"terminal_status": "success", "answer": "leased"})
    """)
    outcome = await execute_pi_run(_context(tmp_path), writer=writer, cell_command=cell, lease_handler=_Lease())
    assert outcome.terminal_status == "success" and outcome.answer == "leased"
    assert [c[0] for c in calls] == ["request", "confirm", "release"]
    assert calls[-1] == ("release", True)


@pytest.mark.asyncio
async def test_token_usage_sums_model_turns(tmp_path):
    script = '''
read()
event(1, "usage.updated", {"usage": {"input_tokens": 10, "output_tokens": 2, "cost": {"total": 0.1}}})
event(2, "usage.updated", {"usage": {"input_tokens": 20, "output_tokens": 3, "cost": {"total": 0.2}}})
event(3, "run.completed")
'''
    result = await execute_pi_run(_context(tmp_path), writer=_RecordingWriter(), cell_command=_stub_cell(script))
    assert result.usage['input_tokens'] == 30
    assert result.usage['output_tokens'] == 5
    assert result.usage['cost']['total'] == pytest.approx(0.3)


@pytest.mark.asyncio
async def test_cancel_racing_segment_commit_is_reported_as_cancel(tmp_path: Path):
    """The commit refuses once cancel_requested_at is set; that is the user's cancel."""
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        read()
        event(1, "run.completed")
        """
    )
    polls = 0

    async def _cancelled():
        nonlocal polls
        polls += 1
        return None if polls == 1 else "user_cancel"

    async def refuse(*_):
        raise ValueError("Session task is no longer running")

    outcome = await execute_pi_run(_context(tmp_path), writer=writer, cell_command=cell,
                                   cancel_reason=_cancelled, segment_handler=refuse)

    assert outcome.terminal_status == "cancelled"
    assert writer.events[-1]["type"] == "run.cancelled"


@pytest.mark.asyncio
async def test_killed_cell_is_lost_even_if_a_grandchild_holds_stdout(tmp_path: Path):
    """Linux CI: an orphaned docker exec kept the stdout socket open, so EOF never came."""
    writer = _RecordingWriter()
    cell = _stub_cell(
        """
        import os, signal, subprocess
        read()
        event(1, "run.started")
        subprocess.Popen(["sleep", "30"], stdout=sys.stdout, stderr=subprocess.DEVNULL)
        os.kill(os.getpid(), signal.SIGKILL)
        """
    )
    started = asyncio.get_running_loop().time()
    outcome = await execute_pi_run(
        _context(tmp_path, total_timeout_seconds=60, idle_timeout_seconds=0), writer=writer, cell_command=cell
    )
    elapsed = asyncio.get_running_loop().time() - started

    assert outcome.terminal_status == "failed"
    assert outcome.error_code == "CELL_LOSS"
    assert outcome.error_message.startswith("后台服务被系统终止，可能是内存超出上限")
    assert elapsed < 10, f"loss detected after {elapsed:.1f}s"
