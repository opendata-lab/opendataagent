from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from config import get_settings, resolve_run_limits
from core.experience import INJECTION_FOLDER, active_experiences_for, build_injection, injection_eligibility
from core.agent_profile_service import normalize_agent_snapshot, normalize_permission_mode
from core.agent_runtime import (_build_system_prompt, _build_mcp_servers, _build_provider_env,
    resolve_agent_skill_runtime, resolve_enabled_skill_runtime, resolve_runtime_provider_selection)
from core.context_governance import build_governance_settings
from core import live_events
from core.interaction_policy import plan_deadline, question_deadline
from core.main_assistant import (
    NO_AVAILABLE_AGENT_MESSAGE,
    DelegationBudgetExhaustedError,
    DelegationDeniedError,
    DelegationError,
    build_delegation_resume_prompt,
    build_delegation_system_prompt,
    validate_delegation_tool_args,
)
from core.pi_event_writer import PiEventWriter
from core.pi_runtime import PiRunContext, accumulate_usage, execute_pi_run
from core.sandbox_config import build_sandbox_config, sync_topic_skills_dir
from core.sandbox_lease import SegmentLeaseHandler, get_sandbox_lease_store
from core.sandbox_lifecycle import remove_docker_container_async, stop_docker_process_group
from core.topic_task_store import get_topic_task_store
from core.topic_workspace import prepare_topic_workspace
from core.task_status import from_engine_outcome

logger = logging.getLogger(__name__)


@dataclass
class TaskExecutionInput:
    """One NL2SQL run's execution contract, assembled by the coordinator/submission layer.

    Timeout fields are persisted at submission time (see ``resolve_task_timeouts``);
    a task carrying ``0``/``None`` falls back to the deployment defaults.

    Fields:
        task_id / topic_id: identity of this run and its conversation topic.
        question: the user prompt for this run.
        history: prior turns, used only when the topic has no session checkpoint.
        provider_id / model: selected runtime provider and model id.
        timeout_seconds: submission-time total budget; waits on cards are not
            counted, and elapsed time accumulates across execution segments.
        sql_read_timeout_seconds: per read-query budget exposed to skill SQL tools.
        sql_write_timeout_seconds: per write-statement budget.
        agent_snapshot: frozen agent profile (skills, data scope, max_turns, ...).
        permission_mode: write/high-risk confirmation policy for this run.
        runtime_limits: effective control-plane budgets carried through the
            internal sandbox protocol; public requests cannot set this field.
        workspace_before: workspace snapshot taken when the task first started,
            so attachments are diffed across all of its segments.
    """

    task_id: str
    topic_id: str
    question: str
    history: list[dict[str, str]]
    provider_id: str
    model: str
    timeout_seconds: int | None = None
    sql_read_timeout_seconds: int | None = None
    sql_write_timeout_seconds: int | None = None
    agent_snapshot: dict[str, Any] | None = None
    user_id: int | None = None
    permission_mode: str | None = None
    # Internal control-plane -> child contract, not a public request override.
    runtime_limits: dict[str, int] | None = None
    workspace_before: dict[str, tuple[int, str]] | None = None
    # False when nobody can answer questions or approve operations (MCP).
    interactive: bool = True
    # Trusted control-plane delegation state; never populated from user input.
    delegation_config: dict[str, Any] | None = None
    routing: dict[str, Any] | None = None
    parent_budget: dict[str, int] | None = None


@dataclass
class TaskExecutionResult:
    task_status: str
    content: str
    usage: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    provider_id: str = ""
    model: str = ""
    delegated_child_task_id: str | None = None


