import fs from "node:fs/promises";
import path from "node:path";
import { randomUUID } from "node:crypto";
import { Type } from "typebox";
import type { ToolDefinition } from "@earendil-works/pi-coding-agent";
import { isRenderableStructuredOutput, STRUCTURED_OUTPUT_MAX_BYTES } from "../context/tabular-digest.js";
import { logDiagnostic } from "../protocol/channel.js";
import type { SandboxManager } from "./sandbox-manager.js";

// All model paths, file operations and pattern matching execute in the container.
// JSON stdin avoids shell quoting and the OS argument-size ceiling on file writes.
const FILE_TOOL = String.raw`
import sys,json,pathlib,subprocess,fnmatch
p=json.load(sys.stdin); name=sys.argv[1]; target=pathlib.Path(p.get('path','.') or '.')
if name=='read':
    lines=target.read_text(encoding='utf-8').splitlines(keepends=True)
    start=max(0,int(p.get('offset',1))-1); limit=max(1,int(p.get('limit',2000)))
    print(''.join(lines[start:start+limit]),end='')
    if start+limit<len(lines): print('\n[More lines available; use offset/limit.]')
elif name=='write':
    target.parent.mkdir(parents=True,exist_ok=True); target.write_text(p['content'],encoding='utf-8'); print('File written')
elif name=='edit':
    original=target.read_text(encoding='utf-8'); changes=[]
    for edit in p['edits']:
        old=edit['oldText']
        if not old or original.count(old)!=1: raise ValueError('oldText must match exactly once')
        start=original.index(old); changes.append((start,start+len(old),edit['newText']))
    changes.sort()
    if any(a[1]>b[0] for a,b in zip(changes,changes[1:])): raise ValueError('Overlapping edits')
    text=original
    for start,end,new in reversed(changes): text=text[:start]+new+text[end:]
    target.write_text(text,encoding='utf-8'); print('File edited')
elif name=='ls':
    items=sorted(target.iterdir(),key=lambda x:x.name)
    limit=max(1,int(p.get('limit',500)))
    for item in items[:limit]: print(item.name+('/' if item.is_dir() else ''))
    if len(items)>limit: print('[Directory listing truncated]')
elif name=='find':
    args=['fd','--glob','--hidden','--max-results',str(max(1,int(p.get('limit',1000)))),'--',p['pattern'],str(target)]
    sys.exit(subprocess.run(args).returncode)
elif name=='grep':
    limit=max(1,int(p.get('limit',100)))
    args=['rg','--line-number','--max-count',str(limit)]
    if p.get('ignoreCase'): args+=['--ignore-case']
    if p.get('literal'): args+=['--fixed-strings']
    if p.get('glob'): args+=['--glob',p['glob']]
    if p.get('context'): args+=['--context',str(max(0,int(p['context'])))]
    with subprocess.Popen(args+['--',p['pattern'],str(target)], stdout=subprocess.PIPE) as result:
        for index,line in enumerate(result.stdout):
            if index<limit: sys.stdout.buffer.write(line)
    sys.exit(0 if result.returncode==1 else result.returncode)
`;

