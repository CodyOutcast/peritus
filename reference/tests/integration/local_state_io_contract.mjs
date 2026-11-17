import assert from "node:assert/strict";
import { mkdtempSync, openSync, closeSync, writeSync, readFileSync, readdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { readUtf8Tail, writeJsonAtomic, replaceAtomicFile } from "../../services/local_state_io.mjs";
import vm from "node:vm";
import { writeFileSync } from "node:fs";

const root = mkdtempSync(join(tmpdir(), "tiro-state-io-"));
try {
  let renames=0;const waits=[];
  replaceAtomicFile("temporary","destination",{rename:()=>{if(++renames<3)throw Object.assign(new Error("busy"),{code:"EPERM"});},wait:ms=>waits.push(ms)});
  assert.equal(renames,3);assert.deepEqual(waits,[20,40]);
  renames=0;
  assert.throws(()=>replaceAtomicFile("temporary","destination",{rename:()=>{renames++;throw Object.assign(new Error("denied"),{code:"EACCES"});},wait:()=>{}}),/denied/);
  assert.equal(renames,6,"Persistent sharing violations remain bounded");
  renames=0;
  assert.throws(()=>replaceAtomicFile("temporary","destination",{rename:()=>{renames++;throw Object.assign(new Error("disk full"),{code:"ENOSPC"});},wait:()=>{}}),/disk full/);
  assert.equal(renames,1,"Nontransient errors are never hidden by retries");
  const state = join(root, "state.json");
  writeJsonAtomic(state, { mode: "running" });
  writeJsonAtomic(state, { mode: "off", text: "服务器" });
  assert.deepEqual(JSON.parse(readFileSync(state, "utf8")), { mode: "off", text: "服务器" });
  assert.equal(readdirSync(root).filter(name => name.endsWith(".tmp")).length, 0);
  const log = join(root, "large.jsonl");
  const fd = openSync(log, "w");
  // A sparse file larger than Node's string limit verifies the read is bounded
  // before allocation. Only its trailing complete records should be returned.
  const tail = '\n{"text":"服务器"}\n{"ok":true}\n';
  writeSync(fd, Buffer.from(tail), 0, Buffer.byteLength(tail), 600 * 1024 * 1024);
  closeSync(fd);
  assert.deepEqual(readUtf8Tail(log, 128).trim().split("\n").map(JSON.parse), [{ text: "服务器" }, { ok: true }]);
  assert.equal(readUtf8Tail(log, 4), "");
  const boundaryLog = join(root, "boundary.jsonl");
  writeFileSync(boundaryLog, '{"first":true}\n{"second":true}\n');
  assert.equal(readUtf8Tail(boundaryLog, Buffer.byteLength('{"second":true}\n')), '{"second":true}\n');
  assert.equal(readUtf8Tail(boundaryLog, Buffer.byteLength('{"second":true}\n') + 2), '{"second":true}\n');
  for (const invalid of [0, -1, NaN, Infinity, 1.5]) assert.throws(() => readUtf8Tail(log, invalid), RangeError);
  const runner = readFileSync("services/autonomous_loop/runner.mjs", "utf8");
  const acquire = runner.slice(runner.indexOf("function acquireLock"), runner.indexOf("function releaseLock"));
  const lockPath = join(root, "worker.lock");
  // Both contenders observed no lock before either created it. Exclusive
  // creation must still prevent the second contender from replacing the owner.
  const context = { process: { pid: 101 }, nowIso: () => "fixture", workspaceRoot: root, lockPath, existsSync: () => false, writeFileSync };
  const claim = vm.runInNewContext(`${acquire}\nacquireLock`, context);
  claim({});
  context.process = { pid: 102 };
  assert.throws(() => claim({}), error => error.code === "EEXIST");
  assert.equal(JSON.parse(readFileSync(lockPath, "utf8")).pid, 101);
} finally {
  rmSync(root, { recursive: true, force: true });
}
console.log(JSON.stringify({ ok: true, atomic_state_replacement: true, bounded_large_log_read: true }));
