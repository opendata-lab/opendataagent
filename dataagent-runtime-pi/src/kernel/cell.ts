/**
 * One run on one Cell.
 *
 * Owns the agent lifecycle for a single cell.init and guarantees the control
 * plane always sees exactly one terminal event, whatever happens: normal
 * completion, model error, policy denial, cancel, or a limit being hit.
 */

import type { Agent } from "@earendil-works/pi-agent-core";
import type { AgentSession, SessionManager, ToolDefinition } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { createDataAgentSession } from "./sdk-session.js";
import { DockerSandboxManager } from "../sandbox/docker-sandbox-manager.js";
import type { SandboxLeaseClient, SandboxManager } from "../sandbox/sandbox-manager.js";
import { createSandboxTools } from "../sandbox/sandbox-tools.js";
import type { AgentEvent as PiAgentEvent, StreamFn } from "@earendil-works/pi-agent-core";
import type { Api, Model, Usage } from "@earendil-works/pi-ai";
import type { CellInitPayload, NeutralAgentEvent } from "../protocol/frames.js";
import { RunStateMachine } from "./run-state-machine.js";
import { EventNormalizer, unwrapToolResult } from "./event-normalizer.js";


import { segmentMcp, McpToolError } from "../mcp/extension.js";
import { redact } from "../observability/redaction.js";
import { logDiagnostic } from "../protocol/channel.js";
import { saveResult } from "../context/result-files.js";
import {
  shouldFold,
  extractDigest,
  DEFAULT_FOLD_THRESHOLD_BYTES,
  formatDigestText,
  STRUCTURED_OUTPUT_MAX_BYTES,
} from "../context/tabular-digest.js";

import { UiToolResultRegistry } from "./ui-tool-result-registry.js";

/**
 * Attach fold provenance without touching anything the tool wrote.
 *
 * The fold used to claim top-level names like `result_ref`, which collides with
 * what a tool reports about itself — fetch_tool_result names the source it read
 * that way. Displacing the loser under a `source_` prefix worked but needed a
 * closed field list, an alias rule, and a mirror of both in Python, all to
 * arbitrate a collision. Nesting the fold's own fields cannot collide at all.
 */
export function withFoldProvenance(
  toolDetails: unknown,
  fold: Record<string, unknown>
): Record<string, unknown> {
  const isPlainObject = (value: unknown): value is Record<string, unknown> =>
    typeof value === "object" && value !== null && !Array.isArray(value);

  // A tool's details are typed as anything. Spreading a string would turn it
  // into numeric keys and a number into nothing, so keep it whole instead.
  const base = isPlainObject(toolDetails)
    ? { ...toolDetails }
    : toolDetails != null
      ? { raw_details: toolDetails }
      : {};

  return { ...base, dataagent_fold: fold };
}

export type EventSink = (event: NeutralAgentEvent) => void;
/** Liveness signal during a slow tool. Carries no state the UI renders. */
export type HeartbeatSink = (detail: Record<string, unknown>) => void;

export interface RunModelFactory {
  (
    providerId: string,
    modelId: string,
    apiFormat: string,
    cacheRetention?: string,
    maxOutputTokens?: number,
    contextWindow?: number
  ): {
    model: Model<Api>;
    streamFn: StreamFn;
  };
}

export interface CellRunResult {
  terminal_status: "success" | "failed" | "cancelled" | "parked";
  checkpoint?: { header: unknown; entries: unknown[]; leaf_id: string | null };
  interaction?: { request_id: string; kind: string; payload: Record<string, unknown> };
  tool_calls?: number;
  turns?: number;
  last_sequence: number;
  error?: string;
}

// Sandbox failures arrive as String(error), i.e. "Error: SANDBOX_COMMAND_TIMEOUT".
const LEADING_ERROR_CODE = /^(?:Error:\s*)?([A-Z][A-Z0-9_]{2,})(?::|$)/;
// Failures a user can act on; any other code reads as a service error.
const USER_ERROR_MESSAGES: Record<string, string> = {
  SANDBOX_COMMAND_TIMEOUT: "工具命令执行超时，请缩小处理范围后重试；持续出现请联系管理员",
  MCP_WRITE_FAILED: "外部系统写入失败，请先确认外部系统中的数据状态再重试",
  SESSION_SNAPSHOT_TOO_LARGE: "会话内容过大，请新建会话后继续",
};

