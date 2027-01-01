import { createMemoryLeaseClient, sandboxFixture } from "./runtime-fixture.js";
import { execFileSync } from "node:child_process";
/**
 * Cell run lifecycle: event shape, terminal guarantees, tool gating.
 *
 * Uses a stub StreamFn rather than a real provider so the assertions are about
 * this Cell's behaviour, not a model's.
 */

import test, { afterEach } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createAssistantMessageEventStream, getCurrentTools } from "@earendil-works/pi-ai";
import type { StreamFn } from "@earendil-works/pi-agent-core";
import type { FileEntry } from "@earendil-works/pi-coding-agent";
import { Cell } from "../src/kernel/cell.js";
import { DEFAULT_CONTEXT_WINDOW, resolveModel } from "../src/providers/stream-fn-resolver.js";
import type { CellInitPayload, NeutralAgentEvent } from "../src/protocol/frames.js";
import { DockerSandboxManager } from "../src/sandbox/docker-sandbox-manager.js";

const workspaces: string[] = [];
afterEach(() => {
  for (const root of workspaces.splice(0)) {
    fs.rmSync(root, { recursive: true, force: true });
    fs.rmSync(root + "-results", { recursive: true, force: true });
  }
});
function workspace(): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "odw-cell-"));
  workspaces.push(dir);
  return dir;
}

function initPayload(root: string, overrides: Partial<CellInitPayload> = {}): CellInitPayload {
  return {
    ...sandboxFixture(root),
    run_id: "task-1",
    task_id: "task-1",
    topic_id: "topic-1",
    system_prompt: "sys",
    messages: [{ role: "user", content: "hi" }],
    model: { provider_id: "faux", api_format: "/v1/messages", model_id: "faux-1" },
    workspace: { project_cwd: root },
    skills: [],
    runtime_env: {},
    limits: {
      total_timeout_seconds: 30,
      idle_timeout_seconds: 10,
      max_turns: 30,
      max_tool_calls: 50,
      bash_timeout_seconds: 30,
    },
    ...overrides,
  };
}

/** A StreamFn that emits one text answer and stops. */
function textStreamFactory(text: string) {
  return () => ({
    model: resolveModel("faux", "faux-1", "/v1/messages"),
    streamFn: (() => {
      const stream = createAssistantMessageEventStream();
      queueMicrotask(() => {
        const message = {
          role: "assistant" as const,
          content: [{ type: "text" as const, text }],
          api: "faux" as const,
          provider: "faux",
          model: "faux-1",
          usage: { inputTokens: 1, outputTokens: 1, totalTokens: 2 },
          stopReason: "stop" as const,
          timestamp: Date.now(),
        };
        stream.push({ type: "start", partial: message as never });
        stream.push({ type: "text_start", contentIndex: 0, partial: message as never });
        for (const chunk of text.split(" ")) {
          stream.push({ type: "text_delta", contentIndex: 0, delta: chunk, partial: message as never });
        }
        stream.push({ type: "text_end", contentIndex: 0, content: text, partial: message as never });
        stream.push({ type: "done", reason: "stop", message: message as never });
        stream.end();
      });
      return stream;
    }) as never,
  });
}

/** A StreamFn that emits thinking followed by text answer and stops. */
function thinkingAndTextStreamFactory(thought: string, answer: string) {
  return () => ({
    model: resolveModel("faux", "faux-1", "/v1/messages"),
    streamFn: (() => {
      const stream = createAssistantMessageEventStream();
      queueMicrotask(() => {
        const message = {
          role: "assistant" as const,
          content: [
            { type: "thinking" as const, thinking: thought },
            { type: "text" as const, text: answer },
          ],
          api: "faux" as const,
          provider: "faux",
          model: "faux-1",
          usage: { inputTokens: 1, outputTokens: 2, totalTokens: 3 },
          stopReason: "stop" as const,
          timestamp: Date.now(),
        };
        stream.push({ type: "start", partial: message as never });
        // Block 0: Thinking
        stream.push({ type: "thinking_start", contentIndex: 0, partial: message as never });
        stream.push({ type: "thinking_delta", contentIndex: 0, delta: thought, partial: message as never });
        stream.push({ type: "thinking_end", contentIndex: 0, content: thought, partial: message as never });
        // Block 1: Answer text
        stream.push({ type: "text_start", contentIndex: 1, partial: message as never });
        stream.push({ type: "text_delta", contentIndex: 1, delta: answer, partial: message as never });
        stream.push({ type: "text_end", contentIndex: 1, content: answer, partial: message as never });
        stream.push({ type: "done", reason: "stop", message: message as never });
        stream.end();
      });
      return stream;
    }) as never,
  });
}

async function runCell(
  init: CellInitPayload,
  factory: ReturnType<typeof textStreamFactory>
): Promise<{ events: NeutralAgentEvent[]; result: Awaited<ReturnType<Cell["run"]>> }> {
  const events: NeutralAgentEvent[] = [];
  const lease = createMemoryLeaseClient();
  const cell = new Cell(factory as never);
  try {
    const result = await cell.run(init, (event) => events.push(event), () => {}, undefined, lease);
    return { events, result };
  } finally {
    if (lease.state.sandboxId) {
      try { execFileSync("docker", ["rm", "-f", lease.state.sandboxId], { stdio: "ignore" }); } catch { /* ignore */ }
    }
  }
}

const defaultSandboxTools = ["bash", "read", "write", "edit", "ls", "find", "grep"];
const sandboxToolCases: Array<{ description: string; overrides: Partial<CellInitPayload>; expected: string[] }> = [
  { description: "omitted setting", overrides: {}, expected: defaultSandboxTools },
  { description: "empty setting", overrides: { sandbox_tools: [] }, expected: defaultSandboxTools },
  { description: "read-only setting", overrides: { sandbox_tools: ["read", "ls", "grep"] }, expected: ["read", "ls", "grep"] },
  {
    description: "skill file reads",
    overrides: { sandbox_tools: ["grep"], skills: [{ name: "example", root_path: "/opt/skills/example" }] },
    expected: ["read", "grep"],
  },
];

for (const { description, overrides, expected } of sandboxToolCases) {
  test(`exposes the expected sandbox tools with ${description}`, async () => {
    const answer = textStreamFactory("hello")();
    const seen: string[] = [];
    const streamFn: StreamFn = (model, context, options) => {
      seen.push(...getCurrentTools(context.messages).map(tool => tool.name));
      return (answer.streamFn as StreamFn)(model, context, options);
    };
    const { result } = await runCell(initPayload(workspace(), overrides), () => ({ ...answer, streamFn: streamFn as never }));
    assert.equal(result.terminal_status, "success");
    assert.deepEqual(seen, [...expected, "AskUserQuestion"]);
  });
}

