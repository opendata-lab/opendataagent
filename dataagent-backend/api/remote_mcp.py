"""A published assistant as a Streamable HTTP MCP server.

Each tool is a thin shell over the same store and submission path the web chat
uses: the caller's token maps to their platform account via ``core.accounts``,
conversations are their ordinary conversations, and a question becomes an
ordinary task that simply cannot ask anything back (interactive=False).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from contextvars import ContextVar
from functools import wraps
from time import monotonic
from typing import Annotated, Any, Literal
from urllib.parse import quote

import pymysql
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field, StringConstraints, field_validator
from starlette.requests import Request as StarletteRequest
from starlette.responses import JSONResponse
from starlette.routing import Route, Router

from api.topic_file_response import topic_file_response
from core import remote_mcp_policy as policy
from core import remote_mcp_tokens as tokens
from core.accounts import (
    AccountContext,
    AgentAccessDeniedError,
    User,
    authenticate_mcp_request,
    require_agent_access,
    current_user,
)
from core.agent_profile_service import build_agent_snapshot
from core.task_status import ACTIVE_TASK_STATUSES
from core.task_submission_service import cancel_task, submit_message_task
from core.topic_task_store import get_topic_task_store

router = APIRouter()
logger = logging.getLogger(__name__)
# (agent ID, store context dict, the public origin the caller used)
_caller: ContextVar[tuple[str, dict[str, Any], str]] = ContextVar("published_mcp_caller")
Identifier = Annotated[str, Field(min_length=1, max_length=64)]
RequestKey = Annotated[str, Field(min_length=8, max_length=128)]
Question = Annotated[str, Field(min_length=1, max_length=16384)]
Page = Annotated[int, Field(ge=1, le=10000)]
PageSize = Annotated[int, Field(ge=1, le=30)]
Search = Annotated[str, Field(max_length=100)]
ToolResult = Annotated[CallToolResult, dict[str, Any]]
WAIT_SECONDS = 25.0
WAIT_POLL_SECONDS = 5.0
CANCEL_WAIT_SECONDS = 5.0
CANCEL_POLL_SECONDS = 0.25
_PUBLIC_STATUS = {"finished": "answered", "error": "failed", "suspended": "cancelled"}
_TOKEN_MANAGEMENT_PATH = "/api/v1/dataagent/mcp-tokens"
_MCP_AUTH_MESSAGES = {
    401: "访问令牌无效或已过期。请检查令牌，必要时重新创建并更新客户端配置。",
    403: "无法从当前地址调用助手。请重新复制 DataAgent 中的 MCP 配置。",
    404: "找不到可访问的助手。请重新复制助手配置，或联系管理员确认访问权限。",
}


def _result(payload: dict[str, Any], *, is_error: bool = False) -> ToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
        structuredContent=payload,
        isError=is_error,
    )


def _error(code: str, message: str, next_step: str, **extra: Any) -> ToolResult:
    return _result(
        {"status": "failed", "error": {"code": code, "message": message, "next_step": next_step}, **extra},
        is_error=True,
    )


def _expected_error(exc: policy.RemoteMcpError) -> ToolResult:
    return _error(exc.code, str(exc), exc.next_step or "请重试。如仍失败，请联系管理员。")


def _with_tool_errors(tool):
    @wraps(tool)
    async def call(*args, **kwargs) -> ToolResult:
        try:
            return await tool(*args, **kwargs)
        except Exception:
            logger.exception("MCP tool failed name=%s", tool.__name__)
            return _error("service_error", "暂时无法完成请求。", "请稍后重试。如仍失败，请联系管理员。")

    return call


def _thread(thread_id: str) -> dict[str, Any]:
    agent_id, context, _ = _caller.get()
    topic = get_topic_task_store().get_topic(thread_id, context=context)
    if not topic or topic.get("agent_id") != agent_id:
        raise policy.RemoteMcpError(
            "not_found", "找不到可访问的会话。", next_step="请从当前助手的会话列表重新选择。",
        )
    return topic


def _file_url(topic_id: str, rel_path: str) -> str:
    agent_id, _, origin = _caller.get()
    return f"{origin}{policy.PREFIX}/{agent_id}/threads/{topic_id}/files/{quote(rel_path)}"


def _run_task(run_id: str) -> dict[str, Any]:
    agent_id, context, _ = _caller.get()
    task = get_topic_task_store().get_task(run_id, context=context)
    if not task or task["agent_id"] != agent_id:
        raise policy.RemoteMcpError(
            "not_found", "找不到可访问的任务。", next_step="请使用当前助手返回的任务编号查询。",
        )
    return task


def _run_result(task: dict[str, Any]) -> dict[str, Any]:
    run_id, topic_id = task["task_id"], task["topic_id"]
    ids = {"run_id": run_id, "thread_id": topic_id}
    status = str(task.get("task_status") or "")
    if status in ACTIVE_TASK_STATUSES:
        return {**ids, "status": "in_progress", "retry_after_ms": 2000}
    page = get_topic_task_store().list_topic_messages_page(
        topic_id=topic_id, page=1, page_size=50, order="desc", context=_caller.get()[1],
    )
    answer = next((m for m in page["items"] if m.get("task_id") == run_id and m.get("sender_type") == "assistant"), {})
    result = {**ids, "status": _PUBLIC_STATUS.get(status, "failed"), "message_id": answer.get("message_id", ""),
              "answer": answer.get("content", "") if status == "finished" else ""}
    if status == "finished":
        result["files"] = [{"name": item.get("name"), "rel_path": item.get("rel_path"), "size": item.get("size"),
                            "download_url": _file_url(topic_id, str(item.get("rel_path") or ""))}
                           for item in answer.get("attachments") or []]
    else:
        result["error"] = _task_error(task, result["status"])
    return result


def _task_error(task: dict[str, Any], status: str) -> dict[str, str]:
    stored = task.get("error") or {}
    code = stored.get("code") if isinstance(stored, dict) else None
    code = code if isinstance(code, str) and code else None
    if status == "cancelled":
        return {
            "code": code or "task_cancelled", "message": "查询已取消。",
            "next_step": "需要继续查询时，请重新发送问题。",
        }
    if code == "PI_RUN_TIMEOUT":
        message = "查询超时。"
        next_step = "请缩小时间范围或减少查询内容后重试。"
    elif code == "PI_RUN_IDLE_TIMEOUT":
        message = "查询长时间没有进展。"
        next_step = "请重试一次。如仍无进展，请联系管理员并提供任务编号。"
    elif code == "agent_access_denied":
        message = "没有可用的助手"
        next_step = "请联系管理员确认助手访问权限。"
    elif code == "run_interrupted":
        message = "执行中断，已发出的操作可能已经生效。"
        next_step = "请先核对操作结果，再决定是否重新提交。需要协助时，请向管理员提供任务编号。"
    else:
        message = "本次查询未能完成。"
        next_step = "请稍后重试。如仍失败，请联系管理员并提供任务编号。"
    return {"code": code or "run_failed", "message": message, "next_step": next_step}


def _run(run_id: str) -> dict[str, Any]:
    return _run_result(_run_task(run_id))


async def _recheck_auth(ctx: Context) -> None:
    try:
        await _authenticate(ctx.request_context.request, _caller.get()[0])
    except HTTPException as exc:
        if exc.status_code == 401:
            raise policy.RemoteMcpError(
                "unauthorized", "访问令牌已失效。", next_step="请更换有效的访问令牌并重新连接。",
            ) from exc
        raise policy.RemoteMcpError(
            "not_found", "无法访问该助手。", next_step="请重新复制助手配置，或联系管理员确认访问权限。",
        ) from exc


async def _wait_for_run(run_id: str, ctx: Context) -> dict[str, Any]:
    started_at = monotonic()
    deadline = started_at + WAIT_SECONDS
    task = await asyncio.to_thread(_run_task, run_id)
    while task["task_status"] in ACTIVE_TASK_STATUSES:
        now = monotonic()
        remaining = deadline - now
        if remaining <= 0:
            break
        message = "任务排队中" if task["task_status"] == "waiting" else "任务执行中"
        await ctx.report_progress(now - started_at, message=message)
        await asyncio.sleep(min(WAIT_POLL_SECONDS, remaining))
        task = await asyncio.to_thread(_run_task, run_id)

    await _recheck_auth(ctx)
    return await asyncio.to_thread(_run_result, task)


async def ask(
    question: Question, request_key: RequestKey, thread_id: Identifier | None = None,
    background: bool = False, *, ctx: Context,
) -> ToolResult:
    """Ask the assistant and wait briefly (up to 25s) for its answer. Set background to return promptly with the run ID.

    If status is in_progress, call get_run with run_id to keep waiting, or call cancel_run to stop it.
    Reuse the request key and question on retry, and pass the thread ID for follow-ups.
    """
    agent_id, context, _ = _caller.get()
    user_id = int(context["user_id"])
    store = get_topic_task_store()
    question = question.strip()
    if not question:
        return _error("invalid_question", "问题内容为空。", "请输入要查询的问题后重试。")
    key = hashlib.sha256(f"{agent_id}\n{user_id}\n{request_key}".encode()).hexdigest()
    try:
        previous = await asyncio.to_thread(store.find_task_by_request_key, key)
        topic = None
        if previous is None and thread_id:
            topic = await asyncio.to_thread(_thread, thread_id)
            if str(topic.get("parent_topic_id") or "").strip():
                return _error("request_failed", "子会话不能直接发送消息。", "请在所属主会话继续查询。")
            if topic.get("current_task_status") in ACTIVE_TASK_STATUSES:
                previous = await asyncio.to_thread(store.find_task_by_request_key, key)
                if previous is None:
                    return _error(
                        "thread_busy", "此会话已有查询在运行。", "请先查看当前查询的结果，完成后再发下一问。",
                        thread_id=thread_id, run_id=topic.get("current_task_id"), retry_after_ms=2000,
                    )
        if previous is None:
            created = topic is None
            if created:
                profile = await asyncio.to_thread(require_agent_access, user_id, agent_id)
                topic = await asyncio.to_thread(
                    store.create_topic,
                    title=question[:60],
                    agent_snapshot=build_agent_snapshot(profile),
                    context=context,
                )
            else:
                await asyncio.to_thread(require_agent_access, user_id, agent_id)
            try:
                submitted = await submit_message_task(
                    topic_id=topic["topic_id"],
                    message_type="text",
                    message_content=question,
                    agent_id=agent_id,
                    interactive=False,
                    request_key=key,
                )
                run_id = submitted["task_id"]
            except pymysql.err.IntegrityError:
                previous = await asyncio.to_thread(store.find_task_by_request_key, key)
                if created and (previous is None or previous["topic_id"] != topic["topic_id"]):
                    await asyncio.to_thread(store.delete_topic, topic["topic_id"])
                if previous is None:
                    raise
            except ValueError:
                if created and await asyncio.to_thread(store.find_task_by_request_key, key) is None:
                    await asyncio.to_thread(store.delete_topic, topic["topic_id"])
                logger.exception("MCP could not submit a question")
                return _error("request_failed", "暂时无法启动查询。", "请稍后重试。如仍失败，请联系管理员。")
        if previous is not None:
            if previous.get("prompt") != question or (thread_id and previous.get("topic_id") != thread_id):
                return _error("request_conflict", "请求异常。", "请重新发起请求。如仍失败，请联系管理员。")
            run_id = previous["task_id"]

        result = await asyncio.to_thread(_run, run_id) if background else await _wait_for_run(run_id, ctx)
        return _result(result, is_error=result["status"] == "failed")
    except (HTTPException, AgentAccessDeniedError):
        return _error("not_found", "找不到可访问的助手。", "请重新复制助手配置，或联系管理员确认访问权限。")
    except policy.RemoteMcpError as exc:
        return _expected_error(exc)


async def list_threads(query: Search = "", page: Page = 1, page_size: PageSize = 10) -> ToolResult:
    """Find this user's conversations with this assistant (web, Widget and MCP), optionally by title."""
    agent_id, context, _ = _caller.get()
    topics = await asyncio.to_thread(get_topic_task_store().list_topics, context=context, agent_id=agent_id)
    query = query.strip()
    matched = [t for t in topics if not query or query in str(t.get("title") or "")]
    start = (page - 1) * page_size
    return _result({"threads": [{"thread_id": t["topic_id"], "title": t.get("title"), "source": t.get("source"),
                         "updated_at": t.get("updated_at")} for t in matched[start:start + page_size]],
            "page": page, "has_more": len(matched) > start + page_size})