function readCheckpoint(manager: SessionManager): CellRunResult["checkpoint"] {
  const checkpoint = { header: manager.getHeader(), entries: manager.getEntries(), leaf_id: manager.getLeafId() };
  return Buffer.byteLength(JSON.stringify(checkpoint)) <= 8 * 1024 * 1024 ? checkpoint : undefined;
}

export class Cell {
  private agent: Agent | null = null;
  private session: AgentSession | null = null;
  private cancelled = false;
  private readonly cancellation = new AbortController();

  constructor(private readonly modelFactory: RunModelFactory) {}

  public cancel(): void {
    this.cancelled = true;
    this.cancellation.abort();
    // Retry backoffs and compaction (whose summary calls retry too) run outside
    // the agent loop; session.abort() stops all of them, agent.abort() alone
    // would leave the cancel waiting out a delay.
    if (this.session) void this.session.abort().catch(() => {});
    else this.agent?.abort();
  }

  public async run(
    init: CellInitPayload,
    sink: EventSink,
    onHeartbeat: HeartbeatSink = () => {},
    onOperationResult?: (requestId: string, result: unknown) => Promise<void>,
    leaseClient?: SandboxLeaseClient
  ): Promise<CellRunResult> {
    const heartbeat = onHeartbeat;
    const sm = new RunStateMachine(init.run_id, init.task_id, init.run_id);
    // Holds the UI copy of a tool result between afterToolCall and the
    // normalizer. Scoped to this run so nothing survives it.
    const uiResults = new UiToolResultRegistry();
    const toolTitles = new Map<string, string>();
    const normalizer = new EventNormalizer(sm, uiResults, init.turn_offset ?? 0, toolTitles);

    const emit = (event: NeutralAgentEvent | null) => {
      if (event) {
        sink(event);
      }
    };

    emit(sm.createEvent("run.started", { topic_id: init.topic_id }));

    let toolCalls = 0;
    let turnCount = 0;
    let limitDenial: string | null = null;
    let activeToolTimer: NodeJS.Timeout | null = null;
    // A non-interactive run (the published MCP endpoint) has nobody to answer a
    // question or approve an operation: it gets no interaction tools, and an
    // operation that would wait for approval is denied instead.
    const interactive = init.interactive !== false;
    // Plan mode holds the listed tools until the user approves a plan.
    const planMode = interactive && init.permission_mode === "plan";
    let planApproved = Boolean(init.plan_approved);
    let parked: CellRunResult["interaction"];
    let sdk: { session: AgentSession; manager: SessionManager } | undefined;
    let promptStartLeaf: string | null | undefined;
    let checkpoint: CellRunResult["checkpoint"];
    let sandbox: SandboxManager | undefined;
    let segmentError: string | undefined;
    const park = (kind: string, request_id: string, payload: Record<string, unknown>) => {
      if (parked) throw new Error("Interaction already pending");
      parked = { kind, request_id: `${init.run_id}:${request_id}`, payload };
      const text = kind === "delegate"
        ? "Delegated to specialist; waiting for specialist result."
        : "Waiting for user; this execution segment has ended.";
      return { content: [{ type: "text" as const, text }], details: { waiting: true } };
    };

    try {
      const mcp = segmentMcp(init, toolTitles, this.cancellation.signal);
      const approvedTools = new Set((init.approved_tools ?? []).map((key) => String(key || "").trim()).filter(Boolean));
      // Cache retention must reach the stream options, not merely the init
      // frame: pi-ai defaults to "short" whenever the option is absent.
      const { model, streamFn } = this.modelFactory(
        init.model.provider_id,
        init.model.model_id,
        init.model.api_format,
        init.governance_settings?.cache_retention,
        init.model.max_output_tokens,
        // frames.ts contract: an unconfigured model window uses governance's
        // max_context_tokens, so SDK compaction triggers before overflow.
        init.model.context_window ?? init.governance_settings?.max_context_tokens
      );
      if (!init.sandbox || !init.results_dir) throw new Error("Protocol v3 requires sandbox and results_dir");
      const activeLeaseClient: SandboxLeaseClient = leaseClient ?? {
        requestLease: async () => { throw new Error("SANDBOX_LEASE_UNAVAILABLE"); },
        confirmSandbox: async () => { throw new Error("SANDBOX_LEASE_UNAVAILABLE"); },
      };
      sandbox = new DockerSandboxManager(
        { ...init.sandbox, env: { ...init.sandbox.env, DATAAGENT_PLAN_STATE: planApproved || !planMode ? "approved" : "pending" } },
        activeLeaseClient,
      );
      const allowedSandboxTools = init.sandbox_tools?.length ? new Set(init.sandbox_tools) : undefined;
      // The resource loader advertises paths. The sandbox tool reads the actual files.
      if (init.skills.length || init.sandbox.hasSkills) allowedSandboxTools?.add("read");
      const baseTools = createSandboxTools(sandbox, { resultsDir: init.results_dir,
        allowedTools: allowedSandboxTools,
        timeoutMs: init.limits.bash_timeout_seconds * 1000,
        inlineBytes: init.governance_settings?.max_inline_result_bytes ?? DEFAULT_FOLD_THRESHOLD_BYTES,
        onUiResult: (id, result) => { const unwrapped = unwrapToolResult(result);
          uiResults.set(id, { output: unwrapped.output, meta: unwrapped.output_meta }); } });
      const interactionTools: ToolDefinition[] = [
        { name: "AskUserQuestion", label: "AskUserQuestion", description: "Ask the user a question and end this segment until they answer.",
          parameters: Type.Object({ questions: Type.Array(Type.Object({ question: Type.String(),
            header: Type.Optional(Type.String()), multiSelect: Type.Optional(Type.Boolean()),
            options: Type.Array(Type.Object({ label: Type.String(), description: Type.Optional(Type.String()), recommended: Type.Optional(Type.Boolean()) }), { minItems: 2, maxItems: 4 }) }), { minItems: 1, maxItems: 4 }) }),
          execute: async (id, args) => park("question", id, args as Record<string, unknown>) },
        ...(planMode ? [{ name: "ExitPlanMode", label: "ExitPlanMode", description: "Submit a plan for approval and end this segment.",
          parameters: Type.Object({ plan: Type.String() }),
          execute: async (id: string, args: unknown) => park("plan", id, args as Record<string, unknown>) }] : []),
      ];
      if (!interactive) interactionTools.length = 0;
      else if (init.allow_questions === false) interactionTools.splice(0, 1);
      const delegationTools: ToolDefinition[] = init.delegation?.enabled
        ? [{
            name: "delegate_agent",
            label: "delegate_agent",
            description: "Delegate a domain or data task to an authorized specialist agent by its display name and wait for its summarized result.",
            parameters: Type.Object({
              target: Type.String({ minLength: 1, description: "Exact display name of an authorized specialist agent listed in the system prompt." }),
              task: Type.String({ minLength: 1, description: "Focused subtask or question for the specialist agent." }),
            }, { additionalProperties: false }),
            execute: async (id, args) => {
              const raw = args && typeof args === "object" && !Array.isArray(args) ? args as Record<string, unknown> : null;
              const extraKeys = raw ? Object.keys(raw).filter((k) => k !== "target" && k !== "task") : [];
              const target = raw ? String(raw.target ?? "").trim() : "";
              const task = raw ? String(raw.task ?? "").trim() : "";
              if (!raw || extraKeys.length > 0 || !target || !task) {
                return { content: [{ type: "text" as const, text: "Invalid delegate_agent arguments: target and task are required with no extra fields." }], details: { invalid: true } };
              }
              if (typeof init.delegation?.remaining === "number" && init.delegation.remaining <= 0) {
                return { content: [{ type: "text" as const, text: "本轮委派次数已达上限，请直接基于已有信息汇总并说明缺口。" }], details: { limit_reached: true } };
              }
              return park("delegate", id, { tool_call_id: id, target, task });
            },
          }]
        : [];
      sdk = await createDataAgentSession(init, model, streamFn,
        [...baseTools, ...interactionTools, ...delegationTools] as ToolDefinition[], mcp);
      await sdk.session.bindExtensions({});
      const agent = sdk.session.agent;
      const { beforeToolCall, afterToolCall } = agent;
      agent.afterToolCall = async (context, signal) => {
          const patch = await afterToolCall?.(context, signal);
          if (patch) context = { ...context, result: { ...context.result, ...patch } };
          const details = context.result?.details as { segment_failed?: boolean; error?: string } | undefined;
          if (details?.segment_failed) segmentError = details.error || "Sandbox command failed";

          const foldThreshold = init.governance_settings?.max_inline_result_bytes ?? DEFAULT_FOLD_THRESHOLD_BYTES;
          const toolResult = context.result;
          const mcpWrite = mcp.tools.get(context.toolCall.name)?.write;
          if (mcpWrite && (patch?.isError ?? context.isError)) segmentError = "MCP_WRITE_FAILED: check the external operation state before retrying";
          if ((toolResult?.details as { storage_path?: string })?.storage_path) return patch;
          if (!toolResult || !Array.isArray(toolResult.content)) {
            return patch;
          }

          // Measure and persist every text block, not just the first. A small
          // leading block used to hide large ones from the threshold, and when
          // the first block did trigger folding the remaining blocks were
          // dropped with the replaced content array and never stored.
          const textBlocks = toolResult.content.filter(
            (block): block is { type: "text"; text: string } => block?.type === "text"
          );
          const nonTextBlockCount = toolResult.content.length - textBlocks.length;
          const rawText = textBlocks.map((block) => String(block.text ?? "")).join("\n");
          if (!shouldFold(rawText, foldThreshold)) {
            return patch;
          }

          // Register the UI's copy before folding anything. The two used to be
          // the same object, so shrinking the model's context also erased the
          // chart from history. Now the transcript keeps the full result and
          // only the model sees the digest — which is also why structured
          // outputs no longer need a fold exemption paid for in tokens.
          const toolCallId = String(context.toolCall?.id ?? "");
          const uiBytes = Buffer.byteLength(rawText, "utf8");
          // Unwrap here rather than storing the raw wrapper, so a registered
          // copy and the normalizer's own fallback produce the same shape. It
          // also keeps the tool's own details: registering content alone
          // silently dropped them for exactly the large results this registry
          // exists to protect, and the fold provenance below then looked like
          // the whole story.
          const unwrapped = unwrapToolResult(toolResult);
          // Sandbox output exactly at the fold threshold may already have a
          // clean stdout copy. Keep it when adding fold provenance below.
          const uiOutput = uiResults.take(toolCallId)?.output ??
            (uiBytes <= STRUCTURED_OUTPUT_MAX_BYTES
              // Copy the array: sharing it would let the fold below mutate what
              // the UI is about to persist.
              ? toolResult.content.map((block) => ({ ...block }))
              : null);
          if (uiOutput) {
            uiResults.set(toolCallId, { output: uiOutput, meta: unwrapped.output_meta });
          } else {
            // Past the persistence ceiling the transcript keeps the digest too.
            // Saying so beats handing the renderer a digest silently, which
            // draws a broken chart with no sign anything was dropped.
            logDiagnostic(
              `STRUCTURED_OUTPUT_TOO_LARGE: ${uiBytes}B exceeds ${STRUCTURED_OUTPUT_MAX_BYTES}B; ` +
                `UI copy will hold the digest`,
              { level: "WARN" }
            );
          }

          try {
            const toolName = String(context.toolCall?.name ?? "tool");
            const saveOutcome = await saveResult(init.results_dir!, rawText);
            const digest = extractDigest(rawText, {
              resultRef: saveOutcome.result_ref,
              toolName,
            });
            let compactText = `Saved output: ${saveOutcome.relative_path} (${saveOutcome.format}, ${saveOutcome.byte_size} bytes).\n` + formatDigestText(digest, saveOutcome.relative_path);
            // Last-resort guard: folding must never make the context larger.
            // Cell capping handles the common case, but a very wide schema or
            // many columns can still out-grow the original.
            if (Buffer.byteLength(compactText, "utf8") >= Buffer.byteLength(rawText, "utf8")) {
              const minimal: Record<string, unknown> = { ...digest };
              delete minimal.preview_head;
              delete minimal.preview_tail;
              compactText = JSON.stringify(minimal, null, 2);
            }

            // Non-text blocks (images and the like) are not folded and not
            // stored, so keep them inline rather than losing them.
            const preservedBlocks = toolResult.content.filter(
              (block: { type?: string }) => block && block.type !== "text"
            );

            // One merge, one shape. The registry built provenance after
            // unwrapping and the returned details before it, so the same
            // source_result_ref sat at the top of output_meta for a small
            // result and inside engine_details for a large one. Where a field
            // lives must not depend on how big the result was.
            //
            // Merging rather than replacing also matters past the persistence
            // ceiling: nothing is registered there, so this is the only copy
            // the transcript gets.
            const foldedDetails = withFoldProvenance(toolResult.details, {
              result_ref: saveOutcome.result_ref,
              storage_path: saveOutcome.relative_path,
              // Both sizes describe the original raw JSON/text, never the preview.
              original_bytes: uiBytes,
              stored_bytes: saveOutcome.byte_size,
              folded_text_blocks: textBlocks.length,
              preserved_blocks: nonTextBlockCount,
            });

            // Record on the UI copy that the model saw a digest, and where the
            // full result lives. The transcript still holds the whole payload;
            // this is provenance, not a substitute for it.
            if (uiOutput) {
              uiResults.set(toolCallId, {
                output: uiOutput,
                meta: unwrapToolResult({ content: uiOutput, details: foldedDetails }).output_meta,
              });
            }

            return {
              content: [{ type: "text" as const, text: compactText }, ...preservedBlocks],
              details: foldedDetails,
              // Folding shrinks the text; it must not turn a failed call into a success.
              ...(toolResult.isError ? { isError: true } : {}),
            };
          } catch (err) {
            segmentError = `RESULT_STORAGE_FAILED: ${String(err)}`;
            logDiagnostic(segmentError, { level: "ERROR" });
            return { content: [{ type: "text" as const, text: segmentError }],
              details: { error: segmentError, segment_failed: true }, isError: true };
          }
        };
      agent.beforeToolCall = async (context, signal) => {
          const decision = await beforeToolCall?.(context, signal);
          if (decision?.block) return decision;
          if (parked) {
            normalizer.markNotExecuted(String(context.toolCall?.id ?? ""));
            const reason = parked.kind === "delegate"
              ? "Not executed: waiting for specialist delegation"
              : "Not executed: waiting for user";
            return { block: true, reason };
          }
          if (segmentError) return { block: true, reason: segmentError };
          toolCalls += 1;
          if (toolCalls > init.limits.max_tool_calls) {
            limitDenial = `已达到本次任务工具调用上限 ${init.limits.max_tool_calls}`;
            // Close the started tool block, as the plan-mode denial below does.
            emit(sm.createEvent("tool.denied", { turn_id: normalizer.turnId,
              tool_call_id: String(context.toolCall?.id ?? ""),
              tool_name: String(context.toolCall?.name ?? ""), reason: limitDenial }));
            return { block: true, reason: limitDenial, terminate: true };
          }
          // Second line of defence. The tools enforce the boundary themselves,
          // but a tool added later must not be able to skip it by forgetting.
          const toolCallId = String(context.toolCall?.id ?? "");
          const toolName = String(context.toolCall?.name ?? "");
          const mcpTool = mcp.tools.get(toolName);
          const hints = mcpTool?.hints;
          const destructive = hints?.destructiveHint === true;
          const write = mcpTool?.write;
          const mode = planApproved ? "acceptEdits" : init.permission_mode ?? "default";
          const mcpToolName = mcpTool?.raw;
          const toolKey = mcpTool?.fingerprint && mcpToolName ? `${mcpTool.fingerprint}:${mcpToolName}` : "";
          const sessionApproved = !destructive && Boolean(toolKey && approvedTools.has(toolKey));
          const needsApproval = write && !sessionApproved && mode !== "bypassPermissions" && (mode !== "acceptEdits" || destructive);
          const reason =
            planMode && !planApproved && (write || ["write", "edit"].includes(toolName))
              ? `计划模式：批准计划前不能调用 ${toolName}。先调用 ExitPlanMode 提交计划，批准后再执行。`
              : !interactive && needsApproval
                ? `${toolName} 需要用户确认，当前入口无法确认，未执行。`
                : null;
          if (reason) {
            emit(
              sm.createEvent("tool.denied", {
                turn_id: normalizer.turnId,
                // The reducer locates the tool block by this id; without it a
                // denied call renders as a call that never finished.
                tool_call_id: toolCallId,
                tool_name: toolName,
                reason,
              })
            );
            return { block: true, reason };
          }
          if (needsApproval) {
            normalizer.markAwaitingApproval(toolCallId);
            park("permission", toolCallId, {
              tool_call_id: toolCallId,
              tool_name: toolName,
              mcp_tool_name: mcpToolName,
              arguments: context.args, annotations: hints, plan_approved: planApproved,
              ...(toolTitles.get(toolName) ? { tool_title: toolTitles.get(toolName) } : {}),
              server_name: mcpTool?.server,
              server_identity: mcpTool?.fingerprint,
            });
            return { block: true, reason: "Not executed: waiting for approval" };
          }
          return undefined;
        };
        // Error and aborted responses are hard exits already; only a normal
        // response may end the run early at the turn ceiling.
      agent.finishTurn = async (turn) => {
          if (parked || segmentError || limitDenial) return { action: "end" };
          if (turn.message.stopReason === "error" || turn.message.stopReason === "aborted") {
            return undefined;
          }
          if (init.limits.max_turns <= 0) {
            return undefined;
          }
          if (!(sm.lastSequence > 0 && turnCount >= init.limits.max_turns)) return undefined;
          // Cut off while it still wanted tools: the task is unfinished, so the
          // run fails like the tool-call ceiling instead of reading as done.
          if (turn.message.stopReason === "toolUse") {
            limitDenial = `已达到本次任务轮数上限 ${init.limits.max_turns}，任务未完成`;
          }
          return { action: "end" };
        };

      this.agent = agent;
      this.session = sdk.session;
      let modelRetries = 0;
      let compacting = false;
      sdk.session.subscribe((event) => {
        if (event.type === "compaction_start") {
          if (event.reason === "threshold" || event.reason === "overflow") {
            compacting = true;
            emit(sm.createEvent("context.compaction_started", { reason: event.reason }));
          }
          return;
        }
        if (event.type === "compaction_end") {
          const ok = Boolean(event.result) && !event.aborted && !event.errorMessage;
          if (!ok) {
            logDiagnostic(
              `context compaction failed (${event.reason}): ${event.errorMessage ?? (event.aborted ? "aborted" : "no result")}`,
              { level: "WARN" }
            );
          }
          if (!compacting) {
            if (ok) logDiagnostic(`unmatched compaction_end (${event.reason})`, { level: "WARN" });
            return;
          }
          compacting = false;
          emit(sm.createEvent("context.compaction_completed", { reason: event.reason, ok }));
          return;
        }
        if (event.type === "auto_retry_end" && event.success) modelRetries = 0;
        if (event.type !== "auto_retry_start") return;
        modelRetries = event.attempt;
        // The failed call's turn is replaced, not spent: it must not count
        // toward max_turns, or retries alone could end the task.
        turnCount = Math.max(0, turnCount - 1);
        logDiagnostic(`model retry ${event.attempt}/${event.maxAttempts} in ${event.delayMs}ms: ${event.errorMessage}`, { level: "WARN" });
        // The failed attempt's turn is replaced by the retry; readers drop its
        // partial text so the reply does not appear twice.
        const discardTurnId = normalizer.discardableTurnId;
        emit(sm.createEvent("run.retrying", { attempt: event.attempt, max_attempts: event.maxAttempts,
          delay_ms: event.delayMs, error_message: event.errorMessage,
          ...(discardTurnId ? { discard_turn_id: discardTurnId } : {}) }));
      });

      agent.subscribe((piEvent: PiAgentEvent) => {
        if (piEvent.type === "turn_start") {
          turnCount += 1;
        } else if (piEvent.type === "tool_execution_start") {
          if (activeToolTimer) clearInterval(activeToolTimer);
          const toolCallId = piEvent.toolCallId;
          const toolName = piEvent.toolName;
          activeToolTimer = setInterval(() => {
            // A protocol frame, not an event: this exists to keep the control
            // plane's idle timer alive during a slow tool, and nothing renders
            // it. Emitting an event instead filled the record table with rows
            // no consumer read.
            heartbeat({ tool_call_id: toolCallId, tool_name: toolName });
          }, 15_000);
        } else if (piEvent.type === "tool_execution_end") {
          if (activeToolTimer) {
            clearInterval(activeToolTimer);
            activeToolTimer = null;
          }
        }
        for (const event of normalizer.normalize(piEvent)) {
          emit(event);
        }
      });

      let prompt = init.prompt ?? init.messages.at(-1)?.content ?? "";
      if (init.resume_operation) {
        const operation = init.resume_operation;
        let result = operation.operation_result;
        if (operation.operation_status !== "done") {
          if (!onOperationResult) throw new Error("Operation result persistence unavailable");
          const tool = await mcp.approved(sdk.session, operation.payload);
          // Already counted when the call parked for approval in the previous segment.
          const turn_id = normalizer.turnId;
          const toolCallId = String(operation.payload.tool_call_id || operation.request_id);
          emit(normalizer.toolStarted(toolCallId, tool.name, redact(operation.payload.arguments ?? {})));
          try {
            const signal = this.cancellation.signal;
            const args = tool.prepareArguments?.(operation.payload.arguments) ?? operation.payload.arguments;
            result = await tool.execute(toolCallId, args, signal, undefined,
              sdk.session.extensionRunner.createToolContext(toolCallId, signal));
          } catch (error) {
            // A server error is a known outcome; a lost transport is not.
            if (!(error instanceof McpToolError)) throw error;
            result = { content: [{ type: "text", text: error.message }], isError: true };
          }
          const resultText = JSON.stringify(result);
          if (Buffer.byteLength(resultText) > STRUCTURED_OUTPUT_MAX_BYTES) {
            const stored = await saveResult(init.results_dir!, resultText);
            result = { content: [{ type: "text", text: `Approved operation result saved: ${stored.relative_path} (${stored.byte_size} bytes).` }],
              details: { storage_path: stored.relative_path, byte_count: stored.byte_size, preview_truncated: true },
              isError: Boolean((result as any)?.isError) };
          }
          await onOperationResult(operation.request_id, result);
          emit(sm.createEvent("tool.completed", { turn_id, tool_call_id: toolCallId,
            tool_name: tool.name, output: (result as any)?.content, is_error: Boolean((result as any)?.isError) }));
        }
        const raw = JSON.stringify(result);
        if (shouldFold(raw, init.governance_settings?.max_inline_result_bytes ?? DEFAULT_FOLD_THRESHOLD_BYTES)) {
          const file = await saveResult(init.results_dir!, raw);
          prompt += `\nApproved operation result: ${file.relative_path} (${file.byte_size} bytes). Read the saved JSON as needed.`;
        } else prompt += "\nApproved operation actual result: " + raw;
      }
      if (this.cancelled) throw new Error("cancelled");
      promptStartLeaf = sdk.manager.getLeafId();
      await sdk.session.prompt(prompt, { expandPromptTemplates: false });
      checkpoint = readCheckpoint(sdk.manager);
      // Cancel wins over a card raised in the same segment: the user stopped the task.
      if (this.cancelled || agent.signal?.aborted) {
        emit(sm.createEvent("run.cancelled", { reason: "cancelled by control plane" }));
        return { terminal_status: "cancelled", last_sequence: sm.lastSequence, tool_calls: toolCalls, turns: turnCount,
          checkpoint: checkpoint?.leaf_id !== promptStartLeaf ? checkpoint : undefined };
      }
      if (!checkpoint) throw new Error("SESSION_SNAPSHOT_TOO_LARGE");
      const sessionState = { checkpoint, tool_calls: toolCalls, turns: turnCount };
      if (parked) return { terminal_status: "parked", last_sequence: sm.lastSequence,
        ...sessionState, interaction: parked };
      if (segmentError) throw new Error(segmentError);
      if (limitDenial) {
        emit(sm.createEvent("run.failed", { error_code: "PI_LIMIT_EXCEEDED", message: limitDenial }));
        return { terminal_status: "failed", last_sequence: sm.lastSequence, ...sessionState, error: limitDenial };
      }

      // agent.prompt() resolves rather than rejects when the model stream
      // fails: the failure is recorded on the agent state as errorMessage.
      // Reporting success here would persist a successful-looking turn that
      // carries no answer, so the state has to be consulted explicitly.
      const modelError = agent.state.errorMessage;
      if (modelError) {
        // The provider's text is for the administrator; the user gets a sentence.
        logDiagnostic(`model error after ${modelRetries} retries: ${modelError}`, { level: "ERROR" });
        const message = modelRetries > 0
          ? `模型服务暂时不可用，已自动重试 ${modelRetries} 次仍未成功，请稍后重试；持续出现请联系管理员`
          : "模型服务返回错误，请联系管理员";
        emit(sm.createEvent("run.failed", { error_code: "PI_MODEL_ERROR", message, detail: modelError }));
        return { terminal_status: "failed", last_sequence: sm.lastSequence, ...sessionState, error: message };
      }

      // A reply cut off at the output ceiling ends the loop like a finished
      // one: no tool call follows, so a model that spent the budget thinking
      // looked like a successful run that produced nothing.
      const last = agent.state.messages[agent.state.messages.length - 1] as { role?: string; stopReason?: string } | undefined;
      if (last?.role === "assistant" && last.stopReason === "length") {
        const message = `模型单次回复达到输出上限 ${model.maxTokens} tokens，回复被截断；请在模型配置中调大“最大输出 tokens”`;
        emit(sm.createEvent("run.failed", { error_code: "PI_OUTPUT_TRUNCATED", message }));
        return { terminal_status: "failed", last_sequence: sm.lastSequence, ...sessionState, error: message };
      }

      emit(sm.createEvent("run.completed", { terminal_status: "success" }));
      return { terminal_status: "success", last_sequence: sm.lastSequence, ...sessionState };
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      const stack = err instanceof Error ? err.stack : message;
      logDiagnostic(`run failed: ${stack}`, { level: "ERROR" });
      // A setup/operation failure before the prompt must not replace the previous checkpoint.
      if (sdk && promptStartLeaf !== undefined && sdk.manager.getLeafId() !== promptStartLeaf &&
          message !== "SESSION_SNAPSHOT_TOO_LARGE") {
        checkpoint ??= readCheckpoint(sdk.manager);
      }
      const sessionState = { checkpoint, tool_calls: toolCalls, turns: turnCount };
      // Cancel surfaces as an abort rejection from the agent loop; it is a
      // cancellation, not a failure, and must not be reported as an error.
      if (this.cancelled) {
        emit(sm.createEvent("run.cancelled", { reason: "cancelled by control plane" }));
        return { terminal_status: "cancelled", last_sequence: sm.lastSequence, ...sessionState };
      }
      // The raw text often starts with an internal code; it becomes error_code,
      // users get a sentence, and the original goes to detail and the logs above.
      const errorCode = LEADING_ERROR_CODE.exec(message)?.[1] ?? "PI_EXECUTION_ERROR";
      emit(sm.createEvent("run.failed", { error_code: errorCode,
        message: USER_ERROR_MESSAGES[errorCode] ?? "后台服务异常，请联系管理员", detail: message }));
      return { terminal_status: "failed", last_sequence: sm.lastSequence, ...sessionState, error: message };
    } finally {
      if (activeToolTimer) {
        clearInterval(activeToolTimer);
        activeToolTimer = null;
      }
      this.agent = null;
      this.session = null;
      try { await sdk?.session.extensionRunner.emit({ type: "session_shutdown", reason: "quit" }); }
      finally {
        sdk?.session.dispose();
        await sandbox?.disconnect();
      }
      // Whatever was never consumed goes now, on every exit path — a run that
      // failed or was cancelled mid-tool would otherwise leave results behind.
      if (uiResults.unconsumed > 0) {
        // Registered but never claimed: the afterToolCall/tool_execution_end
        // pairing is broken, which is the one asymmetry worth logging.
        logDiagnostic(`ui result registry: ${uiResults.unconsumed} unconsumed copy/copies`);
      }
      uiResults.clear();
    }
  }
}
