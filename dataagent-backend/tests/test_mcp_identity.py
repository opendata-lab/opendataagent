"""Execution identity overrides configured headers on every HTTP MCP."""
from types import SimpleNamespace
from core import agent_identity, mcp_admin_service


def test_all_remote_transports_receive_trusted_identity(monkeypatch):
    rows = [
        {"server_id": name, "enabled": True, "transport": kind, "url": "https://example.test/mcp", "headers": {
            "x-agent-user-id": "spoof", "X-Agent-User-Name": "spoof", "X-AGENT-ID": "spoof", "Authorization": "Bearer configured",
        }} for name, kind in [("third-party", "http"), ("events", "http")]
    ]
    monkeypatch.setattr(agent_identity, "_account_name", lambda uid: {42: "zhangsan"}[uid])
    monkeypatch.setattr(mcp_admin_service, "get_runtime_registry_store", lambda: SimpleNamespace(list_mcp_servers=lambda: rows))
    token = agent_identity.set_execution_identity(SimpleNamespace(user_id=42, agent_snapshot={"agent_id": "agent_custom"}))
    try:
        servers = mcp_admin_service.resolve_runtime_mcp_servers(["third-party", "events"])
        for config in servers.values():
            assert config["url"] == "https://example.test/mcp"
            assert config["headers"] == {"Authorization": "Bearer configured", "X-Agent-User-Id": "42", "X-Agent-User-Name": "zhangsan", "X-Agent-Id": "agent_custom"}
    finally:
        agent_identity._identity.reset(token)


def test_missing_user_sends_empty_identity(monkeypatch):
    def unexpected_lookup(uid):
        raise AssertionError("no account lookup without a valid user id")

    monkeypatch.setattr(agent_identity, "_account_name", unexpected_lookup)
    token = agent_identity.set_execution_identity(SimpleNamespace(user_id=None, agent_snapshot={"agent_id": "digest"}))
    try:
        assert agent_identity.current_headers() == {"X-Agent-User-Id": "", "X-Agent-User-Name": "", "X-Agent-Id": "digest"}
    finally:
        agent_identity._identity.reset(token)
