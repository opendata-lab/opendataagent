import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import http from "node:http";
import { execFileSync } from "node:child_process";
import type { SandboxConfig } from "../src/protocol/frames.js";
import { DockerSandboxManager } from "../src/sandbox/docker-sandbox-manager.js";
import { createSandboxTools } from "../src/sandbox/sandbox-tools.js";
import { createMemoryLeaseClient, dockerContainerName } from "./runtime-fixture.js";

const image = process.env.DATAAGENT_SANDBOX_TEST_IMAGE;
const base: SandboxConfig = {
  provider: "docker", runId: "r", knownSandboxId: null, image: "img", cli: "docker",
  uid: 1000, gid: 1000, memory: "2g", cpus: "2", pidsLimit: 512,
  workspaceSource: "/w", resultsSource: "/r", skillsSource: "/s", hasSkills: false,
};

function rmContainer(id?: string | null) {
  if (!id) return;
  try { execFileSync("docker", ["rm", "-f", id], { stdio: "ignore" }); } catch { /* ignore */ }
}

function fixture(overrides?: Partial<SandboxConfig>, lease = createMemoryLeaseClient()) {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "oda-sandbox-test-")));
  const dirs = ["workspace", "results", "skills"].map(name => {
    const dir = path.join(root, name); fs.mkdirSync(dir); return dir;
  });
  fs.mkdirSync(path.join(dirs[2], "test-skill"), { recursive: true });
  fs.writeFileSync(path.join(dirs[2], "test-skill", "SKILL.md"), "# test skill\n");
  fs.writeFileSync(path.join(dirs[1], "result.json"), '{"rows":[1,2,3]}');
  const config: SandboxConfig = {
    provider: "docker", runId: path.basename(root), knownSandboxId: lease.state.sandboxId,
    image: image ?? "test-image", cli: "docker", uid: process.getuid!(), gid: process.getgid!(),
    memory: "512m", cpus: "1", pidsLimit: 128,
    workspaceSource: dirs[0], resultsSource: dirs[1], skillsSource: dirs[2], hasSkills: true,
    ...overrides,
  };
  return { root, dirs, config, lease, manager: new DockerSandboxManager(config, lease) };
}

test("sandbox chart output renders with stderr warnings still visible to the model", async () => {
  const { root, dirs, manager } = fixture();
  const originalPath = process.env.PATH;
  const chart = JSON.stringify({
    kind: "chart_spec", version: 1, chart_type: "bar", title: "Orders",
    x_field: "day", series: [{ name: "Orders", field: "orders", type: "bar" }],
    dataset: [{ day: "Monday", orders: 5 }],
  });
  const warning = "Warning: using default labels";
  fs.writeFileSync(
    path.join(root, "docker"),
    '#!/bin/sh\nif [ "$1" = inspect ]; then echo "Error: No such object" >&2; exit 1; fi\n' +
    'if [ "$1" = run ]; then exit 0; fi\n' +
    'if [ "$1" = exec ]; then\n  shift\n  while [ "$1" = "-i" ] || [ "$1" = "-e" ] || [ "$1" = "--workdir" ]; do\n' +
    '    if [ "$1" = "-i" ]; then shift; elif [ "$1" = "-e" ]; then export "$2"; shift 2; else shift 2; fi\n  done\n' +
    '  shift\n  if [ "$1" = "setsid" ] && [ "$2" = "--wait" ]; then shift 2; fi\n  exec "$@"\nfi\n',
    { mode: 0o755 },
  );
  process.env.PATH = `${root}${path.delimiter}${originalPath ?? ""}`;
  try {
    for (const inlineBytes of [1024, Buffer.byteLength(chart + warning + "\n")]) {
      const rendered: string[] = [];
      const [bash] = createSandboxTools(manager, {
        resultsDir: dirs[1], timeoutMs: 1000, inlineBytes,
        allowedTools: new Set(["bash"]),
        onUiResult: (_id, result) => { rendered.push(result.content[0].text); },
      });
      const result = await bash.execute("chart", {
        command: `printf '%s\\n' '${chart}'; printf '%s\\n' '${warning}' >&2`,
      }, undefined, undefined, {} as never);
      assert.equal(result.isError, false);
      assert.match(JSON.stringify(result.content), /Warning: using default labels/);
      assert.deepEqual(rendered, [`${chart}\n`]);
    }
  } finally {
    try { await manager.disconnect(); }
    finally {
      if (originalPath === undefined) delete process.env.PATH;
      else process.env.PATH = originalPath;
      fs.rmSync(root, { recursive: true, force: true });
    }
  }
});