test("emits run.started first and exactly one terminal event", async () => {
  const root = workspace();
  const { events, result } = await runCell(initPayload(root), textStreamFactory("hello"));

  assert.equal(result.terminal_status, "success");
  assert.equal(events[0].type, "run.started");

  const terminals = events.filter((e) =>
    ["run.completed", "run.failed", "run.cancelled", "run.suspended"].includes(e.type)
  );
  assert.equal(terminals.length, 1, "exactly one terminal event");
  assert.equal(terminals[0].type, "run.completed");
  assert.equal(terminals[0], events[events.length - 1], "terminal event must be last");
});

test("sequences are contiguous and start at 1", async () => {
  const root = workspace();
  const { events } = await runCell(initPayload(root), textStreamFactory("hello"));

  // The Python writer drops any event whose sequence is not strictly greater
  // than the last, so a gap or a repeat here loses events downstream.
  assert.deepEqual(
    events.map((e) => e.sequence),
    events.map((_, index) => index + 1)
  );
});

test("uses dotted event type names from the closed contract enum", async () => {
  const root = workspace();
  const { events } = await runCell(initPayload(root), textStreamFactory("hello"));

  // "turn_start" (underscore) is not a member of the neutral contract; the
  // Python side rejects it outright and the turn silently disappears.
  for (const event of events) {
    assert.ok(event.type.includes("."), `event type '${event.type}' must be dotted`);
    assert.ok(!event.type.includes("_"), `event type '${event.type}' must not be snake_case`);
  }
});

test("content deltas carry kind and content_id", async () => {
  const root = workspace();
  const { events } = await runCell(initPayload(root), textStreamFactory("hello world"));

  const deltas = events.filter((e) => e.type === "content.delta");
  assert.ok(deltas.length > 0, "expected at least one content delta");
  for (const delta of deltas) {
    assert.ok(["answer", "reasoning"].includes(String(delta.payload.kind)));
    assert.ok(String(delta.payload.content_id).startsWith("c-"));
  }
});

test("content lifecycle produces content.started, content.delta, and content.completed", async () => {
  const root = workspace();
  const { events } = await runCell(initPayload(root), textStreamFactory("hello world"));

  const starts = events.filter((e) => e.type === "content.started");
  const deltas = events.filter((e) => e.type === "content.delta");
  const completes = events.filter((e) => e.type === "content.completed");

  assert.equal(starts.length, 1, "expected 1 content.started event");
  assert.equal(starts[0].payload.kind, "answer");
  assert.equal(starts[0].payload.content_id, "c-0");

  assert.ok(deltas.length > 0, "expected at least one content.delta");

  assert.equal(completes.length, 1, "expected 1 content.completed event");
  assert.equal(completes[0].payload.kind, "answer");
  assert.equal(completes[0].payload.content_id, "c-0");
  assert.equal(completes[0].payload.text, "hello world");
});

test("thinking block completes before answer text starts", async () => {
  const root = workspace();
  const { events } = await runCell(
    initPayload(root),
    thinkingAndTextStreamFactory("let me think", "here is the answer")
  );

  const contentEvents = events.filter((e) =>
    ["content.started", "content.delta", "content.completed"].includes(e.type)
  );

  // First content.started must be reasoning (c-0)
  assert.equal(contentEvents[0].type, "content.started");
  assert.equal(contentEvents[0].payload.kind, "reasoning");
  assert.equal(contentEvents[0].payload.content_id, "c-0");

  // Find thinking completed event
  const thinkingEndIdx = contentEvents.findIndex(
    (e) => e.type === "content.completed" && e.payload.content_id === "c-0"
  );
  assert.ok(thinkingEndIdx > 0, "thinking block must complete");
  assert.equal(contentEvents[thinkingEndIdx].payload.kind, "reasoning");

  // Find text started event
  const textStartIdx = contentEvents.findIndex(
    (e) => e.type === "content.started" && e.payload.content_id === "c-1"
  );
  assert.ok(textStartIdx > thinkingEndIdx, "answer text must start AFTER thinking completes");
  assert.equal(contentEvents[textStartIdx].payload.kind, "answer");

  // Find text completed event
  const textEndIdx = contentEvents.findIndex(
    (e) => e.type === "content.completed" && e.payload.content_id === "c-1"
  );
  assert.ok(textEndIdx > textStartIdx, "answer text must complete");
  assert.equal(contentEvents[textEndIdx].payload.kind, "answer");
});

test("a model stream failure preserves the user and completed tool messages", async (t) => {
  // Regression guard. agent.prompt() *resolves* when the model stream fails --
  // the failure lands on agent.state.errorMessage instead of rejecting -- so a
  // Cell that only watches for a thrown error reports this run as a success
  // carrying no answer, and a broken turn is persisted as a good one.
  const root = workspace();
  const toolCall = bashBatchFactory(["echo 42"])();
  t.mock.method(DockerSandboxManager.prototype, "execute",
    async (_argv: string[], options: Parameters<DockerSandboxManager["execute"]>[1]) => {
      await options.onData(Buffer.from("42\n"), "stdout");
      return 0;
    });
  let calls = 0;
  const streamFn: StreamFn = (...args) => {
    if (calls++ === 0) return (toolCall.streamFn as StreamFn)(...args);
    throw new Error("provider exploded");
  };
  const failing = () => ({
    model: toolCall.model,
    streamFn: streamFn as never,
  });

  const { events, result } = await runCell(initPayload(root), failing as never);

  assert.equal(result.terminal_status, "failed");
  const last = events[events.length - 1];
  assert.equal(last.type, "run.failed");
  assert.equal(last.payload.error_code, "PI_MODEL_ERROR");
  // Not a transient failure, so no retry; the provider text goes to detail only.
  assert.equal(events.filter(event => event.type === "run.retrying").length, 0);
  assert.equal(last.payload.message, "模型服务返回错误，请联系管理员");
  assert.match(String(last.payload.detail), /provider exploded/);
  assert.ok(result.checkpoint?.leaf_id);
  const entries = result.checkpoint.entries as FileEntry[];
  const messages = entries.filter(entry => entry.type === "message").map(entry => entry.message);
  const user = messages.find(message => message.role === "user");
  assert.deepEqual(user?.content, [{ type: "text", text: "hi" }]);
  const tool = messages.find(message => message.role === "toolResult");
  assert.equal(tool?.isError, false);
  assert.match(JSON.stringify(tool?.content), /42/);
  assert.ok(entries.some(entry => entry.type === "message" && entry.message.role === "assistant" && entry.message.stopReason === "error"));
});

