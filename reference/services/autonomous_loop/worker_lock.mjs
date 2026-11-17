import { createHash } from "node:crypto";
import { spawnSync } from "node:child_process";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

const helperPath = fileURLToPath(new URL("./claim_worker_lock.ps1", import.meta.url));

export function claimWindowsWorkerLock(lockPath, current) {
  // File creation alone cannot serialize removal of a stale predecessor. The
  // OS mutex covers inspection, reclamation, and exclusive creation together.
  // Windows releases it automatically if the helper crashes.
  const absolutePath = resolve(lockPath);
  const mutexName = `Global\\TiroAutonomousLock_${createHash("sha256").update(absolutePath.toLowerCase()).digest("hex")}`;
  const result = spawnSync("powershell.exe", ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
    "-File", helperPath, "-LockPath", absolutePath, "-MutexName", mutexName], {
    input: JSON.stringify(current), encoding: "utf8", windowsHide: true, timeout: 15000,
    maxBuffer: 64 * 1024
  });
  if (result.error) throw result.error;
  let verdict;
  try { verdict = JSON.parse(result.stdout.trim()); } catch { /* Fail closed on helper failure. */ }
  if (result.status !== 0 || verdict?.ok !== true) {
    const error = new Error(verdict?.error || "Could not safely acquire the autonomous worker lock.");
    error.code = verdict?.code || "WORKER_LOCK_FAILED";
    throw error;
  }
  return current;
}
