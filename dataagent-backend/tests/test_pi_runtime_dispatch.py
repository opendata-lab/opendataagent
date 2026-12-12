"""Pi-only dispatch, identity, credentials and cumulative execution budgets."""
from dataclasses import replace
from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).parents[1]))
from config import Settings
from core import task_executor as executor
from core import agent_identity
from core.agent_identity import current_headers
from core.pi_runtime import PiRunOutcome, execute_pi_run
from core.task_executor import TaskExecutionInput
from tests.test_pi_runtime_contract import _stub_cell


@pytest.fixture
def setup(monkeypatch,tmp_path):
    calls={}
    class Store:
        saved=None
        def get_session_checkpoint(self,_): return self.saved
        def record_task_system_prompt(self,*args): pass
        def get_topic_approved_tools(self,_): return []
        def commit_session_segment(self,**kw): calls['commit']=kw
    store=Store()
    monkeypatch.setattr(executor,'get_topic_task_store',lambda:store)
    monkeypatch.setattr(agent_identity,'_account_name',lambda uid:{7:'alice'}[uid])
    monkeypatch.setattr(executor,'resolve_runtime_provider_selection',lambda *a:{'provider_id':'local-test','model':'stub','api_format':'/v1/chat/completions','api_key':'control-only-token','base_url':'http://127.0.0.1:9999'})
    monkeypatch.setattr(executor,'resolve_enabled_skill_runtime',lambda:{})
    monkeypatch.setattr(executor,'resolve_agent_skill_runtime',lambda *a:{'primary_folder':'sample','enabled_roots':{'sample':str(tmp_path/'skill')}})
    monkeypatch.setattr(executor,'prepare_topic_workspace',lambda *a,**kw:tmp_path)
    monkeypatch.setattr(executor,'_build_system_prompt',lambda *a:'system')
    def servers(*a,**kw): calls['identity']=current_headers(); return {}
    monkeypatch.setattr(executor,'_build_mcp_servers',servers)
    monkeypatch.setattr(executor,'build_sandbox_config',lambda cfg,**kw:({'runId':kw['run_id']},tmp_path/'results'))
    params=TaskExecutionInput(task_id='task-test',topic_id='topic-test',question='hello',history=[{'role':'user','content':'old'}],
        provider_id='local-test',model='stub',agent_snapshot={'agent_id':'agent_default','name':'Test','skill_folders':[],'mcp_server_ids':[]},user_id=7)
    return calls,store,params


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome,expected',[('success','finished'),('failed','error'),('cancelled','suspended'),('parked','parked')])
async def test_outcomes_and_checkpoint_transaction(setup,monkeypatch,outcome,expected):
    calls,store,params=setup
    async def execute(ctx,**kw):
        calls['ctx']=ctx
        if outcome in {'success','parked'}:
            request={'request_id':'r1','kind':'question','payload':{'questions':[]}} if outcome=='parked' else None
            await kw['segment_handler']({'header':{},'entries':[],'leaf_id':None,'turns':2,'tool_calls':3,'tokens':{}},request,2.5,{})
        return PiRunOutcome(terminal_status=outcome,answer='answer',error_code='test_error' if outcome=='failed' else '')
    monkeypatch.setattr(executor,'execute_pi_run',execute)
    result=await executor.execute_task_stream(params)
    assert result.task_status==expected
    ctx=calls['ctx']; assert ctx.history==params.history
    assert ctx.to_init_payload()['sandbox']['runId']==ctx.run_id
    assert 'control-only-token' not in str(ctx.to_init_payload())
    assert calls['identity']=={'X-Agent-User-Id':'7','X-Agent-User-Name':'alice','X-Agent-Id':'agent_default'}
    assert ctx.runtime_env['TZ']=='Asia/Shanghai'
    assert ctx.runtime_env['DATAAGENT_PYTHON_BIN']=='/usr/local/bin/python'
    assert ctx.runtime_env['SKILLS_ROOT_DIR']=='/opt/skills'
    assert 'MYSQL_PASSWORD' not in ctx.runtime_env
    if outcome in {'success','parked'}:
        assert calls['commit']['state']['usage']=={'elapsed_seconds':2.5,'turns':2,'tool_calls':3,'tokens':{}}
        assert bool(calls['commit']['card'])==(outcome=='parked')