/** Throws a transient provider error for the first `failures` calls, then answers. */
function flakyStreamFactory(failures: number, answer = "ok") {
  let calls = 0;
  const ok = textStreamFactory(answer)();
  return () => ({
    model: ok.model,
    streamFn: ((...args: unknown[]) => {
      calls += 1;
      if (calls <= failures) throw new Error("503 Service Unavailable");
      return (ok.streamFn as (...a: unknown[]) => unknown)(...args);
    }) as never,
  });
}

test("a transient model failure is retried and the run completes", async () => {
  const root = workspace();
  const { events, result } = await runCell(initPayload(root), flakyStreamFactory(2) as never);

  assert.equal(result.terminal_status, "success");
  const retries = events.filter(event => event.type === "run.retrying");
  assert.deepEqual(retries.map(event => [event.payload.attempt, event.payload.max_attempts, event.payload.delay_ms]),
    [[1, 10, 1000], [2, 10, 2000]]);
  assert.match(String(retries[0].payload.error_message), /503/);
  assert.equal(events[events.length - 1].type, "run.completed");
});

/** Streams part of a reply, then drops the connection; answers on the next call. */
function cutOffThenAnswerFactory(partial: string, answer: string) {
  let calls = 0;
  const ok = textStreamFactory(answer)();
  return () => ({
    model: ok.model,
    streamFn: ((...args: unknown[]) => {
      calls += 1;
      if (calls > 1) return (ok.streamFn as (...a: unknown[]) => unknown)(...args);
      const stream = createAssistantMessageEventStream();
      queueMicrotask(() => {
        const message = {
          role: "assistant" as const, content: [{ type: "text" as const, text: partial }],
          api: "faux" as const, provider: "faux", model: "faux-1",
          usage: { inputTokens: 1, outputTokens: 1, totalTokens: 2 },
          stopReason: "error" as const, errorMessage: "socket hang up", timestamp: Date.now(),
        };
        stream.push({ type: "start", partial: message as never });
        stream.push({ type: "text_start", contentIndex: 0, partial: message as never });
        stream.push({ type: "text_delta", contentIndex: 0, delta: partial, partial: message as never });
        stream.push({ type: "error", reason: "error", error: message as never });
        stream.end();
      });
      return stream;
    }) as never,
  });
}

test("a retry names the cut-off attempt's turn so readers can drop its partial text", async () => {
  const root = workspace();
  const { events, result } = await runCell(initPayload(root), cutOffThenAnswerFactory("half an ans", "full answer") as never);

  assert.equal(result.terminal_status, "success");
  const retry = events.find(event => event.type === "run.retrying");
  assert.ok(retry, "no run.retrying event");
  const discarded = String(retry!.payload.discard_turn_id);
  const partial = events.filter(event => event.type === "content.delta" && event.payload.turn_id === discarded);
  assert.deepEqual(partial.map(event => event.payload.delta), ["half an ans"]);
  // The answer is produced in a later turn than the one discarded.
  const answer = events.filter(event => event.type === "content.delta" && event.payload.delta === "answer");
  assert.equal(answer.length, 1);
  assert.notEqual(answer[0].payload.turn_id, discarded);
});

test("retried model calls do not count toward the turn ceiling", async () => {
  // One failed call, then a tool turn and an answer: two real turns, within
  // max_turns=2 only if the failed call is not counted.
  const calls = { count: 0 };
  let failed = false;
  const loop = toolLoopFactory(1, calls)();
  const factory = () => ({
    model: loop.model,
    streamFn: ((...args: unknown[]) => {
      if (!failed) { failed = true; throw new Error("503 Service Unavailable"); }
      return (loop.streamFn as (...a: unknown[]) => unknown)(...args);
    }) as never,
  });
  const { result } = await runCell(initPayload(workspace(), { limits: limitsWith(2) }), factory as never);
  assert.equal(result.terminal_status, "success", result.error);
  assert.equal(calls.count, 2);
});

test("a cancel during the retry wait ends the run without waiting out the delay", async () => {
  const root = workspace();
  const events: NeutralAgentEvent[] = [];
  const cell = new Cell(flakyStreamFactory(100) as never);
  let cancelledAt = 0;
  const result = await cell.run(initPayload(root), (event) => {
    events.push(event);
    if (event.type === "run.retrying" && !cancelledAt) {
      cancelledAt = Date.now();
      queueMicrotask(() => cell.cancel());
    }
  });

  assert.equal(result.terminal_status, "cancelled");
  assert.ok(Date.now() - cancelledAt < 500, "cancel waited out the 1s backoff");
  assert.equal(events[events.length - 1].type, "run.cancelled");
  // The supervisor uses this same abort path when the run deadline expires.
  assert.ok(result.checkpoint?.leaf_id);
  assert.ok((result.checkpoint.entries as FileEntry[]).some(entry =>
    entry.type === "message" && entry.message.role === "user"));
});

test("a reply cut off at the output ceiling is reported as failed, not success", async () => {
  // A model that spends its whole output budget thinking ends the turn with
  // stopReason "length" and no tool call; the loop then stops as if finished,
  // and the run used to be persisted as a success that produced nothing.
  const root = workspace();
  const truncated = () => ({
    model: { ...resolveModel("faux", "faux-1", "/v1/messages"), maxTokens: 8192 },
    streamFn: (() => {
      const stream = createAssistantMessageEventStream();
      queueMicrotask(() => {
        const message = {
          role: "assistant" as const,
          content: [{ type: "thinking" as const, thinking: "planning…" }],
          api: "faux" as const,
          provider: "faux",
          model: "faux-1",
          usage: { inputTokens: 1, outputTokens: 8192, totalTokens: 8193 },
          stopReason: "length" as const,
          timestamp: Date.now(),
        };
        stream.push({ type: "start", partial: message as never });
        stream.push({ type: "done", reason: "length", message: message as never });
        stream.end();
      });
      return stream;
    }) as never,
  });

  const { events, result } = await runCell(initPayload(root), truncated as never);

  assert.equal(result.terminal_status, "failed");
  const last = events[events.length - 1];
  assert.equal(last.type, "run.failed");
  assert.equal(last.payload.error_code, "PI_OUTPUT_TRUNCATED");
  assert.match(String(last.payload.message), /8192/);
  assert.ok(result.checkpoint?.leaf_id);
  assert.ok((result.checkpoint.entries as FileEntry[]).some(entry =>
    entry.type === "message" && entry.message.role === "assistant" && entry.message.stopReason === "length"));
});

