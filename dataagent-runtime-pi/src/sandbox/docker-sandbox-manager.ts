import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { randomUUID } from "node:crypto";
import { logDiagnostic } from "../protocol/channel.js";
import type { SandboxConfig } from "../protocol/frames.js";
import { dockerContainerName, type ExecuteOptions, type OutputHandler, type SandboxLeaseClient, type SandboxManager } from "./sandbox-manager.js";

const CONTAINER_NAME_RE = /^oda-sandbox-[0-9a-f]{24}$/;
const PGID_PREFIX = "__ODA_PGID__:";
const SETSID_BOOTSTRAP = 'printf "__ODA_PGID__:%s:%s\\n" "$ODA_OP_ID" "$$"; exec "$@"';

const STOP_PGROUP_SCRIPT = String.raw`
import os, pathlib, signal, sys, time
key, val = sys.argv[1], sys.argv[2]
expected = int(sys.argv[3]) if len(sys.argv) > 3 else 0
needle = f"{key}={val}".encode()
me = os.getpid()
def scan():
    pids, pgids = set(), set()
    for e in pathlib.Path("/proc").iterdir():
        if not e.name.isdigit(): continue
        pid = int(e.name)
        if pid <= 1 or pid == me: continue
        try:
            rest = (e / "stat").read_text().rsplit(")", 1)[1].split()
            if rest[0] == "Z": continue
            pgid = int(rest[2])
            env = (e / "environ").read_bytes().split(b"\0")
        except OSError: continue
        if needle in env:
            pids.add(pid)
            if pgid > 1: pgids.add(pgid)
    if expected > 1 and expected in pgids:
        for e in pathlib.Path("/proc").iterdir():
            if not e.name.isdigit(): continue
            pid = int(e.name)
            if pid <= 1 or pid == me: continue
            try:
                rest = (e / "stat").read_text().rsplit(")", 1)[1].split()
                if rest[0] != "Z" and int(rest[2]) == expected: pids.add(pid)
            except OSError: continue
    return pids, pgids
pids, pgids = scan()
if not pids: print("STOPPED"); sys.exit(0)
for sig in (signal.SIGTERM, signal.SIGKILL):
    for pg in pgids:
        try: os.killpg(pg, sig)
        except OSError: pass
    for pid in pids:
        try: os.kill(pid, sig)
        except OSError: pass
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        pids, pgids = scan()
        if not pids: print("STOPPED"); sys.exit(0)
        time.sleep(0.05)
print("ALIVE:" + ",".join(map(str, sorted(pids))), file=sys.stderr)
sys.exit(2)
`;

interface ActiveOp {
  opId: string;
  containerName: string;
  pgid?: number;
  pgidReady: Promise<number | undefined>;
  child?: ChildProcessWithoutNullStreams;
  stopPromise?: Promise<void>;
}

/** Per-topic reusable Docker container with setsid process-group stop and segment-end disconnect. */
export class DockerSandboxManager implements SandboxManager {
  readonly provider = "docker";
  private activeSandboxId?: string;
  private readyPromise?: Promise<string>;
  private disconnected = false;
  private readonly activeOps = new Set<ActiveOp>();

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

