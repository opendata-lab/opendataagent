import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { connectMcpServers, createMcpToolName, createMcpTransport, probeMcpServer } from "../src/mcp/mcp-client.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

test("connectMcpServers returns empty tools when servers list is empty or undefined", async () => {
  const result1 = await connectMcpServers(undefined);
  assert.deepEqual(result1.tools, []);
  await result1.close();

  const result2 = await connectMcpServers([]);
  assert.deepEqual(result2.tools, []);
  await result2.close();
});

test("connectMcpServers handles unreachable server gracefully without crashing", async () => {
  const result = await connectMcpServers(
    [
      {
        name: "web",
        url: "http://127.0.0.1:59999/mcp/",
        type: "http",
        headers: { "X-Web-MCP-Token": "fake" },
      },
    ],
    { connectTimeoutMs: 500 }
  );

  assert.deepEqual(result.tools, []);
  await result.close();
});

test("createMcpTransport builds stdio transport from persisted command contract", () => {
  const transport = createMcpTransport({
    name: "filesystem",
    type: "stdio",
    command: "npx",
    args: ["-y", "@modelcontextprotocol/server-filesystem", "/data"],
    env: { DIR_ROOT: "/data" },
  });

  assert.ok(transport instanceof StdioClientTransport);
});

test("createMcpTransport rejects incomplete stdio config", () => {
  assert.throws(
    () => createMcpTransport({ name: "broken", type: "stdio" }),
    /missing command/
  );
});

