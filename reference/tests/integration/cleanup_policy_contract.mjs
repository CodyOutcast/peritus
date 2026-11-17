import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  rmSync,
  utimesSync,
  writeFileSync
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const fixtureRoot = mkdtempSync(join(tmpdir(), "tiro-cleanup-contract-"));
const localWorkRoot = join(fixtureRoot, "local_work");
const mt5Root = join(fixtureRoot, "mt5");
const vscodeRoot = join(fixtureRoot, ".vscode-server");
const profilePath = join(fixtureRoot, "terminal_profiles.json");

function createAgedFile(path, ageHours, content = "fixture") {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, content);
  const timestamp = new Date(Date.now() - ageHours * 60 * 60 * 1000);
  utimesSync(path, timestamp, timestamp);
  utimesSync(dirname(path), timestamp, timestamp);
}

function createAgedDirectory(path, ageHours) {
  createAgedFile(join(path, "payload.bin"), ageHours, "x".repeat(1024));
  const timestamp = new Date(Date.now() - ageHours * 60 * 60 * 1000);
  utimesSync(path, timestamp, timestamp);
}

function payloadText(result) {
  return result.content.find((part) => part.type === "text")?.text || "";
}

function parsePayload(result) {
  const text = payloadText(result);
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok) throw new Error(`Tool failed: ${text || "missing payload"}`);
  return payload.data;
}

createAgedDirectory(join(mt5Root, "TiroReports", "old-run"), 13);
createAgedDirectory(join(mt5Root, "TiroReports", "recent-run"), 1);
createAgedFile(join(mt5Root, "Tester", "logs", "old.log"), 13);
createAgedFile(join(mt5Root, "Tester", "logs", "recent.log"), 1);
createAgedFile(join(mt5Root, "Tester", "Bases", "broker-history.hcc"), 240);
createAgedFile(join(mt5Root, "Tester", "cache", "recoverable-cache.bin"), 0.5);
createAgedFile(join(mt5Root, "Tester", "cache", "recent-cache.bin"), 0.1);
createAgedFile(join(mt5Root, "Tester", "Agent-fixture", "MQL5", "Files", "recoverable-temp.bin"), 0.5);
createAgedFile(join(localWorkRoot, "operator_summaries", "old-summary.md"), 48);
createAgedFile(join(localWorkRoot, "operator_summaries", "recent-summary.md"), 1);

for (const [name, age] of [["Stable-oldest", 72], ["Stable-old", 48], ["Stable-previous", 30], ["Stable-current", 1]]) {
  createAgedDirectory(join(vscodeRoot, "cli", "servers", name), age);
}
for (const [name, age] of [["publisher.extension-1.0.0", 72], ["publisher.extension-1.1.0", 30], ["publisher.extension-1.2.0", 1]]) {
  createAgedDirectory(join(vscodeRoot, "extensions", name), age);
}

writeFileSync(profilePath, JSON.stringify({
  profiles: [{
    id: "cleanup-contract",
    terminal_path: join(mt5Root, "terminal64.exe"),
    data_path: mt5Root
  }]
}, null, 2));

const client = new Client({ name: "tiro-cleanup-policy-contract", version: "0.1.0" });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: join(fixtureRoot, "missing.env"),
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: localWorkRoot,
    MT5_TERMINAL_PROFILE_PATH: profilePath,
    TIRO_VSCODE_SERVER_ROOT: vscodeRoot
  }
});

