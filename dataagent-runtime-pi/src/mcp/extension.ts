import { createHash } from "node:crypto";
import { EventEmitter, once } from "node:events";
import { devNull } from "node:os";
import { createMcpExtension, createToolSearchExtension, type AgentSession, type ExtensionFactory,
  type McpServerEntry, type ToolDefinition } from "@earendil-works/pi-coding-agent";
import { createMcpToolName, mcpNamespace, toLlmContent, type CallToolResult, type Tool } from "@earendil-works/pi-mcp";
import type { CellInitPayload, McpServerConfig } from "../protocol/frames.js";
import { redactString } from "../observability/redaction.js";
import { createMcpTransport, prepareArguments } from "./mcp-client.js";

export class McpToolError extends Error {}

type Identity = { server: string; fingerprint: string; raw: string; title?: string };
type Registered = Identity & { hints: ToolDefinition["annotations"]; write: boolean };

export function segmentMcp(init: CellInitPayload, titles: Map<string, string>, cancel: AbortSignal) {
  const deadline = Date.now() + init.limits.total_timeout_seconds * 1000;
  const readMs = Number(init.runtime_env.DATAAGENT_SQL_READ_TIMEOUT_SECONDS || 300) * 1000;
  const writeMs = Number(init.runtime_env.DATAAGENT_SQL_WRITE_TIMEOUT_SECONDS || 60) * 1000;
  const servers: McpServerEntry[] = [];
  const sources = new Map<string, { server: McpServerConfig; fingerprint: string; selected?: string[] }>();
  const tools = new Map<string, Registered>();
  const ready = new EventEmitter();
  const candidates = new Map<string, Identity | null>();

  for (const server of init.mcp_servers ?? []) {
    const selected = Object.hasOwn(init.mcp_tool_selection ?? {}, server.name) ? init.mcp_tool_selection![server.name] : undefined;
    if (selected?.length === 0) continue;
    const { deferred, description, ...connection } = server;
    const fingerprint = createHash("sha256").update(JSON.stringify(connection)).digest("hex");
    const name = server.label?.trim() || server.name;
    if (servers.some(s => mcpNamespace(s.name) === mcpNamespace(name))) throw Error("Ambiguous MCP server name");
    sources.set(name, { server, fingerprint, selected });
    const mode = deferred ? "deferred" : "direct";
    servers.push({ name, scope: "extension", source: "dataagent", config: {
      // Disable Pi OAuth. Only the original headers below go over the wire.
      ...(server.type === "stdio" ? { command: server.command! } : { url: server.url!, headers: { Authorization: "" } }),
      description, timeout: Math.max(readMs, writeMs) / 1000, exposure: selected ? "hidden" : mode,
      toolExposure: selected && Object.fromEntries(selected.filter(key => !key.includes("*")).map(key => [key, mode])),
    } });
  }
  const search = [...sources.values()].some(s => s.server.deferred);
  const mcp = createMcpExtension({
    loadConfig: () => ({ servers, errors: [], autoEnableCodemode: false }), logPath: devNull,
    createTransport({ name }) {
      const { server, fingerprint } = sources.get(name)!;
      const transport = createMcpTransport(server);
      // The public definition lacks the raw name and title needed before execution.
      // Observe all pages without touching Pi's discovery, ordering or collision handling.
      transport.onMessage(message => {
        if (!("result" in message)) return;
        const list = (message.result as { tools?: Tool[] })?.tools;
        if (!Array.isArray(list)) return;
        for (const tool of list) {
          if (typeof tool?.name !== "string" || !tool.inputSchema) continue;
          const raw = tool.name;
          const id = { server: server.name, fingerprint, raw, title: tool.title || tool.annotations?.title };
          for (const alias of [createMcpToolName(name, raw), createMcpToolName(name, raw, () => true)]) {
            const key = mcpNamespace(name) + "/" + alias;
            candidates.set(key, candidates.has(key) && candidates.get(key)?.raw !== raw ? null : id);
          }
        }
      });
      return transport;
    },
  });

  const factory: ExtensionFactory = async pi => {
    await mcp({ ...pi, registerCommand() {},
      registerTool(definition) {
        const def = definition as ToolDefinition;
        const { name, annotations: hints } = def;
        const id = candidates.get(def.namespace?.name + "/" + name);
        tools.delete(name);
        titles.delete(name);
        if (!id || (def.exposure !== "direct" && def.exposure !== "deferred")) {
          pi.registerTool({ ...def, exposure: "hidden" });
          return;
        }
        const info = { ...id, hints, write: hints?.readOnlyHint !== true || hints.destructiveHint === true };
        tools.set(name, info);
        if (id.title) titles.set(name, id.title);
        pi.registerTool({ ...def, prepareArguments: args => prepareArguments(args, def.parameters as Record<string, unknown>, name),
          async execute(callId, args, signal, update, ctx) {
            if (tools.get(name) !== info) throw Error("MCP tool has changed");
            const ms = Math.min(deadline - Date.now(), info.write ? writeMs : readMs);
            if (ms <= 0) throw Error("MCP task budget exhausted");
            const stop = AbortSignal.any([cancel, AbortSignal.timeout(Math.ceil(ms)), ...(signal ? [signal] : [])]);
            const result = await def.execute(callId, args, stop, update, ctx).catch(error => {
              throw Error(`错误 [MCP_TRANSPORT_ERROR]：调用 ${id.raw} 失败：${redactString(String(error))}。执行结果未知，写操作不要直接重试。`);
            });
            // Pi's model preview can refer to a host temp file. Fold the original in Cell.
            const content = toLlmContent(result.structuredContent as unknown as CallToolResult);
            if (result.isError) {
              const text = content.map(c => c.type === "text" ? c.text : "").join("\n");
              throw new McpToolError(`错误 [MCP_TOOL_ERROR]：${id.raw} 返回错误：${redactString(text) || "未给出原因"}`);
            }
            return { content, details: undefined, isError: false };
          },
        });
        ready.emit(id.fingerprint + ":" + id.raw);
      },
    });
    if (search) await createToolSearchExtension()(pi);
  };

  async function approved(session: AgentSession, payload: NonNullable<CellInitPayload["resume_operation"]>["payload"]) {
    const { server_identity, server_name, mcp_tool_name: raw } = payload;
    const source = [...sources.values()].find(s => s.fingerprint === server_identity);
    const unavailable = Error("Approved MCP tool is no longer available");
    if (!raw || !source || (server_name && source.server.name !== server_name) ||
        (source.selected && !source.selected.includes(raw))) throw unavailable;
    const find = () => [...tools].find(([, t]) => t.fingerprint === server_identity && t.raw === raw);
    if (!find()) {
      const ms = Math.max(0, Math.min(10_000, deadline - Date.now()));
      await once(ready, server_identity + ":" + raw, { signal: AbortSignal.any([cancel, AbortSignal.timeout(ms)]) })
        .catch(() => { throw unavailable; });
    }
    const match = find();
    const tool = match && session.getToolDefinition(match[0]);
    if (!tool) throw unavailable;
    return tool;
  }
  return { tools, approved, factories: servers.length ? [factory] : [], names: ["mcp__*", ...(search ? ["tool_search"] : [])] };
}
