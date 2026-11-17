import assert from "node:assert/strict";
import { fork } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync, rmSync, utimesSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { claimWindowsWorkerLock } from "../../services/autonomous_loop/worker_lock.mjs";

if (process.argv[2] === "--contender") {
  const lockPath = process.argv[3];
  try {
    claimWindowsWorkerLock(lockPath, { pid: process.pid, started_at: new Date().toISOString(), workspace_root: process.argv[4] });
    process.send({ ok: true, pid: process.pid });
  } catch (error) { process.send({ ok: false, code: error.code, message: error.message }); }
  // Keep the winner alive until the parent has checked both verdicts.
  setInterval(() => {}, 1000);
} else if (process.platform !== "win32") {
  console.log(JSON.stringify({ ok: true, skipped: "Windows OS mutex contract" }));
} else {
  const root = mkdtempSync(join(tmpdir(), "tiro-lock-concurrency-"));
  const lockPath = join(root, "worker.lock");
  const children = [];
  async function race() {
    const contenders = [0, 1].map(() => {
      const child = fork(fileURLToPath(import.meta.url), ["--contender", lockPath, root], { stdio: ["ignore", "ignore", "pipe", "ipc"] });
      children.push(child);
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error("Worker lock contender timed out.")), 20000);
        child.once("message", result => { clearTimeout(timer); resolve(result); });
        child.once("error", error => { clearTimeout(timer); reject(error); });
        child.once("exit", code => { clearTimeout(timer); reject(new Error(`Contender exited before its verdict: ${code}`)); });
      });
    });
    const results = await Promise.all(contenders);
    assert.equal(results.filter(result => result.ok).length, 1, JSON.stringify(results));
    assert.equal(results.find(result => !result.ok).code, "EEXIST", JSON.stringify(results));
    assert.equal(JSON.parse(readFileSync(lockPath, "utf8")).pid, results.find(result => result.ok).pid);
    await Promise.all(children.splice(0).map(child => new Promise(resolve => { child.once("exit", resolve); child.kill(); })));
  }
  try {
    await race(); // Simultaneous creation.
    await race(); // Simultaneous reclamation of the dead winner's lock.
    for (const invalid of ["{", "{}", "null", "[]", '{"pid":"invalid"}']) {
      writeFileSync(lockPath, invalid);
      assert.throws(() => claimWindowsWorkerLock(lockPath, { pid: process.pid, started_at: "fixture" }), /newly written worker lock/);
    }
    const old = new Date(Date.now() - 60000);
    utimesSync(lockPath, old, old);
    claimWindowsWorkerLock(lockPath, { pid: process.pid, started_at: "fixture" });
    assert.equal(JSON.parse(readFileSync(lockPath, "utf8")).pid, process.pid);
    assert.throws(() => claimWindowsWorkerLock(lockPath, { pid: process.pid, started_at: "another" }), error => error.code === "EEXIST");
  } finally {
    await Promise.all(children.map(child => new Promise(resolve => { child.once("exit", resolve); child.kill(); })));
    rmSync(root, { recursive: true, force: true });
  }
  console.log(JSON.stringify({ ok: true, simultaneous_creation: true, simultaneous_stale_reclamation: true, malformed_lock_guard: true, live_owner_protected: true }));
}
