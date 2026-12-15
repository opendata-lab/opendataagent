import test, { type TestContext } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, readdirSync, rmSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { createAssistantMessageEventStream, getCurrentTools, type AssistantMessage, type JsonObject } from "@earendil-works/pi-ai";
import type { StreamFn } from "@earendil-works/pi-agent-core";
import { createMcpToolName } from "@earendil-works/pi-mcp";
import { Cell } from "../src/kernel/cell.js";
import { resolveModel } from "../src/providers/stream-fn-resolver.js";
import type { CellInitPayload, NeutralAgentEvent } from "../src/protocol/frames.js";
import { probeMcpServer } from "../src/mcp/mcp-client.js";
import { sandboxFixture } from "./runtime-fixture.js";

const service = { name: "srv_s", label: "s", type: "http", url: "https://s.invalid/mcp" };
const grafana = { ...service, name: "g", label: "grafana", deferred: true, description: "监控面板" };
const search = (query: string): [string, JsonObject] => ["tool_search", { query }];
const schema = { type: "object", properties: { params: { type: "object" } } };
const tool = (name: string) => ({ name, title: "执行" + name, inputSchema: schema,
  description: name === "lookup_dashboard" ? "查询仪表盘" : name,
  annotations: { readOnlyHint: name !== "create" } });

function fixture(t: TestContext, catalog: Record<string, string[]>) {
  const root = mkdtempSync(join(tmpdir(), "oda-pi-"));
  t.after(() => { for (const dir of [root, root + "-results"]) rmSync(dir, {recursive: true, force: true}); });
  const env = process.env;
  process.env = {...env, TMPDIR: root, PI_CODING_AGENT_DIR: root};
  t.after(() => { process.env = env; });
  const calls: {name: string; arguments: JsonObject}[] = [], headers: Headers[] = [];
  const http = { status: 200, text: "ok", error: false, refresh: false, stall: false, closed: 0 };
  t.mock.method(globalThis, "fetch", async (url: string, req: RequestInit) => {
    if (req.method === "DELETE") http.closed++;
    if (req.method !== "POST") return new Response(null, {status: 405});
    headers.push(new Headers(req.headers));
    const { method, id, params } = JSON.parse(String(req.body));
    if (id === undefined) return new Response(null, {status: 202});
    const names = catalog[new URL(url).hostname.split(".")[0]];
    const reply = (result: unknown) => ({ jsonrpc: "2.0", id, result });
    if (http.status === 401) return new Response(null, {status:401});
    if (method === "initialize") return Response.json(reply({protocolVersion: "2025-03-26",
      capabilities: {tools: {listChanged: true}, resources: {}}, serverInfo: {name: "fake", version: "1"}}),
      { headers: { "mcp-session-id": "session" } });
    if (method === "tools/list") return Response.json(reply(params?.cursor
      ? {tools:names.slice(50).map(tool)}
      : {tools:names.slice(0,50).map(tool), ...(names.length > 50 ? {nextCursor:"more"} : {})}));
    assert.equal(method, "tools/call");
    calls.push(params);
    if (http.status !== 200) {
      const status = http.status;
      http.status = 200;
      return new Response(null, {status});
    }
    const messages: unknown[] = [];
    if (http.refresh) {
      catalog.s = ["extra"];
      messages.push({jsonrpc: "2.0", method: "notifications/tools/list_changed"});
    }
    if (params._meta) messages.push({jsonrpc: "2.0", method: "notifications/progress",
      params: {progressToken: params._meta.progressToken, progress: 1, message: "working"}});
    if (!http.stall) messages.push(reply({isError: http.error, content: [{type: "text", text: "start"}, {type: "text", text: http.text}]}));
    return Response.json(messages);
  });
  const run = async (steps: [string, JsonObject?][], overrides: Partial<CellInitPayload> = {}) => {
    const model = resolveModel("faux", "faux-1", "/v1/messages");
    const declared: string[][] = [], contexts: string[] = [], events: NeutralAgentEvent[] = [], saved: unknown[] = [];
    const streamFn: StreamFn = (_, ctx) => {
      contexts.push(JSON.stringify(ctx));
      declared.push(getCurrentTools(ctx.messages).map(x => x.name));
      const step = steps[declared.length - 1];
      const message: AssistantMessage = { role: "assistant", api: model.api, provider: model.provider, model: model.id,
        timestamp: Date.now(), stopReason: step ? "toolUse" : "stop",
        usage: {input:1,output:1,cacheRead:0,cacheWrite:0,totalTokens:2,cost:{input:0,output:0,cacheRead:0,cacheWrite:0,total:0}},
        content: step ? [{type:"toolCall", id:"id" + declared.length, name:step[0], arguments:step[1] ?? {}}] : [{type:"text",text:"done"}] };
      const stream = createAssistantMessageEventStream();
      queueMicrotask(() => { stream.push({type:"done",reason:step ? "toolUse" : "stop",message}); stream.end(); });
      return stream;
    };
    const result = await new Cell(() => ({model, streamFn})).run({
      ...sandboxFixture(root), run_id:"run", task_id:"task", topic_id:"topic", system_prompt:"sys", messages:[], prompt:"go",
      workspace:{project_cwd:root}, model:{provider_id:"faux",model_id:"faux-1",api_format:"/v1/messages"},
      skills:[], runtime_env:{}, mcp_servers:[service],
      limits:{total_timeout_seconds:600,idle_timeout_seconds:10,max_turns:12,max_tool_calls:12,bash_timeout_seconds:10},
      ...overrides,
    }, e => events.push(e), undefined, async (_, value) => { saved.push(value); });
    assert.ok(["success","parked"].includes(result.terminal_status), result.error ?? result.terminal_status);
    return {declared, contexts, events, saved, result};
  };
  return { run, calls, http, headers, root, results: root + "-results" };
}

