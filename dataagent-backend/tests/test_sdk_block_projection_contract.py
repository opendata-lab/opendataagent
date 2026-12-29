"""Contract test: backend SDK-record projection matches the shared golden fixtures.

The SDK-record -> rendered-block projection now lives in exactly two places:

* backend ``topic_task_store._project_sdk_records`` (history / eval evidence)
* frontend ``v2StreamParser.processV2Record`` (live streaming)

Both must turn the same ``records`` into the same canonical block list. This test
locks the backend side against ``contracts/sdk-block-projection/cases.json``;
``sdkBlockProjection.contract.spec.js`` locks the frontend side against the same file.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.topic_task_store import _project_sdk_records

_CASES_PATH = Path(__file__).resolve().parents[2] / "contracts" / "sdk-block-projection" / "cases.json"


def _load_cases() -> list[dict[str, Any]]:
    data = json.loads(_CASES_PATH.read_text(encoding="utf-8"))
    return list(data.get("cases") or [])


def _to_canonical(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize backend projection blocks to the shared canonical shape."""
    canonical: list[dict[str, Any]] = []
    for block in blocks:
        btype = block.get("type")
        if btype == "tool_use":
            canonical.append(
                {
                    "kind": "tool_use",
                    "tool_name": block.get("tool_name"),
                    **({"tool_title": block["tool_title"]} if "tool_title" in block else {}),
                    "input": block.get("input"),
                    "output": block.get("output"),
                    "is_error": bool(block.get("is_error")),
                    **({"awaiting_approval": True} if block.get("awaiting_approval") else {}),
                    **({"approval_status": block["approval_status"]} if block.get("approval_status") else {}),
                }
            )
        elif btype == "permission_request":
            canonical.append(
                {
                    "kind": "permission_request",
                    "tool_name": block.get("tool_name"),
                    **({"tool_title": block["tool_title"]} if "tool_title" in block else {}),
                    **({"tool_call_id": block["tool_call_id"]} if block.get("tool_call_id") else {}),
                    **({"destructive": bool(block["destructive"])} if "destructive" in block else {}),
                    "risk_level": block.get("risk_level"),
                    "title": block.get("title"),
                    "summary": block.get("summary"),
                    "decision": block.get("decision"),
                    **{k: block[k] for k in ("child_task_id", "child_topic_id", "agent_id", "agent_name") if block.get(k)},
                }
            )
        elif btype == "question_request":
            canonical.append(
                {
                    "kind": "question_request",
                    "request_id": block.get("request_id"),
                    "questions": block.get("questions") or [],
                    "answered": bool(block.get("answered")),
                    "answers": block.get("answers") or [],
                    **{k: block[k] for k in ("child_task_id", "child_topic_id", "agent_id", "agent_name") if block.get(k)},
                }
            )
        elif btype == "delegation":
            canonical.append(
                {
                    "kind": "delegation",
                    "delegation_no": int(block.get("delegation_no") or 0),
                    "agent_id": block.get("agent_id") or "",
                    "agent_name": block.get("agent_name") or "",
                    "child_topic_id": block.get("child_topic_id") or "",
                    "child_task_id": block.get("child_task_id") or "",
                    "status": block.get("status") or "running",
                    **({"task": block["task"]} if block.get("task") else {}),
                    **({"truncated": bool(block["truncated"])} if "truncated" in block else {}),
                }
            )
        else:
            kind = "text" if btype == "main_text" else str(btype or "")
            text = str(block.get("text") or "")
            if not text.strip():
                continue
            canonical.append({"kind": kind, "text": text})
    return canonical


def test_contract_fixtures_exist() -> None:
    cases = _load_cases()
    assert cases, f"no projection contract cases found at {_CASES_PATH}"


def test_backend_projection_matches_golden_fixtures() -> None:
    for case in _load_cases():
        projected = _project_sdk_records(case["records"])["blocks"]
        assert _to_canonical(projected) == case["expected"], f"case mismatch: {case.get('name')}"


def test_backend_projection_updates_delegation_card_in_place_and_preserves_projected_card_child_ids() -> None:
    records = [
        {"seq_id": 1, "record_type": "delegation", "event_type": None, "data": {
            "delegation_no": 1, "status": "running", "agent_id": "agent_odw",
            "agent_name": "ODW开发", "child_topic_id": "topic_c1", "child_task_id": "task_c1", "task": "创建任务",
        }},
        {"seq_id": 2, "record_type": "permission_request", "event_type": None, "data": {
            "request_id": "req-1", "tool_name": "create_task", "risk_level": "high",
            "title": "创建任务 需要你确认", "summary": "create_task",
            "child_task_id": "task_c1", "child_topic_id": "topic_c1",
            "agent_id": "agent_odw", "agent_name": "ODW开发",
        }},
        {"seq_id": 3, "record_type": "permission_decision", "event_type": None, "data": {
            "request_id": "req-1", "decision": "allow", "source": "user", "child_task_id": "task_c1",
        }},
        {"seq_id": 4, "record_type": "delegation", "event_type": None, "data": {
            "delegation_no": 1, "status": "finished", "agent_id": "agent_odw",
            "agent_name": "ODW开发", "child_topic_id": "topic_c1", "child_task_id": "task_c1", "truncated": False,
        }},
    ]
    projected = _project_sdk_records(records)
    assert projected["resume_after_seq"] == 4
    blocks = projected["blocks"]
    assert len(blocks) == 2
    assert blocks[0]["type"] == "delegation"
    assert blocks[0]["child_task_id"] == "task_c1"
    assert blocks[0]["status"] == "finished"
    assert blocks[0]["delegation_no"] == 1
    assert blocks[1]["type"] == "permission_request"
    assert blocks[1]["child_task_id"] == "task_c1"
    assert blocks[1]["child_topic_id"] == "topic_c1"
    assert blocks[1]["agent_name"] == "ODW开发"
    assert blocks[1]["decision"] == "allow"
