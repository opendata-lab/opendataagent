/**
 * Cell entrypoint.
 *
 * The kernel is constructed *with* a real model factory. A Cell wired without
 * one throws on the first run and passes every test, because tests inject their
 * own stream function — so the wiring, not the kernel, is what this file exists
 * to get right.
 */

import { randomUUID } from "node:crypto";
import { CellChannel, logDiagnostic } from "./protocol/channel.js";
import { Cell } from "./kernel/cell.js";
import { resolveRuntimeModel } from "./providers/stream-fn-resolver.js";
import { PROTOCOL_VERSION, type CellInitPayload, type ProtocolFrame } from "./protocol/frames.js";
import type { SandboxLeaseClient, SandboxLeaseGrant } from "./sandbox/sandbox-manager.js";

function bootstrap(): void {
  const channel = new CellChannel(process.stdin, process.stdout);
  const cell = new Cell(resolveRuntimeModel);

  let running = false;
  const operationAcks = new Map<string, () => void>();
  const leaseWaiters = new Map<string, { resolve: (payload: Record<string, unknown>) => void; reject: (err: Error) => void }>();

  const requestControlFrame = (
    type: "sandbox.lease.request" | "sandbox.lease.confirm",
    payload: Record<string, unknown>,
    signal?: AbortSignal,
  ): Promise<Record<string, unknown>> => {
    if (signal?.aborted) return Promise.reject(new Error("SANDBOX_CANCELLED"));
    const requestId = randomUUID();
    return new Promise((resolve, reject) => {
      const onAbort = () => {
        leaseWaiters.delete(requestId);
        reject(new Error("SANDBOX_CANCELLED"));
      };
      signal?.addEventListener("abort", onAbort, { once: true });
      leaseWaiters.set(requestId, {
        resolve: (data) => { signal?.removeEventListener("abort", onAbort); resolve(data); },
        reject: (err) => { signal?.removeEventListener("abort", onAbort); reject(err); },
      });
      channel.send(type, { ...payload, request_id: requestId });
    });
  };

  const leaseClient: SandboxLeaseClient = {
    async requestLease({ capability, action, knownSandboxId, signal }): Promise<SandboxLeaseGrant> {
      const resp = await requestControlFrame("sandbox.lease.request", {
        capability, action, ...(knownSandboxId ? { known_sandbox_id: knownSandboxId } : {}),
      }, signal);
      if (!resp.ok) {
        const code = String(resp.error_code || "SANDBOX_LEASE_DENIED");
        throw new Error(`${code}: ${String(resp.error || "lease request rejected")}`);
      }
      return {
        action: resp.action === "reconnect" ? "reconnect" : "create",
        creationId: String(resp.creation_id || ""),
        sandboxId: resp.sandbox_id ? String(resp.sandbox_id) : null,
      };
    },
    async confirmSandbox({ capability, creationId, sandboxId, signal }): Promise<void> {
      const resp = await requestControlFrame("sandbox.lease.confirm", {
        capability, creation_id: creationId, sandbox_id: sandboxId,
      }, signal);
      if (!resp.ok) {
        const code = String(resp.error_code || "SANDBOX_LEASE_DENIED");
        throw new Error(`${code}: ${String(resp.error || "sandbox confirmation rejected")}`);
      }
    },
  };

  channel.onFrame(async (frame: ProtocolFrame) => {
    switch (frame.type) {
      case "cell.init": {
        if (running) {
          channel.send("protocol.error", { error: "cell already has an active run" });
          return;
        }
        running = true;
        const init = frame.payload as unknown as CellInitPayload;
        channel.send("cell.ready", { manifest: { runtime_kind: "pi_agent_core", protocol_version: PROTOCOL_VERSION } });
        let terminalEvent: Record<string, unknown> | undefined;
        try {
          const result = await cell.run(
            init,
            (event) => {
              if (["run.completed", "run.failed", "run.cancelled", "run.suspended"].includes(event.type)) terminalEvent = event as unknown as Record<string, unknown>;
              else channel.send("run.event", event as unknown as Record<string, unknown>);
            },
            (detail) => {
              channel.send("run.heartbeat", detail);
            },
            async (requestId, result) => {
              const committed = new Promise<void>(resolve => operationAcks.set(requestId, resolve));
              channel.send("operation.result", { request_id: requestId, result });
              await committed;
            },
            leaseClient,
          );
          if (result.checkpoint) channel.send("session.entries", { ...result.checkpoint, tool_calls: result.tool_calls, turns: result.turns } as unknown as Record<string, unknown>);
          if (terminalEvent) channel.send("run.event", terminalEvent);
          channel.send(result.terminal_status === "parked" ? "run.parked" : "run.settled",
            { ...result, checkpoint: undefined } as unknown as Record<string, unknown>);
        } finally {
          running = false;
          for (const waiter of leaseWaiters.values()) waiter.reject(new Error("SANDBOX_DISCONNECTED"));
          leaseWaiters.clear();
          channel.close();
          await channel.flush();
          process.exit(0);
        }
        return;
      }
      case "run.cancel": {
        logDiagnostic(`cancel requested: ${String((frame.payload as { reason?: string })?.reason ?? "")}`);
        cell.cancel();
        return;
      }
      case "cell.shutdown": {
        channel.close();
        await channel.flush();
        process.exit(0);
        return;
      }
      case "operation.saved": {
        const requestId = String((frame.payload as { request_id?: string }).request_id ?? "");
        operationAcks.get(requestId)?.();
        operationAcks.delete(requestId);
        return;
      }
      case "sandbox.lease.granted":
      case "sandbox.lease.confirmed": {
        const requestId = String((frame.payload as { request_id?: string }).request_id ?? "");
        const waiter = leaseWaiters.get(requestId);
        if (waiter) {
          leaseWaiters.delete(requestId);
          waiter.resolve(frame.payload);
        }
        return;
      }
      default: {
        channel.send("protocol.error", { error: `unknown frame type '${frame.type}'` });
      }
    }
  });

  channel.start();
  logDiagnostic("runtime cell listening on stdio");
}

bootstrap();
