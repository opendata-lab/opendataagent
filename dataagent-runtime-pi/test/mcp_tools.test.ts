import test from "node:test";
import assert from "node:assert/strict";
import { createMcpTransport, probeMcpServer } from "../src/mcp/mcp-client.js";
import { StdioTransport } from "@earendil-works/pi-mcp";

test("createMcpTransport builds stdio transport from persisted command contract", () => {
  const transport = createMcpTransport({
    name: "filesystem",
    type: "stdio",
    command: "npx",
    args: ["-y", "@modelcontextprotocol/server-filesystem", "/data"],
    env: { DIR_ROOT: "/data" },
  });

  assert.ok(transport instanceof StdioTransport);
  assert.equal(transport.options.inheritEnv, false);
  assert.throws(() => createMcpTransport({name: "old", type: "sse", url: "http://localhost"}));
});

test("createMcpTransport rejects incomplete stdio config", () => {
  assert.throws(
    () => createMcpTransport({ name: "broken", type: "stdio" }),
    /missing command/
  );
});

test("probeMcpServer completes initialize and tools/list over stdio", async t => {
  process.env.ODA_FAKE_KEY = "private";
  t.after(() => { delete process.env.ODA_FAKE_KEY; });
  const fixture = String.raw`
if (process.env.ODA_FAKE_KEY || process.env.EXPLICIT !== "yes") process.exit(1);
const readline = require("node:readline");
const lines = readline.createInterface({ input: process.stdin });
lines.on("line", (line) => {
  const message = JSON.parse(line);
  if (message.method === "initialize") {
    process.stdout.write(JSON.stringify({
      jsonrpc: "2.0",
      id: message.id,
      result: {
        protocolVersion: "2025-03-26",
        capabilities: { tools: {} },
        serverInfo: { name: "probe-fixture", version: "1.0.0" }
      }
    }) + "\n");
  } else if (message.method === "tools/list") {
    process.stdout.write(JSON.stringify({
      jsonrpc: "2.0",
      id: message.id,
      result: {
        tools: [
          { name: "get_ontology", description: "按 ID 查询", title: "查询本体", annotations: { title: "读取本体" }, inputSchema: { type: "object" } },
          { name: "search_ontology", annotations: { title: "搜索本体" }, inputSchema: { type: "object" } },
          { name: "echo", inputSchema: { type: "object" } }
        ]
      }
    }) + "\n");
  }
});`;

  const server = {
    name: "stdio-fixture",
    type: "stdio",
    command: process.execPath,
    args: ["-e", fixture], env: { EXPLICIT: "yes" },
  };
  const result = await probeMcpServer(server, { timeoutMs: 2_000 });

  assert.equal(result.toolCount, 3);
  assert.deepEqual(result.toolNames, ["get_ontology", "search_ontology", "echo"]);
  assert.deepEqual(result.toolDescriptions, { get_ontology: "按 ID 查询", search_ontology: "", echo: "" });
  assert.deepEqual(result.toolTitles, {
    get_ontology: "查询本体",
    search_ontology: "搜索本体",
    echo: "echo",
  });
  assert.ok(result.latencyMs >= 0);
});

test("probeMcpServer times out a stalled stdio server", async () => {
  await assert.rejects(
    probeMcpServer({
      name: "stalled-fixture",
      type: "stdio",
      command: process.execPath,
      args: ["-e", "process.stdin.resume()"],
    }, { timeoutMs: 100 }),
    /timed out after 100ms/
  );
});

import {
  prepareArguments,
  resolveRef,
  resolvePropertySchema,
  isObjectProperty,
} from "../src/mcp/mcp-client.js";

const SAMPLE_SCHEMA = {
  $defs: {
    TableDdlInput: {
      type: "object",
      properties: {
        database: { type: "string", description: "数据库名" },
        table: { type: "string", description: "表名" },
        table_id: { type: "integer", description: "表 ID" },
      },
      required: ["database", "table"],
    },
  },
  properties: {
    params: {
      $ref: "#/$defs/TableDdlInput",
    },
    extra_flag: {
      type: "boolean",
    },
  },
  required: ["params"],
  type: "object",
};

test("resolveRef and resolvePropertySchema resolve local $defs correctly", () => {
  const resolved = resolveRef("#/$defs/TableDdlInput", SAMPLE_SCHEMA);
  assert.ok(resolved);
  assert.equal(resolved.type, "object");
  assert.deepEqual(resolved.required, ["database", "table"]);

  const propResolved = resolvePropertySchema(SAMPLE_SCHEMA.properties.params, SAMPLE_SCHEMA);
  assert.equal(propResolved.type, "object");

  assert.equal(isObjectProperty(SAMPLE_SCHEMA.properties.params, SAMPLE_SCHEMA), true);
  assert.equal(isObjectProperty(SAMPLE_SCHEMA.properties.extra_flag, SAMPLE_SCHEMA), false);
});

test("prepareArguments preserves native object arguments (Claude / native format)", () => {
  const input = {
    params: { database: "example", table: "workflow_publish_record" },
    extra_flag: true,
  };
  const prepared = prepareArguments(input, SAMPLE_SCHEMA, "example_get_table_ddl");

  assert.deepEqual(prepared, input);
  assert.equal(typeof prepared.params, "object");
});

test("prepareArguments restores valid JSON string to object for object property", () => {
  const input = {
    params: JSON.stringify({ database: "example", table: "workflow_publish_record" }),
    extra_flag: true,
  };
  const prepared = prepareArguments(input, SAMPLE_SCHEMA, "example_get_table_ddl");

  assert.deepEqual(prepared, {
    params: { database: "example", table: "workflow_publish_record" },
    extra_flag: true,
  });
  assert.equal(typeof prepared.params, "object");
  assert.equal((prepared.params as any).database, "example");
});