try {
  await client.connect(transport);
  const tools = await client.listTools();
  const names = new Set(tools.tools.map((tool) => tool.name));
  if (!names.has("system.cleanup_vscode_server")) throw new Error("Missing system.cleanup_vscode_server.");
  if (!names.has("system.cleanup_database_history")) throw new Error("Missing system.cleanup_database_history.");

  const localWorkDryRun = parsePayload(await client.callTool({
    name: "system.cleanup_local_work",
    arguments: { targets: ["operator_summaries"], older_than_days: 1, dry_run: true }
  }));
  const localWorkCandidates = new Set(localWorkDryRun.candidates.map((item) => item.relative_path.replaceAll("\\", "/")));
  if (!localWorkCandidates.has("operator_summaries/old-summary.md") || localWorkCandidates.has("operator_summaries/recent-summary.md")) {
    throw new Error(`Operator-summary cleanup selection failed: ${JSON.stringify(localWorkDryRun)}`);
  }
  parsePayload(await client.callTool({
    name: "system.cleanup_local_work",
    arguments: { targets: ["operator_summaries"], older_than_days: 1, dry_run: false }
  }));
  if (existsSync(join(localWorkRoot, "operator_summaries", "old-summary.md"))) throw new Error("Old operator summary was not deleted.");
  if (!existsSync(join(localWorkRoot, "operator_summaries", "recent-summary.md"))) throw new Error("Recent operator summary was deleted.");

  const databaseDryRun = parsePayload(await client.callTool({
    name: "system.cleanup_database_history",
    arguments: { retention_days: 7, dry_run: true }
  }));
  if (databaseDryRun.configured !== false || databaseDryRun.retention_days !== 7) {
    throw new Error(`Unconfigured database cleanup contract failed: ${JSON.stringify(databaseDryRun)}`);
  }

  const mt5DryRun = parsePayload(await client.callTool({
    name: "mt5.cleanup_terminal_profile",
    arguments: {
      terminal_profile_id: "cleanup-contract",
      older_than_hours: 12,
      cache_older_than_hours: 12,
      dry_run: true
    }
  }));
  const mt5Candidates = new Set(mt5DryRun.candidates.map((item) => item.relative_path.replaceAll("\\", "/")));
  if (![...mt5Candidates].some((path) => path.includes("TiroReports/old-run"))) {
    throw new Error(`Old MT5 report was not selected: ${JSON.stringify(mt5DryRun)}`);
  }
  if ([...mt5Candidates].some((path) => path.includes("recent-run") || path.includes("Bases"))) {
    throw new Error(`Recent reports or broker history were selected: ${JSON.stringify(mt5DryRun)}`);
  }

  const criticalDiskDryRun = parsePayload(await client.callTool({
    name: "mt5.cleanup_terminal_profile",
    arguments: {
      terminal_profile_id: "cleanup-contract", older_than_hours: 2,
      cache_older_than_hours: 0.25, dry_run: true
    }
  }));
  const criticalCandidates = new Set(criticalDiskDryRun.candidates.map(item => item.relative_path.replaceAll("\\", "/")));
  if (!criticalCandidates.has("Tester/cache/recoverable-cache.bin") ||
      !criticalCandidates.has("Tester/Agent-fixture/MQL5/Files/recoverable-temp.bin")) {
    throw new Error("Critical disk cleanup did not select idle disposable caches older than 15 minutes.");
  }
  if ([...criticalCandidates].some(path => path.includes("recent-cache") || path.includes("recent-run") || path.includes("Bases"))) {
    throw new Error("Critical disk cleanup selected recent outputs or protected broker history.");
  }

  parsePayload(await client.callTool({
    name: "mt5.cleanup_terminal_profile",
    arguments: {
      terminal_profile_id: "cleanup-contract",
      older_than_hours: 12,
      cache_older_than_hours: 12,
      dry_run: false,
      require_no_mt5_processes: false
    }
  }));
  if (existsSync(join(mt5Root, "TiroReports", "old-run"))) throw new Error("Old MT5 report was not deleted.");
  if (!existsSync(join(mt5Root, "TiroReports", "recent-run"))) throw new Error("Recent MT5 report was deleted.");
  if (!existsSync(join(mt5Root, "Tester", "Bases", "broker-history.hcc"))) throw new Error("Broker history was deleted.");

  const vscodeDryRun = parsePayload(await client.callTool({
    name: "system.cleanup_vscode_server",
    arguments: { keep_versions: 2, min_age_hours: 24, dry_run: true }
  }));
  if (vscodeDryRun.candidate_count !== 3) {
    throw new Error(`Expected 3 stale VS Code candidates, got ${JSON.stringify(vscodeDryRun)}`);
  }
  parsePayload(await client.callTool({
    name: "system.cleanup_vscode_server",
    arguments: { keep_versions: 2, min_age_hours: 24, dry_run: false }
  }));
  if (existsSync(join(vscodeRoot, "cli", "servers", "Stable-oldest"))) throw new Error("Oldest VS Code server was not deleted.");
  if (existsSync(join(vscodeRoot, "cli", "servers", "Stable-old"))) throw new Error("Old VS Code server was not deleted.");
  if (!existsSync(join(vscodeRoot, "cli", "servers", "Stable-previous"))) throw new Error("Previous VS Code server was deleted.");
  if (!existsSync(join(vscodeRoot, "cli", "servers", "Stable-current"))) throw new Error("Current VS Code server was deleted.");
  if (existsSync(join(vscodeRoot, "extensions", "publisher.extension-1.0.0"))) throw new Error("Stale extension was not deleted.");

  console.log(JSON.stringify({
    ok: true,
    local_work_operator_summary_candidates: localWorkDryRun.candidate_count,
    mt5_candidate_count: mt5DryRun.candidate_count,
    critical_disk_cache_candidates: criticalDiskDryRun.candidate_count,
    vscode_candidate_count: vscodeDryRun.candidate_count,
    database_cleanup_retention_days: databaseDryRun.retention_days
  }, null, 2));
} finally {
  await client.close();
  rmSync(fixtureRoot, { recursive: true, force: true });
}