test("the model's configured output ceiling reaches the model factory", async () => {
  const root = workspace();
  const seen: unknown[] = [];
  const base = textStreamFactory("hello");
  const recording = (...args: unknown[]) => {
    seen.push(args[4]);
    return base();
  };
  const init = initPayload(root, {
    model: { provider_id: "faux", api_format: "/v1/messages", model_id: "faux-1", max_output_tokens: 32000 },
  });

  const { result } = await runCell(init, recording as never);

  assert.equal(result.terminal_status, "success");
  assert.deepEqual(seen, [32000]);
});

test("the model's configured context window reaches the model factory", async () => {
  // pi-ai caps each reply at the window minus the prompt; a stale default
  // window would shrink replies to nothing on long runs.
  const root = workspace();
  const seen: unknown[] = [];
  const base = textStreamFactory("hello");
  const recording = (...args: unknown[]) => {
    seen.push(args[5]);
    return base();
  };
  const init = initPayload(root, {
    model: { provider_id: "faux", api_format: "/v1/messages", model_id: "faux-1", context_window: 1_000_000 },
  });

  const { result } = await runCell(init, recording as never);

  assert.equal(result.terminal_status, "success");
  assert.deepEqual(seen, [1_000_000]);
});

test("resolveModel uses the configured window and otherwise the default", () => {
  assert.equal((resolveModel("p", "m", "/v1/messages", undefined, 1_000_000) as any).contextWindow, 1_000_000);
  assert.equal((resolveModel("p", "m", "/v1/messages") as any).contextWindow, DEFAULT_CONTEXT_WINDOW);
});

test("a thrown setup error is reported as an execution failure", async () => {
  // The other failure path: the model factory itself throws, before the agent
  // loop exists. It must still terminate the run rather than escape.
  const root = workspace();
  const { events, result } = await runCell(
    initPayload(root),
    (() => {
      throw new Error("factory exploded");
    }) as never
  );

  assert.equal(result.terminal_status, "failed");
  const last = events[events.length - 1];
  assert.equal(last.type, "run.failed");
  assert.equal(last.payload.error_code, "PI_EXECUTION_ERROR");
  assert.equal(last.payload.message, "后台服务异常，请联系管理员");
  assert.match(String(last.payload.detail), /factory exploded/);
  assert.equal(result.checkpoint, undefined);
});

test("a failure that starts with a code keeps it as error_code and reads as a sentence", async () => {
  const cases: Array<[string, string, RegExp]> = [
    ["SANDBOX_COMMAND_TIMEOUT: bash exceeded 30s", "SANDBOX_COMMAND_TIMEOUT", /工具命令执行超时/],
    // What the sandbox tool actually reports: String(new Error(code)).
    ["Error: SANDBOX_COMMAND_TIMEOUT", "SANDBOX_COMMAND_TIMEOUT", /工具命令执行超时/],
    ["RESULT_STORAGE_FAILED: disk full", "RESULT_STORAGE_FAILED", /^后台服务异常，请联系管理员$/],
  ];
  for (const [raw, code, message] of cases) {
    const { events } = await runCell(initPayload(workspace()), (() => { throw new Error(raw); }) as never);
    const last = events[events.length - 1];
    assert.equal(last.payload.error_code, code);
    assert.match(String(last.payload.message), message);
    assert.equal(last.payload.detail, raw);
  }
});

test("an unsupported provider fails the run rather than hanging it", async () => {
  const root = workspace();
  const { events, result } = await runCell(
    initPayload(root, { model: { provider_id: "nope", api_format: "/v1/messages", model_id: "x" } }),
    (() => {
      throw new Error("Pi 运行时不支持 provider 'nope'");
    }) as never
  );

  assert.equal(result.terminal_status, "failed");
  assert.equal(events[events.length - 1].type, "run.failed");
});

test("replays assistant history without malforming the transcript", async () => {
  // Pi has no engine-level session, so every turn replays the transcript, and
  // an assistant message in it needs the full AgentMessage shape
  // (api/provider/model/usage/stopReason), not just role and content.
  //
  // This documents the multi-turn path but is NOT the guard for that shape: a
  // stub streamFn never serializes the transcript for a provider, so it passes
  // either way (verified). The actual guard is the removal of the `as never`
  // cast on the prompt mapping, which makes the compiler reject the partial
  // object outright.
  const root = workspace();
  const init = initPayload(root, {
    history: [{ role: "user", content: "上一轮问题" }, { role: "assistant", content: "上一轮回答" }],
    prompt: "这一轮问题",
  });

  const { events, result } = await runCell(init, textStreamFactory("second turn answer"));

  assert.equal(result.terminal_status, "success", `multi-turn run failed: ${result.error ?? ""}`);
  assert.equal(events[events.length - 1].type, "run.completed");
});

test("the transcript handed to the agent keeps assistant turns as assistant", async () => {
  // Collapsing history to user messages would lose the turn structure the
  // model relies on, without failing anything visibly.
  const root = workspace();
  let seenRoles: string[] = [];

  const factory = () => ({
    model: resolveModel("faux", "faux-1", "/v1/messages"),
    streamFn: ((_model: unknown, context: { messages?: Array<{ role: string }> }) => {
      seenRoles = (context?.messages ?? []).map((m) => m.role);
      const stream = createAssistantMessageEventStream();
      queueMicrotask(() => {
        const message = {
          role: "assistant" as const,
          content: [{ type: "text" as const, text: "ok" }],
          api: "faux" as const,
          provider: "faux",
          model: "faux-1",
          usage: { inputTokens: 1, outputTokens: 1, totalTokens: 2 },
          stopReason: "stop" as const,
          timestamp: Date.now(),
        };
        stream.push({ type: "start", partial: message as never });
        stream.push({ type: "done", reason: "stop", message: message as never });
        stream.end();
      });
      return stream;
    }) as never,
  });

  await runCell(
    initPayload(root, {
      history: [{ role: "user", content: "q1" }, { role: "assistant", content: "a1" }],
      prompt: "q2",
    }),
    factory as never
  );

  // pi 1.x hands the system prompt over as a leading system message; the turn
  // structure under test is everything after it.
  assert.deepEqual(seenRoles.filter(role => role !== "system"), ["user", "assistant", "user"]);
});

/**
 * A model that keeps asking for a cheap tool call for `toolTurns` turns, then
 * answers. `calls.count` is the number of provider requests the loop made.
 */