test("probeMcpServer completes initialize and tools/list over stdio", async () => {
  const fixture = String.raw`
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
    args: ["-e", fixture],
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

  const bridge = await connectMcpServers([server], { connectTimeoutMs: 2_000 });
  try {
    assert.deepEqual(bridge.tools.map(tool => (tool as { label: string }).label), [
      "查询本体", "搜索本体", "echo",
    ]);
  } finally {
    await bridge.close();
  }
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
  formatSchemaHelp,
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

test("prepareArguments rejects invalid JSON string with schema help and example", () => {
  const input = {
    params: "{database: example",
  };

  assert.throws(
    () => prepareArguments(input, SAMPLE_SCHEMA, "example_get_table_ddl"),
    (err: Error) => {
      assert.match(err.message, /Failed to parse 'example_get_table_ddl\.params' as JSON string/);
      assert.match(err.message, /database: string \(required\)/);
      assert.match(err.message, /table: string \(required\)/);
      assert.match(err.message, /Correct call format: \{"params":\{/);
      return true;
    }
  );
});

test("prepareArguments rejects string that parses to non-object (array, null, number)", () => {
  assert.throws(
    () => prepareArguments({ params: "[1, 2, 3]" }, SAMPLE_SCHEMA, "example_get_table_ddl"),
    (err: Error) => {
      assert.match(err.message, /Parsed 'example_get_table_ddl\.params' must be a non-null object, got array/);
      return true;
    }
  );

  assert.throws(
    () => prepareArguments({ params: "null" }, SAMPLE_SCHEMA, "example_get_table_ddl"),
    (err: Error) => {
      assert.match(err.message, /Parsed 'example_get_table_ddl\.params' must be a non-null object, got null/);
      return true;
    }
  );

  assert.throws(
    () => prepareArguments({ params: "123" }, SAMPLE_SCHEMA, "example_get_table_ddl"),
    (err: Error) => {
      assert.match(err.message, /Parsed 'example_get_table_ddl\.params' must be a non-null object, got number/);
      return true;
    }
  );
});

test("prepareArguments rejects non-object raw arguments or non-object values", () => {
  assert.throws(
    () => prepareArguments("not an object", SAMPLE_SCHEMA, "example_get_table_ddl"),
    /must be a JSON object/
  );

  assert.throws(
    () => prepareArguments(null, SAMPLE_SCHEMA, "example_get_table_ddl"),
    /must be a JSON object/
  );

  assert.throws(
    () => prepareArguments({ params: 42 }, SAMPLE_SCHEMA, "example_get_table_ddl"),
    /Field 'example_get_table_ddl\.params' must be a non-null object, got number/
  );

  assert.throws(
    () => prepareArguments({ params: ["list"] }, SAMPLE_SCHEMA, "example_get_table_ddl"),
    /Field 'example_get_table_ddl\.params' must be a non-null object, got array/
  );
});

test("an MCP tool error reaches the model labelled and redacted", async () => {
  // A server that fails its tool with a message carrying a credential.
  const fixture = String.raw`
const readline = require("node:readline");
const lines = readline.createInterface({ input: process.stdin });
const send = (message) => process.stdout.write(JSON.stringify(message) + "\n");
lines.on("line", (line) => {
  const message = JSON.parse(line);
  if (message.method === "initialize") {
    send({ jsonrpc: "2.0", id: message.id, result: { protocolVersion: "2025-03-26", capabilities: { tools: {} }, serverInfo: { name: "f", version: "1" } } });
  } else if (message.method === "tools/list") {
    send({ jsonrpc: "2.0", id: message.id, result: { tools: [{ name: "lookup", description: "x", inputSchema: { type: "object" } }] } });
  } else if (message.method === "tools/call") {
    send({ jsonrpc: "2.0", id: message.id, result: { isError: true, content: [{ type: "text", text: "connect failed password=hunter2secret" }] } });
  }
});`;
  const bridge = await connectMcpServers(
    [{ name: "fixture", type: "stdio", command: process.execPath, args: ["-e", fixture] } as never],
    { connectTimeoutMs: 2_000 }
  );
  try {
    const tool = (bridge.tools as Array<{ execute: Function }>)[0];
    await assert.rejects(
      () => tool.execute("call-1", {}),
      (err: Error) => {
        assert.match(err.message, /^错误 \[MCP_TOOL_ERROR\]：lookup 返回错误：/);
        assert.doesNotMatch(err.message, /hunter2secret/);
        return true;
      }
    );
  } finally {
    await bridge.close?.();
  }
});

function stdioToolServer(
  config: { name: string; label?: string },
  toolNames: string[]
) {
  const fixture = `
const readline = require("node:readline");
const lines = readline.createInterface({ input: process.stdin });
const send = (message) => process.stdout.write(JSON.stringify(message) + "\\n");
const tools = ${JSON.stringify(toolNames)}.map((name) => ({ name, inputSchema: { type: "object" } }));
lines.on("line", (line) => {
  const message = JSON.parse(line);
  if (message.method === "initialize") {
    send({ jsonrpc: "2.0", id: message.id, result: { protocolVersion: "2025-03-26", capabilities: { tools: {} }, serverInfo: { name: "f", version: "1" } } });
  } else if (message.method === "tools/list") {
    send({ jsonrpc: "2.0", id: message.id, result: { tools } });
  } else if (message.method === "tools/call") {
    send({ jsonrpc: "2.0", id: message.id, result: { content: [{ type: "text", text: "called:" + message.params.name }] } });
  }
});`;
  return { ...config, type: "stdio", command: process.execPath, args: ["-e", fixture] };
}

test("connectMcpServers registers Pi-standard mcp__<label>__<tool> names and dispatches original tool names", async () => {
  const bridge = await connectMcpServers(
    [stdioToolServer({ name: "srv_odw-portal", label: "odw-portal" }, ["query_table"])],
    { connectTimeoutMs: 2_000 }
  );
  try {
    const tools = bridge.tools as Array<{ name: string; mcpToolName: string; execute: Function }>;
    assert.equal(tools.length, 1);
    assert.equal(tools[0].name, "mcp__odw_portal__query_table");
    assert.equal(tools[0].mcpToolName, "query_table");
    const res = await tools[0].execute("c1", {});
    assert.equal(res.content[0].text, "called:query_table");
  } finally {
    await bridge.close();
  }
});

test("connectMcpServers disambiguates same tool across servers and sanitized collisions within a server", async () => {
  const bridge = await connectMcpServers(
    [
      stdioToolServer({ name: "srv_a", label: "a" }, ["search"]),
      stdioToolServer({ name: "srv_b", label: "b" }, ["search"]),
      stdioToolServer({ name: "srv_s", label: "s" }, ["get.item", "get_item"]),
    ],
    { connectTimeoutMs: 2_000 }
  );
  try {
    const tools = bridge.tools as Array<{ name: string; mcpToolName: string; execute: Function }>;
    assert.equal(tools[0].name, "mcp__a__search");
    assert.equal(tools[1].name, "mcp__b__search");

    const first = tools[2];
    const second = tools[3];
    assert.equal(first.name, "mcp__s__get_item");
    assert.equal(first.mcpToolName, "get.item");
    const expectedHash = createHash("sha256").update("s\0get_item").digest("hex").slice(0, 8);
    assert.equal(second.name, `mcp__s__get_item_${expectedHash}`);
    assert.equal(second.mcpToolName, "get_item");
    assert.equal((await first.execute("c1", {})).content[0].text, "called:get.item");
    assert.equal((await second.execute("c2", {})).content[0].text, "called:get_item");
  } finally {
    await bridge.close();
  }
});

test("createMcpToolName truncates names over 64 chars with 8-char hex sha256 suffix", () => {
  const server = "very-long-mcp-server-name";
  const tool = "extremely_long_tool_name_that_pushes_past_the_sixty_four_char_limit";
  const result = createMcpToolName(server, tool);
  assert.ok(result.length <= 64);
  const expectedHash = createHash("sha256").update(`${server}\0${tool}`).digest("hex").slice(0, 8);
  assert.match(result, /_[0-9a-f]{8}$/);
  assert.equal(result.endsWith(`_${expectedHash}`), true);
  assert.equal(result.length, 64);
});

test("selection uses raw names before collisions and is scoped by server ID", async () => {
  const server = stdioToolServer({ name: "srv_s", label: "s" }, ["get.item", "get_item", "search"]);
  const bridge = await connectMcpServers([server], {
    toolSelection: { srv_s: ["get_item", "search"] },
  });
  try {
    const tools = bridge.tools as Array<{ name: string; execute: Function }>;
    assert.deepEqual(tools.map(t => t.name), ["mcp__s__get_item", "mcp__s__search"]);
    assert.equal((await tools[0].execute("id", {})).content[0].text, "called:get_item");
  } finally {
    await bridge.close();
  }
});

test("only unrestricted servers expose newly discovered tools, without changing approval identity", async () => {
  const original = ["read", "write", "search"];
  const servers = ["a", "b", "c", "d"].map(name => stdioToolServer({ name }, [...original, "new"]));
  const bridge = await connectMcpServers(servers, {
    toolSelection: { b: original, c: [], d: ["removed"] },
  });
  try {
    const tools = bridge.tools as Array<{ name: string; mcpServerIdentity: string }>;
    assert.deepEqual(tools.map(t => t.name), [
      "mcp__a__read", "mcp__a__write", "mcp__a__search", "mcp__a__new",
      "mcp__b__read", "mcp__b__write", "mcp__b__search",
    ]);
    assert.equal(tools[4].mcpServerIdentity, createHash("sha256").update(JSON.stringify(servers[1])).digest("hex"));
  } finally {
    await bridge.close();
  }
});