test("sandbox rejects malformed limits, network options, mount sources, and env keys", () => {
  const lease = createMemoryLeaseClient();
  assert.doesNotThrow(() => new DockerSandboxManager(base, lease));
  for (const bad of [{ memory: "2g --privileged" }, { memory: "" }, { cpus: "two" }, { pidsLimit: 0 }, { pidsLimit: 1.5 }]) {
    assert.throws(() => new DockerSandboxManager({ ...base, ...bad }, lease), /Invalid sandbox resource limits/);
  }
  for (const networkEnabled of ["true", "false", "bridge", "none", 1, 0, null]) {
    assert.throws(() => new DockerSandboxManager({ ...base, networkEnabled } as unknown as SandboxConfig, lease),
      /Invalid sandbox networkEnabled: expected a boolean/);
  }
  for (const networkMode of ["none", "container:abc", "default", true, false, 123]) {
    assert.throws(() => new DockerSandboxManager({ ...base, networkMode } as unknown as SandboxConfig, lease),
      /Invalid sandbox networkMode: expected 'bridge' or 'host'/);
  }
  assert.throws(() => new DockerSandboxManager({ ...base, skillsSource: "relative" }, lease), /Invalid sandbox mount source/);
  assert.throws(() => new DockerSandboxManager({ ...base, env: { "BAD-KEY": "1" } }, lease), /Invalid sandbox environment key/);
});

test("sandbox derives container name from lease creationId, passes per-exec env, and disconnects without rm", async () => {
  const lease = createMemoryLeaseClient({ creationId: "cid-fixed-1" });
  const expectedName = dockerContainerName("cid-fixed-1");
  const manager = new DockerSandboxManager({ ...base, env: { DATAAGENT_ORIGINAL_QUESTION: "q1" } }, lease);
  const commands: string[][] = [];
  const internals = manager as unknown as {
    command: (args: string[], onData?: (b: Buffer, s: "stdout" | "stderr") => void) => Promise<number>;
  };
  internals.command = async (args, onData) => {
    commands.push(args);
    if (args[0] === "inspect") { onData?.(Buffer.from("Error: No such object"), "stderr"); return 1; }
    return 0;
  };
  await manager.execute(["true"], { timeoutMs: 1000, onData: () => {} });
  await manager.disconnect();

  const runCmd = commands.find(c => c[0] === "run")!;
  assert.equal(runCmd[runCmd.indexOf("--name") + 1], expectedName);
  assert.equal(runCmd.includes("--env"), false, "per-segment env must not be baked into docker run");
  assert.deepEqual(runCmd.slice(-2), ["sleep", "infinity"]);
  const execCmd = commands.find(c => c[0] === "exec")!;
  assert.ok(execCmd.includes("DATAAGENT_ORIGINAL_QUESTION=q1"), execCmd.join(" "));
  assert.equal(commands.some(c => c[0] === "rm"), false, "disconnect must not remove container");
  assert.equal(lease.confirms.length, 1);
  assert.equal(lease.confirms[0].sandboxId, expectedName);
});

const networkCases: Array<{ networkEnabled?: boolean; networkMode?: "bridge" | "host"; expectedNetwork: string }> = [
  { networkEnabled: undefined, expectedNetwork: "none" },
  { networkEnabled: false, expectedNetwork: "none" },
  { networkEnabled: false, networkMode: "bridge", expectedNetwork: "none" },
  { networkEnabled: false, networkMode: "host", expectedNetwork: "none" },
  { networkEnabled: true, expectedNetwork: "bridge" },
  { networkEnabled: true, networkMode: "bridge", expectedNetwork: "bridge" },
  { networkEnabled: true, networkMode: "host", expectedNetwork: "host" },
];