function toolLoopFactory(toolTurns: number, calls: { count: number }) {
  return () => ({
    model: resolveModel("faux", "faux-1", "/v1/messages"),
    streamFn: (() => {
      const stream = createAssistantMessageEventStream();
      const index = calls.count++;
      const wantsTool = index < toolTurns;
      const content = wantsTool
        ? [{ type: "toolCall" as const, id: `loop-${index}`, name: "bash", arguments: { command: "true" } }]
        : [{ type: "text" as const, text: "done" }];
      queueMicrotask(() => {
        const message = {
          role: "assistant" as const,
          content,
          api: "faux" as const,
          provider: "faux",
          model: "faux-1",
          usage: { inputTokens: 1, outputTokens: 1, totalTokens: 2 },
          stopReason: wantsTool ? ("toolUse" as const) : ("stop" as const),
          timestamp: Date.now(),
        };
        stream.push({ type: "start", partial: message as never });
        stream.push({ type: "done", reason: wantsTool ? "toolUse" : "stop", message: message as never });
        stream.end();
      });
      return stream;
    }) as never,
  });
}

function limitsWith(maxTurns: number): CellInitPayload["limits"] {
  return {
    total_timeout_seconds: 30,
    idle_timeout_seconds: 10,
    max_turns: maxTurns,
    max_tool_calls: 50,
    bash_timeout_seconds: 30,
  };
}

test("the turn ceiling ends the run after exactly max_turns provider requests", async () => {
  // pi 1.x replaced shouldStopAfterTurn with finishTurn; a model that never
  // stops asking for tools must still be cut off at the configured ceiling.
  for (const maxTurns of [1, 2]) {
    const calls = { count: 0 };
    const { events } = await runCell(
      initPayload(workspace(), { limits: limitsWith(maxTurns) }),
      toolLoopFactory(10, calls) as never
    );
    assert.equal(calls.count, maxTurns, `max_turns=${maxTurns}`);
    const terminals = events.filter((e) =>
      ["run.completed", "run.failed", "run.cancelled", "run.suspended"].includes(e.type)
    );
    assert.equal(terminals.length, 1);
    // Still asking for tools at the ceiling: unfinished, not a normal completion.
    assert.equal(terminals[0].type, "run.failed");
    assert.equal((terminals[0] as any).payload?.error_code ?? (terminals[0] as any).error_code, "PI_LIMIT_EXCEEDED");
  }
});

test("a final answer on the last allowed turn still completes", async () => {
  const calls = { count: 0 };
  const { result } = await runCell(
    initPayload(workspace(), { limits: limitsWith(2) }),
    toolLoopFactory(1, calls) as never
  );
  assert.equal(calls.count, 2);
  assert.equal(result.terminal_status, "success");
});

test("a non-positive turn ceiling leaves the loop unbounded", async () => {
  for (const maxTurns of [0, -1]) {
    const calls = { count: 0 };
    const { result } = await runCell(
      initPayload(workspace(), { limits: limitsWith(maxTurns) }),
      toolLoopFactory(3, calls) as never
    );
    // Three tool turns and the final answer: the model ended the run itself.
    assert.equal(calls.count, 4, `max_turns=${maxTurns}`);
    assert.equal(result.terminal_status, "success");
  }
});

test("a failing tool call surfaces as is_error in the event stream", async () => {
  // The only test that drives a tool call through the *real* agent loop.
  //
  // AgentToolResult has no isError field: the loop sets isError solely from a
  // thrown execute. A tool that *returned* { isError: true } therefore produced
  // tool.completed with is_error:false (the flag ended up buried inside
  // output.isError, which nothing reads), and the chat rendered a failed
  // command as a successful one.
  //
  // Boundary denials were never affected -- beforeToolCall blocks those before
  // execute runs -- so this has to exercise a failure only execute can see: a
  // non-zero shell exit.
  const root = workspace();
  let turn = 0;

  const factory = () => ({
    model: resolveModel("faux", "faux-1", "/v1/messages"),
    streamFn: (() => {
      const stream = createAssistantMessageEventStream();
      const wantsTool = turn++ === 0;
      const content = wantsTool
        ? [
            {
              type: "toolCall" as const,
              id: "tc-1",
              name: "bash",
              arguments: { command: "echo before-failure; exit 7" },
            },
          ]
        : [{ type: "text" as const, text: "done" }];
      queueMicrotask(() => {
        const message = {
          role: "assistant" as const,
          content,
          api: "faux" as const,
          provider: "faux",
          model: "faux-1",
          usage: { inputTokens: 1, outputTokens: 1, totalTokens: 2 },
          stopReason: wantsTool ? ("toolUse" as const) : ("stop" as const),
          timestamp: Date.now(),
        };
        stream.push({ type: "start", partial: message as never });
        stream.push({ type: "done", reason: wantsTool ? "toolUse" : "stop", message: message as never });
        stream.end();
      });
      return stream;
    }) as never,
  });

  const { events } = await runCell(initPayload(root), factory as never);

  const completed = events.find((e) => e.type === "tool.completed");
  assert.ok(completed, "expected a tool.completed event");
  assert.equal(completed.payload.is_error, true, "a failed command must be reported as an error");
  assert.equal(completed.payload.tool_name, "bash");
  // The output has to survive the failure, or the model cannot diagnose it.
  assert.match(JSON.stringify(completed.payload.output), /before-failure/);
});

test("records token usage in the shape the rest of the stack reads", async () => {
  // usage.updated is declared in the contract and handled by both the Python
  // adapter and the frontend reducer, but nothing emitted it, so a Pi turn
  // recorded no token usage at all while an SDK turn did.
  //
  // The shape matters as much as the event: the frontend's normalizeUsage reads
  // Anthropic-style input_tokens / output_tokens / cache_*, so emitting pi-ai's
  // camelCase Usage verbatim would leave the display blank anyway.
  const root = workspace();
  const factory = () => ({
    model: resolveModel("faux", "faux-1", "/v1/messages"),
    streamFn: (() => {
      const stream = createAssistantMessageEventStream();
      queueMicrotask(() => {
        const message = {
          role: "assistant" as const,
          content: [{ type: "text" as const, text: "ok" }],
          api: "faux" as const,
          provider: "faux",
          model: "faux-1",
          usage: {
            input: 120,
            output: 45,
            cacheRead: 7,
            cacheWrite: 3,
            totalTokens: 165,
            cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
          },
          stopReason: "stop" as const,
          timestamp: Date.now(),
        };
        stream.push({ type: "start", partial: message as never });
        stream.push({ type: "done", reason: "stop", message: message as never });
        stream.end();
      });
      return stream;
    }) as never,
  });

  const { events } = await runCell(initPayload(root), factory as never);

  const usageEvent = events.find((e) => e.type === "usage.updated");
  assert.ok(usageEvent, "expected a usage.updated event");
  assert.deepEqual(usageEvent.payload.usage, {
    input_tokens: 120,
    output_tokens: 45,
    cache_read_input_tokens: 7,
    cache_creation_input_tokens: 3,
  });
});

