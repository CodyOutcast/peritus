import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  alphaCorePolicyVersion,
  canonicalAlphaFingerprint,
  materializedAlphaCore
} from "../../services/alpha_core_v3.mjs";

const read = (path) => readFileSync(resolve(path), "utf8");
const server = read("openclaw/plugins/tiro-tools/server.mjs");
const management = read("services/management_api/server.mjs");
const runner = read("services/autonomous_loop/runner.mjs");
const repair = read("scripts/repair_vectorize_memory_indexes.mjs");
const reclassify = read("scripts/reclassify_operator_strategy_families.mjs");
const rollbackReclassification = read("scripts/rollback_strategy_family_reclassification.mjs");
const migration = read("db/migrations/012_alpha_core_materialization.sql");
const policyRevisionMigration = read("db/migrations/013_alpha_core_policy_revision.sql");
const packageJson = JSON.parse(read("package.json"));

function functionDeclaration(source, name) {
  const start = source.indexOf(`function ${name}(`);
  assert.notEqual(start, -1, `Missing function ${name}.`);
  const open = source.indexOf("{", start);
  let depth = 0;
  let quote = "";
  let escaped = false;
  for (let index = open; index < source.length; index += 1) {
    const character = source[index];
    if (quote) {
      if (escaped) escaped = false;
      else if (character === "\\") escaped = true;
      else if (character === quote) quote = "";
      continue;
    }
    if (character === '"' || character === "'" || character === "`") {
      quote = character;
      continue;
    }
    if (character === "{") depth += 1;
    if (character === "}") depth -= 1;
    if (depth === 0) return source.slice(start, index + 1);
  }
  throw new Error(`Unterminated function ${name}.`);
}

const base = {
  family: "breakout",
  backbone: "DonchianContractionBreakout",
  reference_structure: "The completed Donchian contraction range high and low.",
  non_replaceable_setup: "Require volatility contraction before the release.",
  entry_trigger: "Enter on a completed close beyond the contraction range.",
  direction: "bidirectional",
  entry_time_structure: "Use the first completed release bar.",
  primary_exit: {
    mode: "time_boundary",
    trigger: "Exit after 8 completed bars."
  },
  rules: {
    buy: "Buy above the 20 bar contraction high.",
    sell: "Sell below the 20 bar contraction low.",
    exit: "Exit after 8 bars."
  },
  asset: "EURUSD",
  timeframe: "M15"
};
const contextualVariant = {
  ...base,
  asset: "XAUUSD",
  timeframe: "H4",
  primary_exit: {
    mode: "time_boundary",
    trigger: "Exit after 24 completed bars."
  },
  rules: {
    buy: "Buy above the 55 bar contraction high.",
    sell: "Sell below the 55 bar contraction low.",
    exit: "Exit after 24 bars."
  }
};
const changedExit = {
  ...base,
  primary_exit: {
    mode: "price_invalidation",
    trigger: "Exit when a completed close returns inside the contraction range."
  }
};

const materialized = materializedAlphaCore(base);
assert.equal(
  alphaCorePolicyVersion,
  "v3_exit_lifecycle_r1",
  "Canonical semantic changes require a deliberate alpha-core policy revision."
);
assert.equal(
  materialized.core_hash,
  "8531d46f3590dfc558820c4a93deffacb0f35c5a6fceaec91c974c4a3c67bdd9",
  "Golden lifecycle-core drift requires a policy revision and an intentional golden update."
);
assert.equal(materialized.policy_version, alphaCorePolicyVersion);
assert.equal(materialized.core_hash, canonicalAlphaFingerprint(base));
assert.equal(materialized.nontrivial, true);
assert.ok(Object.keys(materialized.core_components).length > 3);
assert.equal(materialized.core_hash, canonicalAlphaFingerprint(contextualVariant));
assert.notEqual(materialized.core_hash, canonicalAlphaFingerprint(changedExit));

const coreRules = {
  buy: "Buy above the completed contraction range high.",
  sell: "Sell below the completed contraction range low."
};
const emptyAliasFallbacks = {
  ...base,
  rules: {},
  backbone_rules: coreRules,
  exits: [],
  exit_rules: ["Exit after 8 completed bars."]
};
delete emptyAliasFallbacks.primary_exit;
const populatedCanonicalFields = {
  ...base,
  rules: coreRules,
  exits: ["Exit after 8 completed bars."]
};
delete populatedCanonicalFields.primary_exit;
assert.equal(
  canonicalAlphaFingerprint(emptyAliasFallbacks),
  canonicalAlphaFingerprint(populatedCanonicalFields),
  "Empty canonical aliases must not hide populated backbone_rules or exit_rules."
);
assert.equal(
  canonicalAlphaFingerprint(emptyAliasFallbacks),
  "187e609bfe4afd6228243295e73d4085f0561f6629f48f0c3f383dd6091e456b",
  "The corrected empty-alias lifecycle core is a golden policy-revision fixture."
);
const aliasFallbackProfile = materializedAlphaCore(emptyAliasFallbacks);
assert.match(aliasFallbackProfile.core_components.rules, /completed contraction range/);
assert.equal(aliasFallbackProfile.core_components.primary_exit_mode, "time boundary");