for (const c of networkCases) {
  test(`sandbox networkEnabled=${c.networkEnabled} networkMode=${c.networkMode} selects ${c.expectedNetwork}`, async () => {
    const manager = new DockerSandboxManager({ ...base, networkEnabled: c.networkEnabled, networkMode: c.networkMode }, createMemoryLeaseClient());
    const commands: string[][] = [];
    const internals = manager as unknown as {
      command: (args: string[], onData?: (b: Buffer, s: "stdout" | "stderr") => void) => Promise<number>;
    };
    internals.command = async (args, onData) => {
      commands.push(args);
      if (args[0] === "inspect") { onData?.(Buffer.from("Error: No such object"), "stderr"); return 1; }
      return 0;
    };
    const diagnostics: string[] = [];
    const write = process.stderr.write;
    process.stderr.write = ((chunk: string | Uint8Array) => { diagnostics.push(String(chunk)); return true; }) as typeof process.stderr.write;
    try {
      assert.equal(await manager.execute(["true"], { timeoutMs: 1000, onData: () => {} }), 0);
      const runCmd = commands.find(cmd => cmd[0] === "run")!;
      assert.deepEqual(runCmd.filter(arg => arg.startsWith("--network=")), [`--network=${c.expectedNetwork}`]);
      assert.ok(diagnostics.some(line => line.includes(`network=${c.expectedNetwork} networkEnabled=${String(c.networkEnabled)} networkMode=${c.networkMode ?? "bridge"}`)), diagnostics.join(""));
    } finally { process.stderr.write = write; await manager.disconnect(); }
  });
}

test("transient daemon inspect error does not trigger container recreate", async () => {
  const existing = dockerContainerName("cid-existing");
  const lease = createMemoryLeaseClient({ creationId: "cid-existing", sandboxId: existing });
  const manager = new DockerSandboxManager({ ...base, knownSandboxId: existing }, lease);
  const internals = manager as unknown as {
    command: (args: string[], onData?: (b: Buffer, s: "stdout" | "stderr") => void) => Promise<number>;
  };
  internals.command = async (_args, onData) => {
    onData?.(Buffer.from("Cannot connect to the Docker daemon"), "stderr");
    return 1;
  };
  await assert.rejects(manager.execute(["true"], { timeoutMs: 1000, onData: () => {} }), /SANDBOX_UNAVAILABLE/);
  assert.deepEqual(lease.requests.map(r => r.action), ["acquire"]);
});

test("sandbox output storage failures suppress the saved result and disconnect cleanly", async t => {
  const resultsDir = fs.mkdtempSync(path.join(os.tmpdir(), "oda-result-test-"));
  t.after(() => fs.rmSync(resultsDir, { recursive: true, force: true }));
  const manager = new DockerSandboxManager(base, createMemoryLeaseClient());
  const disconnect = t.mock.method(manager, "disconnect", async () => {});
  const tool = createSandboxTools(manager, { resultsDir, timeoutMs: 1000, inlineBytes: 2 }).find(tool => tool.name === "bash")!;
  const open = fsp.open;
  const failWrite = t.mock.method(fsp, "open", async (...args: Parameters<typeof open>) => {
    const file = await open(...args);
    t.mock.method(file, "writeFile", async () => { throw new Error("disk full"); });
    return file;
  });
  const commandOutput = (text: string): typeof manager.execute => async (_argv, options) => {
    await options.onData(Buffer.from(text), "stdout");
    return 0;
  };
  const execute = t.mock.method(manager, "execute", commandOutput("large output"));
  const failed = await tool.execute("failed", { command: "mocked" }, undefined, undefined, {} as never);
  const [failure] = failed.content;
  assert.equal(failed.isError, true);
  assert.ok(failure.type === "text");
  assert.match(failure.text, /RESULT_STORAGE_FAILED.*disk full/);
  assert.doesNotMatch(failure.text, /Output saved:/);
  assert.equal((failed.details as { storage_path?: string }).storage_path, undefined);
  assert.deepEqual(fs.readdirSync(resultsDir), []);
  assert.equal(disconnect.mock.callCount(), 1);

  failWrite.mock.restore();
  execute.mock.mockImplementation(commandOutput("ok"));
  const unlink = t.mock.method(fsp, "unlink", async () => { throw new Error("unlink denied"); });
  const succeeded = await tool.execute("succeeded", { command: "mocked" }, undefined, undefined, {} as never);
  assert.equal(succeeded.isError, false);
  assert.deepEqual(succeeded.content, [{ type: "text", text: "ok" }]);
  assert.equal(unlink.mock.callCount(), 1);
  assert.equal(disconnect.mock.callCount(), 1);
});

