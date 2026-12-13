"""Saved changes may publish without a preview; revision checks still apply."""
import inspect
import json
import pytest
from fastapi.testclient import TestClient
from api import admin_routes
from core import task_submission_service
from core.agent_draft_service import DraftConflict, check_revision, configuration, encode, publishable
from core.agent_profile_service import build_agent_snapshot, default_agent_payload
from main import app


def ready_row():
    config = configuration({**default_agent_payload(), 'visibility': {'mode': 'all', 'allowed_users': [], 'allowed_groups': []}})
    return {'draft_json': encode(config), 'published_json': None, 'revision': 3,
            'preview_revision': 3, 'preview_task_id': 'task_1', 'latest_task_id': 'task_1',
            'preview_status': 'finished', 'is_agent_preview': 1,
            'preview_snapshot': json.dumps(build_agent_snapshot(config))}


def test_successful_current_preview_is_publishable():
    assert publishable(ready_row())


@pytest.mark.parametrize('updates', [
    {'preview_status': 'error'}, {'preview_status': 'suspended'}, {'preview_status': 'running'},
    {'preview_revision': 2}, {'latest_task_id': 'task_new_failed'}, {'is_agent_preview': 0},
    {'preview_snapshot': '{}'}, {'preview_task_id': None},
])
def test_preview_status_does_not_block_publishing_saved_changes(updates):
    assert publishable({**ready_row(), **updates})


def test_same_config_cannot_publish_twice():
    row = ready_row(); row['published_json'] = row['draft_json']
    assert not publishable(row)


def test_configuration_changes_can_publish_without_a_matching_preview():
    row = ready_row(); config = json.loads(row['draft_json']); config['env_vars'] = {'SAFE_FLAG': 'new'}
    row['draft_json'] = encode(config)
    assert publishable(row)


def test_new_builtin_or_custom_draft_can_publish_without_a_preview():
    for builtin in (True, False):
        config = configuration({**default_agent_payload(), "is_builtin": builtin})
        assert publishable({"draft_json": encode(config), "published_json": None})


def test_concurrent_revision_rejected():
    with pytest.raises(DraftConflict):
        check_revision({'revision': 4}, 3)


def test_management_save_requires_revision_and_reports_conflict(monkeypatch):
    from tests.account_test_helpers import bearer_headers, install_fake_accounts

    _, admin, _ = install_fake_accounts()
    headers = bearer_headers(admin.id)
    client = TestClient(app)
    response = client.put('/api/v1/dataagent/agents/a', json={'name': 'new'}, headers=headers)
    assert response.status_code == 422
    monkeypatch.setattr(admin_routes, 'list_documents', lambda: [])
    monkeypatch.setattr(admin_routes, 'skill_folders_from_documents', lambda _: [])
    def conflict(*args):
        raise DraftConflict('草稿已更新')
    monkeypatch.setattr(admin_routes.agent_drafts, 'save', conflict)
    response = client.put('/api/v1/dataagent/agents/a', json={'name': 'new', 'expected_revision': 3}, headers=headers)
    assert response.status_code == 409


def test_static_workbench_route_does_not_match_public_agent_route(monkeypatch):
    from tests.account_test_helpers import bearer_headers, install_fake_accounts

    _, admin, _ = install_fake_accounts()
    monkeypatch.setattr(admin_routes.agent_drafts, 'list', lambda: [{'agent_id': 'draft-only', 'published_version': 0}])
    response = TestClient(app).get('/api/v1/dataagent/agents/workbench', headers=bearer_headers(admin.id))
    assert response.status_code == 200
    assert response.json()[0]['published_version'] == 0


@pytest.mark.parametrize('topic', [
    {'agent_id': 'a', 'is_agent_preview': False},
    {'agent_id': 'other', 'is_agent_preview': True},
])
def test_preview_submission_cannot_target_a_formal_chat(monkeypatch, topic):
    from tests.account_test_helpers import bearer_headers, install_fake_accounts

    _, admin, _ = install_fake_accounts()
    monkeypatch.setattr(admin_routes.agent_drafts, 'get', lambda _: {'revision': 1})
    updated = []
    class Store:
        def get_topic(self, _, context=None): return topic
        def update_topic(self, *args, **kwargs): updated.append((args, kwargs))
    monkeypatch.setattr(admin_routes, 'get_topic_task_store', lambda: Store())
    response = TestClient(app).post(
        '/api/v1/dataagent/agents/a/preview-tasks',
        json={'expected_revision': 1, 'topic_id': 'formal', 'message_content': 'test', 'permission_mode': 'bypassPermissions'},
        headers=bearer_headers(admin.id),
    )
    assert response.status_code == 404
    assert updated == []


