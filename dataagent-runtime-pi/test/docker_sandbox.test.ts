import test from "node:test";
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import type { SandboxConfig } from "../src/protocol/frames.js";
import { DockerSandboxManager } from "../src/sandbox/docker-sandbox-manager.js";
import { createSandboxTools } from "../src/sandbox/sandbox-tools.js";

const image = process.env.DATAAGENT_SANDBOX_TEST_IMAGE;
const base: SandboxConfig = {
  runId: "r", containerName: "oda-sandbox-0123456789abcdef01234567", image: "img", cli: "docker",
  uid: 1000, gid: 1000, lifetimeSeconds: 60, memory: "2g", cpus: "2", pidsLimit: 512,
  workspaceSource: "/w", resultsSource: "/r", skills: [],
};

function fixture() {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "oda-sandbox-test-")));
  const dirs = ["workspace", "results", "skill"].map(name => {
    const dir = path.join(root, name); fs.mkdirSync(dir); return dir;
  });
  fs.writeFileSync(path.join(dirs[1], "result.json"), '{"rows":[1,2,3]}');
  const manager = new DockerSandboxManager({
    runId: root, containerName: "oda-sandbox-" + randomBytes(12).toString("hex"),
    image: image ?? "test-image", cli: "docker", uid: process.getuid!(), gid: process.getgid!(),
    lifetimeSeconds: 60, memory: "512m", cpus: "1", pidsLimit: 128, workspaceSource: dirs[0], resultsSource: dirs[1],
    skills: [{ source: dirs[2], folder: "test-skill" }],
  });
  return { root, dirs, manager };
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
  // Stand in for the Docker CLI while using real child-process stdout and stderr pipes.
  fs.writeFileSync(path.join(root, "docker"), '#!/bin/sh\nif [ "$1" = exec ]; then shift 4; exec "$@"; fi\n', { mode: 0o755 });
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
    try { await manager.close(); }
    finally {
      if (originalPath === undefined) delete process.env.PATH;
      else process.env.PATH = originalPath;
      fs.rmSync(root, { recursive: true, force: true });
    }
  }
});

test("sandbox rejects malformed resource limits before any docker call", () => {
  assert.doesNotThrow(() => new DockerSandboxManager(base));
  for (const bad of [{ memory: "2g --privileged" }, { memory: "" }, { cpus: "two" }, { pidsLimit: 0 }, { pidsLimit: 1.5 }]) {
    assert.throws(() => new DockerSandboxManager({ ...base, ...bad }), /Invalid sandbox resource limits/);
  }
});

test("sandbox network switch rejects non-boolean values", () => {
  for (const networkEnabled of ["true", "false", "bridge", "none", 1, 0, null]) {
    assert.throws(() => new DockerSandboxManager({ ...base, networkEnabled } as unknown as SandboxConfig),
      /Invalid sandbox networkEnabled: expected a boolean/);
  }
});

test("sandbox networkMode rejects values other than bridge or host", () => {
  for (const networkMode of ["none", "container:abc", "default", true, false, 123]) {
    assert.throws(() => new DockerSandboxManager({ ...base, networkMode } as unknown as SandboxConfig),
      /Invalid sandbox networkMode: expected 'bridge' or 'host'/);
  }
  assert.doesNotThrow(() => new DockerSandboxManager({ ...base, networkMode: "bridge" }));
  assert.doesNotThrow(() => new DockerSandboxManager({ ...base, networkMode: "host" }));
});

