"""Credential-free HTTP smoke using real Pi, Docker, MySQL, Redis and local fixtures.

Run after building Pi and oda-sandbox:test, with local MySQL/Redis running and
the backend port free (default 8900). Creates and deletes only its own providers, MCP server, agents
and topics. Logs stay in /tmp/dataagent-http-smoke-*.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid
import httpx

ROOT=Path(__file__).resolve().parents[2]
BACKEND=ROOT/'dataagent-backend'
PORT=os.environ.get('DATAAGENT_SMOKE_PORT','8900')
BASE='http://127.0.0.1:'+PORT
API='/api/v1/nl2sql'
ADMIN='/api/v1/nl2sql-admin'
AGENTS='/api/v1/dataagent'
SUFFIX=uuid.uuid4().hex[:10]
PROVIDER='smoke-'+SUFFIX
MCP='smoke-mcp-'+SUFFIX
SMOKE_USER='smoke_'+SUFFIX
SMOKE_PASS='SmokePass!'+SUFFIX
SMOKE_SECRET='smoke-test-secret-key-0123456789abcdef-0123456789'
LOGS=Path(tempfile.mkdtemp(prefix='dataagent-http-smoke-',dir='/tmp'))
STATE=LOGS/'writes.json'
processes=[]
topics=[]
schedules=[]
saved_default_provider=None
agent_id=None
backend=None
client=httpx.Client(base_url=BASE,timeout=20)


def request(method,path,**kwargs):
    result=client.request(method,path,**kwargs)
    if result.status_code>=400: raise RuntimeError(f'{method} {path}: {result.status_code} {result.text[:500]}')
    return result.json() if result.content else None


def spawn(name,args,env=None):
    process=subprocess.Popen(args,cwd=BACKEND,env=env or os.environ.copy(),stdout=(LOGS/(name+'.log')).open('ab'),stderr=subprocess.STDOUT)
    processes.append(process)
    return process


def stop(process):
    if process and process.poll() is None:
        process.terminate()
        try: process.wait(timeout=15)
        except subprocess.TimeoutExpired: process.kill();process.wait(timeout=5)


def wait_http(url):
    until=time.monotonic()+30
    while time.monotonic()<until:
        try:
            if httpx.get(url,timeout=1).status_code<500: return
        except httpx.HTTPError: pass
        time.sleep(.2)
    raise TimeoutError(url)


def start_backend(*, extra_env=None):
    global backend
    env=os.environ.copy()
    env.pop('DATAAGENT_CONFIG',None)
    env.update(MYSQL_HOST='127.0.0.1',MYSQL_PORT=env.get('MYSQL_PORT','3326'),MYSQL_USER='dataagent',MYSQL_PASSWORD='dataagent123',
        SESSION_MYSQL_DATABASE=env.get('DATAAGENT_SMOKE_SCHEMA','dataagent'),REDIS_HOST='127.0.0.1',REDIS_PORT=env.get('REDIS_PORT','6379'),
        DATAAGENT_SECRET_KEY=SMOKE_SECRET,DATAAGENT_DEFAULT_USER_PASSWORD=SMOKE_PASS,
        SKILLS_ROOT_DIR=str(ROOT/'.claude/skills'),DATAAGENT_HOST_ROOT=str(ROOT),
        DATAAGENT_RUNTIME_PI_DIR=str(ROOT/'dataagent-runtime-pi'),DATAAGENT_SANDBOX_IMAGE=env.get('DATAAGENT_SANDBOX_IMAGE','oda-sandbox:test'),
        DATAAGENT_NODE_BIN=os.environ.get('DATAAGENT_NODE_BIN',str(Path.home()/'.nvm/versions/node/v22.22.0/bin/node')),
        AGENT_TIMEOUT_SECONDS='60',AGENT_BASH_TIMEOUT_SECONDS='2',DATAAGENT_RUN_IDLE_TIMEOUT_SECONDS='5',
        SCHEDULE_SCAN_INTERVAL_SECONDS='5')
    if extra_env: env.update(extra_env)
    backend=spawn('backend',[sys.executable,'-m','uvicorn','main:app','--host','127.0.0.1','--port',PORT],env)
    wait_http(BASE+API+'/health')
    subprocess.run(
        [sys.executable,'-m','core.accounts','create-user','--username',SMOKE_USER,'--password',SMOKE_PASS,'--admin'],
        cwd=BACKEND,env=env,check=False,
    )
    request('POST',API+'/auth/login',json={'username':SMOKE_USER,'password':SMOKE_PASS})


def records(task_id): return request('GET',API+f'/tasks/{task_id}/sdk-events?limit=500')['records']


def wait_task(task_id,statuses={'finished','error','suspended'},seconds=30):
    until=time.monotonic()+seconds
    observed=[]
    while time.monotonic()<until:
        task=request('GET',API+f'/tasks/{task_id}')
        status=task['task_status']
        if not observed or status!=observed[-1]: observed.append(status)
        if status in statuses: return task,observed
        time.sleep(.1)
    raise TimeoutError(f'{task_id}: {observed}')


def submit(scenario,mode='default'):
    topic=request('POST',API+'/topics',json={'title':'SMOKE:'+scenario,'agent_id':agent_id,'permission_mode':mode})
    topics.append(topic['topic_id'])
    if scenario=='QUESTION':
        existing=ROOT/topic['topic_id']/'workspace/output/pre-existing.txt'
        existing.parent.mkdir(parents=True,exist_ok=True)
        existing.write_text('from an earlier task')
    accepted=request('POST',API+'/tasks/deliver-message',json={'topic_id':topic['topic_id'],'content':'SMOKE:'+scenario,
        'provider_id':PROVIDER,'model':'smoke','agent_id':agent_id})
    assert accepted['accepted'] and accepted['task_id']
    return topic['topic_id'],accepted['task_id']


def card(task_id,kind): return next(r['data'] for r in reversed(records(task_id)) if r['record_type']==kind)


def assert_finished(task_id,text):
    result,observed=wait_task(task_id)
    assert result['task_status']=='finished',(result,observed)
    message=request('GET',API+f'/tasks/{task_id}/message')
    assert text in message['content'],message
    with client.stream('GET',API+f'/tasks/{task_id}/sdk-events/stream',timeout=10) as stream:
        stream.raise_for_status(); events=[json.loads(line[6:]) for line in stream.iter_lines() if line.startswith('data: ')]
    assert any(e['event_type']=='run.completed' for e in events)
    print(f'PASS {text}: accepted, {observed}, persisted message, terminal SSE',flush=True)


def topic_containers(topic_id):
    ids=subprocess.check_output(['docker','ps','-aq','--filter','name=^/oda-sandbox-'],text=True).split()
    if not ids: return []
    inspected=json.loads(subprocess.check_output(['docker','inspect',*ids],text=True))
    return [item['Name'].lstrip('/') for item in inspected if any(topic_id in m.get('Source','') for m in item.get('Mounts',[]))]


def write_count(): return len(json.loads(STATE.read_text())) if STATE.exists() else 0


def main():
    global agent_id
    spawn('provider',[sys.executable,'-m','uvicorn','runtime_smoke_provider:app','--app-dir','tests/fixtures','--host','127.0.0.1','--port','8919'])
    env=os.environ.copy();env['DATAAGENT_SMOKE_STATE']=str(STATE)
    spawn('mcp',[sys.executable,'tests/fixtures/runtime_smoke_mcp.py'],env)
    wait_http('http://127.0.0.1:8919/docs');wait_http('http://127.0.0.1:8920/mcp')
    start_backend()
    request('POST',ADMIN+'/providers',json={'provider_id':PROVIDER,'name':'Local smoke fixture','api_format':'/v1/chat/completions',
        'enabled':True,'provider_enabled':True,'enabled_models':['smoke'],'custom_models':['smoke'],
        'api_key':'local-fixture-only','base_url':'http://127.0.0.1:8919'})
    request('POST',AGENTS+'/mcp/servers',json={'server_id':MCP,'name':'Local smoke MCP','transport':'http','url':'http://127.0.0.1:8920/mcp','enabled':True})
    draft=request('POST',AGENTS+'/agents',json={'name':'Runtime smoke '+SUFFIX,'skill_folders':['chart-visualization','report-generation'], 'mcp_server_ids':[MCP]})
    assert 'allowed_tools' not in draft and draft['sandbox_tools']==[]
    agent_id=draft['agent_id']
    request('POST',AGENTS+f'/agents/{agent_id}/publish',json={'expected_revision':draft['revision']})
    _,task=submit('LIVENESS');assert_finished(task,'smoke-ok')
    topic,task=submit('TOOLS');assert_finished(task,'tools-ok')
    assert (ROOT/topic/'workspace/output/count.txt').read_text()=='20001'
    topic,task=submit('MCP_READ');assert_finished(task,'mcp-read-ok')
    assert (ROOT/topic/'workspace/output/rows.txt').read_text()=='1000'
    from zipfile import ZipFile
    from xml.etree import ElementTree
    with ZipFile(ROOT/topic/'workspace/output/full-report.xlsx') as workbook:
        sheet=ElementTree.fromstring(workbook.read('xl/worksheets/sheet1.xml'))
        assert len(sheet.findall('.//{*}sheetData/{*}row'))==1001
    persisted=json.dumps(records(task),ensure_ascii=False)
    assert 'report_generation' in persisted and 'chart_spec' in persisted
    assert 'Smoke full chart' in persisted
    print('PASS bundled skills: complete 1000-row Excel and chart persisted through real sandbox Bash',flush=True)
    raw=[json.loads(p.read_text()) for p in (ROOT/topic/'results').glob('*.json')]
    assert any(isinstance(d,dict) and d.get('warning')=='metadata-preserved' and len(d.get('rows',[]))==1000 for d in raw)
    request('PATCH',AGENTS+f'/mcp/servers/{MCP}',json={'deferred':True})
    try:
        topic,task=submit('MCP_DEFERRED')
        assert_finished(task,'mcp-deferred-ok')
        assert any(len(json.loads(p.read_text()).get('rows',[]))==1000 for p in (ROOT/topic/'results').glob('*.json'))
    finally:
        request('PATCH',AGENTS+f'/mcp/servers/{MCP}',json={'deferred':False})
    topic,task=submit('QUESTION');waiting,_=wait_task(task,{'waiting_input'})
    q_containers=topic_containers(topic); assert len(q_containers)==1, q_containers
    parked_message=request('GET',API+f'/tasks/{task}/message')
    assert parked_message['status']=='running' and not parked_message['content'] and not parked_message['attachments'],parked_message
    question=card(task,'question_request');assert not (ROOT/topic/'workspace/after.txt').exists()
    _,other=submit('LIVENESS');assert_finished(other,'smoke-ok')
    stop(backend);start_backend()
    reply={'request_id':question['request_id'],'answers':[{'question':'Choose?','selected':['A']}]}
    assert request('POST',API+f'/tasks/{task}/question-answer',json=reply)['accepted']
    assert request('POST',API+f'/tasks/{task}/question-answer',json=reply)['accepted']
    assert_finished(task,'resumed-ok');assert not (ROOT/topic/'workspace/after.txt').exists()
    assert topic_containers(topic)==q_containers, 'Question park and resume must reuse the same container'
    assistant=request('GET',API+f'/tasks/{task}/message')
    attached={a['rel_path'] for a in assistant['attachments']}
    assert {'output/before-card.txt','output/after-card.txt'} <= attached, attached
    assert 'output/pre-existing.txt' not in attached, attached
    usage_events=[r['data']['usage'] for r in records(task) if r['event_type']=='usage.updated']
    for field in ('input_tokens','output_tokens'):
        assert assistant['usage'][field] == sum(u[field] for u in usage_events), (assistant['usage'],usage_events)
    print('PASS question restart, slot release, duplicate answer, no batch replay, attachments and token totals across segments',flush=True)
    for scenario,decision in [('PLAN','allow'),('PLAN_REJECT','deny')]:
        topic,task=submit(scenario,'plan');wait_task(task,{'waiting_permission'})
        permission=card(task,'permission_request')
        request('POST',API+f'/tasks/{task}/permission-decision',json={'request_id':permission['request_id'],'decision':decision})
        assert_finished(task,'plan-ok')
        assert (ROOT/topic/'workspace/approved.txt').exists()==(decision=='allow')
        assert not (ROOT/topic/'workspace/denied-before-plan.txt').exists()
    for scenario,decision in [('MCP_WRITE','allow'),('MCP_DENY','deny')]:
        before=write_count();_,task=submit(scenario);wait_task(task,{'waiting_permission'})
        permission=card(task,'permission_request');stop(backend);start_backend()
        reply={'request_id':permission['request_id'],'decision':decision}
        request('POST',API+f'/tasks/{task}/permission-decision',json=reply)
        request('POST',API+f'/tasks/{task}/permission-decision',json=reply)
        assert_finished(task,'write-resumed-ok');assert write_count()==before+(decision=='allow')
    _,task=submit('MCP_ERROR');wait_task(task,{'waiting_permission'})
    permission=card(task,'permission_request')
    request('POST',API+f'/tasks/{task}/permission-decision',json={'request_id':permission['request_id'],'decision':'allow'})
    assert_finished(task,'write-error-reported')
    error_tools=[r for r in records(task) if r['event_type']=='tool.completed' and r['data'].get('is_error')]
    assert any('Validation rejected' in json.dumps(r['data']) for r in error_tools)
    print('PASS explicit MCP server error acknowledged and reported without unknown result',flush=True)
    before=write_count();_,task=submit('MCP_UNKNOWN');wait_task(task,{'waiting_permission'})
    permission=card(task,'permission_request')
    request('POST',API+f'/tasks/{task}/permission-decision',json={'request_id':permission['request_id'],'decision':'allow'})
    until=time.monotonic()+10
    while write_count()==before and time.monotonic()<until: time.sleep(.1)
    assert write_count()==before+1
    stop(backend);start_backend()
    result,_=wait_task(task);assert result['task_status']=='suspended',result
    assert write_count()==before+1
    print('PASS unknown external write is suspended without replay',flush=True)
    _,task=submit('CANCEL');wait_task(task,{'running'})
    request('POST',API+f'/tasks/{task}/cancel');result,_=wait_task(task);assert result['task_status']=='suspended',result
    t_to,task=submit('BASH_TIMEOUT');result,_=wait_task(task);assert result['task_status']=='error',result
    assert 'SANDBOX_COMMAND_TIMEOUT' in str(result)
    assert len(topic_containers(t_to))==1, 'Command timeout must keep container reusable'
    _,task=submit('IDLE');result,_=wait_task(task);assert result['task_status']=='error',result
    assert 'PI_RUN_IDLE_TIMEOUT' in str(result)
    # PR1a: verify per-topic lifecycle (E1.2, E3.3, E3.4, E3.6, E4.1-E4.3, E5.1, E5.3) without global zero-container assertion.
    t_sbx=request('POST',API+'/topics',json={'title':'SMOKE:SANDBOX_PR1A','agent_id':agent_id})['topic_id']
    topics.append(t_sbx)
    t_greet=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_sbx,'content':'SMOKE:LIVENESS','provider_id':PROVIDER,'model':'smoke','agent_id':agent_id})['task_id']
    assert_finished(t_greet,'smoke-ok')
    assert topic_containers(t_sbx)==[], 'Plain greeting must create zero containers'
    t_add=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_sbx,'content':'SMOKE:CALC_ADD','provider_id':PROVIDER,'model':'smoke','agent_id':agent_id})['task_id']
    assert_finished(t_add,'calc-add-ok')
    c_first=topic_containers(t_sbx); assert len(c_first)==1, c_first
    dl=client.get(API+f'/topics/{t_sbx}/files/output/a.txt')
    assert dl.status_code==200 and dl.text.strip()=='2',(dl.status_code,dl.text)
    up=client.post(API+f'/topics/{t_sbx}/files',files={'file':('in.csv',b'k,v\nx,1\n','text/csv')})
    assert up.status_code==200, up.text
    t_rw=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_sbx,'content':'SMOKE:REUSE_WRITE','provider_id':PROVIDER,'model':'smoke','agent_id':agent_id})['task_id']
    assert_finished(t_rw,'reuse-write-ok')
    assert topic_containers(t_sbx)==c_first, 'Follow-up turn must reuse container'
    listed={f['rel_path'] for f in request('GET',API+f'/topics/{t_sbx}/files')['files']}
    assert {'output/a.csv','output/a.txt','uploads/in.csv'}<=listed, listed
    t_rr=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_sbx,'content':'SMOKE:REUSE_READ','provider_id':PROVIDER,'model':'smoke','agent_id':agent_id})['task_id']
    assert_finished(t_rr,'reuse-read-ok')
    assert topic_containers(t_sbx)==c_first
    # External removal -> next turn rebuilds with a new container ID and still reads mounted files (E4.2).
    subprocess.run(['docker','rm','-f',c_first[0]],check=True,stdout=subprocess.DEVNULL)
    assert topic_containers(t_sbx)==[]
    t_rb=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_sbx,'content':'SMOKE:REUSE_READ','provider_id':PROVIDER,'model':'smoke','agent_id':agent_id})['task_id']
    assert_finished(t_rb,'reuse-read-ok')
    c_rebuilt=topic_containers(t_sbx); assert len(c_rebuilt)==1 and c_rebuilt!=c_first, (c_first,c_rebuilt)
    # Deleting this topic cleans only this topic's container (E5.3).
    request('DELETE',API+f'/topics/{t_sbx}'); topics.remove(t_sbx)
    assert topic_containers(t_sbx)==[]
    assert topic_containers(t_to), 'Deleting one topic must not affect another topic container'
    print('PASS cancel, command timeout, idle timeout, per-topic sandbox reuse, external rebuild, and delete cleanup',flush=True)

    draft=request('PUT',AGENTS+f'/agents/{agent_id}',json={'expected_revision':draft['revision'],'sandbox_tools':['ls','grep']})
    assert draft['sandbox_tools']==['ls','grep']
    request('POST',AGENTS+f'/agents/{agent_id}/publish',json={'expected_revision':draft['revision']})
    _,task=submit('SANDBOX_ALLOWLIST');assert_finished(task,'sandbox-allowlist-ok')

    def publish_tools(revision, names):
        saved=request('PUT',AGENTS+f'/agents/{agent_id}',json={
            'expected_revision':revision,'mcp_tool_selection':{MCP:names}})
        assert saved['mcp_tool_selection']=={MCP:names}
        request('POST',AGENTS+f'/agents/{agent_id}/publish',json={'expected_revision':saved['revision']})
        return saved['revision']

    detected=request('POST',AGENTS+f'/mcp/servers/{MCP}/detections')
    assert detected['status']=='verified',detected
    assert {t['name'] for t in detected['tools']}=={'smoke_read_large','smoke_write_record','smoke_write_rejected'}
    revision=publish_tools(draft['revision'],['smoke_read_large','smoke_write_record'])
    before=write_count()
    _,task=submit('MCP_SELECTED')
    wait_task(task,{'waiting_permission'})
    permission=card(task,'permission_request')
    assert write_count()==before
    revision=publish_tools(revision,['smoke_read_large'])
    request('POST',API+f'/tasks/{task}/permission-decision',json={
        'request_id':permission['request_id'],'decision':'allow'})
    assert_finished(task,'selected-write-ok')
    assert write_count()==before+1
    _,task=submit('MCP_READ_ONLY')
    assert_finished(task,'selected-read-only-ok')

    global saved_default_provider
    prev_settings=request('GET',ADMIN+'/settings')
    if prev_settings.get('provider_id') and prev_settings.get('model') and prev_settings['provider_id']!=PROVIDER:
        saved_default_provider=(prev_settings['provider_id'],prev_settings['model'])
    request('PUT',ADMIN+'/settings',json={'provider_id':PROVIDER,'model':'smoke'})
    sched_topic=request('POST',API+'/topics',json={'title':'SMOKE:SCHEDULE_SRC','agent_id':agent_id})['topic_id']
    topics.append(sched_topic)
    updated_agent_name='Runtime smoke v2 '+SUFFIX
    saved_v2=request('PUT',AGENTS+f'/agents/{agent_id}',json={'expected_revision':revision,'name':updated_agent_name})
    request('POST',AGENTS+f'/agents/{agent_id}/publish',json={'expected_revision':saved_v2['revision']})
    sch_current=request('POST',API+'/message-schedule',json={
        'topic_id':sched_topic,'name':'Smoke current '+SUFFIX,
        'message_type':'text','message_content':'SMOKE:LIVENESS',
        'cron_expr':'* * * * *','timezone':'UTC','run_mode':'current_topic','enabled':True})
    sch_new=request('POST',API+'/message-schedule',json={
        'topic_id':sched_topic,'name':'Smoke standalone '+SUFFIX,
        'message_type':'text','message_content':'SMOKE:LIVENESS',
        'cron_expr':'* * * * *','timezone':'UTC','run_mode':'new_topic','enabled':True})
    schedules.extend([sch_current['schedule_id'],sch_new['schedule_id']])
    queried=request('POST',API+'/message-schedule/queries',json={'topic_id':sched_topic,'page':1,'page_size':20})
    assert {item['schedule_id'] for item in queried['list']}>={sch_current['schedule_id'],sch_new['schedule_id']},queried

    def wait_schedule_completed(schedule_id,seconds=95):
        until=time.monotonic()+seconds
        last=None
        while time.monotonic()<until:
            logs=request('POST',API+f'/message-schedule/{schedule_id}/logs',json={'page':1,'page_size':10})['list']
            if logs:
                last=logs[0]
                if last['status']=='completed': return last
                if last['status'] in {'failed','suspended'}: raise AssertionError(f'schedule {schedule_id} failed: {last}')
            time.sleep(1)
        raise TimeoutError(f'schedule {schedule_id} did not complete: {last}')

    log_current=wait_schedule_completed(sch_current['schedule_id'])
    log_new=wait_schedule_completed(sch_new['schedule_id'])
    for sch in (sch_current,sch_new):
        request('PUT',API+f"/message-schedule/{sch['schedule_id']}",json={
            'topic_id':sched_topic,'name':sch['name'],'message_type':'text',
            'message_content':'SMOKE:LIVENESS','cron_expr':'* * * * *','timezone':'UTC',
            'run_mode':sch['run_mode'],'enabled':False})
    assert log_current['topic_id']==sched_topic and log_current['task_id'],log_current
    assert log_new['topic_id'] and log_new['topic_id']!=sched_topic and log_new['task_id'],log_new
    topics.append(log_new['topic_id'])
    assert 'smoke-ok' in request('GET',API+f"/tasks/{log_current['task_id']}/message")['content']
    assert 'smoke-ok' in request('GET',API+f"/tasks/{log_new['task_id']}/message")['content']
    src_topic_detail=request('GET',API+f'/topics/{sched_topic}')
    assert src_topic_detail['agent']['name']=='Runtime smoke '+SUFFIX,src_topic_detail
    new_topic_detail=request('GET',API+f"/topics/{log_new['topic_id']}")
    assert new_topic_detail['agent_id']==agent_id and new_topic_detail['agent']['name']==updated_agent_name,new_topic_detail
    new_msgs=request('GET',API+f"/topics/{log_new['topic_id']}/messages")['items']
    assert any(m['sender_type']=='assistant' and 'smoke-ok' in m['content'] for m in new_msgs),new_msgs
    recent=request('POST',API+'/message-schedule/logs/recent',json={'page':1,'page_size':20})
    assert recent['unread_count']>=2,recent
    marked=request('POST',API+f"/message-schedule/logs/{log_new['schedule_log_id']}/read")
    assert marked['is_read'] is True and marked['read_at'],marked
    print('PASS scheduled tasks: current_topic and new_topic modes fired, logged, persisted, and marked read',flush=True)

    run_main_assistant_smoke()


extra_agents=[]
saved_widget_sites=None
saved_default_remote_mcp=None


def run_main_assistant_smoke():
    """PR A offline HTTP smoke: P1-P4, P6 across 4 channels, Remote MCP, and scheduled card approval."""
    global saved_widget_sites, saved_default_remote_mcp
    stop(backend)
    start_backend(extra_env={'TASK_MAX_CONCURRENCY':'1'})
    queries_log=LOGS/'queries.json'

    def make_specialist(name,desc,visibility='all'):
        d=request('POST',AGENTS+'/agents',json={
            'name':name+' '+SUFFIX,'description':desc,'mcp_server_ids':[MCP],'visibility':{'mode':visibility}})
        request('POST',AGENTS+f"/agents/{d['agent_id']}/publish",json={'expected_revision':d['revision']})
        extra_agents.append(d['agent_id'])
        return d['agent_id'], name+' '+SUFFIX

    sales_id,sales_name=make_specialist('销售问数','负责销售与退货率查询','selected')
    finance_id,finance_name=make_specialist('财务问数','负责财务成本与利润查询','selected')
    odw_id,odw_name=make_specialist('ODW开发','负责工作流查询与任务创建','selected')

    # Enable two widget sites (site A & site B) and remote MCP on agent_default (restored in cleanup).
    cur_settings=request('GET',ADMIN+'/settings')
    saved_widget_sites=cur_settings.get('widget_allowed_sites') or []
    widget_site='smoke-site-a-'+SUFFIX
    widget_site_b='smoke-site-b-'+SUFFIX
    request('PUT',ADMIN+'/settings',json={'widget_allowed_sites':[
        *saved_widget_sites,
        {'website_id':widget_site,'allowed_origins':['http://127.0.0.1:'+PORT]},
        {'website_id':widget_site_b,'allowed_origins':['http://127.0.0.1:'+PORT]},
    ]})
    default_prof=request('GET',AGENTS+'/agents/agent_default')
    saved_default_remote_mcp=bool(default_prof.get('remote_mcp_enabled'))
    request('PUT',AGENTS+'/agents/agent_default/remote-mcp',json={'enabled':True})

    # 1) Direct QA on agent_default -> zero child topics (later reused as legacy default topic to start a child).
    t_direct=request('POST',API+'/topics',json={'title':'MA:direct','agent_id':'agent_default'})['topic_id']
    topics.append(t_direct)
    sub=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_direct,'content':'SMOKE:MA_DIRECT 如何计算环比','provider_id':PROVIDER,'model':'smoke'})
    assert_finished(sub['task_id'],'环比')
    assert not any(r['record_type']=='delegation' for r in records(sub['task_id']))

    # 2) P1 -> P5: unspecified routing to 销售问数, then quoted continuation "按品类拆" reuses child topic & context.
    q_before=len(json.loads(queries_log.read_text())) if queries_log.exists() else 0
    t_p1=request('POST',API+'/topics',json={'title':'MA:P1','agent_id':'agent_default'})['topic_id']
    topics.append(t_p1)
    sub_p1=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_p1,'content':'SMOKE:MA_P1 上月华东退货率','provider_id':PROVIDER,'model':'smoke'})
    assert_finished(sub_p1['task_id'],'销售问数')
    p1_delegs=[r['data'] for r in records(sub_p1['task_id']) if r['record_type']=='delegation']
    assert p1_delegs and p1_delegs[-1]['agent_id']==sales_id and p1_delegs[-1]['status']=='finished',p1_delegs
    p1_child_id=p1_delegs[0]['child_topic_id']
    topics.append(p1_child_id)
    q_after=json.loads(queries_log.read_text())[q_before:]
    assert any(entry['agent_id']==sales_id and entry['user']==SMOKE_USER for entry in q_after),q_after

    # P5 quoted follow-up on t_p1 quoting p1_child_id.
    sub_p5=request('POST',API+'/tasks/deliver-message',json={
        'topic_id':t_p1,'content':'SMOKE:MA_P5_QUOTE 按品类拆','quoted_topic_id':p1_child_id,'provider_id':PROVIDER,'model':'smoke'})
    assert_finished(sub_p5['task_id'],'按品类拆解')
    p5_delegs=[r['data'] for r in records(sub_p5['task_id']) if r['record_type']=='delegation']
    assert p5_delegs and p5_delegs[-1]['child_topic_id']==p1_child_id and p5_delegs[-1]['status']=='finished',p5_delegs
    p1_parent_msgs=request('GET',API+f'/topics/{t_p1}/messages')['items']
    p5_user_msg=next(m for m in reversed(p1_parent_msgs) if m['sender_type']=='user')
    assert p5_user_msg['quoted_topic_id']==p1_child_id,p5_user_msg
    p1_child_msgs=request('GET',API+f'/topics/{p1_child_id}/messages')['items']
    assert len([m for m in p1_child_msgs if m['sender_type']=='user'])==2,p1_child_msgs
    assert any('3.2%' in m['content'] and '家电' in m['content'] for m in p1_child_msgs if m['sender_type']=='assistant'),p1_child_msgs
    web_hist_p5=request('GET',API+'/topics?include_children=true')
    assert [t['topic_id'] for t in web_hist_p5 if t.get('parent_topic_id')==t_p1]==[p1_child_id]
    assert client.post(API+'/tasks/deliver-message',json={'topic_id':p1_child_id,'content':'直接发子会话'}).status_code==400
    assert client.post(API+'/tasks/deliver-message',json={'topic_id':t_p1,'content':'冲突','quoted_topic_id':p1_child_id,'target_agent_id':sales_id}).status_code==400
    print('PASS main-assistant P1->P5: quote reuses child topic & checkpoint context, persists quoted_topic_id',flush=True)

    # 3) P2: @财务问数 runs only 财务问数, next plain question routes to 销售问数.
    t_p2=request('POST',API+'/topics',json={'title':'MA:P2','agent_id':'agent_default'})['topic_id']
    topics.append(t_p2)
    sub_p2a=request('POST',API+'/tasks/deliver-message',json={
        'topic_id':t_p2,'content':f'@{finance_name} SMOKE:MA_P2 11 月成本是多少','provider_id':PROVIDER,'model':'smoke'})
    assert_finished(sub_p2a['task_id'],'财务问数')
    p2a_delegs=[r['data'] for r in records(sub_p2a['task_id']) if r['record_type']=='delegation']
    assert {d['agent_id'] for d in p2a_delegs}=={finance_id},p2a_delegs
    topics.append(p2a_delegs[0]['child_topic_id'])
    sub_p2b=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_p2,'content':'SMOKE:MA_P1 上月华东退货率','provider_id':PROVIDER,'model':'smoke'})
    assert_finished(sub_p2b['task_id'],'销售问数')
    p2b_delegs=[r['data'] for r in records(sub_p2b['task_id']) if r['record_type']=='delegation']
    assert {d['agent_id'] for d in p2b_delegs}=={sales_id},p2b_delegs
    topics.append(p2b_delegs[0]['child_topic_id'])

    # 4) P3: dual-specialist sequential execution under TASK_MAX_CONCURRENCY=1 with parent SSE across waiting_child.
    t_p3=request('POST',API+'/topics',json={'title':'MA:P3','agent_id':'agent_default'})['topic_id']
    topics.append(t_p3)
    sub_p3=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_p3,'content':'SMOKE:MA_P3 对比华东退货率和 11 月成本','provider_id':PROVIDER,'model':'smoke'})
    with client.stream('GET',API+f"/tasks/{sub_p3['task_id']}/sdk-events/stream",timeout=45) as stream:
        stream.raise_for_status()
        p3_events=[json.loads(line[6:]) for line in stream.iter_lines() if line.startswith('data: ')]
    assert any(e.get('event_type')=='run.completed' for e in p3_events)
    p3_delegs=[e['data'] for e in p3_events if e.get('record_type')=='delegation']
    seen_order=[]
    for d in p3_delegs:
        if d['child_task_id'] not in seen_order: seen_order.append(d['child_task_id'])
    assert len(seen_order)==2,p3_delegs
    first_agent=next(d['agent_id'] for d in p3_delegs if d['child_task_id']==seen_order[0])
    second_agent=next(d['agent_id'] for d in p3_delegs if d['child_task_id']==seen_order[1])
    assert (first_agent,second_agent)==(sales_id,finance_id),(first_agent,second_agent)
    for d in p3_delegs:
        if d['child_topic_id'] not in topics: topics.append(d['child_topic_id'])
    p3_msg=request('GET',API+f"/tasks/{sub_p3['task_id']}/message")
    assert '销售问数' in p3_msg['content'] and '财务问数' in p3_msg['content'],p3_msg
    p3_sales_child=next(d['child_topic_id'] for d in p3_delegs if d['agent_id']==sales_id)
    p3_fin_child=next(d['child_topic_id'] for d in p3_delegs if d['agent_id']==finance_id)
    # P3 -> P7: history, child details, child tool/result messages, and cross-agent search.
    p7_hist=request('GET',API+'/topics?include_children=true')
    p7_by_id={item['topic_id']:item for item in p7_hist}
    assert p7_by_id[t_p3]['parent_topic_id'] is None
    assert p7_by_id[p3_sales_child]['parent_topic_id']==t_p3 and p7_by_id[p3_sales_child]['agent_id']==sales_id
    assert p7_by_id[p3_fin_child]['parent_topic_id']==t_p3 and p7_by_id[p3_fin_child]['agent_id']==finance_id
    assert request('GET',API+f'/topics/{p3_sales_child}')['parent_topic_id']==t_p3
    assert request('GET',API+f'/topics/{p3_fin_child}')['parent_topic_id']==t_p3
    sales_child_msgs=request('GET',API+f'/topics/{p3_sales_child}/messages')['items']
    fin_child_msgs=request('GET',API+f'/topics/{p3_fin_child}/messages')['items']
    assert any('smoke_read_large' in json.dumps(m.get('records') or []) and '3.2%' in m['content'] for m in sales_child_msgs if m['sender_type']=='assistant'),sales_child_msgs
    assert any('smoke_read_large' in json.dumps(m.get('records') or []) and '120' in m['content'] for m in fin_child_msgs if m['sender_type']=='assistant'),fin_child_msgs
    print('PASS main-assistant P1/P2/P3/P7: direct QA, sales identity, @specify, 1-slot dual specialist, history & child process',flush=True)

    # 5) P4: ODW write approval projected to parent, survives restart, duplicate approve writes once.
    before_w=write_count()
    t_p4=request('POST',API+'/topics',json={'title':'MA:P4','agent_id':'agent_default'})['topic_id']
    topics.append(t_p4)
    sub_p4=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_p4,'content':'SMOKE:MA_P4 请 ODW开发 创建一个任务','provider_id':PROVIDER,'model':'smoke'})
    until=time.monotonic()+30
    parent_card=None
    while time.monotonic()<until:
        cards=[r['data'] for r in records(sub_p4['task_id']) if r['record_type']=='permission_request']
        if cards: parent_card=cards[-1]; break
        time.sleep(.15)
    assert parent_card and parent_card.get('child_task_id'),parent_card
    assert request('GET',API+f"/tasks/{sub_p4['task_id']}")['task_status']=='waiting_child'
    assert write_count()==before_w
    topics.append(parent_card['child_topic_id'])
    stop(backend); start_backend(extra_env={'TASK_MAX_CONCURRENCY':'1'})
    reply={'request_id':parent_card['request_id'],'decision':'allow'}
    request('POST',API+f"/tasks/{parent_card['child_task_id']}/permission-decision",json=reply)
    request('POST',API+f"/tasks/{parent_card['child_task_id']}/permission-decision",json=reply)
    assert_finished(sub_p4['task_id'],'ODW开发')
    assert write_count()==before_w+1
    print('PASS main-assistant P4: projected card, restart, single write, parent summary',flush=True)

    # 6) Task 1.8 Remote MCP: read succeeds, write requiring approval is skipped, 0 approval cards.
    tok=request('POST',AGENTS+'/mcp-tokens',headers={'Origin':BASE},json={'name':'ma-smoke'})['token']
    before_mcp_w=write_count()
    mcp_headers={'Authorization':'Bearer '+tok,'Accept':'application/json, text/event-stream'}
    mcp_resp=client.post('/api/v1/remote-agents/agent_default/mcp',headers=mcp_headers,json={
        'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'ask','arguments':{
            'question':'SMOKE:MA_REMOTE_RW 查工作流并创建任务','request_key':'ma-remote-'+SUFFIX}}})
    assert mcp_resp.status_code==200,mcp_resp.text
    mcp_payload=[json.loads(line[6:]) for line in mcp_resp.text.splitlines() if line.startswith('data: ')][-1]['result']
    sc=mcp_payload['structuredContent']
    while sc.get('status')=='in_progress':
        time.sleep(.5)
        gr=client.post('/api/v1/remote-agents/agent_default/mcp',headers=mcp_headers,json={
            'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'get_run','arguments':{'run_id':sc['run_id']}}})
        sc=[json.loads(line[6:]) for line in gr.text.splitlines() if line.startswith('data: ')][-1]['result']['structuredContent']
    assert sc['status']=='answered' and '跳过' in sc['answer'],sc
    assert write_count()==before_mcp_w
    topics.append(sc['thread_id'])
    print('PASS main-assistant 1.8: remote MCP read succeeded and write skipped with zero writes',flush=True)

    # 7) Task 1.9 Scheduled task on agent_default: child approval syncs parent schedule log -> approve -> completed.
    before_sch_w=write_count()
    t_sch=request('POST',API+'/topics',json={'title':'MA:Sched','agent_id':'agent_default'})['topic_id']
    topics.append(t_sch)
    sch_ma=request('POST',API+'/message-schedule',json={
        'topic_id':t_sch,'name':'MA sched '+SUFFIX,'message_type':'text',
        'message_content':'SMOKE:MA_P4 定时创建任务','cron_expr':'* * * * *','timezone':'UTC','run_mode':'current_topic','enabled':True})
    schedules.append(sch_ma['schedule_id'])
    until=time.monotonic()+95
    waiting_log=None
    while time.monotonic()<until:
        logs=request('POST',API+f"/message-schedule/{sch_ma['schedule_id']}/logs",json={'page':1,'page_size':10})['list']
        if logs and logs[0]['status']=='waiting_permission':
            waiting_log=logs[0]; break
        time.sleep(1)
    request('PUT',API+f"/message-schedule/{sch_ma['schedule_id']}",json={
        'topic_id':t_sch,'name':sch_ma['name'],'message_type':'text',
        'message_content':'SMOKE:MA_P4 定时创建任务','cron_expr':'* * * * *','timezone':'UTC','run_mode':'current_topic','enabled':False})
    assert waiting_log and waiting_log['topic_id']==t_sch and waiting_log['task_id'],waiting_log
    assert write_count()==before_sch_w
    sch_card=card(waiting_log['task_id'],'permission_request')
    topics.append(sch_card['child_topic_id'])
    request('POST',API+f"/tasks/{sch_card['child_task_id']}/permission-decision",json={'request_id':sch_card['request_id'],'decision':'allow'})
    assert_finished(waiting_log['task_id'],'ODW开发')
    assert write_count()==before_sch_w+1
    done_logs=request('POST',API+f"/message-schedule/{sch_ma['schedule_id']}/logs",json={'page':1,'page_size':10})['list']
    assert done_logs[0]['status']=='completed',done_logs
    print('PASS main-assistant 1.9: scheduled delegation card synced to parent log, approved once, completed',flush=True)

    # 8) P6: limited user without 财务问数 rejected across Web, Widget, Remote MCP, and Schedule.
    limited_user='smoke_lim_'+SUFFIX
    limited_pass='LimPass!'+SUFFIX
    created_u=request('POST',AGENTS+'/users',json={'username':limited_user,'display_name':'Limited','role_keys':['user']})
    request('POST',AGENTS+f"/users/{created_u['id']}/reset-password")
    request('PUT',AGENTS+f'/agents/{sales_id}/grants',json={'user_ids':[created_u['id']],'role_ids':[]})
    lim_client=httpx.Client(base_url=BASE,timeout=20)
    lim_client.post(API+'/auth/login',json={'username':limited_user,'password':SMOKE_PASS}).raise_for_status()
    t_lim=lim_client.post(API+'/topics',json={'title':'MA:P6','agent_id':'agent_default'}).json()['topic_id']
    # Web structured target & @mention -> 400 没有可用的助手.
    r1=lim_client.post(API+'/tasks/deliver-message',json={'topic_id':t_lim,'content':'11月成本','target_agent_id':finance_id})
    assert r1.status_code==400 and '没有可用的助手' in r1.text,(r1.status_code,r1.text)
    r2=lim_client.post(API+'/tasks/deliver-message',json={'topic_id':t_lim,'content':f'@{finance_name} 11月成本'})
    assert r2.status_code==400 and '没有可用的助手' in r2.text,(r2.status_code,r2.text)
    # Web model-forged target -> error 没有可用的助手, zero delegation records.
    r3=lim_client.post(API+'/tasks/deliver-message',json={'topic_id':t_lim,'content':f'SMOKE:MA_P6_FORGE FORGE:{finance_id}','provider_id':PROVIDER,'model':'smoke'}).json()
    res3,_=wait_task(r3['task_id']) if False else (None,None)
    until=time.monotonic()+30
    while time.monotonic()<until:
        res3=lim_client.get(API+f"/tasks/{r3['task_id']}").json()
        if res3['task_status'] in {'finished','error','suspended'}: break
        time.sleep(.1)
    assert res3['task_status']=='error' and '没有可用的助手' in str(res3.get('error')),res3
    # Widget model-forged target.
    w_headers={'X-DataAgent-Client':'widget','X-DataAgent-Website-Id':widget_site,'X-DataAgent-User-Id':limited_user}
    w_client=httpx.Client(base_url=BASE,timeout=20,headers=w_headers)
    t_w=w_client.post(API+'/topics',json={'title':'MA:P6:W','agent_id':'agent_default'}).json()['topic_id']
    rw=w_client.post(API+'/tasks/deliver-message',json={'topic_id':t_w,'content':f'SMOKE:MA_P6_FORGE FORGE:{finance_id}','provider_id':PROVIDER,'model':'smoke'}).json()
    until=time.monotonic()+30
    while time.monotonic()<until:
        resw=w_client.get(API+f"/tasks/{rw['task_id']}").json()
        if resw['task_status'] in {'finished','error','suspended'}: break
        time.sleep(.1)
    assert resw['task_status']=='error' and '没有可用的助手' in str(resw.get('error')),resw
    # Remote MCP model-forged target.
    lim_tok=lim_client.post(AGENTS+'/mcp-tokens',headers={'Origin':BASE},json={'name':'lim-p6'}).json()['token']
    rmcp=lim_client.post('/api/v1/remote-agents/agent_default/mcp',headers={'Authorization':'Bearer '+lim_tok,'Accept':'application/json, text/event-stream'},json={
        'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'ask','arguments':{
            'question':f'SMOKE:MA_P6_FORGE FORGE:{finance_id}','request_key':'lim-p6-'+SUFFIX}}})
    rmcp_sc=[json.loads(line[6:]) for line in rmcp.text.splitlines() if line.startswith('data: ')][-1]['result']['structuredContent']
    assert rmcp_sc['status']=='failed' and '没有可用的助手' in str(rmcp_sc.get('error')),rmcp_sc
    # Schedule model-forged target.
    sch_lim=lim_client.post(API+'/message-schedule',json={
        'topic_id':t_lim,'name':'Lim P6 '+SUFFIX,'message_type':'text',
        'message_content':f'SMOKE:MA_P6_FORGE FORGE:{finance_id}','cron_expr':'* * * * *','timezone':'UTC','run_mode':'current_topic','enabled':True}).json()
    until=time.monotonic()+95
    lim_log=None
    while time.monotonic()<until:
        logs=lim_client.post(API+f"/message-schedule/{sch_lim['schedule_id']}/logs",json={'page':1,'page_size':10}).json()['list']
        if logs and logs[0]['status']=='failed': lim_log=logs[0]; break
        time.sleep(1)
    lim_client.delete(API+f"/message-schedule/{sch_lim['schedule_id']}")
    assert lim_log and '没有可用的助手' in str(lim_log.get('error_message')),lim_log
    for tid in (t_lim,t_w,rmcp_sc.get('thread_id')):
        if tid: lim_client.delete(API+f'/topics/{tid}')
    print('PASS main-assistant P6: unauthorized target rejected across Web, Widget, Remote MCP, and Schedule',flush=True)

    # 9) Task 2.4 (PR B): dual-site Widget delegation/quote/isolation, legacy direct specialist & legacy default topic, cross-agent search.
    wa_headers={'X-DataAgent-Client':'widget','X-DataAgent-Website-Id':widget_site,'X-DataAgent-User-Id':SMOKE_USER,'Origin':'http://127.0.0.1:'+PORT}
    wb_headers={'X-DataAgent-Client':'widget','X-DataAgent-Website-Id':widget_site_b,'X-DataAgent-User-Id':SMOKE_USER,'Origin':'http://127.0.0.1:'+PORT}
    wa_client=httpx.Client(base_url=BASE,timeout=20,headers=wa_headers)
    wb_client=httpx.Client(base_url=BASE,timeout=20,headers=wb_headers)
    t_wa=wa_client.post(API+'/topics',json={'title':'MA:WidgetA','agent_id':'agent_default'}).json()['topic_id']
    topics.append(t_wa)
    sub_wa1=wa_client.post(API+'/tasks/deliver-message',json={'topic_id':t_wa,'content':'SMOKE:MA_P1 上月华东退货率','provider_id':PROVIDER,'model':'smoke'}).json()
    assert_finished(sub_wa1['task_id'],'销售问数')
    wa_child=next(r['data']['child_topic_id'] for r in records(sub_wa1['task_id']) if r['record_type']=='delegation')
    topics.append(wa_child)
    wa_hist=wa_client.get(API+'/topics',params={'agent_id':'agent_default','include_children':'true'}).json()
    wa_ids={item['topic_id'] for item in wa_hist}
    assert {t_wa,wa_child}<=wa_ids,wa_ids
    sub_wa2=wa_client.post(API+'/tasks/deliver-message',json={'topic_id':t_wa,'content':'SMOKE:MA_P5_QUOTE 按品类拆','quoted_topic_id':wa_child,'provider_id':PROVIDER,'model':'smoke'}).json()
    assert_finished(sub_wa2['task_id'],'按品类拆解')
    wa_hist2=wa_client.get(API+'/topics',params={'agent_id':'agent_default','include_children':'true'}).json()
    assert [t['topic_id'] for t in wa_hist2 if t.get('parent_topic_id')==t_wa]==[wa_child]
    wa_msgs=wa_client.get(API+f'/topics/{t_wa}/messages').json()['items']
    assert next(m for m in reversed(wa_msgs) if m['sender_type']=='user')['quoted_topic_id']==wa_child
    # Site B cannot list, inspect, search, or quote Site A's Widget topics.
    wb_ids={item['topic_id'] for item in wb_client.get(API+'/topics',params={'agent_id':'agent_default','include_children':'true'}).json()}
    assert t_wa not in wb_ids and wa_child not in wb_ids,wb_ids
    assert wb_client.get(API+f'/topics/{t_wa}').status_code==404
    assert wb_client.get(API+f'/topics/{wa_child}').status_code==404
    wb_search_ids={item['topic_id'] for item in wb_client.get(API+'/topics/search',params={'agent_id':'agent_default','q':'退货率'}).json()['items']}
    assert t_wa not in wb_search_ids and wa_child not in wb_search_ids
    t_wb=wb_client.post(API+'/topics',json={'title':'MA:WidgetB','agent_id':'agent_default'}).json()['topic_id']
    topics.append(t_wb)
    assert wb_client.post(API+'/tasks/deliver-message',json={'topic_id':t_wb,'content':'跨站点引用','quoted_topic_id':wa_child}).status_code==400

    # Legacy specialist direct topic continues in place (same topic ID, no child, no quote) and is excluded from default widget.
    t_legacy_sales=request('POST',API+'/topics',json={'title':'MA:LegacySales','agent_id':sales_id})['topic_id']
    topics.append(t_legacy_sales)
    sub_ls1=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_legacy_sales,'content':'SMOKE:MA_SALES_SUB 上月华东退货率','provider_id':PROVIDER,'model':'smoke'})
    assert_finished(sub_ls1['task_id'],'3.2%')
    sub_ls2=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_legacy_sales,'content':'SMOKE:MA_P5_QUOTE 按品类拆','provider_id':PROVIDER,'model':'smoke'})
    assert_finished(sub_ls2['task_id'],'家电')
    ls_msgs=request('GET',API+f'/topics/{t_legacy_sales}/messages')['items']
    assert all(m.get('quoted_topic_id') is None for m in ls_msgs)
    assert not any(t.get('parent_topic_id')==t_legacy_sales for t in request('GET',API+'/topics?include_children=true'))
    assert t_legacy_sales not in {t['topic_id'] for t in wa_client.get(API+'/topics',params={'agent_id':'agent_default','include_children':'true'}).json()}

    # Legacy default assistant topic (`t_direct`) initiates a new child topic on the same parent topic ID.
    sub_ld=request('POST',API+'/tasks/deliver-message',json={'topic_id':t_direct,'content':'SMOKE:MA_P1 上月华东退货率','provider_id':PROVIDER,'model':'smoke'})
    assert_finished(sub_ld['task_id'],'销售问数')
    ld_child=next(r['data']['child_topic_id'] for r in records(sub_ld['task_id']) if r['record_type']=='delegation')
    topics.append(ld_child)
    assert request('GET',API+f'/topics/{ld_child}')['parent_topic_id']==t_direct

    # Web unified history excludes Widget/Remote topics, while Web cross-agent search finds main, child, direct, widget & remote!
    web_all_ids={item['topic_id'] for item in request('GET',API+'/topics?include_children=true')}
    assert {t_direct,ld_child,t_legacy_sales,t_p1,p1_child_id,t_p3,p3_sales_child,p3_fin_child}<=web_all_ids
    assert t_wa not in web_all_ids and wa_child not in web_all_ids and sc['thread_id'] not in web_all_ids
    search_ret=request('GET',API+'/topics/search',params={'q':'退货率','limit':50})
    search_ret_ids={item['topic_id'] for item in search_ret['items']}
    assert {t_p1,p1_child_id,t_p3,p3_sales_child,t_legacy_sales,t_wa,wa_child}<=search_ret_ids,search_ret_ids
    search_remote=request('GET',API+'/topics/search',params={'q':'工作流','limit':50})
    assert sc['thread_id'] in {item['topic_id'] for item in search_remote['items']},search_remote
    print('PASS main-assistant PR B (2.4): dual-site widget, legacy direct/default continuation, unified history & cross-agent search',flush=True)


if __name__=='__main__':
    try:
        main()
    finally:
        if backend and backend.poll() is None:
            for sid in schedules:
                try: request('DELETE',API+'/message-schedule/'+sid)
                except Exception as error: print('cleanup schedule:',error,file=sys.stderr)
            for topic in topics:
                try: request('DELETE',API+'/topics/'+topic)
                except Exception as error: print('cleanup topic:',error,file=sys.stderr)
            if saved_default_provider:
                try: request('PUT',ADMIN+'/settings',json={'provider_id':saved_default_provider[0],'model':saved_default_provider[1]})
                except Exception as error: print('restore default provider:',error,file=sys.stderr)
            if saved_widget_sites is not None:
                try: request('PUT',ADMIN+'/settings',json={'widget_allowed_sites':saved_widget_sites})
                except Exception: pass
            if saved_default_remote_mcp is not None:
                try: request('PUT',AGENTS+'/agents/agent_default/remote-mcp',json={'enabled':saved_default_remote_mcp})
                except Exception: pass
            for path in ([AGENTS+f'/agents/{a}' for a in extra_agents]+([AGENTS+f'/agents/{agent_id}'] if agent_id else [])+[AGENTS+'/mcp/servers/'+MCP,ADMIN+'/providers/'+PROVIDER]):
                try: request('DELETE',path)
                except Exception: pass
        for process in reversed(processes): stop(process)
        print('Logs:',LOGS,flush=True)
