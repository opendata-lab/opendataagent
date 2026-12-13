from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from config import get_settings, update_settings
from core import agent_profile_service


from core.experience import DIGEST_AGENT_ID  # noqa: E402

class _RecordingProfileStore:
    """Counts the store traffic a profile read triggers."""

    def __init__(self):
        self.calls: list[str] = []
        self.profiles = {
            agent_profile_service.DEFAULT_AGENT_ID: {
                "agent_id": agent_profile_service.DEFAULT_AGENT_ID,
                "name": "default", "is_default": True,
            },
            DIGEST_AGENT_ID: {"agent_id": DIGEST_AGENT_ID, "name": "经验总结", "is_builtin": True},
        }

    def init_schema(self):
        self.calls.append("init_schema")

    def get_profile(self, agent_id):
        self.calls.append(f"get_profile:{agent_id}")
        return self.profiles.get(agent_id)

    def save_profile(self, payload):
        self.calls.append("save_profile")
        self.profiles[payload["agent_id"]] = payload
        return payload

    def list_profiles(self):
        self.calls.append("list_profiles")
        return list(self.profiles.values())

    def backfill_default_bindings(self, default_snapshot):
        self.calls.append("backfill_default_bindings")


def test_listing_agents_does_not_reseed_builtins_on_every_read(monkeypatch):
    """The welcome page paid the built-in seed plus a full-table backfill per read.

    `bootstrap_default_agent_profile()` ran on every `list_agent_profiles()` and
    every `get_agent_profile()`: three profile SELECTs plus
    `backfill_default_bindings()`, which issues two
    `UPDATE ... WHERE agent_id IS NULL OR ...` statements against
    `da_agent_topic` and `da_agent_task` and commits. That is one-time migration
    work sitting on a hot read path, and it only gets more expensive as those
    tables grow.
    """
    store = _RecordingProfileStore()
    monkeypatch.setattr(agent_profile_service, "get_agent_profile_store", lambda: store)
    monkeypatch.setattr(agent_profile_service, "_builtin_agents_seeded", False)

    agent_profile_service.list_agent_profiles()
    seeding_calls = [call for call in store.calls if call != "list_profiles"]
    assert "backfill_default_bindings" in seeding_calls, "first call still seeds"

    store.calls.clear()

    # Steady state: five more reads, no reseeding and no backfill.
    for _ in range(5):
        agent_profile_service.list_agent_profiles()
        agent_profile_service.get_agent_profile(agent_profile_service.DEFAULT_AGENT_ID)

    assert "backfill_default_bindings" not in store.calls
    assert "save_profile" not in store.calls
    assert "init_schema" not in store.calls
    # Each read still hits the store for live data, and nothing more.
    assert store.calls.count("list_profiles") == 5
    assert store.calls.count(f"get_profile:{agent_profile_service.DEFAULT_AGENT_ID}") == 5


def test_bootstrap_default_agent_profile_still_returns_default(monkeypatch):
    store = _RecordingProfileStore()
    monkeypatch.setattr(agent_profile_service, "get_agent_profile_store", lambda: store)
    monkeypatch.setattr(agent_profile_service, "_builtin_agents_seeded", False)

    profile = agent_profile_service.bootstrap_default_agent_profile()

    assert profile["agent_id"] == agent_profile_service.DEFAULT_AGENT_ID
    # Still current after the seed is skipped, rather than a cached snapshot.
    store.profiles[agent_profile_service.DEFAULT_AGENT_ID]["name"] = "renamed"
    assert agent_profile_service.bootstrap_default_agent_profile()["name"] == "renamed"


def test_default_agent_payload_is_general_builtin_agent():
    payload = agent_profile_service.default_agent_payload()

    assert payload["agent_id"] == "agent_default"
    assert payload["name"] == "默认助手"
    assert payload["description"] == "通用对话与分析入口，预置图表与报告能力。"
    # 默认助手开箱具备与平台无关的展示能力，不依赖任何 DataAgent 技能
    assert payload["skill_folders"] == ["chart-visualization", "report-generation"]
    assert payload["mcp_server_ids"] == []
    assert "allowed_tools" not in payload
    assert payload["is_default"] is True
    assert payload["is_builtin"] is True


def test_redeployment_seed_preserves_edited_builtin_profiles(monkeypatch):
    store = _RecordingProfileStore()
    default = store.profiles[agent_profile_service.DEFAULT_AGENT_ID]
    default.update(name="用户命名", skill_folders=["custom-skill"], system_prompt="用户提示词")
    monkeypatch.setattr(agent_profile_service, "get_agent_profile_store", lambda: store)
    monkeypatch.setattr(agent_profile_service, "_builtin_agents_seeded", False)
    agent_profile_service.ensure_builtin_agent_profiles()
    assert "save_profile" not in store.calls
    assert store.profiles[agent_profile_service.DEFAULT_AGENT_ID] == default
    assert default["name"] == "用户命名" and default["skill_folders"] == ["custom-skill"]


