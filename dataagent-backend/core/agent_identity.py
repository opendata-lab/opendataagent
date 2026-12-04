"""Trusted execution identity; never sourced from model tool arguments.

Internal code passes integer ``user_id``; HTTP header encoding to text happens
strictly at the boundary here. ``X-Agent-User-Name`` carries the account name
(for widget sessions, the host-reported user name the account is bound to) so
downstream MCP servers can tell who is acting without knowing DataAgent ids.
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Any

IDENTITY_HEADERS = ("X-Agent-User-Id", "X-Agent-User-Name", "X-Agent-Id")

_identity: ContextVar[dict[str, str]] = ContextVar("agent_identity", default={})


def current_headers() -> dict[str, str]:
    return dict(_identity.get())


def _account_name(user_id: int) -> str:
    from core.accounts import get_account_store

    user = get_account_store().get_user(user_id)
    return user.username if user is not None else ""


def set_execution_identity(params: Any):
    agent_id = str((getattr(params, "agent_snapshot", None) or {}).get("agent_id") or "")
    raw_uid = getattr(params, "user_id", None)
    valid_uid = isinstance(raw_uid, int) and not isinstance(raw_uid, bool) and raw_uid > 0
    return _identity.set({
        "X-Agent-User-Id": str(raw_uid) if valid_uid else "",
        "X-Agent-User-Name": _account_name(raw_uid) if valid_uid else "",
        "X-Agent-Id": agent_id,
    })