const sparse = materializedAlphaCore({}, {
  strategy_family: "breakout",
  backbone_name: "SessionRangeBreakout",
  rule_summary: "Enter after a completed close beyond the previous session range.",
  backbone_rules: {
    buy: "Buy above the previous session high.",
    sell: "Sell below the previous session low."
  }
});
assert.equal(sparse.nontrivial, true);
assert.ok(sparse.core_hash);

assert.ok(
  server.includes('from "../../../services/alpha_core_v3.mjs"')
    && repair.includes('from "../services/alpha_core_v3.mjs"')
    && management.includes('from "../alpha_core_v3.mjs"')
    && reclassify.includes('from "../services/alpha_core_v3.mjs"')
    && rollbackReclassification.includes('from "../services/alpha_core_v3.mjs"')
    && !server.includes("function canonicalAlphaText(")
    && !repair.includes("function compactCoreText("),
  "All catalog writers/repairs must use the one shared V3 canonicalizer."
);

for (const table of ["strategy", "strategy_variant"]) {
  assert.match(migration, new RegExp(`ALTER TABLE ${table}[^;]+alpha_core_policy_version[^;]+alpha_core_hash[^;]+alpha_core_components_json`, "s"));
}
assert.ok(
  migration.includes("idx_strategy_alpha_core_lookup")
    && migration.includes("idx_strategy_variant_alpha_core_lookup")
    && migration.includes("idx_strategy_alpha_core_materialization_gap")
    && migration.includes("idx_strategy_variant_alpha_core_materialization_gap")
    && !/UPDATE\s+(?:strategy|strategy_variant)/i.test(migration),
  "The migration must be additive/indexed and must leave canonical backfill to JavaScript."
);
assert.ok(
  policyRevisionMigration.includes("DROP INDEX IF EXISTS idx_strategy_alpha_core_materialization_gap")
    && policyRevisionMigration.includes("DROP INDEX IF EXISTS idx_strategy_variant_alpha_core_materialization_gap")
    && (policyRevisionMigration.match(/v3_exit_lifecycle_r1/g) || []).length === 2,
  "The policy revision migration must make every prior materialization visible to the fail-closed gap indexes."
);

const claim = server.slice(
  server.indexOf("async function assertFreshAlphaCoreClaimAvailable"),
  server.indexOf("async function dbWriteRunAndMetrics")
);
assert.ok(
  claim.includes("pg_advisory_xact_lock(hashtextextended")
    && claim.includes("assertAlphaCoreMaterializationComplete")
    && claim.includes("s.alpha_core_policy_version = $2")
    && claim.includes("s.alpha_core_hash = $3")
    && claim.includes("sv.alpha_core_policy_version = $2")
    && claim.includes("sv.alpha_core_hash = $3")
    && claim.includes('error.code = "ALPHA_CORE_INDEX_INCOMPLETE"')
    && claim.includes('error.code = "ALPHA_CORE_CLAIM_CONFLICT"')
    && !claim.includes("canonicalAlphaFingerprint(effective"),
  "Accepted V1 claims must lock, require complete materialization, and use indexed exact lookup."
);

assert.ok(
  (server.match(/alpha_core_components_json/g) || []).length >= 8
    && (management.match(/alpha_core_components_json/g) || []).length >= 6,
  "Autonomous and operator catalog writes must materialize both strategy representations."
);

assert.ok(
  reclassify.includes("materializeStrategyAlphaCores")
    && reclassify.includes("alpha_core_policy_version = x.policy_version")
    && reclassify.includes("stableJson(row.alpha_core_components_json)")
    && rollbackReclassification.includes("materializeStrategyAlphaCores")
    && rollbackReclassification.includes("alpha_core_components_json = x.core_components"),
  "Maintained family reclassification and rollback paths must keep materialized cores transactionally current."
);

const recordCandidateHandler = server.slice(
  server.indexOf('"strategy.record_candidate_metadata"'),
  server.indexOf('"strategy.write_mq5"')
);
assert.ok(
  server.includes('...(error?.code ? { error_code: String(error.code) } : {})')
    && recordCandidateHandler.indexOf("await dbWriteStrategyVariant") >= 0
    && recordCandidateHandler.indexOf("writeLocalWorkingState();", recordCandidateHandler.indexOf("await dbWriteStrategyVariant"))
      > recordCandidateHandler.indexOf("await dbWriteStrategyVariant"),
  "Atomic claim errors must preserve their code and must occur before candidate-local artifacts are written."
);