def test_preview_submission_succeeds_and_matches_submit_message_task_signature(monkeypatch):
    from tests.account_test_helpers import bearer_headers, install_fake_accounts

    _, admin, _ = install_fake_accounts()
    monkeypatch.setattr(admin_routes.agent_drafts, 'get', lambda _: {'revision': 1})
    updated = []

    class Store:
        def get_topic(self, topic_id, context=None):
            return {'topic_id': topic_id, 'agent_id': 'a', 'is_agent_preview': True}
        def update_topic(self, topic_id, **kwargs):
            updated.append((topic_id, kwargs))

    monkeypatch.setattr(admin_routes, 'get_topic_task_store', lambda: Store())
    monkeypatch.setattr(admin_routes.agent_drafts, 'reserve_preview', lambda agent_id, rev, topic: 'tok_1')
    registered = []
    monkeypatch.setattr(
        admin_routes.agent_drafts,
        'register_preview',
        lambda agent_id, rev, task_id, token: registered.append((agent_id, rev, task_id, token)),
    )
    submit_sig = inspect.signature(task_submission_service.submit_message_task)
    submit_calls = []

    async def fake_submit_message_task(*args, **kwargs):
        bound = submit_sig.bind(*args, **kwargs)
        submit_calls.append(dict(bound.arguments))
        return {'task_id': 'task_preview_1', 'topic_id': bound.arguments['topic_id'], 'task_status': 'waiting'}

    monkeypatch.setattr(admin_routes, 'submit_message_task', fake_submit_message_task)

    response = TestClient(app).post(
        '/api/v1/dataagent/agents/a/preview-tasks',
        json={'expected_revision': 1, 'topic_id': 'preview_1', 'message_content': 'hello preview'},
        headers=bearer_headers(admin.id),
    )
    assert response.status_code == 200
    assert response.json()['task_id'] == 'task_preview_1'
    assert updated == []
    assert submit_calls == [{
        'topic_id': 'preview_1',
        'message_type': 'text',
        'message_content': 'hello preview',
        'agent_id': 'a',
        'provider_id': None,
        'model': None,
    }]
    assert registered == [('a', 1, 'task_preview_1', 'tok_1')]


def test_preview_submission_updates_permission_mode_only_after_reserve(monkeypatch):
    from tests.account_test_helpers import bearer_headers, install_fake_accounts

    _, admin, _ = install_fake_accounts()
    monkeypatch.setattr(admin_routes.agent_drafts, 'get', lambda _: {'revision': 1})
    order = []

    class Store:
        def get_topic(self, topic_id, context=None):
            return {'topic_id': topic_id, 'agent_id': 'a', 'is_agent_preview': True}
        def update_topic(self, topic_id, *, permission_mode=None, context=None):
            order.append(('update', topic_id, permission_mode, context['user_id']))

    monkeypatch.setattr(admin_routes, 'get_topic_task_store', lambda: Store())
    monkeypatch.setattr(admin_routes.agent_drafts, 'reserve_preview', lambda *_: (order.append('reserve'), 'tok_1')[1])
    monkeypatch.setattr(admin_routes.agent_drafts, 'register_preview', lambda *_: None)

    async def fake_submit(**kwargs):
        order.append('submit')
        return {'task_id': 'task_plan_1', 'topic_id': kwargs['topic_id'], 'task_status': 'waiting'}

    monkeypatch.setattr(admin_routes, 'submit_message_task', fake_submit)
    headers = bearer_headers(admin.id)

    ok = TestClient(app).post(
        '/api/v1/dataagent/agents/a/preview-tasks',
        json={'expected_revision': 1, 'topic_id': 'preview_1', 'message_content': 'hi', 'permission_mode': 'plan'},
        headers=headers,
    )
    assert ok.status_code == 200 and ok.json()['task_id'] == 'task_plan_1'
    assert order == ['reserve', ('update', 'preview_1', 'plan', admin.id), 'submit']

    order.clear()
    monkeypatch.setattr(admin_routes.agent_drafts, 'reserve_preview', lambda *_: (_ for _ in ()).throw(DraftConflict('busy')))
    conflict = TestClient(app).post(
        '/api/v1/dataagent/agents/a/preview-tasks',
        json={'expected_revision': 1, 'topic_id': 'preview_1', 'message_content': 'hi', 'permission_mode': 'bypassPermissions'},
        headers=headers,
    )
    assert conflict.status_code == 409
    assert order == []