test("U1 U4 direct declarations, both collision members and a hidden sibling", async t => {
  const names = ["get.item","get_item","lookup"];
  const {run,calls,headers,http,root} = fixture(t, {s:names});
  const aliases = names.slice(0,2).map(n => createMcpToolName("s",n,()=>true));
  const {declared} = await run([[aliases[0]], [aliases[1]]]);
  assert.deepEqual(declared[0].filter(n=>n.startsWith("mcp__")).sort(), [...aliases,"mcp__s__lookup"].sort());
  assert.ok(!declared[0].some(n=>/tool_search|codemode|mcp_resource/.test(n)));
  assert.deepEqual(calls.map(c=>c.name),names.slice(0,2));
  assert.equal(headers[0].has("authorization"),false);
  assert.equal(http.closed,1);
  assert.deepEqual(readdirSync(root), []);
  const selected = await run([[aliases[0]],["mcp__s__get_item"]], {mcp_tool_selection:{srv_s:names.slice(1)}});
  assert.deepEqual(selected.declared[0].filter(n=>n.startsWith("mcp__")).sort(),[aliases[1],"mcp__s__lookup"].sort());
  assert.equal(calls.length,2);
  for (const list of [[],["missing"]]) assert.ok(!(await run([], {mcp_tool_selection:{srv_s:list}})).declared[0].some(n=>n.startsWith("mcp__")));
});

test("U4 only unrestricted catalogs acquire new tools, including long names", async t => {
  const long = "very_long_name".repeat(6), catalog = {s:["lookup",long]};
  const {run} = fixture(t,catalog);
  const initial = await run([],{mcp_servers:[{...service,label:"odw-portal"}]});
  assert.ok(initial.declared[0].includes("mcp__odw_portal__lookup"));
  assert.ok(initial.declared[0].some(n=>n.length===64 && /_[a-f0-9]{8}$/.test(n)));
  const selected = [...catalog.s];
  catalog.s.push("new_tool");
  assert.ok((await run([])).declared[0].includes("mcp__s__new_tool"));
  assert.ok(!(await run([],{mcp_tool_selection:{srv_s:selected}})).declared[0].includes("mcp__s__new_tool"));
});

test("U1 HTTP 401 leaves no auth state and no tool declarations", async t => {
  const {run, http, root, headers} = fixture(t,{s:["lookup"]});
  http.status=401;
  const {declared} = await run([]);
  assert.ok(!declared[0].some(n => n.startsWith("mcp__")));
  assert.ok(headers.every(h => !h.has("authorization")));
  assert.deepEqual(readdirSync(root),[]);
});

test("U2 U4 mixed servers, Chinese search, hidden tools and list refresh", async t => {
  const names = ["lookup_dashboard", ...Array.from({length:39},(_,i)=>"other"+i)];
  const {run,http,calls} = fixture(t,{s:[...names,"purgearchives"]});
  const target = "mcp__grafana__lookup_dashboard";
  const config = {mcp_servers:[service,grafana],mcp_tool_selection:{g:names,srv_s:names}};
  const hidden = await run([search("purgearchives"),["mcp__grafana__purgearchives"]],config);
  assert.match(hidden.contexts[1],/No matching tools/);
  const {declared,contexts} = await run([search("查询仪表盘"),[target]],config);
  assert.equal(declared[0].filter(n=>n.startsWith("mcp__s__")).length,40);
  assert.match(contexts[0],/监控面板/);
  assert.ok(declared[0].includes("tool_search") && !declared[0].includes(target));
  assert.ok(declared[1].includes(target) && declared[1].includes("mcp__s__lookup_dashboard"));
  assert.deepEqual(calls.map(c=>c.name),["lookup_dashboard"]);
  http.refresh=true;
  const refreshed = await run([[target.replace("grafana","s")],["mcp__s__extra"]],{mcp_tool_selection:{srv_s:names}});
  assert.ok(!refreshed.declared.at(-1)!.some(n=>n.startsWith("mcp__")));
  assert.equal(calls.length,2);
});