async def get_thread(thread_id: Identifier, page: Page = 1, page_size: PageSize = 10) -> ToolResult:
    """Read a conversation's messages, newest first. Pass its thread ID to ask to continue it."""
    try:
        topic = await asyncio.to_thread(_thread, thread_id)
    except policy.RemoteMcpError as exc:
        return _expected_error(exc)
    data = await asyncio.to_thread(get_topic_task_store().list_topic_messages_page, topic_id=thread_id,
                                   page=page, page_size=page_size, order="desc", context=_caller.get()[1])
    return _result({"thread_id": thread_id, "title": topic.get("title"), "source": topic.get("source"),
            "messages": [{"message_id": m["message_id"], "role": m["sender_type"], "content": m["content"]}
                         for m in data["items"] if m.get("sender_type") in {"user", "assistant"}],
            "page": page, "has_more": data["total"] > page * page_size})


async def get_run(run_id: Identifier, *, ctx: Context) -> ToolResult:
    """Wait briefly (up to 25s) for a run and return its state, answer and file links.

    If status is in_progress, call get_run with run_id to keep waiting, or call cancel_run to stop it.
    """
    try:
        return _result(await _wait_for_run(run_id, ctx))
    except policy.RemoteMcpError as exc:
        return _expected_error(exc)


async def cancel_run(run_id: Identifier, *, ctx: Context) -> ToolResult:
    """Cancel an in-progress run and return its resulting status.

    If the run has already finished, returns its terminal status without error.
    """
    try:
        task = await asyncio.to_thread(_run_task, run_id)
        if str(task.get("task_status") or "") not in ACTIVE_TASK_STATUSES:
            return _result(await asyncio.to_thread(_run_result, task))
        _, context, _ = _caller.get()
        cancelled = await cancel_task(run_id, context=context, store=get_topic_task_store())
        if not cancelled:
            raise policy.RemoteMcpError(
                "not_found", "找不到可访问的任务。", next_step="请使用当前助手返回的任务编号查询。",
            )
        if str(cancelled.get("task_status") or "") in ACTIVE_TASK_STATUSES:
            deadline = monotonic() + CANCEL_WAIT_SECONDS
            while str(cancelled.get("task_status") or "") in ACTIVE_TASK_STATUSES:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                await asyncio.sleep(min(CANCEL_POLL_SECONDS, remaining))
                cancelled = await asyncio.to_thread(_run_task, run_id)
            await _recheck_auth(ctx)
        return _result(await asyncio.to_thread(_run_result, cancelled))
    except policy.RemoteMcpError as exc:
        return _expected_error(exc)