export function createSandboxTools(manager: SandboxManager, options: {
  resultsDir: string; timeoutMs: number; inlineBytes: number;
  allowedTools?: ReadonlySet<string>;
  onUiResult?: (id: string, result: { content: Array<{ type: "text"; text: string }>; details: Record<string, unknown> }) => void;
}): ToolDefinition[] {
  const location = { path: Type.Optional(Type.String()) };
  const schemas = {
    bash: Type.Object({ command: Type.String() }),
    read: Type.Object({ path: Type.String(), offset: Type.Optional(Type.Integer({ minimum: 1 })), limit: Type.Optional(Type.Integer({ minimum: 1 })) }),
    write: Type.Object({ path: Type.String(), content: Type.String() }),
    edit: Type.Object({ path: Type.String(), edits: Type.Array(Type.Object({ oldText: Type.String(), newText: Type.String() }), { minItems: 1 }) }),
    ls: Type.Object({ ...location, limit: Type.Optional(Type.Integer({ minimum: 1 })) }),
    find: Type.Object({ ...location, pattern: Type.String(), limit: Type.Optional(Type.Integer({ minimum: 1 })) }),
    grep: Type.Object({ ...location, pattern: Type.String(), glob: Type.Optional(Type.String()), ignoreCase: Type.Optional(Type.Boolean()), literal: Type.Optional(Type.Boolean()), context: Type.Optional(Type.Integer({ minimum: 0 })), limit: Type.Optional(Type.Integer({ minimum: 1 })) }),
  };
  const { allowedTools } = options;
  const enabledEntries = Object.entries(schemas).filter(([name]) => !allowedTools || allowedTools.has(name));
  const readHint = !allowedTools || allowedTools.has("bash")
    ? "Use offset/limit for fewer lines, or bash/Python to process a long single-line file."
    : "Use offset/limit for fewer lines.";
  return enabledEntries.map(([name, parameters]) => ({
    name, label: name, description: `${name} in the isolated sandbox. Paths are relative to /mnt/workspace; results are at /mnt/results.`, parameters,
    execute: async (id, raw, signal) => {
      const params = raw as Record<string, unknown>;
      const filename = `res_${randomUUID().replace(/-/g, "")}.txt`;
      const tempPath = path.join(options.resultsDir, `.${filename}.tmp`);
      const finalPath = path.join(options.resultsDir, filename);
      let output: fs.FileHandle | undefined;
      try {
        if (name !== "read") {
          await fs.mkdir(options.resultsDir, { recursive: true });
          output = await fs.open(tempPath, "wx");
        }
      } catch (cause) {
        await manager.disconnect();
        const error = `RESULT_STORAGE_FAILED: ${String(cause)}`;
        return { content: [{ type: "text", text: error }], details: { error, segment_failed: true }, isError: true };
      }
      let bytes = 0;
      const preview: Buffer[] = [];
      let previewBytes = 0;
      const stdout: Buffer[] = [];
      let stdoutBytes = 0;
      let writeChain = Promise.resolve();
      let writeError: unknown;
      let storedBytes = 0;
      let exitCode = 1;
      let error: string | undefined;
      try {
        exitCode = await manager.execute(name === "bash"
          ? ["bash", "-o", "pipefail", "-c", String(params.command)]
          : ["python", "-c", FILE_TOOL, name], {
          input: name === "bash" ? undefined : JSON.stringify(params),
          timeoutMs: options.timeoutMs, signal,
          onData: (chunk, source) => {
            if (source === "stdout") {
              stdoutBytes += chunk.length;
              if (options.onUiResult && stdoutBytes <= STRUCTURED_OUTPUT_MAX_BYTES) stdout.push(chunk);
            }
            bytes += chunk.length;
            const remaining = Math.max(0, options.inlineBytes - previewBytes);
            if (remaining) { const part = chunk.subarray(0, remaining); preview.push(part); previewBytes += part.length; }
            if (!output) return;
            const destination = output;
            writeChain = writeChain.then(async () => { if (!writeError) { await destination.writeFile(chunk); storedBytes += chunk.length; } }).catch(e => { writeError = e; });
            return writeChain;
          },
        });
      } catch (cause) { error = String(cause); }
      finally { await writeChain; try { await output?.close(); } catch (cause) { writeError = cause; } }
      if (writeError) {
        await manager.disconnect();
        error = `RESULT_STORAGE_FAILED: saved ${storedBytes} of ${bytes} received bytes. ${String(writeError)}`;
      }
      const file = name === "read" ? path.posix.resolve("/mnt/workspace", String(params.path)) : `/mnt/results/${filename}`;
      const text = Buffer.concat(preview).toString("utf8");
      const readTruncated = name === "read" && bytes > options.inlineBytes && !error && exitCode === 0;
      let saved = !writeError && name !== "read" && bytes > options.inlineBytes;
      if (saved && output) {
        try {
          await fs.rename(tempPath, finalPath);
        } catch (cause) {
          saved = false;
          await manager.disconnect();
          error = `RESULT_STORAGE_FAILED: failed to publish ${filename}. ${String(cause)}`;
        }
      }
      if (!saved && output) {
        try {
          await fs.unlink(tempPath);
        } catch (cause) {
          logDiagnostic(`Failed to remove sandbox result ${filename}: ${String(cause)}`, { level: "WARN", source: "sandbox" });
        }
      }
      const details = { exit_code: exitCode, byte_count: bytes, ...(readTruncated ? { storage_path: file, preview_truncated: true } : {}), ...(saved ? { storage_path: file, format: "text",
          dataagent_fold: { storage_path: file, original_bytes: bytes, stored_bytes: storedBytes,
            result_ref: filename.replace(/\.txt$/, "") } } : {}), ...(error ? { error, segment_failed: true } : {}) };
      // Give the UI clean stdout when the model's preview has been truncated or
      // includes stderr. Keep the model preview and saved output as received.
      if (!error && !readTruncated && (saved || stdoutBytes < bytes) && stdoutBytes <= STRUCTURED_OUTPUT_MAX_BYTES && options.onUiResult) {
        const complete = Buffer.concat(stdout, stdoutBytes).toString("utf8");
        if (isRenderableStructuredOutput(complete)) options.onUiResult(id, { content: [{ type: "text", text: complete }], details });
      }
      return {
        content: [{ type: "text", text: text + (saved ? `\nOutput saved: ${file} (${storedBytes} bytes, UTF-8 text).` : "") + (readTruncated ? `\nRead preview truncated. Source: ${file}. ${readHint}` : "") + (error ? `\n${error}` : "") }],
        details, isError: Boolean(error) || exitCode !== 0,
      };
    },
  }));
}
