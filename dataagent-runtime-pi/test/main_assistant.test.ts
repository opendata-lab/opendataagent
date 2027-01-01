import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createAssistantMessageEventStream, getCurrentTools, type AssistantMessage, type JsonObject } from "@earendil-works/pi-ai";
import { Cell } from "../src/kernel/cell.js";
import { resolveModel } from "../src/providers/stream-fn-resolver.js";
import { execFileSync } from "node:child_process";
import { createMemoryLeaseClient, sandboxFixture } from "./runtime-fixture.js";
import type { CellInitPayload, NeutralAgentEvent } from "../src/protocol/frames.js";

type Call = { name: string; arguments: JsonObject };
const usage = {
  input: 2, output: 2, cacheRead: 0, cacheWrite: 0, totalTokens: 4,
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
};

function scripted(
  turns: Array<{ calls?: Call[]; text?: string }>,
  inspect?: (context: { messages: unknown[]; tools?: Array<{ name: string }> }) => void
) {
  let turn = 0;
  const model = resolveModel("faux", "faux-1", "/v1/messages");
  return () => ({
    model,
    streamFn: ((_model: unknown, context: { messages: unknown[]; tools?: Array<{ name: string }> }) => {
      inspect?.(context);
      const spec = turns[turn++] ?? { text: "done" };
      const calls = spec.calls ?? [];
      const message: AssistantMessage = {
        role: "assistant", api: model.api, provider: model.provider, model: model.id,
        usage, timestamp: Date.now(), stopReason: calls.length ? "toolUse" : "stop",
        content: calls.length
          ? calls.map((c, i) => ({ type: "toolCall", id: `call-${turn}-${i}`, ...c }))
          : [{ type: "text", text: spec.text ?? "done" }],
      };
      const stream = createAssistantMessageEventStream();
      queueMicrotask(() => {
        stream.push({ type: "done", reason: calls.length ? "toolUse" : "stop", message });
        stream.end();
      });
      return stream;
    }) as never,
  });
}

function makeInit(root: string, overrides: Partial<CellInitPayload> = {}): CellInitPayload {
  return {
    ...sandboxFixture(root),
    run_id: path.basename(root),
    task_id: "task-ma-1",
    topic_id: "topic-ma-1",
    system_prompt: "main assistant test",
    messages: [],
    history: [],
    prompt: "如何计算环比",
    model: { provider_id: "faux", api_format: "/v1/messages", model_id: "faux-1" },
    workspace: { project_cwd: root },
    skills: [],
    runtime_env: {},
    limits: { total_timeout_seconds: 30, idle_timeout_seconds: 10, max_turns: 10, max_tool_calls: 20, bash_timeout_seconds: 10 },
    ...overrides,
  };
}

const MCP_READ_WRITE_FIXTURE = String.raw`
const fs = require("node:fs");
const readline = require("node:readline");
const logPath = process.env.FIXTURE_LOG;
const lines = readline.createInterface({ input: process.stdin });
const send = (message) => process.stdout.write(JSON.stringify(message) + "\n");
lines.on("line", (line) => {
  const message = JSON.parse(line);
  if (message.method === "initialize") {
    send({ jsonrpc: "2.0", id: message.id, result: { protocolVersion: "2025-03-26", capabilities: { tools: {} }, serverInfo: { name: "odw-fixture", version: "1.0.0" } } });
  } else if (message.method === "tools/list") {
    send({
      jsonrpc: "2.0", id: message.id,
      result: {
        tools: [
          { name: "list_workflows", title: "查询工作流", description: "read workflows", annotations: { readOnlyHint: true }, inputSchema: { type: "object", properties: {} } },
          { name: "create_task", title: "创建任务", description: "create odw task", annotations: { readOnlyHint: false }, inputSchema: { type: "object", properties: { name: { type: "string" } } } }
        ]
      }
    });
  } else if (message.method === "tools/call") {
    fs.appendFileSync(logPath, message.params.name + "\n");
    send({ jsonrpc: "2.0", id: message.id, result: { content: [{ type: "text", text: "ok:" + message.params.name }] } });
  }
});`;