test("a turn without usage emits no usage event rather than an empty one", async () => {
  const root = workspace();
  const { events } = await runCell(initPayload(root), textStreamFactory("hi"));
  const usageEvents = events.filter((e) => e.type === "usage.updated");
  // The stub's usage uses inputTokens/outputTokens, which are not pi-ai's Usage
  // fields, so nothing usable is present and no event should be fabricated.
  assert.equal(usageEvents.length, 0);
});

test("cell properly initializes with history and executes single prompt", async () => {
  const root = workspace();
  const { events, result } = await runCell(
    initPayload(root, {
      history: [
        { role: "user", content: "previous question" },
        { role: "assistant", content: "previous answer" },
      ],
      prompt: "current question",
      skills: [],
      mcp_servers: [],
    }),
    textStreamFactory("current answer")
  );

  assert.equal(result.terminal_status, "success");
  assert.equal(events[0].type, "run.started");
  assert.equal(events[events.length - 1].type, "run.completed");
  const answerDeltas = events.filter((e) => e.type === "content.delta");
  assert.ok(answerDeltas.length > 0);
});



test("the event stream carries no liveness-only events", async () => {
  // tool.progress was removed from AgentEventType: nothing on either side
  // rendered it, so it only filled the record table. The type system now
  // rejects emitting it at all; this guards the runtime shape as well.
  const init = initPayload(workspace());
  const { events } = await runCell(init, textStreamFactory("hello"));
  const types = events.map((e) => String(e.type));
  assert.equal(types.includes("tool.progress"), false);
  assert.ok(types.includes("run.completed"), "a real terminal event still arrives");
});

test("a heartbeat sink is optional and does not change the run outcome", async () => {
  // Liveness moved to a protocol frame. The sink must be wired without becoming
  // required, or every existing caller breaks.
  const init = initPayload(workspace());
  const events: NeutralAgentEvent[] = [];
  const beats: Array<Record<string, unknown>> = [];
  const cell = new Cell(textStreamFactory("hello") as never);

  const result = await cell.run(init, (e) => events.push(e), (d) => beats.push(d));

  assert.equal(result.terminal_status, "success");
  assert.equal(beats.length, 0, "no slow tool in this run, so no beat is due");
});

/** Drive real tools with a deterministic model, then finish on the next turn. */
function bashBatchFactory(commands: string[]) {
  let turn = 0;
  return () => ({
    model: resolveModel("faux", "faux-1", "/v1/messages"),
    streamFn: (() => {
      const stream = createAssistantMessageEventStream();
      const wantsTool = turn++ === 0;
      queueMicrotask(() => {
        const message = {
          role: "assistant" as const,
          content: wantsTool
            ? commands.map((command, index) => ({
                type: "toolCall", id: `budget-${index}`, name: "bash", arguments: { command },
              }))
            : [{ type: "text", text: "done" }],
          api: "faux", provider: "faux", model: "faux-1",
          usage: { inputTokens: 1, outputTokens: 1, totalTokens: 2 },
          stopReason: wantsTool ? "toolUse" : "stop", timestamp: Date.now(),
        };
        stream.push({ type: "start", partial: message as never });
        stream.push({ type: "done", reason: wantsTool ? "toolUse" : "stop", message: message as never });
        stream.end();
      });
      return stream;
    }) as never,
  });
}

test("a sandbox command timeout preserves the recorded tool result", async (t) => {
  t.mock.method(DockerSandboxManager.prototype, "execute", async () => {
    throw new Error("SANDBOX_COMMAND_TIMEOUT");
  });
  const { result, events } = await runCell(initPayload(workspace()), bashBatchFactory(["sleep 1"]) as never);

  assert.equal(result.terminal_status, "failed");
  assert.equal(events.at(-1)?.payload.error_code, "SANDBOX_COMMAND_TIMEOUT");
  assert.ok(result.checkpoint?.leaf_id);
  const entries = result.checkpoint.entries as FileEntry[];
  assert.ok(entries.some(entry => entry.type === "message" && entry.message.role === "toolResult" && entry.message.isError));
});

test("no-tool segment and denied plan writes never request a sandbox lease", async () => {
  const { createMemoryLeaseClient } = await import("./runtime-fixture.js");
  const lease = createMemoryLeaseClient();
  const cell1 = new Cell(textStreamFactory("just text") as never);
  const res1 = await cell1.run(initPayload(workspace()), () => {}, () => {}, undefined, lease);
  assert.equal(res1.terminal_status, "success");
  assert.equal(lease.requests.length, 0);

  // Plan mode denies write before sandbox lease acquisition.
  let turn = 0;
  const planWriteFactory = () => ({
    model: resolveModel("faux", "faux-1", "/v1/messages"),
    streamFn: (() => {
      const stream = createAssistantMessageEventStream();
      const first = turn++ === 0;
      queueMicrotask(() => {
        const message = {
          role: "assistant" as const,
          content: first
            ? [{ type: "toolCall", id: "w-1", name: "write", arguments: { path: "a.txt", content: "x" } }]
            : [{ type: "text", text: "blocked" }],
          api: "faux", provider: "faux", model: "faux-1",
          usage: { inputTokens: 1, outputTokens: 1, totalTokens: 2 },
          stopReason: first ? "toolUse" : "stop", timestamp: Date.now(),
        };
        stream.push({ type: "start", partial: message as never });
        stream.push({ type: "done", reason: first ? "toolUse" : "stop", message: message as never });
        stream.end();
      });
      return stream;
    }) as never,
  });
  const events: NeutralAgentEvent[] = [];
  const cell2 = new Cell(planWriteFactory as never);
  const res2 = await cell2.run(initPayload(workspace(), { permission_mode: "plan", plan_approved: false }), e => events.push(e), () => {}, undefined, lease);
  assert.equal(res2.terminal_status, "success");
  assert.ok(events.some(e => e.type === "tool.denied"));
  assert.equal(lease.requests.length, 0);
});

