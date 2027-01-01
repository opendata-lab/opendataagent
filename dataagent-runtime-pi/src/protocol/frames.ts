/**
 * Stdio protocol shared with the Python control plane.
 *
 * The Python side of this contract is core/pi_runtime.py, and it is pinned from
 * both directions by a cross-process test (tests/test_pi_runtime_contract.py)
 * that drives a real child process. That test exists because two sides of a
 * framed protocol can disagree on payload shape while each side's own unit
 * tests stay green — a wrapper here (payload = {event}) versus a bare event
 * there silently drops every event, and nothing local would notice.
 *
 * Note in particular: the payload of `run.event` IS the neutral AgentEvent, not
 * an object containing one.
 */

export const PROTOCOL_VERSION = 3;

/** Frames the control plane sends to this Cell. */
export type InboundFrameType =
  | "cell.init"
  | "run.cancel"
  | "cell.shutdown"
  | "operation.saved"
  | "sandbox.lease.granted"
  | "sandbox.lease.confirmed";
/** Frames this Cell sends to the control plane. */
export type OutboundFrameType =
  | "cell.ready"
  | "run.event"
  // Liveness only. The control plane refreshes its idle timer on any frame, so
  // a slow tool no longer needs a synthetic tool.progress event that nothing
  // renders just to avoid being mistaken for a stall.
  | "run.heartbeat"
  | "run.settled"
  | "session.entries"
  | "run.parked"
  | "operation.result"
  | "sandbox.lease.request"
  | "sandbox.lease.confirm"
  | "protocol.error";

export interface ProtocolFrame<T = Record<string, unknown>> {
  protocol_version: number;
  type: string;
  payload: T;
}

/** Neutral agent event. Mirrors contracts/agent-events/v1. */
export type AgentEventType =
  | "run.started"
  | "turn.started"
  | "content.started"
  | "content.delta"
  | "content.completed"
  | "tool.started"
  | "tool.completed"
  | "tool.denied"
  | "usage.updated"
  | "run.retrying"
  | "context.compaction_started"
  | "context.compaction_completed"
  | "turn.completed"
  | "run.completed"
  | "run.failed"
  | "run.cancelled"
  | "run.suspended";

export interface NeutralAgentEvent {
  event_id: string;
  run_id: string;
  task_id: string;
  task_attempt_id: string;
  sequence: number;
  timestamp: string;
  type: AgentEventType;
  payload: Record<string, unknown>;
}

export interface ToolStartedPayload extends Record<string, unknown> {
  turn_id: string;
  tool_call_id: string;
  tool_name: string;
  tool_title?: string;
  input: unknown;
}

export interface McpServerConfig {
  deferred?: boolean;
  description?: string;
  name: string;
  /** Registry display name used as `<server>` in `mcp__<server>__<tool>`. */
  label?: string;
  type?: string;
  url?: string;
  headers?: Record<string, string>;
  command?: string;
  args?: string[];
  env?: Record<string, string>;
}

export interface GovernanceSettings {
  max_inline_result_bytes?: number;
  max_context_tokens?: number;
  /**
   * Prompt cache retention passed explicitly to pi-ai.
   *
   * pi-ai defaults to "short" when nothing is supplied, so caching was on while
   * the backend believed DISABLE_PROMPT_CACHING had turned it off — a variable
   * the Pi runtime never reads.
   */
  cache_retention?: "short" | "long" | "off" | "none";
}

export interface SandboxConfig {
  provider?: "docker";
  runId: string;
  knownSandboxId?: string | null;
  image: string;
  cli: "docker";
  uid: number;
  gid: number;
  memory: string;
  cpus: string;
  pidsLimit: number;
  /** Enable Docker networking; false isolates the sandbox. */
  networkEnabled?: boolean;
  /** Network mode when networkEnabled is true: 'bridge' (default) or 'host'. */
  networkMode?: "bridge" | "host";
  workspaceSource: string;
  resultsSource: string;
  skillsSource: string;
  hasSkills?: boolean;
  env?: Record<string, string>;
}

export interface CellInitPayload {
  run_id: string;
  task_id: string;
  topic_id: string;
  system_prompt: string;
  messages: Array<{ role: string; content: string }>;
  history?: Array<{ role: string; content: string }>;
  prompt?: string;
  model: {
    provider_id: string;
    api_format: "/v1/messages" | "/v1/chat/completions";
    model_id: string;
    /** The model's configured output ceiling per reply; absent means the runtime default. */
    max_output_tokens?: number;
    /** The model's context window as configured; absent means governance_settings.max_context_tokens. */
    context_window?: number;
  };
  workspace: { project_cwd: string };
  sandbox: SandboxConfig;
  results_dir: string;
  session_checkpoint?: { header: unknown; entries: unknown[]; leaf_id: string | null };
  plan_approved?: boolean;
  turn_offset?: number;
  allow_questions?: boolean;
  /** false: nobody can answer questions or approve operations during this run. */
  interactive?: boolean;
  resume_operation?: {
    request_id: string;
    payload: {
      tool_call_id?: string;
      tool_name: string;
      mcp_tool_name?: string;
      server_name?: string;
      server_identity?: string;
      arguments: Record<string, unknown>;
    };
    operation_status: string;
    operation_result?: unknown;
  };
  /** Pi sandbox tool names to register; omitted or empty registers all of them. */
  sandbox_tools?: string[];
  skills: Array<{ name: string; root_path: string }>;
  mcp_servers?: McpServerConfig[];
  /** Server ID to raw tool names. Missing key allows all, [] allows none. */
  mcp_tool_selection?: Record<string, string[]>;
  runtime_env: Record<string, string>;
  limits: {
    total_timeout_seconds: number;
    idle_timeout_seconds: number;
    max_turns: number;
    max_tool_calls: number;
    bash_timeout_seconds: number;
  };
  governance_settings?: GovernanceSettings;
  /** "plan" adds ExitPlanMode and gates writes until the plan is approved. */
  permission_mode?: string;
  /** Session-approved non-destructive MCP tools, formatted as `${server_identity}:${tool_name}`. */
  approved_tools?: string[];
  /** Main assistant delegation configuration, supplied only by the trusted control plane. */
  delegation?: {
    enabled: boolean;
    remaining?: number;
    candidates?: Array<{ name: string; description: string }>;
  };
}

export function makeFrame<T extends Record<string, unknown>>(
  type: OutboundFrameType,
  payload: T
): ProtocolFrame<T> {
  return { protocol_version: PROTOCOL_VERSION, type, payload };
}