def test_publish_mcp_selection_round_trip(monkeypatch):
    from unittest.mock import MagicMock
    from core import agent_draft_service as drafts
    from core.agent_profile_service import AgentProfileStore, normalize_agent_profile_payload
    from tests.account_test_helpers import bearer_headers, install_fake_accounts

    servers = {"a", "b"}
    profiles = AgentProfileStore()
    store = drafts.AgentDraftStore()
    old = normalize_agent_profile_payload({"name": "test", "mcp_server_ids": ["a", "b"]},
                                          available_skill_folders=set(), available_mcp_server_ids=servers)
    old.update(agent_id="agent_1", is_default=False, is_builtin=False)
    blob = encode(configuration(old))
    assert "mcp_tool_selection" not in json.loads(blob)
    row = dict(draft_json=blob, published_json=blob, revision=1, published_version=1)
    published = dict(old)
    conn = MagicMock()

    def execute(sql, args):
        if "SET draft_json" in sql:
            row.update(draft_json=args[0], revision=row["revision"] + 1)
        elif "INSERT INTO da_agent_profile" in sql:
            columns = sql.split("(", 1)[1].split(")", 1)[0].split(",")
            assert sql.count("%s") == len(args)
            record = dict(zip(map(str.strip, columns), args, strict=True))
            published.update(profiles._normalize_row(record))
        elif "SET published_json" in sql:
            row.update(published_json=row["draft_json"], published_version=2)
        else:
            pytest.fail(sql)

    conn.cursor.return_value.__enter__.return_value.execute.side_effect = execute
    monkeypatch.setattr(store, "_connect", lambda: conn)
    monkeypatch.setattr(store, "_read", lambda *args, **kwargs: row)
    monkeypatch.setattr(store, "ensure", lambda _: None)
    monkeypatch.setattr(drafts, "get_agent_profile", lambda _: published)
    monkeypatch.setattr(drafts, "get_agent_profile_store", lambda: profiles)
    monkeypatch.setattr(drafts, "available_mcp_server_ids", lambda: servers)

    monkeypatch.setattr(admin_routes, "agent_drafts", store)
    monkeypatch.setattr(admin_routes, "list_documents", lambda: [])
    monkeypatch.setattr(admin_routes, "skill_folders_from_documents", lambda _: set())
    _, admin, _ = install_fake_accounts()
    client = TestClient(app, headers=bearer_headers(admin.id))
    url = "/api/v1/dataagent/agents/agent_1"
    for invalid in ({"other": []}, {"a": [" "]}):
        response = client.put(url, json={"expected_revision": 1, "mcp_tool_selection": invalid})
        assert response.status_code == 400
        assert row["draft_json"] == blob

    unchanged = store.save("agent_1", {"mcp_tool_selection": {}}, 1, set())
    assert unchanged["revision"] == 1 and not unchanged["has_changes"]
    selection = {"a": ["get.item", "search"]}
    draft = client.put(url, json={"expected_revision": 1, "mcp_tool_selection": selection}).json()
    assert build_agent_snapshot(draft)["mcp_tool_selection"] == selection
    assert build_agent_snapshot(published)["mcp_tool_selection"] == {}
    result = client.post(url + "/publish", json={"expected_revision": draft["revision"]}).json()
    assert result["published_version"] == 2 and not result["has_changes"]
    assert build_agent_snapshot(published)["mcp_tool_selection"] == selection
