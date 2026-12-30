import { spawn } from "node:child_process";
import { logDiagnostic } from "../protocol/channel.js";
import type { SandboxConfig } from "../protocol/frames.js";
import { dockerContainerName, type ExecuteOptions, type OutputHandler, type SandboxLeaseClient, type SandboxManager } from "./sandbox-manager.js";

const CONTAINER_NAME_RE = /^oda-sandbox-[0-9a-f]{24}$/;

/** Per-topic reusable Docker container. Disconnects at segment end without removing it. */
export class DockerSandboxManager implements SandboxManager {
  readonly provider = "docker";
  private activeSandboxId?: string;
  private readyPromise?: Promise<string>;
  private disconnected = false;

  constructor(private readonly config: SandboxConfig, private readonly leaseClient: SandboxLeaseClient) {
    if (!Number.isInteger(config.uid) || !Number.isInteger(config.gid) || config.uid <= 0 || config.gid <= 0) {
      throw new Error("Invalid sandbox UID/GID");
    }
    if (!/^\d+[bkmg]?$/i.test(config.memory) || !/^\d+(\.\d+)?$/.test(config.cpus) ||
      !Number.isInteger(config.pidsLimit) || config.pidsLimit <= 0) {
      throw new Error("Invalid sandbox resource limits");
    }
    if (config.networkEnabled !== undefined && typeof config.networkEnabled !== "boolean") {
      throw new Error("Invalid sandbox networkEnabled: expected a boolean");
    }
    if (config.networkMode !== undefined && config.networkMode !== "bridge" && config.networkMode !== "host") {
      throw new Error("Invalid sandbox networkMode: expected 'bridge' or 'host'");
    }
    // --mount uses commas as delimiters; never allow a source to inject options.
    for (const source of [config.workspaceSource, config.resultsSource, config.skillsSource]) {
      if (typeof source !== "string" || !source.startsWith("/") || /[,\n\r\0]/.test(source)) {
        throw new Error("Invalid sandbox mount source");
      }
    }
    for (const key of Object.keys(config.env ?? {})) {
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) throw new Error("Invalid sandbox environment key");
    }
  }

  get sandboxId(): string | undefined { return this.activeSandboxId; }

  protected command(args: string[], onData: OutputHandler = () => {}, timeoutMs = 30_000, input?: string): Promise<number> {
    return new Promise((resolve, reject) => {
      const child = spawn(this.config.cli, args, { stdio: ["pipe", "pipe", "pipe"] });
      child.stdin.on("error", () => {});
      child.stdin.end(input);
      const timer = timeoutMs > 0 ? setTimeout(() => { child.kill("SIGKILL"); reject(new Error("Container CLI timed out")); }, timeoutMs) : undefined;
      const consume = (stream: typeof child.stdout, source: "stdout" | "stderr") => {
        stream.on("data", (data: Buffer) => {
          stream.pause();
          Promise.resolve(onData(data, source)).then(() => stream.resume(), error => { child.kill("SIGKILL"); reject(error); });
        });
      };
      consume(child.stdout, "stdout");
      consume(child.stderr, "stderr");
      child.once("error", error => { clearTimeout(timer); reject(error); });
      child.once("close", code => { clearTimeout(timer); resolve(code ?? 1); });
    });
  }

  private async inspectState(name: string): Promise<"running" | "stopped" | "absent"> {
    let out = "";
    let err = "";
    const code = await this.command(["inspect", "--format", "{{.State.Running}}", name], (b, s) => {
      if (s === "stdout") out += b.toString();
      else err = (err + b.toString()).slice(-2048);
    }, 15_000);
    if (code === 0) return out.trim() === "true" ? "running" : "stopped";
    if (/no such (object|container)/i.test(err)) return "absent";
    throw new Error(`SANDBOX_UNAVAILABLE: docker inspect failed: ${err.trim() || `exit ${code}`}`);
  }

  private async createContainer(creationId: string): Promise<string> {
    const name = dockerContainerName(creationId);
    if (!CONTAINER_NAME_RE.test(name)) throw new Error("Invalid sandbox containerName");
    const state = await this.inspectState(name);
    if (state === "running") return name;
    if (state === "stopped") await this.command(["rm", "-f", name], () => {}, 15_000);
    const c = this.config;
    const mode = c.networkMode === "host" ? "host" : "bridge";
    const network = c.networkEnabled === true ? mode : "none";
    logDiagnostic(`sandbox start name=${name} network=${network} networkEnabled=${String(c.networkEnabled)} networkMode=${c.networkMode ?? "bridge"}`, { source: "sandbox" });
    const args = ["run", "-d", "--rm", "--pull=never", "--name", name,
      "--label", "oda.managed=true", "--label", `oda.creation_id=${creationId}`,
      `--network=${network}`, "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
      `--memory=${c.memory}`, `--memory-swap=${c.memory}`, `--cpus=${c.cpus}`, `--pids-limit=${c.pidsLimit}`,
      "--user", `${c.uid}:${c.gid}`,
      "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m,mode=1777", "--workdir", "/mnt/workspace",
      "--mount", `type=bind,src=${c.workspaceSource},dst=/mnt/workspace`,
      "--mount", `type=bind,src=${c.resultsSource},dst=/mnt/results,readonly`,
      "--mount", `type=bind,src=${c.skillsSource},dst=/opt/skills,readonly`,
      c.image, "sleep", "infinity"];
    let error = "";
    try {
      const code = await this.command(args, data => { error = (error + data.toString()).slice(-4096); });
      if (code !== 0) throw new Error(error.trim() || `exit ${code}`);
    } catch (cause) {
      throw new Error("SANDBOX_UNAVAILABLE: " + String(cause));
    }
    return name;
  }

  private async ensureReady(signal?: AbortSignal): Promise<string> {
    if (this.disconnected) throw new Error("SANDBOX_DISCONNECTED");
    if (this.activeSandboxId) return this.activeSandboxId;
    if (!this.readyPromise) {
      this.readyPromise = (async () => {
        let grant = await this.leaseClient.requestLease({
          capability: "terminal", action: "acquire", knownSandboxId: this.config.knownSandboxId ?? null, signal,
        });
        if (grant.action === "reconnect" && grant.sandboxId) {
          if (!CONTAINER_NAME_RE.test(grant.sandboxId)) throw new Error("Invalid sandbox containerName");
          const state = await this.inspectState(grant.sandboxId);
          if (state === "running") {
            this.activeSandboxId = grant.sandboxId;
            return grant.sandboxId;
          }
          if (state === "stopped") await this.command(["rm", "-f", grant.sandboxId], () => {}, 15_000);
          grant = await this.leaseClient.requestLease({
            capability: "terminal", action: "recreate", knownSandboxId: grant.sandboxId, signal,
          });
          if (grant.action === "reconnect" && grant.sandboxId) {
            if (await this.inspectState(grant.sandboxId) !== "running") {
              throw new Error(`SANDBOX_UNAVAILABLE: container ${grant.sandboxId} is not running`);
            }
            this.activeSandboxId = grant.sandboxId;
            return grant.sandboxId;
          }
        }
        const name = await this.createContainer(grant.creationId);
        await this.leaseClient.confirmSandbox({ capability: "terminal", creationId: grant.creationId, sandboxId: name, signal });
        this.activeSandboxId = name;
        return name;
      })().catch(error => {
        this.readyPromise = undefined;
        throw error;
      });
    }
    const id = await this.readyPromise;
    if (this.disconnected) throw new Error("SANDBOX_DISCONNECTED");
    return id;
  }

  async execute(argv: string[], options: ExecuteOptions): Promise<number> {
    if (!Number.isFinite(options.timeoutMs) || options.timeoutMs <= 0) throw new Error("Invalid command timeout");
    if (options.signal?.aborted) throw new Error("SANDBOX_CANCELLED");
    let timer: NodeJS.Timeout | undefined;
    let reason: string | undefined;
    let rejectStopped: (error: Error) => void = () => {};
    const stopped = new Promise<never>((_, reject) => { rejectStopped = reject; });
    const stop = (message: string) => {
      if (reason) return;
      reason = message;
      rejectStopped(new Error(message));
    };
    const cancel = () => stop("SANDBOX_CANCELLED");
    options.signal?.addEventListener("abort", cancel, { once: true });
    const run = async () => {
      let name: string;
      try { name = await this.ensureReady(options.signal); }
      catch (error) { if (reason) return stopped; throw error; }
      if (reason) return stopped;
      timer = setTimeout(() => stop("SANDBOX_COMMAND_TIMEOUT"), options.timeoutMs);
      const envArgs: string[] = [];
      for (const [key, value] of Object.entries(this.config.env ?? {})) envArgs.push("-e", `${key}=${value}`);
      const code = await this.command(
        ["exec", ...(options.input === undefined ? [] : ["-i"]), ...envArgs, "--workdir", "/mnt/workspace", name, ...argv],
        options.onData, 0, options.input,
      );
      if (reason) return stopped;
      return code;
    };
    try { return await Promise.race([run(), stopped]); }
    finally {
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", cancel);
    }
  }

  async disconnect(): Promise<void> {
    this.disconnected = true;
  }
}
