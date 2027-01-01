"""Deterministic OpenAI-compatible local provider, with no external credentials."""
import asyncio
import json
import re
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

app=FastAPI()
requests=[]

@app.get('/smoke-state')
async def smoke_state(): return requests


@app.post('/v1/chat/completions')
async def complete(request:Request):
    payload=await request.json()
    messages=payload.get('messages',[])
    transcript=json.dumps(messages,ensure_ascii=False)
    user_transcript=json.dumps([m for m in messages if m.get('role')=='user'],ensure_ascii=False)
    matches=re.findall(r'SMOKE:([A-Z0-9_]+)',user_transcript) or re.findall(r'SMOKE:([A-Z0-9_]+)',transcript)
    scenario=matches[-1] if matches else 'LIVENESS'
    tools=[m for m in messages if m.get('role')=='tool']
    declared_tools=[tool['function']['name'] for tool in payload.get('tools',[])]
    calls=[]; answer='smoke-ok'
    def call(name,**args): calls.append({'id':f'call-{len(tools)}-{len(calls)}','type':'function','function':{'name':name,'arguments':json.dumps(args)}})
    def mcp_tool(bare:str)->str:
        matches=[name for name in declared_tools if name.endswith(f'__{bare}')]
        assert len(matches)==1,(bare,declared_tools)
        return matches[0]
    def candidate_by_prefix(prefix:str)->str:
        sys_text='\n'.join(str(m.get('content') or '') for m in messages if m.get('role')=='system')
        found=re.findall(r'^\s*-\s+`([^`]+)`：',sys_text,re.M)
        for name in found:
            if name.startswith(prefix): return name
        raise AssertionError(f'candidate {prefix} not found in {found}')
    last_marker_pos=transcript.rfind('SMOKE:'+scenario)
    turn_transcript=transcript[last_marker_pos:] if last_marker_pos>=0 else transcript
    delegation_results=re.findall(r'\[委派结果',turn_transcript)
    if scenario=='TOOLS':
        if not tools:
            call('write',path='sample.txt',content='alpha\nbeta\n')
            call('edit',path='sample.txt',edits=[{'oldText':'beta','newText':'gamma'}])
            call('read',path='sample.txt');call('ls',path='.')
            call('find',pattern='*.txt');call('grep',pattern='gamma')
            call('bash',command='python -c \'print("x"*20000)\'')
        elif len(tools)==7:
            file=re.search(r'/mnt/results/res_[a-z0-9]+\.txt',json.dumps(tools[-1]))[0]
            call('bash',command=f'python -c \'from pathlib import Path; p=Path("{file}"); Path("output").mkdir(exist_ok=True); Path("output/count.txt").write_text(str(len(p.read_text()))); print(len(p.read_text()))\'')
        else: answer='tools-ok'
    elif scenario=='SANDBOX_ALLOWLIST':
        tool_names=set(declared_tools)
        sandbox_names={'bash','read','write','edit','ls','find','grep'}
        assert tool_names & sandbox_names == {'read','ls','grep'}, tool_names
        assert 'AskUserQuestion' in tool_names, tool_names
        mcp_tool('smoke_read_large')
        if not tools: call('read',path='/opt/skills/chart-visualization/SKILL.md')
        else:
            assert 'name: chart-visualization' in json.dumps(tools,ensure_ascii=False), tools
            answer='sandbox-allowlist-ok'
    elif scenario=='QUESTION':
        if not tools:
            call('bash',command='mkdir -p output; echo before >before.txt; echo first >output/before-card.txt')
            call('AskUserQuestion',questions=[{'question':'Choose?','options':[{'label':'A','recommended':True},{'label':'B'}]}])
            call('bash',command='echo forbidden >after.txt')
        elif len(tools)==3: call('bash',command='echo second >output/after-card.txt')
        else: answer='resumed-ok'
    elif scenario in {'PLAN','PLAN_REJECT'}:
        if not tools:
            call('write',path='denied-before-plan.txt',content='forbidden')
            call('ExitPlanMode',plan='# Smoke plan\nCreate the approved file')
        elif not any('approved.txt' in json.dumps(m) for m in messages):
            call('write',path='approved.txt',content='approved')
        else: answer='plan-ok'
    elif scenario in {'MCP_SELECTED','MCP_READ_ONLY'}:
        expected={mcp_tool('smoke_read_large')}
        if scenario=='MCP_SELECTED':
            expected.add(mcp_tool('smoke_write_record'))
        assert {name for name in declared_tools if name.startswith('mcp__')}==expected,declared_tools
        if scenario=='MCP_READ_ONLY':
            answer='selected-read-only-ok'
        elif not tools:
            call(mcp_tool('smoke_write_record'),value=scenario)
        else:
            answer='selected-write-ok'
    elif scenario=='MCP_DEFERRED':
        if not tools:
            assert 'tool_search' in declared_tools and not any(n.startswith('mcp__') for n in declared_tools),declared_tools
            call('tool_search',query='smoke_read_large')
        elif len(tools)==1:
            read=mcp_tool('smoke_read_large')
            assert read in json.dumps(tools[-1]),tools
            call(read)
        else:
            assert len(tools)==2 and '/mnt/results/' in json.dumps(tools[-1]),tools
            answer='mcp-deferred-ok'
    elif scenario=='MCP_READ':
        if not tools: call(mcp_tool('smoke_read_large'))
        elif len(tools)==1:
            file=re.search(r'/mnt/results/res_[a-z0-9]+\.json',json.dumps(tools[-1]))[0]
            call('bash',command=f'python -c \'import json; from pathlib import Path; d=json.loads(Path("{file}").read_text()); Path("output").mkdir(exist_ok=True); Path("output/rows.txt").write_text(str(len(d["rows"]))); print(len(d["rows"]))\'')
            call('bash',command=f'"$DATAAGENT_PYTHON_BIN" "${{SKILLS_ROOT_DIR}}/report-generation/scripts/generate_report.py" --input-file {file} --output output/full-report.xlsx --title "Smoke full data"')
            call('bash',command=f'"$DATAAGENT_PYTHON_BIN" "${{SKILLS_ROOT_DIR}}/chart-visualization/scripts/build_chart_spec.py" --input-file {file} --chart-type line --x-field id --y-field id --title "Smoke full chart"')
        else: answer='mcp-read-ok'
    elif scenario in {'MCP_WRITE','MCP_DENY','MCP_UNKNOWN','MCP_ERROR'}:
        if not tools:
            if scenario=='MCP_ERROR': call(mcp_tool('smoke_write_rejected'))
            else: call(mcp_tool('smoke_write_record'),value=scenario,hold=scenario=='MCP_UNKNOWN')
        else: answer='write-error-reported' if scenario=='MCP_ERROR' and 'MCP_TOOL_ERROR' in transcript else 'write-resumed-ok'
    elif scenario in {'BASH_TIMEOUT','CANCEL_BASH','CRASH_BASH'}:
        if not tools: call('bash',command='sleep 600 & sleep 600 & wait')
    elif scenario=='CALC_ADD':
        if not tools:
            call('bash',command='python -c "from pathlib import Path; Path(\'output\').mkdir(exist_ok=True); Path(\'output/a.txt\').write_text(str(1+1)); print(Path(\'output/a.txt\').read_text())"')
        else: answer='calc-add-ok'
    elif scenario=='REUSE_WRITE':
        if 'k,v' not in turn_transcript:
            call('write',path='work/report.py',content='VAL = 1\n')
            call('edit',path='work/report.py',edits=[{'oldText':'VAL = 1','newText':'VAL = 2'}])
            call('bash',command='mkdir -p output; printf "col\\n1\\n" > output/a.csv; cat uploads/in.csv')
        else: answer='reuse-write-ok'
    elif scenario=='REUSE_READ':
        if 'VAL = 2' not in turn_transcript:
            call('read',path='work/report.py')
        else: answer='reuse-read-ok'
    elif scenario=='MA_DIRECT':
        answer='环比 = (本期 - 上期) / 上期'
    elif scenario=='MA_P1':
        if not delegation_results:
            call('delegate_agent',target=candidate_by_prefix('销售问数'),task='SMOKE:MA_SALES_SUB 上月华东退货率')
        else:
            answer='根据销售问数查询，上月华东退货率为 3.2%。'
    elif scenario=='MA_SALES_SUB':
        if not tools: call(mcp_tool('smoke_read_large'))
        else: answer='销售问数查询结果：上月华东退货率 3.2%。'
    elif scenario=='MA_P5_QUOTE':
        if 'delegate_agent' in declared_tools:
            answer='根据销售问数按品类拆解：家电退货率 2.8%，服饰退货率 3.6%（沿用上月华东退货率口径）。'
        else:
            assert '上月华东退货率' in transcript and '3.2%' in transcript, transcript
            if '/mnt/results/' not in turn_transcript:
                call(mcp_tool('smoke_read_large'))
            else:
                answer='销售问数按品类拆解（沿用上月华东退货率 3.2% 口径）：家电 2.8%，服饰 3.6%。'
    elif scenario=='MA_P2':
        if 'delegate_agent' in declared_tools:
            answer='根据财务问数查询，11 月成本为 120 万元。'
        elif not tools:
            call(mcp_tool('smoke_read_large'))
        else:
            answer='财务问数查询结果：11 月成本为 120 万元。'
    elif scenario=='MA_FINANCE_SUB':
        if not tools: call(mcp_tool('smoke_read_large'))
        else: answer='财务问数查询结果：11 月成本为 120 万元。'
    elif scenario=='MA_P3':
        if len(delegation_results)==0:
            call('delegate_agent',target=candidate_by_prefix('销售问数'),task='SMOKE:MA_SALES_SUB 华东退货率')
        elif len(delegation_results)==1:
            call('delegate_agent',target=candidate_by_prefix('财务问数'),task='SMOKE:MA_FINANCE_SUB 11月成本')
        else:
            answer='综合汇总：销售问数显示华东退货率 3.2%，财务问数显示 11 月成本 120 万元。'
    elif scenario=='MA_P4':
        if not delegation_results:
            call('delegate_agent',target=candidate_by_prefix('ODW开发'),task='SMOKE:MA_ODW_WRITE 创建任务')
        else:
            answer='ODW开发 已完成任务创建。'
    elif scenario=='MA_ODW_WRITE':
        if not tools: call(mcp_tool('smoke_write_record'),value='MA_P4_ODW')
        else: answer='ODW 任务创建成功。'
    elif scenario=='MA_REMOTE_RW':
        if not delegation_results:
            call('delegate_agent',target=candidate_by_prefix('ODW开发'),task='SMOKE:MA_ODW_RW 查询工作流并创建任务')
        else:
            answer='ODW开发 已查询工作流；创建任务因需要确认已跳过未执行。'
    elif scenario=='MA_ODW_RW':
        if not tools:
            call(mcp_tool('smoke_read_large'))
            call(mcp_tool('smoke_write_record'),value='MA_REMOTE_SKIP')
        else:
            answer='工作流查询完成，创建任务需要确认已跳过未执行。'
    elif scenario=='MA_P6_FORGE':
        forged=re.findall(r'FORGE:(agent_[A-Za-z0-9_]+)',transcript)[-1]
        call('delegate_agent',target=forged,task='查11月财务成本')
    async def stream():
        entry={'scenario':scenario,'state':'running'}
        requests.append(entry)
        try:
            if scenario in {'IDLE','CANCEL'}: await asyncio.sleep(60)
            base={'id':'local-smoke','object':'chat.completion.chunk','created':1,'model':payload.get('model','smoke')}
            yield 'data: '+json.dumps({**base,'choices':[{'index':0,'delta':{'role':'assistant'},'finish_reason':None}]})+'\n\n'
            if calls:
                for i,c in enumerate(calls):
                    yield 'data: '+json.dumps({**base,'choices':[{'index':0,'delta':{'tool_calls':[{'index':i,**c}]},'finish_reason':None}]})+'\n\n'
                finish='tool_calls'
            else:
                yield 'data: '+json.dumps({**base,'choices':[{'index':0,'delta':{'content':answer},'finish_reason':None}]})+'\n\n'
                finish='stop'
            yield 'data: '+json.dumps({**base,'choices':[{'index':0,'delta':{},'finish_reason':finish}],'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15}})+'\n\n'
            yield 'data: [DONE]\n\n'
            entry['state']='finished'
        finally:
            if entry['state']=='running': entry['state']='disconnected'
    return StreamingResponse(stream(),media_type='text/event-stream')
