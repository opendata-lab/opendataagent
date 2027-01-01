import fs from "node:fs";
import path from "node:path";
import { randomUUID } from "node:crypto";
import { dockerContainerName, type SandboxLeaseClient, type SandboxLeaseGrant } from "../src/sandbox/sandbox-manager.js";

export function sandboxFixture(root: string) {
  const results = `${root}-results`;
  const skills = `${root}-skills`;
  fs.mkdirSync(results, { recursive: true });
  fs.mkdirSync(skills, { recursive: true });
  return {
    results_dir: results,
    sandbox: {
      provider: "docker" as const,
      runId: path.basename(root),
      knownSandboxId: null,
      image: process.env.DATAAGENT_SANDBOX_TEST_IMAGE || "oda-sandbox:pr1a",
      cli: "docker" as const,
      uid: process.getuid!(),
      gid: process.getgid!(),
      memory: "512m",
      cpus: "1",
      pidsLimit: 128,
      workspaceSource: fs.realpathSync(root),
      resultsSource: fs.realpathSync(results),
      skillsSource: fs.realpathSync(skills),
      hasSkills: false,
    },
  };
}

export function createMemoryLeaseClient(initial?: { creationId?: string; sandboxId?: string | null }): SandboxLeaseClient & {
  requests: Array<{ action: "acquire" | "recreate"; knownSandboxId?: string | null }>;
  confirms: Array<{ creationId: string; sandboxId: string }>;
  state: { creationId: string; sandboxId: string | null };
} {
  const state = { creationId: initial?.creationId ?? randomUUID().replace(/-/g, ""), sandboxId: initial?.sandboxId ?? null };
  const requests: Array<{ action: "acquire" | "recreate"; knownSandboxId?: string | null }> = [];
  const confirms: Array<{ creationId: string; sandboxId: string }> = [];
  return {
    requests,
    confirms,
    state,
    async requestLease({ action, knownSandboxId }): Promise<SandboxLeaseGrant> {
      requests.push({ action, knownSandboxId });
      if (action === "recreate" && (state.sandboxId === knownSandboxId || !state.sandboxId)) {
        state.creationId = randomUUID().replace(/-/g, "");
        state.sandboxId = null;
      }
      if (state.sandboxId) return { action: "reconnect", creationId: state.creationId, sandboxId: state.sandboxId };
      return { action: "create", creationId: state.creationId, sandboxId: null };
    },
    async confirmSandbox({ creationId, sandboxId }): Promise<void> {
      confirms.push({ creationId, sandboxId });
      if (creationId !== state.creationId) throw new Error("SANDBOX_LEASE_LOST: creation_id mismatch");
      state.sandboxId = sandboxId;
    },
  };
}

export { dockerContainerName };
