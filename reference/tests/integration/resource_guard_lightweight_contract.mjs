import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const runnerPath = resolve("services/autonomous_loop/runner.mjs");
const runner = readFileSync(runnerPath, "utf8");

const helperMatch = runner.match(/async function callResourceStatusForGuard\(client\) \{[\s\S]*?\n\}/);
if (!helperMatch) {
  throw new Error("Resident loop must centralize routine resource checks in callResourceStatusForGuard().");
}

const helper = helperMatch[0];
if (!helper.includes('"system.resource_status"')) {
  throw new Error("callResourceStatusForGuard() must call system.resource_status.");
}
if (!helper.includes("include_processes: true")) {
  throw new Error("Resource guard still needs process visibility.");
}
if (!helper.includes("include_local_work_storage: false")) {
  throw new Error("Routine resource guard checks must not perform a full local_work storage walk.");
}
if (!helper.includes("persist_report: false")) {
  throw new Error("Routine resource guard checks must not persist reports.");
}

const directHeavyGuardCalls = [...runner.matchAll(/callTool\(client,\s*"system\.resource_status",\s*\{([\s\S]*?)\}\s*,\s*60000\)/g)]
  .filter((match) => match[1].includes("include_local_work_storage: true"));
if (directHeavyGuardCalls.length > 0) {
  throw new Error("Routine runner resource checks must use the lightweight guard helper, not include_local_work_storage=true.");
}

console.log(JSON.stringify({
  ok: true,
  helper: "callResourceStatusForGuard",
  include_processes: true,
  include_local_work_storage: false,
  persist_report: false
}, null, 2));
