import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import type { SandboxConfig } from "../src/protocol/frames.js";
import { DockerSandboxManager } from "../src/sandbox/docker-sandbox-manager.js";
import { createMemoryLeaseClient } from "./runtime-fixture.js";

const image = process.env.DATAAGENT_SANDBOX_TEST_IMAGE;

function rmContainer(id?: string | null) {
  if (!id) return;
  try { execFileSync("docker", ["rm", "-f", id], { stdio: "ignore" }); } catch { /* ignore */ }
}

function liveSleeps(containerId: string): string[] {
  const out = execFileSync("docker", ["exec", containerId, "python", "-c",
    "import os, pathlib\nme=os.getpid()\nfor e in pathlib.Path('/proc').iterdir():\n  if not e.name.isdigit() or int(e.name)==me: continue\n  try:\n    argv=[a for a in (e/'cmdline').read_bytes().split(b'\\x00') if a]\n    st=(e/'stat').read_text().rsplit(')',1)[1].split()[0]\n    if len(argv)==2 and argv[0].endswith(b'sleep') and argv[1]==b'600' and st!='Z': print(e.name)\n  except OSError: pass"
  ], { encoding: "utf8" });
  return out.trim().split("\n").filter(Boolean);
}

function makeFixture() {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "oda-cancel-test-")));
  const dirs = ["workspace", "results", "skills"].map(n => { const d = path.join(root, n); fs.mkdirSync(d); return d; });
  const lease = createMemoryLeaseClient();
  const config: SandboxConfig = {
    provider: "docker", runId: path.basename(root), knownSandboxId: null,
    image: image ?? "test-image", cli: "docker", uid: process.getuid!(), gid: process.getgid!(),
    memory: "512m", cpus: "1", pidsLimit: 128,
    workspaceSource: dirs[0], resultsSource: dirs[1], skillsSource: dirs[2], hasSkills: false,
  };
  return { root, config, lease, manager: new DockerSandboxManager(config, lease) };
}

test("cancel and timeout kill two sleeps via process group within 5s and reuse the container (E5.1)", { skip: !image }, async () => {
  const { root, config, lease, manager } = makeFixture();
  let id: string | undefined;
  try {
    // 1) Cancel mid-command with two sleep 600 children.
    const ac = new AbortController();
    let started = false;
    const p1 = manager.execute(["bash", "-c", "sleep 600 & sleep 600 & echo READY; wait"], {
      timeoutMs: 30_000, signal: ac.signal,
      onData: b => { if (b.toString().includes("READY")) started = true; },
    });
    const waitDeadline = Date.now() + 10_000;
    while (!started && Date.now() < waitDeadline) await new Promise(r => setTimeout(r, 50));
    assert.ok(started, "command did not become ready");
    id = manager.sandboxId!;
    assert.equal(liveSleeps(id).length, 2);

    const t0 = Date.now();
    ac.abort();
    await assert.rejects(p1, /SANDBOX_CANCELLED/);
    assert.ok(Date.now() - t0 < 5_000, "cancel exceeded 5s budget");
    assert.deepEqual(liveSleeps(id), [], "no sleep 600 may survive cancel");

    // Repeated stop is a safe no-op.
    await manager.stopProcessGroup(id, "nonexistent-op", 0);

    // 2) Timeout on SIGTERM-trapping process escalates to SIGKILL within 5s and keeps container reusable.
    const t1 = Date.now();
    await assert.rejects(manager.execute(["bash", "-c", "trap '' TERM; sleep 600 & sleep 600 & wait"], {
      timeoutMs: 400, onData: () => {},
    }), /SANDBOX_COMMAND_TIMEOUT/);
    assert.ok(Date.now() - t1 < 5_000, "timeout stop exceeded 5s budget");
    assert.deepEqual(liveSleeps(id), [], "no sleep 600 may survive timeout");

    // 3) Next segment reuses exact same container ID.
    await manager.disconnect();
    const m2 = new DockerSandboxManager({ ...config, runId: "run-next", knownSandboxId: id }, lease);
    const out: Buffer[] = [];
    const code = await m2.execute(["bash", "-c", "echo reused-ok"], { timeoutMs: 10_000, onData: b => { out.push(b); } });
    assert.equal(code, 0);
    assert.equal(m2.sandboxId, id);
    assert.equal(Buffer.concat(out).toString().trim(), "reused-ok");
    await m2.disconnect();
  } finally {
    rmContainer(id);
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("group leader exiting early still allows stop to find and kill orphaned children", { skip: !image }, async () => {
  const { root, manager } = makeFixture();
  let id: string | undefined;
  try {
    // Subshell spawns sleep 600 and exits immediately; outer process holds stdout so exec stays open, or leader exits.
    const ac = new AbortController();
    let ready = false;
    const execPromise = manager.execute(["bash", "-c", "(sleep 600 &); echo ORPHANED; sleep 60"], {
      timeoutMs: 30_000, signal: ac.signal,
      onData: b => { if (b.toString().includes("ORPHANED")) ready = true; },
    });
    const until = Date.now() + 10_000;
    while (!ready && Date.now() < until) await new Promise(r => setTimeout(r, 50));
    id = manager.sandboxId!;
    assert.ok(liveSleeps(id).length >= 1);
    ac.abort();
    await assert.rejects(execPromise, /SANDBOX_CANCELLED/);
    assert.deepEqual(liveSleeps(id), []);
    await manager.disconnect();
  } finally {
    rmContainer(id);
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("startup abort prevents spawning docker exec and leaks no container", async () => {
  const { root, manager } = makeFixture();
  const ac = new AbortController();
  ac.abort();
  await assert.rejects(manager.execute(["true"], { timeoutMs: 1000, signal: ac.signal, onData: () => {} }), /SANDBOX_CANCELLED/);
  assert.equal(manager.sandboxId, undefined);
  fs.rmSync(root, { recursive: true, force: true });
});
