import { createHash } from "node:crypto";

export type OutputHandler = (data: Buffer, source: "stdout" | "stderr") => void | Promise<void>;

export interface ExecuteOptions {
  input?: string;
  signal?: AbortSignal;
  timeoutMs: number;
  onData: OutputHandler;
}

export interface SandboxLeaseGrant {
  action: "create" | "reconnect";
  creationId: string;
  sandboxId?: string | null;
}

export interface SandboxLeaseClient {
  requestLease(params: {
    capability: "terminal";
    action: "acquire" | "recreate";
    knownSandboxId?: string | null;
    signal?: AbortSignal;
  }): Promise<SandboxLeaseGrant>;
  confirmSandbox(params: {
    capability: "terminal";
    creationId: string;
    sandboxId: string;
    signal?: AbortSignal;
  }): Promise<void>;
}

export interface SandboxManager {
  readonly provider: string;
  readonly sandboxId: string | undefined;
  execute(argv: string[], options: ExecuteOptions): Promise<number>;
  disconnect(): Promise<void>;
}

export function dockerContainerName(creationId: string): string {
  return "oda-sandbox-" + createHash("sha256").update(creationId).digest("hex").slice(0, 24);
}