@pytest.mark.asyncio
async def test_next_task_restores_the_failed_segment_from_cell_stdio(setup, monkeypatch):
    calls, store, params = setup
    checkpoint = {
        "header": {"type": "session", "version": 3},
        "entries": [
            {"type": "message", "id": "u1", "message": {"role": "user", "content": params.question}},
            {"type": "message", "id": "t1", "message": {
                "role": "toolResult", "toolCallId": "call-1", "content": [{"type": "text", "text": "42"}],
            }},
        ],
        "leaf_id": "t1",
    }
    failed = _stub_cell(f"""
        read()
        send("session.entries", {checkpoint!r})
        event(1, "run.failed", {{"error_code": "PI_MODEL_ERROR"}})
    """)
    following = _stub_cell(f"""
        init = read()["payload"]
        assert init["session_checkpoint"] == {checkpoint!r}, init
        assert init["history"] == [], init
        assert init["prompt"] == "What did the tool return?", init
        event(1, "run.completed")
    """)

    async def execute(ctx, **kwargs):
        command = failed if ctx.task_id == params.task_id else following
        return await execute_pi_run(ctx, cell_command=command, **kwargs)

    store.append_sdk_record = lambda **kwargs: None
    monkeypatch.setattr(executor, "execute_pi_run", execute)
    result = await executor.execute_task_stream(params)
    assert result.task_status == "error"
    commit = calls["commit"]
    assert commit["card"] is None
    store.saved = {**commit["checkpoint"], "task_id": commit["task_id"], "version": 1, "state": commit["state"]}

    next_params = replace(params, task_id="next-task", question="What did the tool return?")
    result = await executor.execute_task_stream(next_params)
    assert result.task_status == "finished"
    assert calls["commit"]["expected_version"] == 1


@pytest.mark.asyncio
async def test_resume_subtracts_task_budget_and_does_not_replay_history(setup,monkeypatch):
    calls,store,params=setup
    store.saved={'task_id':params.task_id,'version':4,'header':{},'entries':[],'leaf_id':None,'state':{
        'usage':{'elapsed_seconds':100,'turns':5,'tool_calls':8},'plan_approved':False,
        'interaction':{'request_id':'r1','kind':'question','result':{'answers':[{'selected':['A']}]}}}}
    async def execute(ctx,**kw): calls['ctx']=ctx; return PiRunOutcome(terminal_status='success',answer='continued')
    monkeypatch.setattr(executor,'execute_pi_run',execute)
    await executor.execute_task_stream(params)
    ctx=calls['ctx']; assert ctx.total_timeout_seconds==1700
    assert ctx.max_turns==35 and ctx.max_tool_calls==192 and ctx.history==[]
    assert '"request_id": "r1"' in ctx.prompt
    store.saved['state']['usage']['elapsed_seconds']=1800
    with pytest.raises(ValueError,match='budget exhausted'):
        await executor.execute_task_stream(params)


@pytest.mark.asyncio
async def test_tokens_persist_across_segments_and_task_baseline_is_checkpointed(setup, monkeypatch):
    calls, store, params = setup
    params.workspace_before = {'output/existing.txt': (10, 'before')}
    store.saved = {'task_id': params.task_id, 'version': 1, 'header': {}, 'entries': [], 'leaf_id': None,
        'state': {'usage': {'turns': 1, 'tokens': {'input_tokens': 10, 'output_tokens': 2}}}}
    async def execute(ctx, **kwargs):
        await kwargs['segment_handler']({'header': {}, 'entries': [], 'leaf_id': None, 'turns': 1}, None, 1, {'input_tokens': 20, 'output_tokens': 3})
        return PiRunOutcome(terminal_status='success', answer='done', usage={'input_tokens': 20, 'output_tokens': 3})
    store.append_sdk_record = lambda **kwargs: None
    monkeypatch.setattr(executor, 'execute_pi_run', execute)
    result = await executor.execute_task_stream(params)
    assert result.usage == {'input_tokens': 30, 'output_tokens': 5}
    assert calls['commit']['state']['usage']['tokens'] == result.usage
    assert calls['commit']['state']['workspace_before'] == params.workspace_before


@pytest.mark.asyncio
async def test_sandbox_runtime_env_inherits_configured_timezone(setup, monkeypatch):
    calls, _, params = setup
    cfg = Settings(_env_file=None, dataagent_timezone='America/Los_Angeles')
    monkeypatch.setattr(executor, 'get_settings', lambda: cfg)

    async def execute(ctx, **kwargs):
        calls['ctx'] = ctx
        return PiRunOutcome(terminal_status='success', answer='ok')

    monkeypatch.setattr(executor, 'execute_pi_run', execute)
    await executor.execute_task_stream(params)
    assert calls['ctx'].runtime_env['TZ'] == 'America/Los_Angeles'