def test_a_missing_experience_digest_agent_is_seeded_once(monkeypatch):
    store = _RecordingProfileStore()
    del store.profiles[DIGEST_AGENT_ID]
    monkeypatch.setattr(agent_profile_service, "get_agent_profile_store", lambda: store)
    monkeypatch.setattr(agent_profile_service, "_builtin_agents_seeded", False)
    agent_profile_service.ensure_builtin_agent_profiles()
    assert store.calls.count("save_profile") == 1






def test_normalize_agent_profile_payload_accepts_scoped_runtime_config():
    payload = agent_profile_service.normalize_agent_profile_payload(
        {
            "name": "质量巡检助手",
            "description": "只处理数据质量规则和巡检结果分析。",
            "system_prompt": "你是数据质量巡检场景的智能体。",
            "permission_mode": "bypassPermissions",
            "sandbox_tools": ["read", "grep", "read"],
            "mcp_server_ids": ["web"],
            "skill_folders": ["example-business-knowledge"],
            "max_turns": 12,
            "env_vars": {"AGENT_SCENE": "quality"},

        },
        available_skill_folders={"example-business-knowledge", "example-platform-tools"},
        available_mcp_server_ids={"web"},
    )

    assert payload["name"] == "质量巡检助手"
    assert "permission_mode" not in payload
    assert payload["sandbox_tools"] == ["read", "grep"]
    assert payload["mcp_server_ids"] == ["web"]
    assert payload["skill_folders"] == ["example-business-knowledge"]
    assert payload["max_turns"] == 12
    assert payload["env_vars"] == {"AGENT_SCENE": "quality"}




def test_sandbox_tool_configuration_is_explicit_and_can_be_cleared():
    existing = {"name": "Configured", "sandbox_tools": ["read"]}
    options = dict(existing=existing, available_skill_folders=set(), available_mcp_server_ids=set())
    normalize = agent_profile_service.normalize_agent_profile_payload
    assert normalize({"description": "edited"}, **options)["sandbox_tools"] == ["read"]
    assert normalize({"sandbox_tools": []}, **options)["sandbox_tools"] == []
    for unknown in (["AskUserQuestion"], ["Read"], ["glob"]):
        with pytest.raises(ValueError, match="unknown sandbox tool"):
            normalize({"sandbox_tools": unknown}, **options)

    # Pre-Pi snapshots carry a legacy allowed_tools list; it never restricts tools.
    normalize_snapshot = agent_profile_service.normalize_agent_snapshot
    assert normalize_snapshot(existing)["sandbox_tools"] == ["read"]
    assert normalize_snapshot({"allowed_tools": ["Read", "LS", "Glob", "Grep"]})["sandbox_tools"] == []


def test_normalize_agent_profile_payload_rejects_reserved_environment_keys():
    with pytest.raises(ValueError, match="reserved environment variable"):
        agent_profile_service.normalize_agent_profile_payload(
            {
                "name": "危险配置",
                "env_vars": {"DATAAGENT_TOKEN": "bad"},
            },
            available_skill_folders=set(),
            available_mcp_server_ids=set(),
        )


def test_normalize_agent_profile_payload_defaults_visibility_to_all():
    payload = agent_profile_service.normalize_agent_profile_payload(
        {"name": "默认可见性智能体"},
        available_skill_folders=set(),
        available_mcp_server_ids=set(),
    )

    assert payload["visibility"] == {"mode": "all"}


def test_normalize_agent_profile_payload_accepts_visibility_scope():
    payload = agent_profile_service.normalize_agent_profile_payload(
        {
            "name": "受限智能体",
            "visibility": {
                "mode": "selected",
                "allowed_users": ["SSO:42", " local:alice "],
            },
        },
        available_skill_folders=set(),
        available_mcp_server_ids=set(),
    )

    assert payload["visibility"] == {"mode": "selected"}


def test_normalize_agent_profile_payload_preserves_existing_visibility_on_partial_update():
    existing = {
        "name": "受限智能体",
        "visibility": {"mode": "selected", "allowed_users": [], "allowed_groups": []},
    }
    payload = agent_profile_service.normalize_agent_profile_payload(
        {"description": "只改描述"},
        existing=existing,
        available_skill_folders=set(),
        available_mcp_server_ids=set(),
    )

    assert payload["visibility"]["mode"] == "selected"