test("default assistant handles general QA and own tools directly without specialists", async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "oda-ma-direct-"));
  const lease = createMemoryLeaseClient();
  t.after(() => {
    if (lease.state.sandboxId) try { execFileSync("docker", ["rm", "-f", lease.state.sandboxId], { stdio: "ignore" }); } catch { /* ignore */ }
    fs.rmSync(root, { recursive: true, force: true }); fs.rmSync(root + "-results", { recursive: true, force: true }); fs.rmSync(root + "-skills", { recursive: true, force: true });
  });
  let declared: Array<{ name: string; description?: string; parameters?: Record<string, unknown> }> = [];
  const cell = new Cell(scripted([
    { calls: [{ name: "write", arguments: { path: "output/chart.json", content: "{\"kind\":\"chart_spec\"}" } }] },
    { text: "环比 = (本期 - 上期) / 上期，已生成图表和报告。" },
  ], (ctx) => { declared = getCurrentTools(ctx.messages as never) as Array<{ name: string; description?: string; parameters?: Record<string, unknown> }>; }));
  const result = await cell.run(makeInit(root, {
    delegation: { enabled: true, remaining: 3, candidates: [] },
  }), () => {}, () => {}, undefined, lease);
  assert.equal(result.terminal_status, "success", result.error);
  assert.equal(result.interaction, undefined);
  const delegateTool = declared.find((tool) => tool.name === "delegate_agent");
  assert.ok(delegateTool);
  assert.match(delegateTool.description ?? "", /display name/i);
  const targetSchema = (delegateTool.parameters as { properties?: { target?: { description?: string } } })?.properties?.target;
  assert.match(targetSchema?.description ?? "", /display name/i);
  assert.ok(declared.some((tool) => tool.name === "write"));
  assert.equal(fs.readFileSync(path.join(root, "output/chart.json"), "utf8"), "{\"kind\":\"chart_spec\"}");
});

test("default assistant can use admin-configured data MCP tool directly without delegating", async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "oda-ma-own-mcp-"));
  const logPath = path.join(root, "mcp.log");
  t.after(() => { fs.rmSync(root, { recursive: true, force: true }); fs.rmSync(root + "-results", { recursive: true, force: true }); });
  const cell = new Cell(scripted([
    { calls: [{ name: "mcp__odw__list_workflows", arguments: {} }] },
    { text: "已通过默认助手自身配置的数据工具查得工作流列表。" },
  ]));
  const result = await cell.run(makeInit(root, {
    delegation: { enabled: true, remaining: 3, candidates: [] },
    mcp_servers: [{ name: "odw", type: "stdio", command: process.execPath, args: ["-e", MCP_READ_WRITE_FIXTURE], env: { FIXTURE_LOG: logPath } }],
  }), () => {});
  assert.equal(result.terminal_status, "success", result.error);
  assert.equal(result.interaction, undefined);
  assert.equal(fs.readFileSync(logPath, "utf8").trim(), "list_workflows");
});

test("delegate_agent parks in both interactive and non-interactive runs, blocks same-batch follow-up calls, and resumes with own tools", async (t) => {
  for (const interactive of [true, false]) {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), `oda-ma-park-${interactive}-`));
    const lease = createMemoryLeaseClient();
    t.after(() => {
      if (lease.state.sandboxId) try { execFileSync("docker", ["rm", "-f", lease.state.sandboxId], { stdio: "ignore" }); } catch { /* ignore */ }
      fs.rmSync(root, { recursive: true, force: true }); fs.rmSync(root + "-results", { recursive: true, force: true }); fs.rmSync(root + "-skills", { recursive: true, force: true });
    });
    const events: NeutralAgentEvent[] = [];
    const first = new Cell(scripted([
      {
        calls: [
          { name: "delegate_agent", arguments: { target: "销售问数", task: "查询上月华东退货率" } },
          { name: "delegate_agent", arguments: { target: "财务问数", task: "同批第二个委派必须被拒绝" } },
          { name: "write", arguments: { path: "should-not-exist.txt", content: "no" } },
        ],
      },
    ]));
    const parked = await first.run(makeInit(root, {
      interactive,
      delegation: {
        enabled: true,
        remaining: 3,
        candidates: [{ name: "销售问数", description: "销售与退货率" }],
      },
    }), (e) => events.push(e), () => {}, undefined, lease);
    assert.equal(parked.terminal_status, "parked", parked.error);
    assert.equal(parked.interaction?.kind, "delegate");
    assert.equal(parked.interaction?.payload.target, "销售问数");
    assert.equal(parked.interaction?.payload.task, "查询上月华东退货率");
    assert.equal(fs.existsSync(path.join(root, "should-not-exist.txt")), false);
    const completed = events.filter((e) => e.type === "tool.completed");
    assert.equal(completed.length, 3);
    assert.equal(completed[1].payload.not_executed, true);
    assert.equal(completed[2].payload.not_executed, true);
    assert.equal(events.some((e) => e.type === "run.completed"), false);

    // Resume after specialist returns: default assistant still keeps its own tools.
    const second = new Cell(scripted([
      { calls: [{ name: "write", arguments: { path: "output/summary.txt", content: "销售问数：3.2%" } }] },
      { text: "根据销售问数结果，上月华东退货率为 3.2%。" },
    ]));
    const resumed = await second.run(makeInit(root, {
      run_id: `resume-${interactive}`,
      interactive,
      session_checkpoint: parked.checkpoint,
      prompt: JSON.stringify({ delegation_no: 1, agent_name: "销售问数", status: "finished", summary: "3.2%", truncated: false }),
      delegation: { enabled: true, remaining: 2, candidates: [] },
    }), () => {}, () => {}, undefined, lease);
    assert.equal(resumed.terminal_status, "success", resumed.error);
    assert.equal(fs.readFileSync(path.join(root, "output/summary.txt"), "utf8"), "销售问数：3.2%");
  }
});

