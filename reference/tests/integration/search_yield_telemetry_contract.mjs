import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const serverSource = readFileSync(serverPath, "utf8");
const searchStart = serverSource.indexOf('"strategy.search_yield_summary"');
const searchEnd = serverSource.indexOf('"strategy.record_condition"', searchStart);
const searchSource = serverSource.slice(searchStart, searchEnd);
const similarStart = serverSource.indexOf('"memory.search_similar_alpha"');
const similarEnd = serverSource.indexOf('"memory.write_event"', similarStart);
const similarSource = serverSource.slice(similarStart, similarEnd);

function requireSource(source, snippet, message) {
  if (!source.includes(snippet)) throw new Error(message);
}

for (const [snippet, label] of [
  ["'{alpha_signature,asset}'", "direct alpha-signature asset"],
  ["'{candidate,alpha_signature,asset}'", "candidate alpha-signature asset"],
  ["'{candidate,symbol}'", "candidate symbol"],
  ["'{candidate,strategy_id}'", "candidate correlation ID"],
  ["'{seed,symbol}'", "cycle-seed symbol"],
  ["'{seed,timeframe}'", "cycle-seed timeframe"],
  ["'{seed,required_family}'", "cycle-seed required family"],
  ["'{seed,strategy_id}'", "cycle-seed correlation ID"]
]) {
  requireSource(
    searchSource,
    snippet,
    `Search-yield telemetry is missing the ${label} fallback.`
  );
}

if (searchSource.includes("AND (we.strategy_id IS NOT NULL OR we.variant_id IS NOT NULL)")) {
  throw new Error("Pre-persistence workflow events are still excluded from search-yield telemetry.");
}

for (const field of [
  "fresh_ideas",
  "dedupe_pass",
  "dedupe_block",
  "dedupe_failure",
  "valid_broad_tests",
  "primary_broad_tests",
  "transferability_broad_tests",
  "unattributed_broad_tests",
  "last_valid_broad_at",
  "last_primary_broad_at",
  "asset_evidence",
  "occupied_alpha_cores"
]) {
  requireSource(searchSource, field, `Search-yield telemetry is missing ${field}.`);
}

requireSource(
  searchSource,
  "const allCellKeys = new Set([...conditionByCell.keys(), ...eventByCell.keys()]);",
  "Event-only search cells are not retained for telemetry."
);
requireSource(
  searchSource,
  "const rewardA = 2 * a.broad_pass + 8 * a.optimized_pass + 30 * a.forward_pass + 120 * a.stored_for_review;",
  "Existing condition-yield reward semantics changed unexpectedly."
);

requireSource(
  similarSource,
  "query_core_hash: queryCatalogProfile.core_hash",
  "Similarity search does not expose the already-computed query core hash."
);
for (const field of [
  "family",
  "backbone",
  "reference_structure",
  "entry_trigger",
  "directional_behavior"
]) {
  requireSource(
    similarSource,
    `${field}: queryCatalogProfile.${field}`,
    `Similarity search does not expose query core component: ${field}.`
  );
}

function requireNumber(value, label) {
  if (typeof value !== "number" || Number.isNaN(value)) {
    throw new Error(`${label} must be a number.`);
  }
}

const client = new Client({
  name: "tiro-search-yield-telemetry-contract",
  version: "0.1.0"
});
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: join(workspaceRoot, ".env"),
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: join(workspaceRoot, "local_work")
  }
});

try {
  await client.connect(transport);
  const result = await client.callTool({
    name: "strategy.search_yield_summary",
    arguments: {
      window_days: 14,
      min_attempts_per_cell: 0,
      limit: 200
    }
  });
  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok) {
    throw new Error(`strategy.search_yield_summary failed: ${text || "missing result text"}`);
  }

  const data = payload.data || {};
  for (const field of [
    "conditions",
    "fresh_ideas",
    "dedupe_pass",
    "dedupe_block",
    "dedupe_failure",
    "duplicate_skip",
    "validation_failure",
    "compile_failure",
    "valid_broad_tests",
    "primary_broad_tests",
    "transferability_broad_tests",
    "unattributed_broad_tests"
  ]) {
    requireNumber(data.totals?.[field], `totals.${field}`);
  }
  if (!Array.isArray(data.asset_evidence)) throw new Error("asset_evidence must be an array.");
  if (!Array.isArray(data.occupied_alpha_cores)) throw new Error("occupied_alpha_cores must be an array.");
  if (!Array.isArray(data.cells)) throw new Error("cells must be an array.");
  for (const cell of data.cells) {
    for (const field of [
      "fresh_ideas",
      "dedupe_pass",
      "dedupe_block",
      "dedupe_failure",
      "valid_broad_tests",
      "primary_broad_tests",
      "transferability_broad_tests",
      "unattributed_broad_tests"
    ]) {
      requireNumber(cell[field], `cell.${field}`);
    }
  }
  for (const evidence of data.asset_evidence) {
    if (!Object.hasOwn(evidence, "last_primary_broad_at")) throw new Error("Primary evidence age is missing.");
    for (const field of ["valid_broad_tests", "primary_broad_tests", "transferability_broad_tests", "unattributed_broad_tests"]) {
      requireNumber(evidence[field], `asset_evidence.${field}`);
    }
    if (evidence.valid_broad_tests !== evidence.primary_broad_tests + evidence.transferability_broad_tests + evidence.unattributed_broad_tests) {
      throw new Error(`Asset broad evidence does not reconcile: ${JSON.stringify(evidence)}.`);
    }
  }
  for (const occupied of data.occupied_alpha_cores) {
    if (!occupied.strategy_id || !occupied.alpha_core_hash) {
      throw new Error(`Occupied alpha core lacks identity: ${JSON.stringify(occupied)}.`);
    }
    if (!occupied.core || typeof occupied.core !== "object" || Array.isArray(occupied.core)) {
      throw new Error(`Occupied alpha core lacks structured components: ${JSON.stringify(occupied)}.`);
    }
  }
  if (data.totals.dedupe_block + data.totals.dedupe_failure !== data.totals.duplicate_skip) {
    throw new Error("De-duplication block/failure outcomes do not reconcile with duplicate_skip.");
  }

  console.log(JSON.stringify({
    ok: true,
    configured: data.configured,
    cell_count: data.cells.length,
    occupied_alpha_core_count: data.occupied_alpha_cores.length,
    totals: data.totals
  }, null, 2));
} finally {
  await client.close();
}