  protected command(
    args: string[], onData: OutputHandler = () => {}, timeoutMs = 30_000, input?: string,
    onSpawn?: (child: ChildProcessWithoutNullStreams) => void,
  ): Promise<number> {
    return new Promise((resolve, reject) => {
      const child = spawn(this.config.cli, args, { stdio: ["pipe", "pipe", "pipe"] });
      onSpawn?.(child);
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

  async stopProcessGroup(containerName: string, opId: string, pgid = 0): Promise<void> {
    let err = "";
    const code = await this.command(
      ["exec", containerName, "python", "-c", STOP_PGROUP_SCRIPT, "ODA_OP_ID", opId, String(pgid)],
      (b, s) => { if (s === "stderr") err = (err + b.toString()).slice(-1024); },
      10_000,
    );
    if (code !== 0 && !/no such (object|container)|is not running/i.test(err)) {
      throw new Error(`SANDBOX_STOP_UNVERIFIED: ${err.trim() || `exit ${code}`}`);
    }
  }

  private async stopOp(op: ActiveOp): Promise<void> {
    op.stopPromise ??= (async () => {
      const pgid = await Promise.race([
        op.pgidReady,
        new Promise<undefined>(resolve => setTimeout(() => resolve(undefined), 1000)),
      ]);
      try {
        await this.stopProcessGroup(op.containerName, op.opId, pgid ?? op.pgid ?? 0);
      } finally {
        try { op.child?.kill("SIGKILL"); } catch { /* ignore */ }
      }
    })();
    return op.stopPromise;
  }

  async execute(argv: string[], options: ExecuteOptions): Promise<number> {
    if (!Number.isFinite(options.timeoutMs) || options.timeoutMs <= 0) throw new Error("Invalid command timeout");
    if (options.signal?.aborted) throw new Error("SANDBOX_CANCELLED");
    let timer: NodeJS.Timeout | undefined;
    let reason: string | undefined;
    let activeOp: ActiveOp | undefined;
    let rejectStopped: (error: Error) => void = () => {};
    const stopped = new Promise<never>((_, reject) => { rejectStopped = reject; });
    const stop = (message: string) => {
      if (reason) return;
      reason = message;
      const cleanup = activeOp ? this.stopOp(activeOp) : Promise.resolve();
      void cleanup.then(() => rejectStopped(new Error(message)), err => rejectStopped(err instanceof Error ? err : new Error(message)));
    };
    const cancel = () => stop("SANDBOX_CANCELLED");
    options.signal?.addEventListener("abort", cancel, { once: true });

    const run = async () => {
      let name: string;
      try { name = await this.ensureReady(options.signal); }
      catch (error) { if (reason) return stopped; throw error; }
      if (reason || options.signal?.aborted) { stop("SANDBOX_CANCELLED"); return stopped; }

      const opId = randomUUID().replace(/-/g, "");
      let resolvePgid: (pgid: number | undefined) => void = () => {};
      const op: ActiveOp = {
        opId, containerName: name,
        pgidReady: new Promise(resolve => { resolvePgid = resolve; }),
      };
      activeOp = op;
      this.activeOps.add(op);
      timer = setTimeout(() => stop("SANDBOX_COMMAND_TIMEOUT"), options.timeoutMs);

      let headerParsed = false;
      let headerBuf = Buffer.alloc(0);
      const handleData: OutputHandler = async (chunk, source) => {
        if (source !== "stdout" || headerParsed) return options.onData(chunk, source);
        headerBuf = Buffer.concat([headerBuf, chunk]);
        const nl = headerBuf.indexOf(0x0a);
        if (nl < 0) {
          if (headerBuf.length > 128) {
            headerParsed = true;
            resolvePgid(undefined);
            const flush = headerBuf;
            headerBuf = Buffer.alloc(0);
            return options.onData(flush, "stdout");
          }
          return;
        }
        headerParsed = true;
        const line = headerBuf.subarray(0, nl).toString("utf8").replace(/\r$/, "");
        const rest = headerBuf.subarray(nl + 1);
        headerBuf = Buffer.alloc(0);
        if (line.startsWith(PGID_PREFIX)) {
          const parts = line.slice(PGID_PREFIX.length).split(":");
          const parsedPgid = Number(parts[1]);
          if (parts[0] === opId && Number.isInteger(parsedPgid) && parsedPgid > 1) {
            op.pgid = parsedPgid;
            resolvePgid(parsedPgid);
          } else {
            resolvePgid(undefined);
          }
          if (rest.length > 0) return options.onData(rest, "stdout");
          return;
        }
        resolvePgid(undefined);
        return options.onData(Buffer.concat([Buffer.from(line + "\n", "utf8"), rest]), "stdout");
      };

      const envArgs: string[] = ["-e", `ODA_RUN_ID=${this.config.runId}`, "-e", `ODA_OP_ID=${opId}`];
      for (const [key, value] of Object.entries(this.config.env ?? {})) envArgs.push("-e", `${key}=${value}`);
      try {
        const code = await this.command(
          ["exec", ...(options.input === undefined ? [] : ["-i"]), ...envArgs, "--workdir", "/mnt/workspace", name,
            "setsid", "--wait", "bash", "-c", SETSID_BOOTSTRAP, "_", ...argv],
          handleData, 0, options.input, child => { op.child = child; },
        );
        if (!headerParsed) {
          headerParsed = true;
          resolvePgid(undefined);
          if (headerBuf.length > 0) await options.onData(headerBuf, "stdout");
        }
        if (reason) return stopped;
        return code;
      } finally {
        resolvePgid(op.pgid);
        this.activeOps.delete(op);
      }
    };
    try { return await Promise.race([run(), stopped]); }
    finally {
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", cancel);
    }
  }

  async disconnect(): Promise<void> {
    this.disconnected = true;
    await Promise.allSettled([...this.activeOps].map(op => this.stopOp(op)));
  }
}