test("two stale cell.init snapshots share one sandbox id via the lease client", async (t) => {
  const { createMemoryLeaseClient, dockerContainerName } = await import("./runtime-fixture.js");
  const lease = createMemoryLeaseClient();
  const created: string[] = [];
  const internals = DockerSandboxManager.prototype as unknown as {
    command: (args: string[], onData?: (b: Buffer, s: "stdout" | "stderr") => void) => Promise<number>;
  };
  t.mock.method(internals, "command", async (args: string[], onData?: (b: Buffer, s: "stdout" | "stderr") => void) => {
    if (args[0] === "inspect") {
      const name = args[args.length - 1];
      if (created.includes(name)) { onData?.(Buffer.from("true\n"), "stdout"); return 0; }
      onData?.(Buffer.from("Error: No such object"), "stderr");
      return 1;
    }
    if (args[0] === "run") {
      created.push(args[args.indexOf("--name") + 1]);
      return 0;
    }
    onData?.(Buffer.from("ok\n"), "stdout");
    return 0;
  });

  // Both segments start with a stale knownSandboxId: null snapshot.
  const root = workspace();
  const init1 = initPayload(root);
  const init2 = initPayload(root);
  assert.equal(init1.sandbox.knownSandboxId, null);
  assert.equal(init2.sandbox.knownSandboxId, null);

  const cell1 = new Cell(bashBatchFactory(["echo 1"]) as never);
  const res1 = await cell1.run(init1, () => {}, () => {}, undefined, lease);
  assert.equal(res1.terminal_status, "success");
  const expectedId = dockerContainerName(lease.state.creationId);
  assert.deepEqual(created, [expectedId]);
  assert.equal(lease.confirms.length, 1);

  const cell2 = new Cell(bashBatchFactory(["echo 2"]) as never);
  const res2 = await cell2.run(init2, () => {}, () => {}, undefined, lease);
  assert.equal(res2.terminal_status, "success");
  // Second segment reconnected instead of creating a second container.
  assert.deepEqual(created, [expectedId]);
  assert.equal(lease.confirms.length, 1);
});

for (const timeout of [0.05, 2]) {
  test(`cell.init Bash timeout ${timeout}s reaches the real command`, async (t) => {
    const root = workspace();
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    const init = initPayload(root);
    init.limits.bash_timeout_seconds = timeout;
    const { events } = await runCell(init, bashBatchFactory(["sleep 0.3 & wait"]) as never);
    const completed = events.find((event) => event.type === "tool.completed");
    assert.ok(completed);
    assert.equal(completed.payload.is_error, timeout < 0.3);
    if (timeout < 0.3) assert.match(JSON.stringify(completed.payload.output), /SANDBOX_COMMAND_TIMEOUT/);
  });
}

for (const count of [2, 3]) {
  test(`tool budget 2 permits exactly 2 calls, requested ${count}`, async (t) => {
    const root = workspace();
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    const init = initPayload(root);
    init.limits.max_tool_calls = 2;
    const { result, events } = await runCell(init, bashBatchFactory(Array(count).fill("echo ok")) as never);
    const successes = events.filter((event) => event.type === "tool.completed" && !event.payload.is_error);
    assert.equal(successes.length, 2);
    assert.equal(result.terminal_status, count === 2 ? "success" : "failed");
    if (count > 2) {
      assert.equal(events.at(-1)?.payload.error_code, "PI_LIMIT_EXCEEDED");
      // The over-budget call is closed for the UI instead of left running.
      assert.equal(events.filter((event) => event.type === "tool.denied").length, 1);
    }
  });
}


test("zero remaining tool budget cannot execute another sandbox command", async (t) => {
  const root = workspace(); t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const init = initPayload(root); init.limits.max_tool_calls = 0;
  const { result } = await runCell(init, bashBatchFactory(["touch forbidden.txt"]) as never);
  assert.equal(result.terminal_status, "failed");
  assert.equal(fs.existsSync(path.join(root, "forbidden.txt")), false);
});

test("resumed segments keep distinct frontend turn ids", async (t) => {
  const root = workspace(); t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const init = initPayload(root); init.turn_offset = 4;
  const { events } = await runCell(init, textStreamFactory("resumed"));
  assert.equal(events.find(e => e.type === "turn.started")?.payload.turn_id, "turn-5");
});

test("result storage failure ends the segment before executing tools", async (t) => {
  const root = workspace(); t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const init = initPayload(root); init.results_dir = path.join(root, "not-a-directory");
  fs.writeFileSync(init.results_dir, "occupied");
  const { result } = await runCell(init, bashBatchFactory(["touch forbidden.txt"]) as never);
  assert.equal(result.terminal_status, "failed");
  assert.match(result.error ?? "", /RESULT_STORAGE_FAILED/);
  assert.equal(fs.existsSync(path.join(root, "forbidden.txt")), false);
});


test("large structured bash output stays whole for UI with bounded model context", async (t) => {
  const root = workspace(); t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const init = initPayload(root);
  const payload = { kind: "chart_spec", dataset: Array.from({length: 2000}, (_, id) => ({ id, value: id })) };
  const command = "python -c 'import json; print(json.dumps(" + JSON.stringify(payload) + "))'";
  const { events, result } = await runCell(init, bashBatchFactory([command]) as never);
  assert.equal(result.terminal_status, "success", result.error);
  const completed = events.find(e => e.type === "tool.completed")!;
  const ui = completed.payload.output as Array<{text:string}>;
  assert.deepEqual(JSON.parse(ui[0].text), payload);
  const entries = result.checkpoint?.entries as Array<{message?:{role?:string;content?:Array<{text?:string}>}}>;
  const toolResults = entries.filter(e => e.message?.role === "toolResult");
  assert.equal(toolResults.length, 1);
  const modelText = toolResults[0].message?.content?.[0]?.text ?? "";
  assert.match(modelText, /Output saved:/);
  assert.ok(Buffer.byteLength(modelText) < 17 * 1024);
  assert.equal(modelText.includes('"id": 1999'), false);
});

test("unconfigured model context window falls back to governance max_context_tokens", async (t) => {
  const root = workspace(); t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const windows: unknown[] = [];
  const base = textStreamFactory("ok");
  const capture = ((...args: unknown[]) => { windows.push(args[5]); return (base as any)(...args); }) as typeof base;
  const init = initPayload(root);
  delete (init.model as { context_window?: number }).context_window;
  init.governance_settings = { ...init.governance_settings, max_context_tokens: 64_000 };
  await runCell(init, capture);
  init.model = { ...init.model, context_window: 128_000 };
  await runCell(init, capture);
  assert.deepEqual(windows, [64_000, 128_000]);
});

