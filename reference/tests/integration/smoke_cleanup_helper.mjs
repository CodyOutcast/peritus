import { spawnSync } from "node:child_process";
import { join } from "node:path";

export function cleanupSmokeResidue(workspaceRoot) {
  const result = spawnSync(process.execPath, [join(workspaceRoot, "scripts", "cleanup_smoke_data.mjs"), "--apply", "--quiet"], {
    cwd: workspaceRoot,
    env: process.env,
    stdio: "pipe",
    encoding: "utf8"
  });
  if (result.status !== 0) {
    const detail = [result.stdout, result.stderr].filter(Boolean).join("\n").trim();
    throw new Error(`Smoke cleanup failed${detail ? `: ${detail}` : "."}`);
  }
}