def test_normalize_agent_profile_payload_rejects_invalid_visibility_mode():
    with pytest.raises(ValueError, match="invalid visibility mode"):
        agent_profile_service.normalize_agent_profile_payload(
            {"name": "非法可见性", "visibility": {"mode": "vip-only"}},
            available_skill_folders=set(),
            available_mcp_server_ids=set(),
        )


def test_build_agent_snapshot_excludes_visibility():
    snapshot = agent_profile_service.build_agent_snapshot(
        {
            "agent_id": "agent_scoped",
            "name": "受限智能体",
            "visibility": {"mode": "selected", "allowed_users": ["SSO:42"], "allowed_groups": []},
        }
    )

    # 快照供运行时消费，可见性只在实时 profile 上强制，避免话题携带过期副本。
    assert "visibility" not in snapshot


def test_build_agent_snapshot_keeps_runtime_fields_without_timestamps():
    snapshot = agent_profile_service.build_agent_snapshot(
        {
            "agent_id": "agent_quality",
            "name": "质量巡检助手",
            "description": "只处理数据质量规则和巡检结果分析。",
            "system_prompt": "你是数据质量巡检场景的智能体。",
            "permission_mode": "default",
                "mcp_server_ids": ["web"],
            "skill_folders": ["example-business-knowledge"],
            "max_turns": 8,
            "plan_timeout_action": "park",
            "env_vars": {"AGENT_SCENE": "quality"},
            "is_default": False,
            "is_builtin": False,
            "created_at": "2026-05-21T10:00:00",
            "updated_at": "2026-05-21T11:00:00",
        }
    )

    assert snapshot == {
        "agent_id": "agent_quality",
        "name": "质量巡检助手",
        "description": "只处理数据质量规则和巡检结果分析。",
        "system_prompt": "你是数据质量巡检场景的智能体。",
        "mcp_server_ids": ["web"],
        "skill_folders": ["example-business-knowledge"],
        "sandbox_tools": [],
        "mcp_tool_selection": {},
        "max_turns": 8,
        "plan_timeout_action": "park",
        "env_vars": {"AGENT_SCENE": "quality"},
        "is_default": False,
        "is_builtin": False,
    }


def test_plan_timeout_action_defaults_to_park_and_reaches_the_snapshot():
    payload = agent_profile_service.normalize_agent_profile_payload(
        {"name": "建模助手"},
        available_skill_folders=set(),
        available_mcp_server_ids=set(),
    )
    assert payload["plan_timeout_action"] == "park"

    approving = agent_profile_service.normalize_agent_profile_payload(
        {"name": "建模助手", "plan_timeout_action": "approve"},
        available_skill_folders=set(),
        available_mcp_server_ids=set(),
    )
    snapshot = agent_profile_service.build_agent_snapshot({**approving, "agent_id": "agent-1"})
    assert snapshot["plan_timeout_action"] == "approve"


def test_plan_timeout_action_rejects_unknown_values():
    with pytest.raises(ValueError, match="plan_timeout_action"):
        agent_profile_service.normalize_agent_profile_payload(
            {"name": "建模助手", "plan_timeout_action": "deny"},
            available_skill_folders=set(),
            available_mcp_server_ids=set(),
        )


def test_mcp_selection_preserves_explicit_lists_and_prunes_unbound_servers():
    def normalize(payload, existing=None):
        return agent_profile_service.normalize_agent_profile_payload(
            payload, existing=existing, available_skill_folders=set(), available_mcp_server_ids={"a", "b", "c"}
        )

    base = normalize({"name": "test", "mcp_server_ids": ["a", "b"]})
    assert base["mcp_tool_selection"] == {}
    assert agent_profile_service.normalize_agent_snapshot({"mcp_server_ids": ["a"]})["mcp_tool_selection"] == {}
    old_row = {"agent_id": "old", "mcp_tool_selection_json": None}
    assert agent_profile_service.AgentProfileStore()._normalize_row(old_row)["mcp_tool_selection"] == {}

    selection = {"a": ["Get.item", "get_item", "search"], "b": []}
    updated = normalize({"mcp_tool_selection": {"a": ["search", "Get.item", "get_item", "search"], "b": []}}, base)
    assert agent_profile_service.build_agent_snapshot(updated)["mcp_tool_selection"] == selection
    assert normalize({"name": "renamed"}, updated)["mcp_tool_selection"] == selection
    assert normalize({"mcp_server_ids": ["b"]}, updated)["mcp_tool_selection"] == {"b": []}
    assert normalize({"mcp_tool_selection": {}}, updated)["mcp_tool_selection"] == {}
    with pytest.raises(ValueError, match="unbound"):
        normalize({"mcp_tool_selection": {"c": []}}, updated)
    with pytest.raises(ValueError, match="blank"):
        normalize({"mcp_tool_selection": {"a": [" "]}}, updated)