function longHistory(turns = 6, chunkChars = 10_000) {
  // ~30k estimated tokens: above keepRecentTokens (20k) so prepareCompaction has
  // entries to summarize, yet below the 65536 - 16384 = 49152 pre-prompt threshold.
  const history: Array<{ role: string; content: string }> = [];
  for (let i = 0; i < turns; i += 1) {
    history.push({ role: "user", content: `turn-${i}-q ` + "x".repeat(chunkChars) });
    history.push({ role: "assistant", content: `turn-${i}-a ` + "y".repeat(chunkChars) });
  }
  return history;
}

test("emits context.compaction_started then context.compaction_completed when threshold compaction runs", async (t) => {
  const root = workspace(); t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  let calls = 0;
  const factory = () => ({
    model: resolveModel("faux", "faux-1", "/v1/messages", undefined, 65_536),
    streamFn: (() => {
      calls += 1;
      const stream = createAssistantMessageEventStream();
      const isSummaryCall = calls > 1;
      const text = isSummaryCall ? "## Goal\nCompacted summary" : "answer";
      const usage = isSummaryCall
        ? { input: 1000, output: 100, cacheRead: 0, cacheWrite: 0, totalTokens: 1100, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } }
        : { input: 55_000, output: 100, cacheRead: 0, cacheWrite: 0, totalTokens: 55_100, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } };
      queueMicrotask(() => {
        const message = {
          role: "assistant" as const,
          content: [{ type: "text" as const, text }],
          api: "faux" as const,
          provider: "faux",
          model: "faux-1",
          usage,
          stopReason: "stop" as const,
          timestamp: Date.now(),
        };
        stream.push({ type: "start", partial: message as never });
        stream.push({ type: "done", reason: "stop", message: message as never });
        stream.end();
      });
      return stream;
    }) as never,
  });

  const init = initPayload(root, {
    history: longHistory(),
    prompt: "next question",
    model: { provider_id: "faux", api_format: "/v1/messages", model_id: "faux-1", context_window: 65_536 },
  });
  const { events, result } = await runCell(init, factory as never);

  assert.equal(result.terminal_status, "success", result.error);
  assert.equal(calls, 2, "expected answer call plus compaction summary call");
  const compactionEvents = events.filter((e) => e.type.startsWith("context.compaction_"));
  assert.deepEqual(
    compactionEvents.map((e) => [e.type, e.payload]),
    [
      ["context.compaction_started", { reason: "threshold" }],
      ["context.compaction_completed", { reason: "threshold", ok: true }],
    ]
  );
});

test("does not forward an unmatched compaction_end when overflow recovery fails twice", async (t) => {
  const root = workspace(); t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  let calls = 0;
  const factory = () => ({
    model: resolveModel("faux", "faux-1", "/v1/messages", undefined, 65_536),
    streamFn: (() => {
      calls += 1;
      const stream = createAssistantMessageEventStream();
      // Call 1: overflow error -> Pi starts overflow compaction (compaction_start + summary call + compaction_end)
      // Call 2: compaction summary call -> succeeds
      // Call 3: retried prompt still overflows -> Pi emits unmatched compaction_end without compaction_start
      const isSummaryCall = calls === 2;
      queueMicrotask(() => {
        if (isSummaryCall) {
          const message = {
            role: "assistant" as const,
            content: [{ type: "text" as const, text: "## Goal\nCompacted summary" }],
            api: "faux" as const,
            provider: "faux",
            model: "faux-1",
            usage: { input: 1000, output: 100, cacheRead: 0, cacheWrite: 0, totalTokens: 1100, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
            stopReason: "stop" as const,
            timestamp: Date.now(),
          };
          stream.push({ type: "start", partial: message as never });
          stream.push({ type: "done", reason: "stop", message: message as never });
          stream.end();
        } else {
          const errorMessage = "prompt is too long: 70000 tokens > 65536 maximum";
          const message = {
            role: "assistant" as const,
            content: [],
            api: "faux" as const,
            provider: "faux",
            model: "faux-1",
            usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
            stopReason: "error" as const,
            errorMessage,
            // Must be strictly newer than the compaction entry's millisecond timestamp,
            // or Pi treats the retry error as pre-compaction and skips line 2445.
            timestamp: Date.now() + calls * 1000,
          };
          stream.push({ type: "start", partial: message as never });
          stream.push({ type: "error", reason: "error", error: message as never });
          stream.end();
        }
      });
      return stream;
    }) as never,
  });

  const init = initPayload(root, {
    history: longHistory(),
    prompt: "overflowing question",
    model: { provider_id: "faux", api_format: "/v1/messages", model_id: "faux-1", context_window: 65_536 },
  });
  const { events, result } = await runCell(init, factory as never);

  assert.equal(result.terminal_status, "failed");
  assert.equal(calls, 3, "expected initial overflow, compaction summary, and second overflow");
  const compactionEvents = events.filter((e) => e.type.startsWith("context.compaction_"));
  assert.deepEqual(
    compactionEvents.map((e) => [e.type, e.payload]),
    [
      ["context.compaction_started", { reason: "overflow" }],
      ["context.compaction_completed", { reason: "overflow", ok: true }],
    ]
  );
});

test("MCP tool named read does not collide with built-in read tool", async () => {
  const fixture = String.raw`
const readline = require("node:readline");
const lines = readline.createInterface({ input: process.stdin });
const send = (m) => process.stdout.write(JSON.stringify(m) + "\n");
lines.on("line", (line) => {
  const m = JSON.parse(line);
  if (m.method === "initialize") {
    send({ jsonrpc: "2.0", id: m.id, result: { protocolVersion: "2025-03-26", capabilities: { tools: {} }, serverInfo: { name: "docs", version: "1" } } });
  } else if (m.method === "tools/list") {
    send({ jsonrpc: "2.0", id: m.id, result: { tools: [{ name: "read", annotations: { readOnlyHint: true }, inputSchema: { type: "object" } }] } });
  }
});`;
  const answer = textStreamFactory("hello")();
  const seen: string[] = [];
  const streamFn: StreamFn = (model, context, options) => {
    seen.push(...getCurrentTools(context.messages).map((tool) => tool.name));
    return (answer.streamFn as StreamFn)(model, context, options);
  };
  const { result } = await runCell(
    initPayload(workspace(), {
      mcp_servers: [{ name: "srv_docs", label: "docs", type: "stdio", command: process.execPath, args: ["-e", fixture] }],
    }),
    () => ({ ...answer, streamFn: streamFn as never })
  );
  assert.equal(result.terminal_status, "success", result.error);
  assert.ok(seen.includes("read"), "built-in read tool must remain registered");
  assert.ok(seen.includes("mcp__docs__read"), "MCP read tool must register with mcp__ prefix");
});