test("U3 deferred write resumes once before the model with stable raw identity", async t => {
  const {run,calls} = fixture(t,{s:["create"]});
  const opts = {mcp_servers:[grafana]};
  const {result} = await run([search("create"),["mcp__grafana__create",{params:'{"value":2}'}]],opts);
  assert.equal(result.terminal_status,"parked");
  assert.equal(calls.length,0);
  const resume_operation = {...result.interaction!,operation_status:"executing"} as unknown as CellInitPayload["resume_operation"];
  const resumed = await run([],{...opts,resume_operation});
  assert.deepEqual(calls[0].arguments,{params:{value:2}});
  assert.equal(resumed.events.find(e=>e.type==="tool.started")?.payload.tool_call_id,"id2");
  assert.match(resumed.contexts[0],/Approved operation actual result/);
  assert.equal(resumed.events.find(e=>e.type==="tool.started")?.payload.tool_title,"执行create");
  await run([],{...opts,resume_operation:{...resume_operation!,operation_status:"done",operation_result:resumed.saved[0]}});
  assert.equal(calls.length,1);
  const next = await run([search("create"),["mcp__grafana__create"]],opts);
  await run([],{mcp_servers:[{...grafana,deferred:false}],resume_operation:{
    ...resume_operation!,payload:next.result.interaction!.payload as NonNullable<typeof resume_operation>["payload"]}});
  assert.equal(calls.length,2);
});

test("U3 validation, redaction, progress-independent deadlines and complete multi-block output", async t => {
  const {run,http,calls,results} = fixture(t,{s:["lookup"]});
  const name = "mcp__s__lookup";
  const bad = await run([[name,{params:"{bad"}]]);
  assert.match(bad.contexts[1],/validation[^]*params/i);
  assert.equal(calls.length,0);
  http.error=true;
  http.text="password=hunter2secret";
  const failure = await run([[name]]);
  assert.match(failure.contexts[1],/MCP_TOOL_ERROR/);
  assert.doesNotMatch(failure.contexts[1],/hunter2secret/);
  http.error=false;
  http.text="x".repeat(16384)+"middle-marker"+"y".repeat(16384);
  const large = await run([[name]],{governance_settings:{max_inline_result_bytes:16384}});
  assert.match(large.contexts[1],/\/mnt\/results\//);
  assert.match(JSON.stringify(large.events),/middle-marker/);
  assert.doesNotMatch(JSON.stringify([large.events,large.contexts]),/pi-mcp-/);
  assert.match(readFileSync(join(results,readdirSync(results)[0]),"utf8"),/middle-marker/);
  http.stall=true;
  const timed = await run([[name]],{runtime_env:{DATAAGENT_SQL_READ_TIMEOUT_SECONDS:"0.04"}});
  assert.match(timed.contexts[1],/MCP_TRANSPORT_ERROR/);
});

test("U3 read/write caps and exhausted task budget", async t => {
  const {run,calls} = fixture(t,{s:["lookup","create"]});
  const durations: number[] = [], timeout = AbortSignal.timeout;
  t.mock.method(AbortSignal,"timeout",(ms:number) => { durations.push(ms); return timeout(ms); });
  const steps: [string][] = [["mcp__s__lookup"],["mcp__s__create"]];
  await run(steps,{permission_mode:"bypassPermissions"});
  assert.ok(durations.includes(300000) && durations.includes(60000));
  const limits = {total_timeout_seconds:5,idle_timeout_seconds:5,max_turns:6,max_tool_calls:5,bash_timeout_seconds:5};
  await run(steps,{permission_mode:"bypassPermissions",limits});
  assert.ok(durations.filter(ms=>ms>4000 && ms<=5000).length>=2);
  await run([steps[0]],{limits:{...limits,total_timeout_seconds:0}});
  assert.equal(calls.length,4);
});

test("U5 U3 probe limit, literal headers, expired session vs transient failure", async t => {
  const {run,http,calls,headers} = fixture(t,{s:["lookup",...Array.from({length:101},(_,i)=>"f"+i)]});
  const probe = await probeMcpServer({...service,headers:{Authorization:"Bearer fake"}});
  assert.equal(probe.toolCount,102);
  assert.equal(probe.toolNames.length,100);
  assert.equal(headers[0].get("authorization"),"Bearer fake");
  assert.equal(calls.length,0);
  for(const status of [404,503]) {
    http.status=status;
    await run([["mcp__s__lookup"]]);
    assert.equal(calls.length,status===404?2:3);
  }
});