const claimConflictDetails = Function(
  `"use strict"; return (${functionDeclaration(runner, "alphaCoreClaimConflictDetails")});`
)();
assert.deepEqual(
  claimConflictDetails({
    ok: false,
    data: {
      error_code: "ALPHA_CORE_CLAIM_CONFLICT",
      message: "Atomic lifecycle-core claim conflict with winner/v1.",
      conflict: { strategy_id: "winner", variant_id: "v1", lifecycle_cohort: "portfolio_reference" }
    }
  }),
  {
    error_code: "ALPHA_CORE_CLAIM_CONFLICT",
    message: "Atomic lifecycle-core claim conflict with winner/v1.",
    conflict: { strategy_id: "winner", variant_id: "v1", lifecycle_cohort: "portfolio_reference" }
  }
);
assert.equal(claimConflictDetails({ ok: false, data: { error_code: "UNRELATED" } }), null);
const claimConflictDisposition = Function(
  `"use strict"; return (${functionDeclaration(runner, "alphaCoreClaimConflictDisposition")});`
)();
assert.equal(claimConflictDisposition("portfolio_reference"), "discard_duplicate");
assert.equal(claimConflictDisposition("candidate"), "route_existing_candidate");
assert.equal(claimConflictDisposition("rejected"), "route_rejected_refinement");
const pipelineClaimCatch = runner.slice(
  runner.indexOf("const alphaCoreConflict = alphaCoreClaimConflictDetails(error)"),
  runner.indexOf("async function rejectConditionlessCandidateAfterPipelineFailure")
);
const claimConflictHandler = runner.slice(
  runner.indexOf("async function handleAlphaCoreClaimConflict"),
  runner.indexOf("async function recordCandidateWorkingState")
);
assert.ok(
  pipelineClaimCatch.indexOf("handleAlphaCoreClaimConflict")
      < pipelineClaimCatch.indexOf("rejectConditionlessCandidateAfterPipelineFailure")
    && claimConflictHandler.includes('reason_code: "block_exact_core_claim_conflict"')
    && claimConflictHandler.includes('decision_source: "atomic_core_claim"')
    && claimConflictHandler.includes('strategy_status: "duplicate_skipped"')
    && claimConflictHandler.includes("alphaCoreClaimConflictDisposition(matchCohort)")
    && claimConflictHandler.includes("Leave the fresh race-loser ID unused")
    && claimConflictHandler.includes("recordDuplicateGateOutcome")
    && runner.slice(
      runner.indexOf("async function recordCandidateWorkingState"),
      runner.indexOf("async function repairCandidate")
    ).includes('callToolResult(client, "strategy.record_candidate_metadata"'),
  "A losing atomic core claim must be handled as a candidate-local duplicate, not a cycle/system failure."
);

const structuredSearch = server.slice(
  server.indexOf("async function structuredAlphaMatches"),
  server.indexOf("function hasCoreBacktestMetrics")
);
assert.ok(
  structuredSearch.includes("authoritative_full_catalog_scan")
    && structuredSearch.includes("assertAlphaCoreMaterializationComplete")
    && structuredSearch.includes("FROM strategy s")
    && structuredSearch.includes("FROM strategy_variant sv")
    && !structuredSearch.includes("catalogCoreHashes"),
  "Fuzzy matching must intentionally retain the authoritative scan until vector projection has durable coverage state."
);

assert.ok(
  repair.includes('process.argv.includes("--materialize-alpha-cores-only")')
    && repair.includes("materializeAlphaCatalogRows")
    && repair.includes("jsonb_to_recordset")
    && repair.includes("alphaCoreMaterializationCurrent")
    && repair.includes("Alpha-core audit found")
    && packageJson.scripts["alpha-cores:backfill"]
    && packageJson.scripts["alpha-cores:audit"],
  "Deployment must have an explicit idempotent JavaScript backfill and dry coverage audit."
);

console.log(JSON.stringify({
  ok: true,
  contract: "alpha_core_materialization",
  policy_version: alphaCorePolicyVersion,
  checks: {
    shared_canonicalizer: true,
    exit_inclusive_fingerprint: true,
    golden_policy_revision: true,
    additive_materialization_schema: true,
    indexed_fail_closed_claim: true,
    all_catalog_writers_materialize: true,
    maintenance_writers_materialize: true,
    atomic_claim_race_is_candidate_local: true,
    explicit_backfill_and_audit: true,
    authoritative_fuzzy_scan_retained: true
  }
}, null, 2));