test("sandbox uses the configured container name and rejects invalid names", async () => {
  for (const containerName of [undefined, "", "oda-sandbox-short", base.containerName + "\n", base.containerName.toUpperCase()]) {
    assert.throws(() => new DockerSandboxManager({ ...base, containerName } as SandboxConfig), /Invalid sandbox containerName/);
  }

  const manager = new DockerSandboxManager(base);
  const commands: string[][] = [];
  const internals = manager as unknown as { command: (args: string[]) => Promise<number> };
  internals.command = async args => { commands.push(args); return 0; };
  await manager.execute(["true"], { timeoutMs: 1000, onData: () => {} });
  await manager.close();

  const nameFlag = commands[0].indexOf("--name");
  assert.ok(nameFlag >= 0);
  assert.equal(commands[0][nameFlag + 1], base.containerName);
  assert.deepEqual(commands[1], ["exec", "--workdir", "/mnt/workspace", base.containerName, "true"]);
  assert.deepEqual(commands[2], ["rm", "-f", base.containerName]);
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
  test(`sandbox networkEnabled=${c.networkEnabled} networkMode=${c.networkMode} selects the expected docker argument`, async () => {
    const manager = new DockerSandboxManager({ ...base, networkEnabled: c.networkEnabled, networkMode: c.networkMode });
    const commands: string[][] = [];
    // Capture the CLI boundary without invoking Docker.
    const internals = manager as unknown as { command: (args: string[]) => Promise<number> };
    internals.command = async args => { commands.push(args); return 0; };
    const diagnostics: string[] = [];
    const write = process.stderr.write;
    process.stderr.write = ((chunk: string | Uint8Array) => { diagnostics.push(String(chunk)); return true; }) as typeof process.stderr.write;
    try {
      assert.equal(await manager.execute(["true"], { timeoutMs: 1000, onData: () => {} }), 0);
      assert.equal(commands[0][0], "run");
      assert.deepEqual(commands[0].filter(arg => arg.startsWith("--network=")), [`--network=${c.expectedNetwork}`]);
      // The effective value is logged so a deployment can see what docker actually received.
      assert.ok(diagnostics.some(line => line.includes(`network=${c.expectedNetwork} networkEnabled=${String(c.networkEnabled)} networkMode=${c.networkMode ?? "bridge"}`)), diagnostics.join(""));
    } finally { process.stderr.write = write; await manager.close(); }
  });
}

test("sandbox output storage failures suppress the saved result and unlink failures preserve the result", async t => {
  const resultsDir = fs.mkdtempSync(path.join(os.tmpdir(), "oda-result-test-"));
  t.after(() => fs.rmSync(resultsDir, { recursive: true, force: true }));
  const manager = new DockerSandboxManager(base);
  const close = t.mock.method(manager, "close", async () => {});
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
  assert.equal(close.mock.callCount(), 1);

  failWrite.mock.restore();
  execute.mock.mockImplementation(commandOutput("ok"));
  const unlink = t.mock.method(fsp, "unlink", async () => { throw new Error("unlink denied"); });
  const succeeded = await tool.execute("succeeded", { command: "mocked" }, undefined, undefined, {} as never);
  assert.equal(succeeded.isError, false);
  assert.deepEqual(succeeded.content, [{ type: "text", text: "ok" }]);
  assert.equal(unlink.mock.callCount(), 1);
  assert.equal(close.mock.callCount(), 1);
});

test("real sandbox reuses one container and enforces readonly mounts and no network", { skip: !image }, async () => {
  const { root, dirs, manager } = fixture();
  const execute = async (args: string[]) => {
    const chunks: Buffer[] = [];
    const code = await manager.execute(args, { timeoutMs: 15_000, onData: b => { chunks.push(b); } });
    return { code, text: Buffer.concat(chunks).toString() };
  };
  try {
    const results = await Promise.all([
      execute(["python", "-c", "from pathlib import Path; Path('hello.txt').write_text('hello')"]),
      execute(["cat", "/mnt/results/result.json"]),
    ]);
    assert.equal(results[0].code, 0);
    assert.equal(results[1].text, '{"rows":[1,2,3]}');
    assert.equal(fs.readFileSync(path.join(dirs[0], "hello.txt"), "utf8"), "hello");
    for (const dest of ["/mnt/results/new.txt", "/opt/skills/test-skill/new.txt", "/etc/new.txt"]) {
      assert.notEqual((await execute(["python", "-c", "import sys;open(sys.argv[1],'w').write('x')", dest])).code, 0);
    }
    const [container] = JSON.parse(execFileSync("docker", ["inspect", manager.containerName], { encoding: "utf8" }));
    assert.equal(container.HostConfig.NetworkMode, "none");
    assert.equal(container.HostConfig.ReadonlyRootfs, true);
    assert.ok(!container.Mounts.some((m: { Destination: string }) => m.Destination.includes("docker.sock")));
  } finally {
    await manager.close(); fs.rmSync(root, { recursive: true, force: true });
  }
});

test("slow container startup does not spend the command timeout", { skip: !image }, async () => {
  const { root, manager } = fixture();
  // Simulate a slow daemon: startup takes longer than the whole command budget.
  const internals = manager as unknown as { start: () => Promise<void> };
  const realStart = internals.start.bind(manager);
  internals.start = async () => { await new Promise(resolve => setTimeout(resolve, 1500)); await realStart(); };
  try {
    const code = await manager.execute(["true"], { timeoutMs: 1000, onData: () => {} });
    assert.equal(code, 0);
  } finally {
    await manager.close(); fs.rmSync(root, { recursive: true, force: true });
  }
});

test("timeout destroys all descendants and the segment cannot restart", { skip: !image }, async () => {
  const { root, manager } = fixture();
  try {
    await manager.execute(["true"], { timeoutMs: 15_000, onData: () => {} });
    await assert.rejects(manager.execute(["bash", "-c", "sleep 60 & wait"], {
      timeoutMs: 300, onData: () => {},
    }), /SANDBOX_COMMAND_TIMEOUT/);
    const remaining = execFileSync("docker", ["ps", "-aq", "--filter", `name=^/${manager.containerName}$`], { encoding: "utf8" });
    assert.equal(remaining.trim(), "");
    await assert.rejects(manager.execute(["true"], { timeoutMs: 1000, onData: () => {} }), /SANDBOX_CLOSED/);
  } finally {
    await manager.close(); fs.rmSync(root, { recursive: true, force: true });
  }
});

test("seven sandbox tools edit files and consume a complete saved result", { skip: !image || !image.startsWith("oda-sandbox") }, async () => {
  const { root, dirs, manager } = fixture();
  const tools = createSandboxTools(manager, { resultsDir: dirs[1], timeoutMs: 15_000, inlineBytes: 1024 });
  const call = async (name: string, args: Record<string, unknown>) => {
    const tool = tools.find(t => t.name === name)!;
    return tool.execute("test", args, new AbortController().signal, undefined, {} as never);
  };
  try {
    assert.deepEqual(tools.map(t => t.name).sort(), ["bash", "read", "write", "edit", "ls", "find", "grep"].sort());
    assert.equal((await call("write", { path: "folder/a.txt", content: "alpha\nbeta\n" })).isError, false);
    assert.equal((await call("edit", { path: "folder/a.txt", edits: [{ oldText: "beta", newText: "gamma" }] })).isError, false);
    const text = JSON.stringify(await call("read", { path: "folder/a.txt" }));
    assert.match(text, /gamma/);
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
  } finally { await manager.close(); fs.rmSync(root, { recursive: true, force: true }); }
});

test("grep limits output across files", { skip: !image || !image.startsWith("oda-sandbox") }, async () => {
  const { root, dirs, manager } = fixture();
  const tools = createSandboxTools(manager, { resultsDir: dirs[1], timeoutMs: 15_000, inlineBytes: 1024 });
  const grep = tools.find(tool => tool.name === "grep")!;
  try {
    fs.writeFileSync(path.join(dirs[0], "a.txt"), "match\n".repeat(3));
    fs.writeFileSync(path.join(dirs[0], "b.txt"), "match\n".repeat(3));

    const result = await grep.execute("test", { pattern: "match", limit: 4 }, undefined, undefined, {} as never);
    assert.equal(result.isError, false);
    const lines = (result.content[0] as { text: string }).text.trimEnd().split("\n");
    assert.equal(lines.length, 4);
    assert.equal(new Set(lines.map(line => line.split(":")[0])).size, 2);
  } finally {
    await manager.close();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("read keeps small files clean and references long JSON without copying it", {skip:!image}, async () => {
  const {root,dirs,manager}=fixture();
  const tools=createSandboxTools(manager,{resultsDir:dirs[1],timeoutMs:15000,inlineBytes:1024});
  const call=async (name:string,args:Record<string,unknown>)=>tools.find(t=>t.name===name)!.execute("read-test",args,new AbortController().signal,undefined,{} as never);
  const raw=JSON.stringify({rows:Array.from({length:1000},(_,id)=>({id,label:"数据".repeat(6)}))});
  fs.writeFileSync(path.join(dirs[1],"compact.json"),raw);
  const files=fs.readdirSync(dirs[1]).sort();
  try {
    const small=await call("read",{path:"/mnt/results/result.json"});
    assert.equal((small.content[0] as any).text,'{"rows":[1,2,3]}');
    assert.equal((small.details as any).storage_path,undefined);
    const large=await call("read",{path:"/mnt/results/compact.json",offset:1,limit:1});
    assert.equal((large.details as any).storage_path,"/mnt/results/compact.json");
    assert.match((large.content[0] as any).text,/Read preview truncated/);
    const tail=await call("bash",{command:`python -c 'import json; print(json.load(open("/mnt/results/compact.json"))["rows"][-1]["id"])'`});
    assert.equal((tail.content[0] as any).text,'999\n');
    assert.equal((await call("read",{path:"missing.txt"})).isError,true);
    assert.equal((await call("bash",{command:"echo small-error >&2; exit 2"})).isError,true);
    assert.deepEqual(fs.readdirSync(dirs[1]).sort(),files);
  } finally {await manager.close();fs.rmSync(root,{recursive:true,force:true});}
});