test("specialist without delegation config has no delegate_agent tool, and remaining=0 rejects further delegation without parking", async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "oda-ma-spec-"));
  t.after(() => { fs.rmSync(root, { recursive: true, force: true }); fs.rmSync(root + "-results", { recursive: true, force: true }); });
  let specialistTools: string[] = [];
  const specialist = new Cell(scripted([
    { calls: [{ name: "delegate_agent", arguments: { target: "财务问数", task: "nested" } }] },
    { text: "无法委派" },
  ], (ctx) => { specialistTools = getCurrentTools(ctx.messages as never).map((tool) => tool.name); }));
  const specRes = await specialist.run(makeInit(root), () => {});
  assert.equal(specRes.terminal_status, "success", specRes.error);
  assert.equal(specRes.interaction, undefined);
  assert.equal(specialistTools.includes("delegate_agent"), false);

  // Remaining=0 returns limit message without parking so model summarizes with gap.
  const limited = new Cell(scripted([
    { calls: [{ name: "delegate_agent", arguments: { target: "销售问数", task: "fourth" } }] },
    { text: "已达委派上限，以下为已有汇总与缺口说明。" },
  ]));
  const limRes = await limited.run(makeInit(root, {
    run_id: "limit-zero",
    delegation: { enabled: true, remaining: 0, candidates: [] },
  }), () => {});
  assert.equal(limRes.terminal_status, "success", limRes.error);
  assert.equal(limRes.interaction, undefined);
});

test("non-interactive child task runs read-only MCP tool and skips write requiring confirmation", async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "oda-ma-mcp-ni-"));
  const logPath = path.join(root, "mcp.log");
  t.after(() => { fs.rmSync(root, { recursive: true, force: true }); fs.rmSync(root + "-results", { recursive: true, force: true }); });
  const events: NeutralAgentEvent[] = [];
  const child = new Cell(scripted([
    {
      calls: [
        { name: "mcp__odw__list_workflows", arguments: {} },
        { name: "mcp__odw__create_task", arguments: { name: "job_1" } },
      ],
    },
    { text: "工作流已查询；创建任务需要确认已跳过未执行。" },
  ]));
  const result = await child.run(makeInit(root, {
    interactive: false,
    permission_mode: "default",
    mcp_servers: [{ name: "odw", type: "stdio", command: process.execPath, args: ["-e", MCP_READ_WRITE_FIXTURE], env: { FIXTURE_LOG: logPath } }],
  }), (e) => events.push(e));
  assert.equal(result.terminal_status, "success", result.error);
  assert.equal(result.interaction, undefined);
  assert.equal(fs.readFileSync(logPath, "utf8").trim(), "list_workflows");
  const denied = events.filter((e) => e.type === "tool.denied");
  assert.equal(denied.length, 1);
  assert.equal(denied[0].payload.tool_name, "mcp__odw__create_task");
});