async def _execute_task_stream(params: TaskExecutionInput, *,
    is_cancel_requested: Callable[[], Awaitable[Any] | Any] | None = None,
) -> TaskExecutionResult:
    cfg = get_settings()
    store = get_topic_task_store()
    target = resolve_runtime_provider_selection(params.provider_id, params.model)
    provider_id = str(target.get("provider_id") or "")
    model = str(target.get("model") or "")
    api_format = str(target.get("api_format") or "/v1/messages")
    snapshot = normalize_agent_snapshot(params.agent_snapshot) if params.agent_snapshot else None
    skills = resolve_agent_skill_runtime(snapshot, resolve_enabled_skill_runtime())
    roots = dict(skills.get("enabled_roots") or {})
    workspace = prepare_topic_workspace(params.topic_id, list(roots), allow_empty=True)
    saved = store.get_session_checkpoint(params.topic_id)
    state = dict(saved["state"]) if saved and saved["task_id"] == params.task_id else {}
    previous_usage = dict(state.get("usage") or {})
    child_usage = dict((params.routing or {}).get("child_usage") or {})
    interaction = state.get("interaction") or {}
    pending_result = (params.routing or {}).get("pending_result")
    consume_delegation_no: int | None = None
    prompt = params.question
    operation = None
    if interaction:
        if not interaction.get("result"):
            raise ValueError("Session is still waiting for an answer")
        prompt = json.dumps({"request_id":interaction["request_id"],"kind":interaction["kind"],
            "user_response":interaction["result"]},ensure_ascii=False)
        if interaction["kind"] == "permission" and interaction["result"].get("decision") == "allow":
            operation = store.claim_confirmed_operation(topic_id=params.topic_id,task_id=params.task_id,request_id=interaction["request_id"])
    elif isinstance(pending_result, dict) and pending_result:
        include_original = (
            str((params.routing or {}).get("mode") or "") in {"directed", "quote"}
            and not (saved and saved["task_id"] == params.task_id)
        )
        prompt = build_delegation_resume_prompt(
            pending_result=pending_result,
            original_question=params.question,
            include_original_question=include_original,
        )
        consume_delegation_no = int(pending_result.get("delegation_no") or 0) or None
    limits = params.runtime_limits or resolve_run_limits(cfg,
        agent_max_turns=int((snapshot or {}).get("max_turns") or 0),total_timeout_seconds=params.timeout_seconds)
    limits = dict(limits)
    if params.parent_budget:
        if params.parent_budget.get("max_turns") is not None:
            limits["max_turns"] = min(limits["max_turns"], int(params.parent_budget["max_turns"]))
        if params.parent_budget.get("max_tool_calls") is not None:
            limits["max_tool_calls"] = min(limits["max_tool_calls"], int(params.parent_budget["max_tool_calls"]))
    total_elapsed = float(previous_usage.get("elapsed_seconds", 0)) + float(child_usage.get("elapsed_seconds", 0))
    total_turns = int(previous_usage.get("turns", 0)) + int(child_usage.get("turns", 0))
    total_tool_calls = int(previous_usage.get("tool_calls", 0)) + int(child_usage.get("tool_calls", 0))
    limits["total_timeout_seconds"] -= math.ceil(total_elapsed)
    limits["max_turns"] -= total_turns
    limits["max_tool_calls"] -= total_tool_calls
    if min(limits["total_timeout_seconds"],limits["max_turns"]) <= 0 or limits["max_tool_calls"] < 0:
        raise ValueError("PI_LIMIT_EXCEEDED: cumulative task budget exhausted")
    limits["bash_timeout_seconds"] = min(limits["bash_timeout_seconds"],limits["total_timeout_seconds"])
    # Plan, accept-edits and bypass are choices a person makes for a session.
    mode = normalize_permission_mode(params.permission_mode) if params.interactive else "default"
    plan_approved = bool(state.get("plan_approved"))
    runtime_env = {"TZ": cfg.dataagent_timezone, "DATAAGENT_PYTHON_BIN":"/usr/local/bin/python", "SKILLS_ROOT_DIR":"/opt/skills",
        "DATAAGENT_SKILL_ROOT": "/opt/skills/" + str(skills.get("primary_folder") or ""),
        "DATAAGENT_ENABLED_SKILLS": ",".join(roots),
        "DATAAGENT_ENABLED_SKILL_ROOTS":json.dumps({name:f"/opt/skills/{name}" for name in roots}),
        "DATAAGENT_PLAN_STATE":"approved" if plan_approved or mode != "plan" else "pending",
        "DATAAGENT_ORIGINAL_QUESTION":params.question,
        "DATAAGENT_SQL_READ_TIMEOUT_SECONDS":str(min(params.sql_read_timeout_seconds or limits["total_timeout_seconds"],limits["total_timeout_seconds"])),
        "DATAAGENT_SQL_WRITE_TIMEOUT_SECONDS":str(min(params.sql_write_timeout_seconds or 60,limits["total_timeout_seconds"]))}
    runtime_env.update((snapshot or {}).get("env_vars") or {})
    run_id = uuid.uuid4().hex
    injection_prompt = ""
    experience_files: dict[str, str] = {}
    agent_id = str((snapshot or {}).get("agent_id") or "")
    eligible, _reason = injection_eligibility(
        agent_id,
        injection_enabled=bool(cfg.dataagent_experience_injection_enabled),
    )
    if eligible:
        try:
            if INJECTION_FOLDER in roots:
                raise ValueError("Reserved injection mount name is already used by a skill")
            items = await asyncio.to_thread(active_experiences_for, agent_id)
            built = build_injection(items)
            injection_prompt = built["prompt"]
            experience_files = built["files"]
        except Exception:
            # Advisory entries must not make the task unavailable.
            logger.warning("experience.inject_failed task_id=%s agent_id=%s", params.task_id, agent_id, exc_info=True)
    known_lease = await asyncio.to_thread(store.get_sandbox_lease, params.topic_id) if hasattr(store, "get_sandbox_lease") else None
    sandbox, results = build_sandbox_config(
        cfg, run_id=run_id, workspace=workspace,
        known_sandbox_id=(known_lease or {}).get("sandbox_id"),
        has_skills=bool(roots or experience_files), env=runtime_env,
    )
    skills_dir = workspace.parent / "skills"
    lease_handler = SegmentLeaseHandler(
        topic_id=params.topic_id, run_id=run_id,
        lease_ttl_seconds=int(getattr(cfg, "dataagent_sandbox_lease_ttl_seconds", 60) or 60),
        store=get_sandbox_lease_store(),
        on_acquired=lambda: sync_topic_skills_dir(skills_dir, roots, experience_files),
        on_verify_stop=lambda sbx_id, old_run: stop_docker_process_group(sbx_id, key="ODA_RUN_ID", value=old_run),
        on_cleanup_sandbox=lambda _prov, sbx_id: remove_docker_container_async(sbx_id),
    )
    provider_env = _build_provider_env(api_format,api_key=str(target.get("api_key") or ""),
        auth_token=str(target.get("auth_token") or ""),base_url=str(target.get("base_url") or ""))
    system_prompt = _build_system_prompt(skills,snapshot)
    if not saved and params.history:
        system_prompt += "\nHistorical result caches at workspace/.dataagent/results were migrated to /mnt/results with the same filenames."
    system_prompt += injection_prompt
    if mode == "plan" and not plan_approved:
        system_prompt += "\n" + (Path(__file__).parents[1]/"prompts/plan_mode.md").read_text()
    if not params.interactive:
        system_prompt += "\n" + (Path(__file__).parents[1]/"prompts/non_interactive_mode.md").read_text()
    if params.delegation_config and params.delegation_config.get("enabled"):
        system_prompt += "\n\n" + build_delegation_system_prompt(
            params.delegation_config.get("candidates") or [],
            remaining=int(params.delegation_config.get("remaining") or 0),
        )
    await asyncio.to_thread(store.record_task_system_prompt,params.task_id,system_prompt)
    approved_tools = (
        await asyncio.to_thread(store.get_topic_approved_tools, params.topic_id)
        if params.interactive
        else []
    )
    servers = _build_mcp_servers(cfg,(snapshot or {}).get("mcp_server_ids"),agent_snapshot=snapshot)
    ctx = PiRunContext(task_id=params.task_id,topic_id=params.topic_id,run_id=run_id,
        provider_id=provider_id,api_format=api_format,model=model,system_prompt=system_prompt,
        messages=[],history=params.history if not saved else [],prompt=prompt,project_cwd=workspace,
        provider_env=provider_env,runtime_env=runtime_env,sandbox=sandbox,results_dir=str(results),
        session_checkpoint={key:saved[key] for key in ("header","entries","leaf_id")} if saved else None,
        plan_approved=plan_approved,resume_operation=operation,permission_mode=mode,
        approved_tools=approved_tools,
        sandbox_tools=(snapshot or {}).get("sandbox_tools", []),
        mcp_tool_selection=(snapshot or {}).get("mcp_tool_selection", {}),
        delegation=params.delegation_config if (params.delegation_config and params.delegation_config.get("enabled")) else None,
        turn_offset=int(previous_usage.get("turns",0)),
        allow_questions=cfg.dataagent_ask_user_question_enabled,
        interactive=params.interactive,
        skills=[{"name":name,"root_path":f"/opt/skills/{name}"} for name in roots],
        mcp_servers=[{"name":name,**conf} for name,conf in servers.items()],
        max_output_tokens=target.get("max_output_tokens"),context_window=target.get("context_window"),
        governance_settings=build_governance_settings(cfg,provider_env),**limits)
    writer = PiEventWriter(store,params.task_id,params.topic_id,initial_turn_index=int(previous_usage.get("turns",0)))
    delegation_outcome: dict[str, Any] = {}

    async def commit(checkpoint,request,elapsed,token_usage,*,allow_cancel_requested=False):
        next_state = {"plan_approved":plan_approved,"usage":{
            "elapsed_seconds":previous_usage.get("elapsed_seconds",0)+elapsed,
            "turns":previous_usage.get("turns",0)+int(checkpoint.get("turns") or 0),
            "tool_calls":previous_usage.get("tool_calls",0)+int(checkpoint.get("tool_calls") or 0),
            "tokens":accumulate_usage(previous_usage.get("tokens"),token_usage)},
            "workspace_before":params.workspace_before}
        if request and request.get("kind") == "delegate":
            try:
                target_name, sub_task = validate_delegation_tool_args(request.get("payload"))
                handoff = await asyncio.to_thread(
                    store.accept_delegation,
                    parent_task_id=params.task_id,
                    target_agent_name=target_name,
                    sub_prompt=sub_task,
                    tool_call_id=str((request.get("payload") or {}).get("tool_call_id") or ""),
                    request_id=str(request.get("request_id") or ""),
                    checkpoint=checkpoint,
                    expected_version=int((saved or {}).get("version", 0)),
                    state=next_state,
                    turn_index=writer.turn_index,
                    consume_delegation_no=consume_delegation_no,
                )
                delegation_outcome["child_task_id"] = str(handoff.get("child_task_id") or "")
            except DelegationError as exc:
                delegation_outcome["error"] = exc
            return
        card = None
        if request:
            kind = request["kind"]; data=request["payload"]; request_id=request["request_id"]
            if kind not in {"question","plan","permission"}: raise ValueError("Invalid interaction kind")
            next_state["interaction"] = request
            if kind == "question":
                deadline = question_deadline(cfg).iso
                card={"record_type":"question_request","data":{"request_id":request_id,"questions":data["questions"],"deadline_at":deadline}}
            else:
                deadline = plan_deadline(cfg,snapshot).iso if kind == "plan" else ""
                annotations = data.get("annotations") if isinstance(data.get("annotations"), dict) else {}
                destructive = kind != "plan" and annotations.get("destructiveHint") is True
                tool_name = "ExitPlanMode" if kind == "plan" else data["tool_name"]
                display_name = data.get("tool_title") or tool_name
                card={"record_type":"permission_request","data":{"request_id":request_id,
                    "tool_name":tool_name,
                    "risk_level":"plan" if kind == "plan" else "high",
                    "title":"请确认执行计划" if kind == "plan" else f"{display_name} 需要你确认",
                    "summary":data.get("plan") or display_name,
                    "payload_preview":data,"deadline_at":deadline,
                    "destructive":destructive}}
                if data.get("tool_call_id"): card["data"]["tool_call_id"]=str(data["tool_call_id"])
                if data.get("tool_title"): card["data"]["tool_title"]=data["tool_title"]
                if kind == "plan": next_state["plan_approved"]=False
            next_state["interaction"]["deadline_at"] = deadline
        commit_kwargs: dict[str, Any] = {
            "task_id": params.task_id,
            "checkpoint": checkpoint,
            "expected_version": int((saved or {}).get("version", 0)),
            "state": next_state,
            "card": card,
            "turn_index": writer.turn_index,
            "allow_cancel_requested": allow_cancel_requested,
        }
        if consume_delegation_no is not None:
            commit_kwargs["consume_delegation_no"] = consume_delegation_no
        await asyncio.to_thread(store.commit_session_segment, **commit_kwargs)

    async def operation_result(payload):
        await asyncio.to_thread(store.save_confirmed_operation_result,topic_id=params.topic_id,task_id=params.task_id,
            request_id=payload["request_id"],result=payload["result"])

    async def cancelled():
        if is_cancel_requested is None: return None
        value=is_cancel_requested()
        return await value if inspect.isawaitable(value) else value

    live_events.open_channel(params.task_id,writer.open_blocks_snapshot)
    try:
        outcome = await execute_pi_run(ctx,writer=writer,cancel_reason=cancelled,segment_handler=commit,operation_handler=operation_result,lease_handler=lease_handler)
    finally:
        live_events.close_channel(params.task_id)
    if delegation_outcome.get("error") is not None:
        exc = delegation_outcome["error"]
        total_usage = accumulate_usage(previous_usage.get("tokens"), outcome.usage) or None
        if isinstance(exc, DelegationDeniedError):
            return TaskExecutionResult(
                task_status="error",
                content=NO_AVAILABLE_AGENT_MESSAGE,
                usage=total_usage,
                error={"code": "agent_access_denied", "message": NO_AVAILABLE_AGENT_MESSAGE},
                provider_id=provider_id,
                model=model,
            )
        if isinstance(exc, DelegationBudgetExhaustedError):
            return TaskExecutionResult(
                task_status="error",
                content="单轮执行超时",
                usage=total_usage,
                error={"code": "PI_RUN_TIMEOUT", "message": "单轮执行超时"},
                provider_id=provider_id,
                model=model,
            )
        return TaskExecutionResult(
            task_status="error",
            content=str(exc),
            usage=total_usage,
            error={"code": "delegation_invalid", "message": str(exc)},
            provider_id=provider_id,
            model=model,
        )
    return TaskExecutionResult(task_status="parked" if outcome.terminal_status=="parked" else from_engine_outcome(outcome.terminal_status),
        content=outcome.answer or outcome.error_message,usage=accumulate_usage(previous_usage.get("tokens"),outcome.usage) or None,
        error={"code":outcome.error_code,"message":outcome.error_message} if outcome.error_code else None,
        provider_id=provider_id,model=model,
        delegated_child_task_id=delegation_outcome.get("child_task_id") or None)


async def execute_task_stream(params: TaskExecutionInput, *, is_cancel_requested=None) -> TaskExecutionResult:
    from core.agent_identity import _identity, set_execution_identity
    token = set_execution_identity(params)
    try:
        return await _execute_task_stream(params,is_cancel_requested=is_cancel_requested)
    finally:
        _identity.reset(token)
