#!/usr/bin/env python3
"""
End-to-end browser regression suite for the built Widget IIFE (`dist/widget`).

Covers:
  1. Example entrypages: `examples/widget/floating.html`, `inline.html`, `api-demo.html`
     (including demo fallback, standalone Ask modal, destroy/reinstall, login gate).
  2. Layout & multi-instance: floating, docked-left, docked-right, back to floating,
     panel-layout reserved width, close/reopen element reuse, multi-instance isolation,
     and main-site SDK ESM + Widget IIFE coexistence.
  3. Full mocked DataAgent backend flows:
     - Auth headers (`X-DataAgent-Client`, `X-DataAgent-Website-Id`, `X-DataAgent-User-Id`)
       and backend 401 -> single login gate transition.
     - Empty topic first send -> SSE streaming -> persistence -> reload restore,
       multi-page history (>500 rows), leave-while-running detach & return resume at cursor,
       explicit cancel vs detach, delete & new conversation.
     - AskUserQuestion (with failure retry), PermissionCard (remember + note), PlanCard
       approval updating permission mode to `acceptEdits`, historical card disabled.
     - File upload (empty topic lazy creation + quick-switch discard), HTML sandbox preview,
       authenticated downloads (attachment, Markdown, thinking, tool export) with Chinese
       and space filenames checking request headers, external link untouched, inline & tool charts.
     - Shared message queue: enqueue while running, FIFO, edit restoring text + attachments,
       delete, `立即` on non-head item cancelling & waiting for terminal before sending,
       host `sendMessage` waiting for UI queue without double submit.

Run with Playwright Python environment:
  ~/.agents/venvs/webapp-testing/bin/python dataagent-frontend/scripts/widget-browser-regression.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright


FRONTEND_DIR = Path(__file__).resolve().parents[1]
WIDGET_DIST_DIR = FRONTEND_DIR / "dist" / "widget"
SDK_DIST_DIR = FRONTEND_DIR / "packages" / "agent-conversation" / "dist"
EXAMPLES_DIR = FRONTEND_DIR / "examples" / "widget"


class MockDataAgentState:
    def __init__(self):
        self.lock = threading.RLock()
        self.reset()

    def reset(self):
        with self.lock:
            self.seq = 0
            self.force_401 = False
            self.fail_next_question = False
            self.headers_seen = []
            self.download_headers = []
            self.cancel_calls = []
            self.permission_decisions = []
            self.question_answers = []
            self.deliver_calls = []
            self.topics = {}
            self.messages = {}
            self.tasks = {}
            self.task_events = {}
            self.task_gates = {}
            self.files = {}
            self._seed_topics()

    def _seed_topics(self):
        # Seed a multi-page history topic (502 messages across 2 pages)
        big_msgs = []
        for i in range(1, 502):
            big_msgs.append({
                "message_id": f"big-m-{i}",
                "sender_type": "user" if i % 2 == 1 else "assistant",
                "content": f"跨页消息 {i}",
                "status": "success",
                "created_at": "2026-12-08T08:00:00Z",
                "finished_at": "2026-12-08T08:00:05Z",
                "seq_id": i,
            })
        chart_spec = json.dumps({
            "kind": "chart_spec",
            "version": 1,
            "chart_type": "line",
            "title": "发布趋势",
            "x_field": "day",
            "series": [{"name": "次数", "field": "cnt", "type": "line"}],
            "dataset": [{"day": "12-01", "cnt": 10}, {"day": "12-02", "cnt": 18}],
        }, ensure_ascii=False)
        big_msgs.append({
            "message_id": "big-m-502",
            "sender_type": "assistant",
            "content": f"最终结论，见 [月报 汇总](output/月报%20汇总.csv) 和 [官网](https://example.com)。\n{chart_spec}",
            "blocks": [
                {"type": "thinking", "text": "思考参考 [思考 附件](output/思考%20附件.txt)"},
                {
                    "type": "tool_use",
                    "tool_id": "tool-exp-1",
                    "tool_name": "export_sql",
                    "input": {"sql": "SELECT 1"},
                    "output": json.dumps({
                        "kind": "sql_export",
                        "sql": "SELECT 1",
                        "file_path": "/ws/output/导出 报表.csv",
                        "columns": ["a"],
                        "preview_rows": [{"a": 1}],
                    }, ensure_ascii=False),
                    "is_error": False,
                },
                {
                    "type": "tool_use",
                    "tool_id": "tool-chart-1",
                    "tool_name": "render_chart",
                    "input": {},
                    "output": chart_spec,
                    "is_error": False,
                },
                {
                    "type": "permission_request",
                    "request_id": "hist-perm-1",
                    "tool_name": "drop_temp",
                    "risk_level": "high",
                    "title": "历史权限确认",
                    "summary": "已处理的历史卡片",
                    "decision": "allow",
                },
                {
                    "type": "main_text",
                    "text": f"最终结论，见 [月报 汇总](output/月报%20汇总.csv) 和 [官网](https://example.com)。\n{chart_spec}",
                },
            ],
            "attachments": [
                {"name": "预览报告.html", "rel_path": "output/预览报告.html", "size": 64, "content_type": "text/html"},
                {"name": "销售 报表.csv", "rel_path": "output/销售 报表.csv", "size": 32, "content_type": "text/csv"},
            ],
            "status": "success",
            "created_at": "2026-12-08T08:05:00Z",
            "finished_at": "2026-12-08T08:05:10Z",
            "seq_id": 502,
        })
        self.topics["topic-rich"] = {
            "topic_id": "topic-rich",
            "title": "多页与富媒体历史",
            "permission_mode": "default",
            "current_task_id": "task-rich-old",
            "current_task_status": "finished",
            "message_count": 502,
            "updated_at": "2026-12-08T08:05:10Z",
        }
        self.messages["topic-rich"] = big_msgs
        self.files[("topic-rich", "output/预览报告.html")] = (
            "<h1>安全沙箱预览</h1><script>window.__xss=1</script>",
            "text/html; charset=utf-8",
        )
        self.files[("topic-rich", "output/销售 报表.csv")] = ("col\n1\n", "text/csv; charset=utf-8")
        self.files[("topic-rich", "output/月报 汇总.csv")] = ("month,val\n12,42\n", "text/csv; charset=utf-8")
        self.files[("topic-rich", "output/思考 附件.txt")] = ("thinking-note\n", "text/plain; charset=utf-8")
        self.files[("topic-rich", "output/导出 报表.csv")] = ("a\n1\n", "text/csv; charset=utf-8")

    def next_id(self, prefix):
        with self.lock:
            self.seq += 1
            return f"{prefix}-{self.seq}"


def make_handler(state: MockDataAgentState, fixture_html_map: dict[str, str]):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_bytes(self, status: int, data: bytes, content_type: str):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, status: int, payload):
            self._send_bytes(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _read_json(self):
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def _record_headers(self):
            hdrs = {
                "path": self.path,
                "client": self.headers.get("X-DataAgent-Client", ""),
                "website_id": self.headers.get("X-DataAgent-Website-Id", ""),
                "user_id": self.headers.get("X-DataAgent-User-Id", ""),
            }
            with state.lock:
                state.headers_seen.append(hdrs)
            return hdrs

        def _check_401(self):
            if state.force_401:
                self._send_json(401, {"detail": "登录态已失效，请重新登录"})
                return True
            return False

        def do_OPTIONS(self):
            self._send_bytes(204, b"", "text/plain")

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            # Static files: widget dist, sdk dist, examples, inline fixtures
            if path in fixture_html_map:
                self._send_bytes(200, fixture_html_map[path].encode("utf-8"), "text/html; charset=utf-8")
                return
            if path.startswith("/widget/"):
                rel = path[len("/widget/"):]
                fpath = WIDGET_DIST_DIR / rel
                if fpath.is_file():
                    ctype = "application/javascript; charset=utf-8" if rel.endswith(".js") else (
                        "text/css; charset=utf-8" if rel.endswith(".css") else "application/octet-stream"
                    )
                    self._send_bytes(200, fpath.read_bytes(), ctype)
                    return
            if path.startswith("/sdk/"):
                rel = path[len("/sdk/"):]
                fpath = SDK_DIST_DIR / rel
                if fpath.is_file():
                    self._send_bytes(200, fpath.read_bytes(), "application/javascript; charset=utf-8")
                    return
            if path.startswith("/examples/widget/"):
                rel = path[len("/examples/widget/"):]
                fpath = EXAMPLES_DIR / rel
                if fpath.is_file():
                    self._send_bytes(200, fpath.read_bytes(), "text/html; charset=utf-8")
                    return

            # API routes
            if path.startswith("/api/"):
                hdrs = self._record_headers()
                if self._check_401():
                    return

                if path == "/api/v1/nl2sql/runtime-config":
                    self._send_json(200, {
                        "default_provider_id": "openai",
                        "default_model": "gpt-4o",
                        "providers": [
                            {"provider_id": "openai", "display_name": "OpenAI", "models": ["gpt-4o", "gpt-4.1"], "default_model": "gpt-4o", "enabled": True}
                        ],
                    })
                    return

                if path.startswith("/api/v1/dataagent/agents/") and path.endswith("/slash-commands"):
                    self._send_json(200, {"slash_commands": ["compact", "clear"]})
                    return

                if path.startswith("/api/v1/dataagent/agents/"):
                    self._send_json(200, {
                        "name": "测试智能体",
                        "preset_questions": ["预设问题一", "预设问题二", "预设问题三"],
                    })
                    return

                if path == "/api/v1/nl2sql/topics":
                    with state.lock:
                        items = list(state.topics.values())
                    self._send_json(200, {"list": items})
                    return

                # Topic files download: /api/v1/nl2sql/topics/<id>/files/<relPath>
                if path.startswith("/api/v1/nl2sql/topics/") and "/files/" in path:
                    rest = path[len("/api/v1/nl2sql/topics/"):]
                    tid, encoded_rel = rest.split("/files/", 1)
                    rel_path = urllib.parse.unquote(encoded_rel)
                    with state.lock:
                        state.download_headers.append({**hdrs, "topic_id": tid, "rel_path": rel_path})
                        entry = state.files.get((tid, rel_path))
                    if entry:
                        body, ctype = entry
                        self._send_bytes(200, body.encode("utf-8") if isinstance(body, str) else body, ctype)
                    else:
                        self._send_json(404, {"detail": f"File not found: {rel_path}"})
                    return

                # Topic messages: /api/v1/nl2sql/topics/<id>/messages
                if path.startswith("/api/v1/nl2sql/topics/") and path.endswith("/messages"):
                    tid = path[len("/api/v1/nl2sql/topics/"):-len("/messages")]
                    page_num = int((qs.get("page") or ["1"])[0])
                    page_size = int((qs.get("page_size") or ["500"])[0])
                    with state.lock:
                        all_msgs = list(state.messages.get(tid, []))
                    start = (page_num - 1) * page_size
                    chunk = all_msgs[start:start + page_size]
                    self._send_json(200, {"topic_id": tid, "total": len(all_msgs), "items": chunk})
                    return

                # Single topic: /api/v1/nl2sql/topics/<id>
                if path.startswith("/api/v1/nl2sql/topics/"):
                    tid = path[len("/api/v1/nl2sql/topics/"):]
                    with state.lock:
                        t = state.topics.get(tid) or {"topic_id": tid, "current_task_id": "", "current_task_status": ""}
                    self._send_json(200, t)
                    return

                # SSE stream: /api/v1/nl2sql/tasks/<id>/sdk-events/stream
                if path.startswith("/api/v1/nl2sql/tasks/") and path.endswith("/sdk-events/stream"):
                    task_id = path[len("/api/v1/nl2sql/tasks/"):-len("/sdk-events/stream")]
                    after_id = int((qs.get("after_id") or ["0"])[0])
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self._stream_task(task_id, after_id)
                    return

                # Task status: /api/v1/nl2sql/tasks/<id>
                if path.startswith("/api/v1/nl2sql/tasks/"):
                    task_id = path[len("/api/v1/nl2sql/tasks/"):]
                    with state.lock:
                        t = dict(state.tasks.get(task_id) or {"task_id": task_id, "task_status": "finished"})
                    self._send_json(200, t)
                    return

            self._send_json(404, {"detail": f"Not found: {path}"})

        def _stream_task(self, task_id: str, after_id: int):
            sent_seq = after_id
            for _ in range(120):
                with state.lock:
                    events = list(state.task_events.get(task_id, []))
                    task = dict(state.tasks.get(task_id) or {})
                for ev in events:
                    seq_id = int(ev.get("seq_id", 0))
                    if seq_id > sent_seq:
                        chunk = f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8")
                        try:
                            self.wfile.write(chunk)
                            self.wfile.flush()
                        except Exception:
                            return
                        sent_seq = seq_id
                if task.get("task_status") in ("finished", "error", "suspended"):
                    return
                time.sleep(0.05)

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            self._record_headers()
            if path == "/api/v1/nl2sql/widget-events":
                self._send_json(200, {"ok": True})
                return
            if self._check_401():
                return

            # Create topic
            if path == "/api/v1/nl2sql/topics":
                body = self._read_json()
                tid = state.next_id("topic")
                now = "2026-12-08T10:00:00Z"
                t = {
                    "topic_id": tid,
                    "title": body.get("title") or "新话题",
                    "permission_mode": body.get("permission_mode") or "default",
                    "current_task_id": "",
                    "current_task_status": "",
                    "message_count": 0,
                    "created_at": now,
                    "updated_at": now,
                }
                with state.lock:
                    state.topics[tid] = t
                    state.messages[tid] = []
                self._send_json(200, t)
                return

            # Upload file: /api/v1/nl2sql/topics/<id>/files
            if path.startswith("/api/v1/nl2sql/topics/") and path.endswith("/files"):
                tid = path[len("/api/v1/nl2sql/topics/"):-len("/files")]
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length) if length > 0 else b""
                # Parse filename from multipart form
                text = raw.decode("utf-8", errors="ignore")
                fname = "upload.csv"
                marker = 'filename="'
                idx = text.find(marker)
                if idx >= 0:
                    end = text.find('"', idx + len(marker))
                    if end > idx:
                        fname = text[idx + len(marker):end]
                rel = f"uploads/{fname}"
                with state.lock:
                    state.files[(tid, rel)] = ("uploaded-bytes", "text/csv; charset=utf-8")
                self._send_json(200, {"name": fname, "rel_path": rel, "size": len(raw), "content_type": "text/csv"})
                return

            # Deliver message
            if path == "/api/v1/nl2sql/tasks/deliver-message":
                body = self._read_json()
                tid = body.get("topic_id", "")
                content = body.get("content", "")
                task_id = state.next_id("task")
                now = "2026-12-08T10:01:00Z"
                with state.lock:
                    state.deliver_calls.append({"topic_id": tid, "content": content, "task_id": task_id, "permission_mode": body.get("permission_mode")})
                    msgs = state.messages.setdefault(tid, [])
                    msgs.append({"message_id": state.next_id("u"), "sender_type": "user", "content": content, "created_at": now, "seq_id": len(msgs) + 1})
                    asst = {
                        "message_id": state.next_id("a"),
                        "sender_type": "assistant",
                        "content": "",
                        "task_id": task_id,
                        "status": "running",
                        "created_at": now,
                        "resume_after_seq": 0,
                        "blocks": [],
                        "seq_id": len(msgs) + 1,
                    }
                    msgs.append(asst)
                    state.tasks[task_id] = {"task_id": task_id, "topic_id": tid, "task_status": "running"}
                    if tid in state.topics:
                        state.topics[tid]["current_task_id"] = task_id
                        state.topics[tid]["current_task_status"] = "running"
                        state.topics[tid]["updated_at"] = now
                    state.task_events[task_id] = []
                # Drive scripted async execution in background thread
                threading.Thread(target=self._run_scripted_task, args=(tid, task_id, content), daemon=True).start()
                self._send_json(200, {"task_id": task_id, "task_status": "waiting"})
                return

            # Cancel task
            if path.startswith("/api/v1/nl2sql/tasks/") and path.endswith("/cancel"):
                task_id = path[len("/api/v1/nl2sql/tasks/"):-len("/cancel")]
                with state.lock:
                    state.cancel_calls.append(task_id)
                    t = state.tasks.get(task_id)
                    if t:
                        t["task_status"] = "suspended"
                        t["finished_at"] = "2026-12-08T10:02:00Z"
                        tid = t.get("topic_id")
                        if tid in state.topics:
                            state.topics[tid]["current_task_status"] = "suspended"
                        for m in state.messages.get(tid, []):
                            if m.get("task_id") == task_id:
                                m["status"] = "cancelled"
                    gate = state.task_gates.get(task_id)
                    if gate:
                        gate.set()
                self._send_json(200, {"task_id": task_id, "task_status": "suspended", "finished_at": "2026-12-08T10:02:00Z"})
                return

            # Permission decision
            if path.startswith("/api/v1/nl2sql/tasks/") and path.endswith("/permission-decision"):
                task_id = path[len("/api/v1/nl2sql/tasks/"):-len("/permission-decision")]
                body = self._read_json()
                with state.lock:
                    state.permission_decisions.append({"task_id": task_id, **body})
                    events = state.task_events.setdefault(task_id, [])
                    events.append({
                        "seq_id": len(events) + 1,
                        "record_type": "permission_decision",
                        "data": {
                            "request_id": body.get("request_id"),
                            "decision": body.get("decision"),
                            "note": body.get("note", ""),
                            "remember": body.get("remember", ""),
                        },
                    })
                    gate = state.task_gates.get(task_id)
                    if gate:
                        gate.set()
                self._send_json(200, {"ok": True})
                return

            # Question answer
            if path.startswith("/api/v1/nl2sql/tasks/") and path.endswith("/question-answer"):
                task_id = path[len("/api/v1/nl2sql/tasks/"):-len("/question-answer")]
                body = self._read_json()
                with state.lock:
                    if state.fail_next_question:
                        state.fail_next_question = False
                        self._send_json(500, {"detail": "模拟提交失败"})
                        return
                    state.question_answers.append({"task_id": task_id, **body})
                    events = state.task_events.setdefault(task_id, [])
                    events.append({
                        "seq_id": len(events) + 1,
                        "record_type": "question_answer",
                        "data": {"request_id": body.get("request_id"), "answers": body.get("answers", [])},
                    })
                    gate = state.task_gates.get(task_id)
                    if gate:
                        gate.set()
                self._send_json(200, {"ok": True})
                return

            self._send_json(404, {"detail": f"POST not found: {path}"})

        def _run_scripted_task(self, tid: str, task_id: str, content: str):
            def push(ev):
                with state.lock:
                    events = state.task_events.setdefault(task_id, [])
                    ev["seq_id"] = len(events) + 1
                    events.append(ev)
                    for m in state.messages.get(tid, []):
                        if m.get("task_id") == task_id:
                            m["resume_after_seq"] = ev["seq_id"]

            def finish(reply_text: str):
                push({"record_type": "done", "data": {}})
                with state.lock:
                    t = state.tasks.get(task_id)
                    if not t or t.get("task_status") == "suspended":
                        return
                    t["task_status"] = "finished"
                    t["finished_at"] = "2026-12-08T10:03:00Z"
                    if tid in state.topics:
                        state.topics[tid]["current_task_status"] = "finished"
                    for m in state.messages.get(tid, []):
                        if m.get("task_id") == task_id:
                            m["status"] = "success"
                            m["content"] = reply_text
                            m["finished_at"] = "2026-12-08T10:03:00Z"
                            m["blocks"] = [{"type": "main_text", "text": reply_text}]

            push({"record_type": "stream", "data": {"type": "message_start", "usage": {}}})

            if "[HOLD]" in content:
                # Slow task used for queue / cancel / detach-resume testing
                push({"record_type": "stream", "data": {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}}})
                push({"record_type": "stream", "data": {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "前半段输出-"}}})
                gate = threading.Event()
                with state.lock:
                    state.task_gates[task_id] = gate
                gate.wait(timeout=3.0)
                with state.lock:
                    if state.tasks.get(task_id, {}).get("task_status") == "suspended":
                        return
                push({"record_type": "stream", "data": {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "后半段完成"}}})
                push({"record_type": "stream", "data": {"type": "content_block_stop", "index": 0}})
                finish("前半段输出-后半段完成")
                return

            if "[ASK]" in content:
                push({
                    "record_type": "question_request",
                    "data": {
                        "request_id": "q-req-1",
                        "questions": [{"header": "维度", "question": "按天还是按周？", "options": [{"label": "按天", "description": "每日统计"}]}],
                    },
                })
                gate = threading.Event()
                with state.lock:
                    state.task_gates[task_id] = gate
                    state.tasks[task_id]["task_status"] = "waiting_input"
                gate.wait(timeout=5.0)
                push({"record_type": "stream", "data": {"type": "content_block_start", "index": 1, "content_block": {"type": "text"}}})
                push({"record_type": "stream", "data": {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "已按天统计完成"}}})
                push({"record_type": "stream", "data": {"type": "content_block_stop", "index": 1}})
                finish("已按天统计完成")
                return

            if "[PLAN]" in content:
                push({
                    "record_type": "permission_request",
                    "data": {
                        "request_id": "plan-req-1",
                        "tool_name": "ExitPlanMode",
                        "risk_level": "plan",
                        "title": "执行计划",
                        "summary": "# 计划\n1. 创建表\n2. 跑校验",
                    },
                })
                gate = threading.Event()
                with state.lock:
                    state.task_gates[task_id] = gate
                    state.tasks[task_id]["task_status"] = "waiting_permission"
                gate.wait(timeout=5.0)
                push({"record_type": "stream", "data": {"type": "content_block_start", "index": 1, "content_block": {"type": "text"}}})
                push({"record_type": "stream", "data": {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "计划已执行"}}})
                push({"record_type": "stream", "data": {"type": "content_block_stop", "index": 1}})
                finish("计划已执行")
                return

            # Fast normal response
            reply = f"回复：{content}"
            push({"record_type": "stream", "data": {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}}})
            push({"record_type": "stream", "data": {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": reply}}})
            push({"record_type": "stream", "data": {"type": "content_block_stop", "index": 0}})
            finish(reply)

        def do_PUT(self):
            path = urllib.parse.urlparse(self.path).path
            self._record_headers()
            if self._check_401():
                return
            body = self._read_json()
            if path.startswith("/api/v1/nl2sql/topics/") and "/feedback" in path:
                self._send_json(200, {"feedback": body.get("feedback", "")})
                return
            if path.startswith("/api/v1/nl2sql/topics/"):
                tid = path[len("/api/v1/nl2sql/topics/"):]
                with state.lock:
                    if tid in state.topics:
                        state.topics[tid].update(body)
                        self._send_json(200, state.topics[tid])
                        return
                self._send_json(200, {"topic_id": tid, **body})
                return
            self._send_json(404, {"detail": "PUT not found"})

        def do_DELETE(self):
            path = urllib.parse.urlparse(self.path).path
            self._record_headers()
            if self._check_401():
                return
            if path.startswith("/api/v1/nl2sql/topics/"):
                tid = path[len("/api/v1/nl2sql/topics/"):]
                with state.lock:
                    state.topics.pop(tid, None)
                    state.messages.pop(tid, None)
                self._send_json(200, {"status": "ok"})
                return
            self._send_json(404, {"detail": "DELETE not found"})

    return Handler


SHADOW_HELPER_JS = r"""
window.__deepQuery = (root, selector) => {
  const queue = [root];
  while (queue.length) {
    const cur = queue.shift();
    if (!cur) continue;
    const hit = cur.querySelector ? cur.querySelector(selector) : null;
    if (hit) return hit;
    const nodes = cur.querySelectorAll ? cur.querySelectorAll('*') : [];
    for (const n of nodes) {
      if (n.shadowRoot) queue.push(n.shadowRoot);
    }
  }
  return null;
};
window.__deepQueryAll = (root, selector) => {
  const results = [];
  const queue = [root];
  while (queue.length) {
    const cur = queue.shift();
    if (!cur) continue;
    if (cur.querySelectorAll) {
      results.push(...cur.querySelectorAll(selector));
      for (const n of cur.querySelectorAll('*')) {
        if (n.shadowRoot) queue.push(n.shadowRoot);
      }
    }
  }
  return results;
};
window.__deepText = (root) => {
  if (!root) return '';
  let out = root.textContent || '';
  const nodes = root.querySelectorAll ? root.querySelectorAll('*') : [];
  for (const n of nodes) {
    if (n.shadowRoot) out += window.__deepText(n.shadowRoot);
  }
  return out;
};
"""


def run_suite(screenshots_dir: Path | None = None):
    if not (WIDGET_DIST_DIR / "dataagent-widget.bundle.js").is_file():
        raise RuntimeError(f"Missing built widget bundle at {WIDGET_DIST_DIR}; run `npm run build:widget` first.")
    if not (WIDGET_DIST_DIR / "style.css").is_file():
        raise RuntimeError(f"Missing built widget style.css at {WIDGET_DIST_DIR}.")

    state = MockDataAgentState()
    fixtures = {
        "/fixture/mock-backend.html": """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>Mock Backend Widget</title></head><body>
          <div id="inline-host" style="width:920px;height:680px;"></div>
          <script src="/widget/dataagent-widget.bundle.js"></script>
        </body></html>""",
        "/fixture/narrow-inline.html": """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>Narrow Inline Sidebar Regression</title></head><body style="margin:16px;background:#f8fafc;">
          <div id="narrow-inline-host" style="width:440px;height:680px;"></div>
          <script src="/widget/dataagent-widget.bundle.js"></script>
        </body></html>""",
        "/fixture/coexist.html": """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>SDK + Widget Coexist</title></head><body>
          <script type="module">
            import { defineAgentConversation } from '/sdk/index.js';
            defineAgentConversation();
            window.__sdkLoaded = true;
          </script>
          <script src="/widget/dataagent-widget.bundle.js" defer></script>
        </body></html>""",
    }

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state, fixtures))
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    report = {"chromium_version": "", "scenarios": {}}

    def snap(page, name):
        if screenshots_dir:
            screenshots_dir.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshots_dir / f"{name}.png"))

    def setup_example_routes(page):
        page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
        page.route("https://fonts.gstatic.com/**", lambda route: route.abort())
        page.route(
            "http://localhost:3001/widget/**",
            lambda route: route.continue_(url=route.request.url.replace("http://localhost:3001", base)),
        )

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            report["chromium_version"] = browser.version

            # ── 1. examples/widget/floating.html (+ dock left/right/floating) ──
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            setup_example_routes(page)
            page_errors = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            # Keep backend unreachable for demo-floating example's login gate / demo check
            page.goto(f"{base}/examples/widget/floating.html", wait_until="load")
            page.add_script_tag(content=SHADOW_HELPER_JS)
            page.wait_for_timeout(400)
            # floating.html has websiteId="demo-floating" without userId -> shows login gate when opened
            floating_res = page.evaluate("""async () => {
              const host = document.querySelector('[data-odw-widget-root]');
              const launcher = host.shadowRoot.querySelector('.odw-launcher');
              launcher.click();
              await new Promise(r => setTimeout(r, 200));
              const loginGate = Boolean(host.shadowRoot.querySelector('[data-testid="widget-login-required"]'));
              // Switch layout modes: docked-left -> docked-right -> floating
              window.DataAgentWidget.setPanelMode('docked-left');
              await new Promise(r => setTimeout(r, 80));
              const leftLayout = window.DataAgentWidget.getPanelLayout();
              window.DataAgentWidget.setPanelMode('docked-right');
              await new Promise(r => setTimeout(r, 80));
              const rightLayout = window.DataAgentWidget.getPanelLayout();
              window.DataAgentWidget.setPanelMode('floating');
              await new Promise(r => setTimeout(r, 80));
              const floatLayout = window.DataAgentWidget.getPanelLayout();
              return { loginGate, leftLayout, rightLayout, floatLayout };
            }""")
            assert floating_res["loginGate"] is True
            assert floating_res["leftLayout"]["side"] == "left" and floating_res["leftLayout"]["reservedWidth"] > 0
            assert floating_res["rightLayout"]["side"] == "right" and floating_res["rightLayout"]["reservedWidth"] > 0
            assert floating_res["floatLayout"]["mode"] == "floating" and floating_res["floatLayout"]["reservedWidth"] == 0
            snap(page, "example-floating")
            report["scenarios"]["example_floating"] = {"ok": True, "page_errors": page_errors, **floating_res}
            page.close()

            # ── 2. examples/widget/inline.html ──
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            setup_example_routes(page)
            page_errors = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(f"{base}/examples/widget/inline.html", wait_until="load")
            page.wait_for_timeout(400)
            inline_res = page.evaluate("""() => {
              const host = document.querySelector('#inline-widget-container [data-odw-widget-root]');
              return {
                mounted: Boolean(host),
                mode: host?.getAttribute('data-odw-widget-mode'),
                hasStylesheetLink: Boolean(host?.shadowRoot?.querySelector('link[rel="stylesheet"]')),
                hasLoginGate: Boolean(host?.shadowRoot?.querySelector('[data-testid="widget-login-required"]')),
              };
            }""")
            assert inline_res["mounted"] and inline_res["mode"] == "inline" and inline_res["hasStylesheetLink"]
            snap(page, "example-inline")
            report["scenarios"]["example_inline"] = {"ok": True, "page_errors": page_errors, **inline_res}
            page.close()

            # ── 3. examples/widget/api-demo.html (+ Ask modal + destroy/reinstall + demo mode) ──
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            setup_example_routes(page)
            page_errors = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(f"{base}/examples/widget/api-demo.html", wait_until="load")
            page.add_script_tag(content=SHADOW_HELPER_JS)
            page.wait_for_timeout(500)
            api_demo_res = page.evaluate("""async () => {
              // Destroy default script-installed instance and install a programmatic demo instance (no websiteId)
              window.DataAgentWidget.destroy();
              const removedAfterDestroy = !document.querySelector('[data-odw-widget-root]');
              const ctrl = window.DataAgentWidget.installWidget({
                displayMode: 'floating',
                agentId: 'demo',
                projectName: 'Demo 无后端验证',
                projectColor: '#6366f1',
                apiBaseUrl: 'http://127.0.0.1:1'
              });
              const events = [];
              ctrl.on('message:sent', (p) => events.push({ name: 'message:sent', p }));
              ctrl.on('message', (p) => events.push({ name: 'message', p }));
              ctrl.open({ draft: '预填草稿' });
              await new Promise(r => setTimeout(r, 350));
              const host = document.querySelector('[data-odw-widget-root]');
              const conv = host.shadowRoot.querySelector('dataagent-widget-conversation');
              const draftOk = conv?.value === '预填草稿';
              // Ask modal standalone path
              ctrl.ask('最近30天工作流发布次数趋势');
              await new Promise(r => setTimeout(r, 800));
              const askModalText = document.querySelector('[data-odw-ask-modal]')?.textContent || '';
              ctrl.closeAskModal();
              // Send a demo message via public API
              ctrl.sendMessage('Demo 测试问题');
              await new Promise(r => setTimeout(r, 400));
              const sentVisible = window.__deepText(host.shadowRoot).includes('Demo 测试问题');
              ctrl.cancel();
              await new Promise(r => setTimeout(r, 150));
              ctrl.destroy();
              return {
                removedAfterDestroy,
                draftOk,
                askModalOk: askModalText.includes('工作流发布趋势分析'),
                sentVisible,
                sentEventsCount: events.filter(e => e.name === 'message:sent').length
              };
            }""")
            assert api_demo_res["removedAfterDestroy"] and api_demo_res["draftOk"] and api_demo_res["askModalOk"] and api_demo_res["sentVisible"]
            report["scenarios"]["example_api_demo"] = {"ok": True, "page_errors": page_errors, **api_demo_res}
            page.close()

            # ── 4. Coexistence: SDK ESM first + Widget IIFE + multi-instance ──
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page_errors = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(f"{base}/fixture/coexist.html", wait_until="load")
            page.wait_for_function("window.__sdkLoaded === true && typeof window.DataAgentWidget?.installWidget === 'function'")
            coexist_res = page.evaluate(f"""async () => {{
              const a = window.DataAgentWidget.installWidget({{
                displayMode: 'floating', position: 'bottom-left',
                websiteId: 'site-a', userId: 'alice', agentId: 'agent-1',
                projectName: '实例A', apiBaseUrl: '{base}'
              }});
              const b = window.DataAgentWidget.installWidget({{
                displayMode: 'floating', position: 'bottom-right',
                websiteId: 'site-b', userId: 'bob', agentId: 'agent-1',
                projectName: '实例B', apiBaseUrl: '{base}'
              }});
              a.open({{ draft: 'A草稿' }});
              b.open({{ draft: 'B草稿' }});
              await new Promise(r => setTimeout(r, 300));
              const roots = [...document.querySelectorAll('[data-odw-widget-root]')];
              const convA = roots[0].shadowRoot.querySelector('dataagent-widget-conversation');
              const convB = roots[1].shadowRoot.querySelector('dataagent-widget-conversation');
              const isolated = convA.value === 'A草稿' && convB.value === 'B草稿';
              const distinctTags = Boolean(
                customElements.get('dataagent-conversation')
                && customElements.get('dataagent-widget-conversation')
                && customElements.get('dataagent-conversation') !== customElements.get('dataagent-widget-conversation')
              );
              a.destroy();
              b.destroy();
              return {{ count: roots.length, isolated, distinctTags, innerShadows: Boolean(convA.shadowRoot && convB.shadowRoot) }};
            }}""")
            assert coexist_res["count"] == 2 and coexist_res["isolated"] and coexist_res["distinctTags"] and coexist_res["innerShadows"] and not page_errors
            report["scenarios"]["coexist_multi_instance"] = {"ok": True, "page_errors": page_errors, **coexist_res}
            page.close()

            # ── 5. Full Mocked Backend Suite (History, Stream, Resume, Cards, Files, Charts, Queue, 401) ──
            state.reset()
            page = browser.new_page(viewport={"width": 1280, "height": 820})
            page_errors = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(f"{base}/fixture/mock-backend.html", wait_until="load")
            page.add_script_tag(content=SHADOW_HELPER_JS)

            # Mount inline widget against mock backend with authorized site + test user
            page.evaluate(f"""async () => {{
              window.__events = [];
              window.__fullscreenCtx = null;
              window.__ctrl = window.DataAgentWidget.installWidget({{
                displayMode: 'inline',
                containerId: 'inline-host',
                websiteId: 'site-auth',
                userId: 'tester-01',
                agentId: 'agent-real',
                projectName: '统一组件验证',
                projectColor: '#2563eb',
                apiBaseUrl: '{base}',
                onFullscreen: (ctx) => {{ window.__fullscreenCtx = ctx; }}
              }});
              for (const ev of ['message:sent', 'message:done', 'message:copied', 'message:feedback', 'login:required', 'error']) {{
                window.__ctrl.on(ev, (payload) => window.__events.push({{ ev, payload }}));
              }}
              await new Promise(r => setTimeout(r, 400));
            }}""")

            # 5a. Rich history (502 messages across 2 pages), charts, preview sandbox, auth file downloads, historical card disabled
            rich_res = page.evaluate("""async () => {
              const host = document.querySelector('[data-odw-widget-root]');
              const outer = host.shadowRoot;
              outer.querySelector('[data-testid="history-topic-topic-rich"]').click();
              await new Promise(r => setTimeout(r, 500));
              const conv = outer.querySelector('dataagent-widget-conversation');
              const inner = conv.shadowRoot;

              // Finished answers fold their process; the conclusion keeps one chart.
              const foldedToggles = inner.querySelectorAll('.dac-process-toggle').length;
              const foldedChartCount = inner.querySelectorAll('.chart-spec-view').length;
              inner.querySelectorAll('.dac-process-toggle').forEach(b => b.click());
              await new Promise(r => setTimeout(r, 300));

              const msgCount = inner.querySelectorAll('.dac-message').length;
              const chartCount = inner.querySelectorAll('.chart-spec-view').length;
              const extLink = inner.querySelector('.dac-bubble a[href="https://example.com"]');
              const extUntouched = Boolean(extLink && !extLink.hasAttribute('data-dac-file-path'));

              // Historical permission card must be disabled
              const histPermBtn = inner.querySelector('.v2-perm-btn');
              const histCardDisabled = !histPermBtn || Boolean(histPermBtn.disabled);

              // HTML sandbox preview
              const previewBtn = inner.querySelector('[data-action="preview"]');
              previewBtn?.click();
              await new Promise(r => setTimeout(r, 250));
              const frame = inner.querySelector('.dac-preview-frame');
              const sandboxAttr = frame ? frame.getAttribute('sandbox') : null;
              const srcdocHasHeading = frame ? (frame.getAttribute('srcdoc') || '').includes('安全沙箱预览') : false;
              inner.querySelector('.dac-preview-close')?.click();
              await new Promise(r => setTimeout(r, 100));

              // Trigger authenticated downloads from all 4 entry points
              // (intercept anchor.click to avoid native download dialogs)
              const origClick = HTMLAnchorElement.prototype.click;
              let downloadClicks = 0;
              HTMLAnchorElement.prototype.click = function() {
                if (this.hasAttribute('download')) { downloadClicks += 1; return; }
                return origClick.call(this);
              };
              try {
                // 1) Attachment card download (销售 报表.csv)
                const attLinks = [...inner.querySelectorAll('.dac-attachments a[data-dac-file-path]')];
                const csvAtt = attLinks.find(a => a.getAttribute('data-dac-file-path') === 'output/销售 报表.csv');
                csvAtt?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
                await new Promise(r => setTimeout(r, 150));

                // 2) Markdown workspace link (月报 汇总.csv)
                const mdLink = inner.querySelector('.dac-bubble a[data-dac-file-path="output/月报 汇总.csv"]');
                mdLink?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
                await new Promise(r => setTimeout(r, 150));

                // 3) Thinking block workspace link (思考 附件.txt)
                inner.querySelector('.dac-thinking-summary')?.click();
                await new Promise(r => setTimeout(r, 150));
                const thinkLink = inner.querySelector('.dac-thinking-content a[data-dac-file-path="output/思考 附件.txt"]');
                thinkLink?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
                await new Promise(r => setTimeout(r, 150));

                // 4) Tool export download (导出 报表.csv)
                inner.querySelector('.tool-output-head')?.click();
                await new Promise(r => setTimeout(r, 150));
                const expLink = inner.querySelector('.tool-export-download');
                expLink?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
                await new Promise(r => setTimeout(r, 150));
              } finally {
                HTMLAnchorElement.prototype.click = origClick;
              }

              return { foldedToggles, foldedChartCount, msgCount, chartCount, extUntouched, histCardDisabled, sandboxAttr, srcdocHasHeading, downloadClicks };
            }""")
            assert rich_res["msgCount"] == 502, f"Expected 502 paged messages, got {rich_res}"
            assert rich_res["foldedToggles"] >= 1, rich_res
            assert rich_res["foldedChartCount"] >= 1, rich_res
            assert rich_res["chartCount"] >= 2
            assert rich_res["extUntouched"] is True
            assert rich_res["histCardDisabled"] is True
            assert rich_res["sandboxAttr"] == "" and rich_res["srcdocHasHeading"] is True
            assert rich_res["downloadClicks"] == 4
            downloaded_paths = [h["rel_path"] for h in state.download_headers]
            for expected_path in ["output/预览报告.html", "output/销售 报表.csv", "output/月报 汇总.csv", "output/思考 附件.txt", "output/导出 报表.csv"]:
                assert expected_path in downloaded_paths, f"Missing auth download for {expected_path}: {downloaded_paths}"
            assert all(h["website_id"] == "site-auth" and h["user_id"] == "tester-01" and h["client"] == "widget" for h in state.download_headers)
            snap(page, "mock-rich-history")
            report["scenarios"]["mock_rich_history_and_files"] = {"ok": True, **rich_res, "download_count": len(state.download_headers)}

            # 5b. Empty topic first upload + send, AskUserQuestion retry, PlanCard approval -> acceptEdits
            state.fail_next_question = True
            cards_res = page.evaluate("""async () => {
              const host = document.querySelector('[data-odw-widget-root]');
              const outer = host.shadowRoot;
              outer.querySelector('[data-testid="new-conversation"]').click();
              await new Promise(r => setTimeout(r, 150));
              const conv = outer.querySelector('dataagent-widget-conversation');
              const inner = conv.shadowRoot;

              // Upload on empty topic -> lazy topic creation + upload
              const fileInput = inner.querySelector('input[type="file"]');
              const dt = new DataTransfer();
              dt.items.add(new File(['a,b\\n1,2'], '数据.csv', { type: 'text/csv' }));
              fileInput.files = dt.files;
              fileInput.dispatchEvent(new Event('change', { bubbles: true }));
              await new Promise(r => setTimeout(r, 250));
              const chipText = inner.querySelector('.dac-chip-name')?.textContent || '';

              // Send [ASK] with attachment
              conv.value = '[ASK] 请问维度';
              await new Promise(r => setTimeout(r, 80));
              inner.querySelector('[part~="send-button"]').click();
              for (let i = 0; i < 20 && !inner.querySelector('.dac-q-opt'); i++) {
                await new Promise(r => setTimeout(r, 80));
              }
              const questionCardShown = Boolean(inner.querySelector('.dac-q-card'));
              if (!questionCardShown) {
                return { chipText, questionCardShown, innerText: inner.textContent, err: inner.querySelector('.dac-upload-error')?.textContent || '' };
              }
              // First click fails (simulated 500), second succeeds
              inner.querySelector('.dac-q-opt').click();
              for (let i = 0; i < 15 && !inner.querySelector('.dac-q-failed'); i++) {
                await new Promise(r => setTimeout(r, 60));
              }
              const failedBannerShown = Boolean(inner.querySelector('.dac-q-failed'));
              inner.querySelector('.dac-q-opt').click();
              for (let i = 0; i < 25 && !inner.textContent.includes('已按天统计完成'); i++) {
                await new Promise(r => setTimeout(r, 80));
              }
              const askFinished = inner.textContent.includes('已按天统计完成');

              // Send [PLAN] and approve -> permission mode adopts acceptEdits
              conv.value = '[PLAN] 制定方案';
              await new Promise(r => setTimeout(r, 80));
              inner.querySelector('[part~="send-button"]').click();
              for (let i = 0; i < 20 && !inner.querySelector('.dac-plan-choice.primary'); i++) {
                await new Promise(r => setTimeout(r, 80));
              }
              const approveBtn = inner.querySelector('.dac-plan-choice.primary');
              const planShown = Boolean(approveBtn);
              approveBtn?.click();
              for (let i = 0; i < 25 && !inner.textContent.includes('计划已执行'); i++) {
                await new Promise(r => setTimeout(r, 80));
              }
              const modeAfterPlan = inner.querySelector('[data-control="permission-mode"]')?.getAttribute('data-value');
              const planFinished = inner.textContent.includes('计划已执行');

              return { chipText, questionCardShown, failedBannerShown, askFinished, planShown, modeAfterPlan, planFinished };
            }""")
            assert cards_res["chipText"] == "数据.csv", f"Upload failed: {cards_res}"
            assert cards_res["questionCardShown"] and cards_res["failedBannerShown"] and cards_res["askFinished"], f"Ask failed: {cards_res} deliver={state.deliver_calls} events={state.task_events}"
            assert cards_res["planShown"] and cards_res["modeAfterPlan"] == "acceptEdits" and cards_res["planFinished"], f"Plan failed: {cards_res}"
            snap(page, "mock-cards-and-upload")
            report["scenarios"]["mock_cards_and_upload"] = {"ok": True, **cards_res}

            # 5c. Shared queue: enqueue 2 items, edit with attachment, 立即 on non-head item + host sendMessage coexistence + detach/resume
            queue_res = page.evaluate("""async () => {
              const host = document.querySelector('[data-odw-widget-root]');
              const outer = host.shadowRoot;
              outer.querySelector('[data-testid="new-conversation"]').click();
              await new Promise(r => setTimeout(r, 150));
              const conv = outer.querySelector('dataagent-widget-conversation');
              const inner = conv.shadowRoot;

              // Start a held run
              conv.value = '[HOLD] 任务一';
              await new Promise(r => setTimeout(r, 50));
              inner.querySelector('[part~="send-button"]').click();
              await new Promise(r => setTimeout(r, 250));

              // Queue 2 items while running (2nd with attachment)
              conv.value = '队列甲';
              await new Promise(r => setTimeout(r, 30));
              inner.querySelector('[part~="send-button"]').click();
              await new Promise(r => setTimeout(r, 80));

              const fileInput = inner.querySelector('input[type="file"]');
              const dt = new DataTransfer();
              dt.items.add(new File(['q'], '队列附件.csv', { type: 'text/csv' }));
              fileInput.files = dt.files;
              fileInput.dispatchEvent(new Event('change', { bubbles: true }));
              await new Promise(r => setTimeout(r, 200));
              conv.value = '队列乙';
              await new Promise(r => setTimeout(r, 30));
              inner.querySelector('[part~="send-button"]').click();
              await new Promise(r => setTimeout(r, 100));

              // Edit 队列乙 -> restores both text and attachment, then re-queue it
              inner.querySelectorAll('[part~="queue-edit"]')[1].click();
              await new Promise(r => setTimeout(r, 80));
              const editRestoredText = conv.value === '队列乙';
              const editRestoredChip = inner.querySelector('.dac-chip-name')?.textContent === '队列附件.csv';
              inner.querySelector('[part~="send-button"]').click();
              await new Promise(r => setTimeout(r, 100));

              // Also send host outbound message while running -> must wait behind UI queue
              window.__ctrl.sendMessage('宿主排队消息');
              await new Promise(r => setTimeout(r, 100));

              // Click 立即 on non-head item (队列乙) -> cancels held run, sends 队列乙, then 队列甲, then 宿主排队消息
              inner.querySelectorAll('[part~="queue-send-now"]')[1].click();
              await new Promise(r => setTimeout(r, 1000));

              const finalText = inner.textContent;
              const queueRemaining = inner.querySelectorAll('[part~="queue-item"]').length;
              return { editRestoredText, editRestoredChip, queueRemaining, hasAllReplies: finalText.includes('队列乙') && finalText.includes('队列甲') && finalText.includes('宿主排队消息') };
            }""")
            assert queue_res["editRestoredText"] and queue_res["editRestoredChip"]
            assert queue_res["queueRemaining"] == 0 and queue_res["hasAllReplies"]
            assert len(state.cancel_calls) >= 1
            # Verify delivery order: 队列乙 before 队列甲 before 宿主排队消息
            delivered_contents = [d["content"] for d in state.deliver_calls]
            idx_yi = next(i for i, c in enumerate(delivered_contents) if "队列乙" in c)
            idx_jia = next(i for i, c in enumerate(delivered_contents) if "队列甲" in c)
            idx_host = next(i for i, c in enumerate(delivered_contents) if "宿主排队消息" in c)
            assert idx_yi < idx_jia < idx_host, f"Unexpected delivery order: {delivered_contents}"
            snap(page, "mock-queue-complete")
            report["scenarios"]["mock_queue_and_outbound"] = {"ok": True, **queue_res, "cancel_calls": len(state.cancel_calls)}

            # 5d. Backend 401 -> single login:required gate
            state.force_401 = True
            auth_res = page.evaluate("""async () => {
              const before = window.__events.filter(e => e.ev === 'login:required').length;
              const outer = document.querySelector('[data-odw-widget-root]').shadowRoot;
              outer.querySelector('[data-testid="history-topic-topic-rich"]').click();
              await new Promise(r => setTimeout(r, 300));
              const after = window.__events.filter(e => e.ev === 'login:required').length;
              const loginGateVisible = Boolean(outer.querySelector('[data-testid="widget-login-required"]'));
              return { loginEventsDelta: after - before, loginGateVisible };
            }""")
            assert auth_res["loginGateVisible"] is True and auth_res["loginEventsDelta"] == 1
            report["scenarios"]["mock_401_login_gate"] = {"ok": True, **auth_res}
            assert not page_errors, f"Unexpected page errors: {page_errors}"
            page.close()

            # ── 6. Narrow/Wide Inline History Sidebar & Floating Drawer Regression ──
            state.reset()
            page = browser.new_page(viewport={"width": 1280, "height": 820})
            page_errors = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(f"{base}/fixture/narrow-inline.html", wait_until="load")
            page.evaluate(f"""async () => {{
              window.__inlineCtrl = window.DataAgentWidget.installWidget({{
                displayMode: 'inline', containerId: 'narrow-inline-host', websiteId: 'site-auth', userId: 'tester-01',
                agentId: 'agent-real', projectName: '窄容器内联验证', projectColor: '#2563eb', apiBaseUrl: '{base}'
              }});
              await new Promise(r => setTimeout(r, 350));
            }}""")
            snap(page, "inline-440-collapsed")
            narrow_init = page.evaluate("""() => {
              const s = document.querySelector('#narrow-inline-host [data-odw-widget-root]').shadowRoot;
              return { sidebar: !!s.querySelector('.query-sidebar'), backdrop: !!s.querySelector('.query-sidebar-backdrop'),
                toggle: !!s.querySelector('[data-testid="inline-history-toggle"]'),
                convVisible: (s.querySelector('dataagent-widget-conversation')?.getBoundingClientRect().width || 0) > 300 };
            }""")
            assert narrow_init == {"sidebar": False, "backdrop": False, "toggle": True, "convVisible": True}, narrow_init

            page.evaluate("async () => { document.querySelector('#narrow-inline-host [data-odw-widget-root]').shadowRoot.querySelector('[data-testid=\"inline-history-toggle\"]').click(); await new Promise(r => setTimeout(r, 150)); }")
            snap(page, "inline-440-open")
            narrow_flow = page.evaluate("""async () => {
              const wait = (ms) => new Promise(r => setTimeout(r, ms));
              const hostBox = document.getElementById('narrow-inline-host');
              const s = hostBox.querySelector('[data-odw-widget-root]').shadowRoot;
              const openPos = getComputedStyle(s.querySelector('.query-sidebar')).position;
              const openMask = !!s.querySelector('.query-sidebar-backdrop');
              s.querySelector('[data-testid="history-topic-topic-rich"]').click(); await wait(250);
              const collapsedAfterSelect = !s.querySelector('.query-sidebar') && !s.querySelector('.query-sidebar-backdrop');
              s.querySelector('[data-testid="inline-history-toggle"]').click(); await wait(100);
              s.querySelector('.query-sidebar-backdrop').click(); await wait(100);
              const collapsedAfterMask = !s.querySelector('.query-sidebar') && !s.querySelector('.query-sidebar-backdrop');
              s.querySelector('[data-testid="inline-history-toggle"]').click(); await wait(100);
              s.querySelector('[data-testid="new-conversation"]').click(); await wait(100);
              const collapsedAfterNew = !s.querySelector('.query-sidebar');
              hostBox.style.width = '600px'; await wait(150);
              const boundary600Narrow = !s.querySelector('.query-sidebar') && !!s.querySelector('[data-testid="inline-history-toggle"]');
              hostBox.style.width = '800px'; await wait(150);
              const wideVisible = !!s.querySelector('.query-sidebar') && !s.querySelector('[data-testid="inline-history-toggle"]');
              const widePos = getComputedStyle(s.querySelector('.query-sidebar')).position;
              s.querySelector('[data-testid="history-topic-topic-rich"]').click(); await wait(200);
              const wideStaysOpen = !!s.querySelector('.query-sidebar');
              hostBox.style.width = '440px'; await wait(150);
              const shrunkToNarrow = !s.querySelector('.query-sidebar') && !!s.querySelector('[data-testid="inline-history-toggle"]');
              hostBox.style.width = '800px'; await wait(150);
              const restoredToWide = !!s.querySelector('.query-sidebar') && !s.querySelector('[data-testid="inline-history-toggle"]');
              return { openPos, openMask, collapsedAfterSelect, collapsedAfterMask, collapsedAfterNew, boundary600Narrow, wideVisible, widePos, wideStaysOpen, shrunkToNarrow, restoredToWide };
            }""")
            assert narrow_flow["openPos"] == "absolute" and narrow_flow["openMask"] and narrow_flow["widePos"] != "absolute", narrow_flow
            assert all(narrow_flow[k] for k in ("collapsedAfterSelect", "collapsedAfterMask", "collapsedAfterNew", "boundary600Narrow", "wideVisible", "wideStaysOpen", "shrunkToNarrow", "restoredToWide")), narrow_flow
            snap(page, "inline-800-wide")

            floating_check = page.evaluate(f"""async () => {{
              window.__inlineCtrl.destroy();
              const ctrl = window.DataAgentWidget.installWidget({{ displayMode: 'floating', websiteId: 'site-auth', userId: 'tester-01', agentId: 'agent-real', projectName: '悬浮面板验证', apiBaseUrl: '{base}' }});
              ctrl.open(); await new Promise(r => setTimeout(r, 300));
              const s = document.querySelector('[data-odw-widget-root]').shadowRoot;
              const initClosed = !s.querySelector('.query-sidebar') && !s.querySelector('[data-testid="inline-history-toggle"]');
              s.querySelector('.odw-history-toggle').click(); await new Promise(r => setTimeout(r, 150));
              const opened = !!s.querySelector('.query-sidebar') && !!s.querySelector('.query-sidebar-backdrop') && !s.querySelector('[data-testid="inline-history-toggle"]');
              s.querySelector('.query-sidebar-backdrop').click(); await new Promise(r => setTimeout(r, 150));
              return {{ initClosed, opened, closedByMask: !s.querySelector('.query-sidebar') }};
            }}""")
            assert floating_check == {"initClosed": True, "opened": True, "closedByMask": True}, floating_check
            snap(page, "floating-panel")
            report["scenarios"]["inline_narrow_wide_and_floating_sidebar"] = {"ok": True, **narrow_init, **narrow_flow, **floating_check}
            assert not page_errors, f"Unexpected page errors: {page_errors}"
            page.close()

            browser.close()
    finally:
        server.shutdown()

    return report


def main():
    parser = argparse.ArgumentParser(description="Browser regression suite for dist/widget")
    parser.add_argument("--screenshots-dir", type=Path, default=None, help="Optional directory to save screenshots")
    args = parser.parse_args()
    report = run_suite(screenshots_dir=args.screenshots_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