test("real sandbox reuses container across segments, updates env/skills, enforces isolation, and rebuilds after external rm", { skip: !image }, async () => {
  const { root, dirs, config, lease, manager: m1 } = fixture({
    env: { DATAAGENT_ORIGINAL_QUESTION: "turn-1", DATAAGENT_PLAN_STATE: "pending" },
  });
  const runCmd = async (mgr: DockerSandboxManager, args: string[]) => {
    const chunks: Buffer[] = [];
    const code = await mgr.execute(args, { timeoutMs: 15_000, onData: b => { chunks.push(b); } });
    return { code, text: Buffer.concat(chunks).toString() };
  };
  let id1: string | undefined;
  let id2: string | undefined;
  try {
    // Segment 1: write file, check mounts, isolation, and raw import error (T1.2).
    const r1 = await runCmd(m1, ["python", "-c", "from pathlib import Path; Path('work').mkdir(exist_ok=True); Path('work/report.py').write_text('v=1\\n'); print(1+1)"]);
    assert.equal(r1.code, 0);
    assert.equal(r1.text.trim(), "2");
    id1 = m1.sandboxId!;
    assert.ok(id1);
    const missingPkg = await runCmd(m1, ["python", "-c", "import oda_probe"]);
    assert.notEqual(missingPkg.code, 0);
    assert.match(missingPkg.text, /ModuleNotFoundError.*oda_probe/);
    for (const dest of ["/mnt/results/new.txt", "/opt/skills/test-skill/new.txt", "/etc/new.txt"]) {
      assert.notEqual((await runCmd(m1, ["python", "-c", "import sys;open(sys.argv[1],'w').write('x')", dest])).code, 0);
    }
    const [container] = JSON.parse(execFileSync("docker", ["inspect", id1], { encoding: "utf8" }));
    assert.equal(container.HostConfig.NetworkMode, "none");
    assert.equal(container.HostConfig.ReadonlyRootfs, true);
    assert.deepEqual(container.HostConfig.CapDrop, ["ALL"]);
    assert.ok(!container.Mounts.some((m: { Destination: string }) => m.Destination.includes("docker.sock")));
    await m1.disconnect();

    // Segment 2: reconnects to same container ID, sees updated per-segment env & skills dir!
    fs.rmSync(path.join(dirs[2], "test-skill"), { recursive: true, force: true });
    fs.mkdirSync(path.join(dirs[2], "skill-b"), { recursive: true });
    fs.writeFileSync(path.join(dirs[2], "skill-b", "SKILL.md"), "# skill b\n");
    const m2 = new DockerSandboxManager({
      ...config, runId: "run-2", knownSandboxId: id1,
      env: { DATAAGENT_ORIGINAL_QUESTION: "turn-2", DATAAGENT_PLAN_STATE: "approved" },
    }, lease);
    const r2 = await runCmd(m2, ["bash", "-c", "echo $DATAAGENT_ORIGINAL_QUESTION:$DATAAGENT_PLAN_STATE; ls /opt/skills; cat work/report.py"]);
    assert.equal(r2.code, 0);
    assert.equal(m2.sandboxId, id1, "segment 2 must reuse same container");
    assert.match(r2.text, /turn-2:approved/);
    assert.match(r2.text, /skill-b/);
    assert.doesNotMatch(r2.text, /test-skill/);
    assert.match(r2.text, /v=1/);
    await m2.disconnect();

    // External removal -> segment 3 rebuilds with a new container ID and still sees mounted files (E4.2).
    rmContainer(id1);
    const m3 = new DockerSandboxManager({ ...config, runId: "run-3", knownSandboxId: id1 }, lease);
    const r3 = await runCmd(m3, ["cat", "work/report.py"]);
    assert.equal(r3.code, 0);
    assert.equal(r3.text.trim(), "v=1");
    id2 = m3.sandboxId!;
    assert.ok(id2 && id2 !== id1, "rebuilt container must have a new id");
    await m3.disconnect();
  } finally {
    rmContainer(id1);
    rmContainer(id2);
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("real sandbox installs from local pip index when network enabled and reuses package across segments (T1.3, E4.1)", { skip: !image || !image.startsWith("oda-sandbox") }, async () => {
  // Build a tiny pure-Python wheel in a temp dir and serve PEP 503 simple index over local HTTP.
  const indexRoot = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "oda-pip-index-")));
  const wheelName = "oda_probe-0.1.0-py3-none-any.whl";
  execFileSync("python3", ["-c", `
import zipfile, pathlib, sys
w = pathlib.Path(sys.argv[1])
with zipfile.ZipFile(w, 'w') as z:
    z.writestr('oda_probe.py', 'VALUE = 42\\n')
    z.writestr('oda_probe-0.1.0.dist-info/METADATA', 'Metadata-Version: 2.1\\nName: oda-probe\\nVersion: 0.1.0\\n')
    z.writestr('oda_probe-0.1.0.dist-info/WHEEL', 'Wheel-Version: 1.0\\nGenerator: test\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n')
    z.writestr('oda_probe-0.1.0.dist-info/RECORD', '')
`, path.join(indexRoot, wheelName)]);
  const server = http.createServer((req, res) => {
    if (req.url === "/simple/oda-probe/" || req.url === "/simple/oda-probe") {
      res.writeHead(200, { "Content-Type": "text/html" });
      res.end(`<a href="/packages/${wheelName}">${wheelName}</a>`);
      return;
    }
    if (req.url === `/packages/${wheelName}`) {
      res.writeHead(200, { "Content-Type": "application/octet-stream" });
      res.end(fs.readFileSync(path.join(indexRoot, wheelName)));
      return;
    }
    res.writeHead(404); res.end();
  });
  await new Promise<void>(resolve => server.listen(0, "0.0.0.0", () => resolve()));
  const port = (server.address() as { port: number }).port;
  const host = process.platform === "darwin" ? "host.docker.internal" : (() => {
    const [net] = JSON.parse(execFileSync("docker", ["network", "inspect", "bridge"], { encoding: "utf8" })) as Array<{
      IPAM?: { Config?: Array<{ Gateway?: string }> };
    }>;
    const configs = net?.IPAM?.Config ?? [];
    const gw = configs.find(c => typeof c.Gateway === "string" && /^\d+\.\d+\.\d+\.\d+$/.test(c.Gateway))?.Gateway
      ?? configs.find(c => typeof c.Gateway === "string" && c.Gateway.length > 0)?.Gateway;
    if (!gw) throw new Error("Docker bridge network has no IPAM Gateway");
    return gw;
  })();
  const pipEnv = { PIP_INDEX_URL: `http://${host}:${port}/simple`, PIP_TRUSTED_HOST: host };
  const f1 = fixture({ networkEnabled: true, networkMode: "bridge", env: pipEnv });
  const f2 = fixture({ networkEnabled: false });
  let id1: string | undefined;
  let idOther: string | undefined;
  const execText = async (mgr: DockerSandboxManager, cmd: string) => {
    const chunks: Buffer[] = [];
    const code = await mgr.execute(["bash", "-c", cmd], { timeoutMs: 25_000, onData: b => { chunks.push(b); } });
    return { code, text: Buffer.concat(chunks).toString() };
  };
  try {
    const install = await execText(f1.manager, '"$DATAAGENT_PYTHON_BIN" -m pip install --no-deps --user oda-probe');
    assert.equal(install.code, 0, install.text);
    id1 = f1.manager.sandboxId!;
    await f1.manager.disconnect();

    // Second segment on same topic reuses container and imports without re-installing.
    const m1b = new DockerSandboxManager({ ...f1.config, runId: "run-b", knownSandboxId: id1, networkEnabled: false, env: {} }, f1.lease);
    const imp = await execText(m1b, 'python -c "import oda_probe; print(oda_probe.VALUE)"');
    assert.equal(imp.code, 0, imp.text);
    assert.equal(imp.text.trim(), "42");
    assert.equal(m1b.sandboxId, id1);
    await m1b.disconnect();

    // Another topic cannot import oda_probe.
    const other = await execText(f2.manager, 'python -c "import oda_probe"');
    idOther = f2.manager.sandboxId;
    assert.notEqual(other.code, 0);
    assert.match(other.text, /ModuleNotFoundError/);
    await f2.manager.disconnect();
  } finally {
    server.close();
    rmContainer(id1 ?? f1.manager.sandboxId ?? f1.lease.state.sandboxId);
    rmContainer(idOther ?? f2.manager.sandboxId ?? f2.lease.state.sandboxId);
    fs.rmSync(indexRoot, { recursive: true, force: true });
    fs.rmSync(f1.root, { recursive: true, force: true });
    fs.rmSync(f2.root, { recursive: true, force: true });
  }
});

