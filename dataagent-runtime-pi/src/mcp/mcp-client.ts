import { McpClient, StdioTransport, StreamableHttpTransport } from "@earendil-works/pi-mcp";
import type { Tool } from "@earendil-works/pi-mcp";
import type { McpServerConfig } from "../protocol/frames.js";

export interface McpProbeResult {
  toolCount: number;
  toolNames: string[];
  toolDescriptions: Record<string, string>;
  toolTitles: Record<string, string>;
  latencyMs: number;
  toolAnnotations: Record<string, Record<string, unknown>>;
}

function mcpToolTitle(tool: Tool): string | undefined {
  return tool.title || tool.annotations?.title;
}

function withTimeout<T>(promise: Promise<T>, timeoutMs: number, message: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(message)), timeoutMs);
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        clearTimeout(timer);
        reject(error);
      }
    );
  });
}

export function createMcpTransport(server: McpServerConfig) {
  if (server.type === "stdio") {
    if (!server.command) throw new Error(`MCP stdio server '${server.name}' is missing command`);
    return new StdioTransport({
      command: server.command, args: server.args, inheritEnv: false,
      env: { PATH: process.env.PATH ?? "", HOME: process.env.HOME ?? "", ...server.env },
    });
  }
  if (server.type !== "http" || !server.url) throw new Error("Expected Streamable HTTP URL or stdio command");
  return new StreamableHttpTransport({ url: server.url, headers: server.headers });
}

/**
 * Connect one MCP server with the same SDK transports used by the Pi Cell and
 * prove that tool discovery works. No business tool is invoked.
 */
export async function probeMcpServer(
  server: McpServerConfig,
  options?: { timeoutMs?: number }
): Promise<McpProbeResult> {
  const timeoutMs = options?.timeoutMs ?? 10_000;
  const startedAt = Date.now();
  const transport = createMcpTransport(server);
  const client = new McpClient({ name: "dataagent-mcp-probe", version: "1" });

  try {
    const toolsList = await withTimeout(
      (async () => {
        await client.connect(transport);
        return client.listTools();
      })(),
      timeoutMs,
      `Connection to MCP server '${server.name}' timed out after ${timeoutMs}ms`
    );
    const tools = toolsList.slice(0, 100);
    return {
      toolCount: toolsList.length,
      toolAnnotations: Object.fromEntries(tools.map(tool => [tool.name, { ...tool.annotations }])),
      toolDescriptions: Object.fromEntries(tools.map(tool => [tool.name, tool.description ?? ""])),
      toolTitles: Object.fromEntries(tools.map(tool => [tool.name, mcpToolTitle(tool) || tool.name])),
      toolNames: tools.map(tool => tool.name),
      latencyMs: Math.max(0, Date.now() - startedAt),
    };
  } finally {
    try {
      await withTimeout(client.close(), 1_000, "Timed out while closing MCP probe client");
    } catch {
      // The outer probe process is short-lived; closing is best-effort after a
      // failed or timed-out handshake and must not replace the useful error.
    }
  }
}

export function resolveRef(ref: string, rootSchema: Record<string, unknown>): Record<string, unknown> | undefined {
  if (!ref.startsWith("#/")) return undefined;
  const parts = ref.slice(2).split("/");
  let current: any = rootSchema;
  for (const part of parts) {
    if (!current || typeof current !== "object") return undefined;
    if (!Object.hasOwn(current, part)) return undefined;
    current = current[part];
  }
  return typeof current === "object" && current !== null ? current : undefined;
}

export function resolvePropertySchema(
  propSchema: Record<string, unknown>,
  rootSchema: Record<string, unknown>
): Record<string, unknown> {
  const seen = new Set();
  while (propSchema && typeof propSchema.$ref === "string" && !seen.has(propSchema)) {
    seen.add(propSchema);
    const resolved = resolveRef(propSchema.$ref, rootSchema);
    if (!resolved) break;
    propSchema = resolved;
  }
  return propSchema;
}

export function isObjectProperty(
  propSchema: Record<string, unknown>,
  rootSchema: Record<string, unknown>
): boolean {
  const resolved = resolvePropertySchema(propSchema, rootSchema);
  if (!resolved || typeof resolved !== "object") return false;
  if (resolved.type === "object") return true;
  if (resolved.properties && typeof resolved.properties === "object") return true;
  if (Array.isArray(resolved.type) && resolved.type.includes("object")) return true;
  return false;
}

export function prepareArguments(
  rawArgs: unknown,
  inputSchema: Record<string, unknown>,
  toolName: string
): Record<string, unknown> {
  if (rawArgs === null || typeof rawArgs !== "object" || Array.isArray(rawArgs)) {
    throw new Error(
      `Tool '${toolName}' arguments must be a JSON object, got ${rawArgs === null ? "null" : Array.isArray(rawArgs) ? "array" : typeof rawArgs}`
    );
  }

  const args = { ...(rawArgs as Record<string, unknown>) };
  const properties = (inputSchema.properties || {}) as Record<string, Record<string, unknown>>;
  for (const [key, property] of Object.entries(properties)) {
    const value = args[key];
    if (typeof value !== "string" || !value.trimStart().startsWith("{") || !isObjectProperty(property, inputSchema)) continue;
    try { args[key] = JSON.parse(value); } catch { /* Leave invalid values for Pi's path-aware validation. */ }
  }
  return args;
}