async def feedback(thread_id: Identifier, message_id: Identifier, rating: Literal["like", "dislike"]) -> ToolResult:
    """Record the user's explicit rating of a specific answer."""
    try:
        await asyncio.to_thread(_thread, thread_id)
    except policy.RemoteMcpError as exc:
        return _expected_error(exc)
    updated = await asyncio.to_thread(get_topic_task_store().update_message_feedback, topic_id=thread_id,
                                      message_id=message_id, feedback=rating, context=_caller.get()[1])
    if not updated:
        return _error("not_found", "找不到可评价的回答。", "请打开原会话，从其中的助手回答重新选择。")
    return _result({"message_id": message_id, "rating": rating})


def create_server() -> FastMCP:
    server = FastMCP("DataAgent assistant", stateless_http=True, json_response=False,
                     transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    server.add_tool(_with_tool_errors(ask), annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
    server.add_tool(_with_tool_errors(list_threads), annotations=ToolAnnotations(readOnlyHint=True))
    server.add_tool(_with_tool_errors(get_thread), annotations=ToolAnnotations(readOnlyHint=True))
    server.add_tool(_with_tool_errors(get_run), annotations=ToolAnnotations(readOnlyHint=True))
    server.add_tool(_with_tool_errors(cancel_run), annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
    server.add_tool(_with_tool_errors(feedback), annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
    server.streamable_http_app()
    return server


def _origin(request: StarletteRequest) -> str:
    return f"{request.url.scheme}://{request.url.netloc}"


def _published(agent_id: str, ctx: AccountContext) -> dict[str, Any]:
    if ctx.user is None:
        raise policy.RemoteMcpError("unauthorized", "访问令牌无效或已过期")
    try:
        profile = require_agent_access(ctx.user.id, agent_id)
    except AgentAccessDeniedError as exc:
        raise policy.RemoteMcpError("not_found", "找不到可访问的 MCP 助手") from exc
    if not profile.get("remote_mcp_enabled"):
        raise policy.RemoteMcpError("not_found", "找不到可访问的 MCP 助手")
    return ctx.to_store_context()


async def _authenticate(
    request: StarletteRequest, agent_id: str, *, allow_web_session: bool = False,
) -> dict[str, Any]:
    origin = _origin(request)
    if request.headers.get("origin", origin) != origin:
        raise HTTPException(403)
    try:
        ctx = await asyncio.to_thread(authenticate_mcp_request, request, allow_web_session=allow_web_session)
        policy.endpoint(origin, agent_id)
        return await asyncio.to_thread(_published, agent_id, ctx)
    except HTTPException as exc:
        if exc.status_code == 401:
            raise HTTPException(
                401,
                str(exc.detail),
                headers={"WWW-Authenticate": 'Bearer realm="DataAgent MCP"'},
            ) from exc
        raise
    except policy.RemoteMcpError as exc:
        if exc.code == "unauthorized":
            raise HTTPException(
                401,
                str(exc),
                headers={"WWW-Authenticate": 'Bearer realm="DataAgent MCP"'},
            ) from exc
        raise HTTPException(404, str(exc)) from exc


class RemoteTransport:
    async def __call__(self, scope, receive, send) -> None:
        request = StarletteRequest(scope)
        agent_id = request.path_params["agent_id"]
        try:
            context = await _authenticate(request, agent_id)
        except (HTTPException, policy.RemoteMcpError) as exc:
            status = exc.status_code if isinstance(exc, HTTPException) else 404
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            headers = exc.headers if isinstance(exc, HTTPException) else None
            await JSONResponse({"detail": _MCP_AUTH_MESSAGES.get(status, detail)}, status, headers)(scope, receive, send)
            return
        token = _caller.set((agent_id, context, _origin(request)))
        try:
            await scope["app"].state.remote_mcp.session_manager.handle_request(scope, receive, send)
        finally:
            _caller.reset(token)


transport = Router(routes=[Route("/{agent_id}/mcp", RemoteTransport())], redirect_slashes=False)


class CreateMcpTokenRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


def _token_user(
    request: Request,
    user: Annotated[User, Depends(current_user)],
) -> User:
    origin = request.headers.get("Origin")
    if (request.method != "GET" or origin is not None) and origin != _origin(request):
        raise HTTPException(403, "请求必须来自 DataAgent 网页")
    return user


TokenUser = Annotated[User, Depends(_token_user)]


@router.get(_TOKEN_MANAGEMENT_PATH)
def list_mcp_tokens(user: TokenUser):
    return {"items": tokens.list_tokens(user.id)}


@router.post(_TOKEN_MANAGEMENT_PATH, status_code=201)
def create_mcp_token(payload: CreateMcpTokenRequest, response: Response, user: TokenUser):
    item, token = tokens.create_token(user.id, payload.name)
    response.headers["Cache-Control"] = "no-store"
    return {"item": item, "token": token}


@router.delete(_TOKEN_MANAGEMENT_PATH + "/{token_id}")
def revoke_mcp_token(token_id: int, user: TokenUser):
    item = tokens.revoke_token(token_id, user_id=user.id)
    if item is None:
        raise HTTPException(404, "找不到访问令牌")
    return {"item": item}


@router.get(policy.PREFIX + "/{agent_id}/threads/{thread_id}/files/{rel_path:path}")
async def download(agent_id: str, thread_id: str, rel_path: str, request: Request):
    """Download an owned workspace file with a browser session or an MCP token."""
    context = await _authenticate(request, agent_id, allow_web_session=True)
    topic = await asyncio.to_thread(get_topic_task_store().get_topic, thread_id, context=context)
    if not topic or topic.get("agent_id") != agent_id:
        raise HTTPException(404)
    return topic_file_response(thread_id, rel_path, download=True)