test("seven sandbox tools edit files and consume a complete saved result", { skip: !image || !image.startsWith("oda-sandbox") }, async () => {
  const { root, dirs, manager } = fixture();
  const tools = createSandboxTools(manager, { resultsDir: dirs[1], timeoutMs: 15_000, inlineBytes: 1024 });
  const call = async (name: string, args: Record<string, unknown>) =>
    tools.find(t => t.name === name)!.execute("test", args, new AbortController().signal, undefined, {} as never);
  try {
    assert.deepEqual(tools.map(t => t.name).sort(), ["bash", "read", "write", "edit", "ls", "find", "grep"].sort());
    assert.equal((await call("write", { path: "folder/a.txt", content: "alpha\nbeta\n" })).isError, false);
    assert.equal((await call("edit", { path: "folder/a.txt", edits: [{ oldText: "beta", newText: "gamma" }] })).isError, false);
    assert.match(JSON.stringify(await call("read", { path: "folder/a.txt" })), /gamma/);
    assert.match(JSON.stringify(await call("ls", { path: "folder" })), /a.txt/);
    assert.match(JSON.stringify(await call("find", { pattern: "*.txt" })), /a.txt/);
    assert.match(JSON.stringify(await call("grep", { pattern: "gamma" })), /gamma/);
    assert.equal((await call("write", { path: "/mnt/results/forbidden", content: "no" })).isError, true);
    fs.writeFileSync(path.join(root, "host-secret"), "host-only");
    assert.equal((await call("read", { path: path.join(root, "host-secret") })).isError, true);
    const large = await call("bash", { command: "python -c 'print(\"x\"*20000)'" });
    const stored = (large.details as { storage_path: string }).storage_path;
    assert.match(stored, /^\/mnt\/results\/res_.*\.txt$/);
    assert.equal(fs.readFileSync(path.join(dirs[1], path.basename(stored))).length, 20001);
    const consumed = await call("bash", { command: `python -c 'from pathlib import Path; print(len(Path("${stored}").read_text()))'` });
    assert.match(JSON.stringify(consumed), /20001/);
  } finally {
    const id = manager.sandboxId;
    await manager.disconnect();
    rmContainer(id);
    fs.rmSync(root, { recursive: true, force: true });
  }
});
