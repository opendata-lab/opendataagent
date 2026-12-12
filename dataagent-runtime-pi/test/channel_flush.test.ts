/**
 * Frames must survive process exit.
 *
 * Writes to a pipe are asynchronous. Once the pipe buffer fills — which it does
 * whenever the parent drains slowly, and the real parent persists every event
 * to MySQL before reading the next line — further writes queue in memory, and
 * process.exit() throws that queue away. The terminal event is the last frame
 * written, so losing the tail turns a completed run into CELL_LOSS carrying a
 * truncated answer.
 *
 * A corked Writable makes pending writes deterministic, then forwards them
 * to the child's real stdout pipe when the event loop can drain them.
 */

import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
// dist/test -> dist -> dist/src/protocol/channel.js
const channelModule = path.resolve(here, "..", "src", "protocol", "channel.js");

/** Child that emits `count` frames through CellChannel, then exits. */
function childSource(count: number, withFlush: boolean): string {
  return `
import { Writable } from "node:stream";
import { CellChannel } from ${JSON.stringify(channelModule)};
const output = new Writable({
  write(chunk, encoding, done) {
    process.stdout.write(chunk, encoding, done);
  },
});
output.cork();
setImmediate(() => output.uncork());
const channel = new CellChannel(process.stdin, output);
for (let i = 1; i <= ${count}; i++) {
  channel.send("run.event", { sequence: i, filler: "x".repeat(200) });
}
channel.send("run.settled", { terminal_status: "success", last_sequence: ${count} });
channel.close();
${withFlush ? "await channel.flush();" : ""}
process.exit(0);
`;
}

async function runChild(count: number, withFlush: boolean): Promise<string[]> {
  return new Promise<string[]>((resolve, reject) => {
    const child = spawn(process.execPath, ["--input-type=module", "--eval", childSource(count, withFlush)], {
      stdio: ["ignore", "pipe", "inherit"],
    });
    let buffer = "";
    child.stdout.setEncoding("utf8").on("data", (chunk: string) => {
      buffer += chunk;
    });
    child.on("error", reject);
    child.on("close", (code, signal) => {
      if (code !== 0) {
        reject(new Error(`child exited with ${code ?? signal}`));
        return;
      }
      resolve(buffer.split("\n").filter((line) => line.trim()));
    });
  });
}

test("flush drains all pending frames before exit", async () => {
  const count = 3000;
  const lines = await runChild(count, true);

  assert.equal(lines.length, count + 1, `expected ${count + 1} frames, got ${lines.length}`);

  const last = JSON.parse(lines[lines.length - 1]) as { type: string; payload: { last_sequence: number } };
  assert.equal(last.type, "run.settled", "the settle frame must survive exit");
  assert.equal(last.payload.last_sequence, count);

  const secondLast = JSON.parse(lines[lines.length - 2]) as { payload: { sequence: number } };
  assert.equal(secondLast.payload.sequence, count, "the final event must survive exit");
});

test("exiting without flushing does lose frames", async () => {
  // Pins the reason flush() exists. If this ever stops losing frames the
  // guarantee has moved elsewhere and the flush contract should be revisited
  // rather than silently trusted.
  const count = 3000;
  const lines = await runChild(count, false);

  assert.ok(
    lines.length < count + 1,
    `expected truncation without flush, but all ${lines.length} frames arrived`
  );
});
