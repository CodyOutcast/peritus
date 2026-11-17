import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  STRATEGY_FAMILIES,
  legacyCandidateRejectedFamily
} from "../../services/strategy_family_classifier.mjs";

const server = readFileSync(resolve("openclaw/plugins/tiro-tools/server.mjs"), "utf8");
const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8");

function sourceSection(source, startMarker, endMarker) {
  const start = source.indexOf(startMarker);
  const end = source.indexOf(endMarker, start + startMarker.length);
  assert.notEqual(start, -1, `Missing source marker: ${startMarker}`);
  assert.notEqual(end, -1, `Missing source marker: ${endMarker}`);
  return source.slice(start, end);
}

const expectedLegacyAliases = new Map([
  ["opening range breakout", "breakout"],
  ["breakout scalping", "breakout"],
  ["momentum scalping", "momentum"]
]);
for (const [legacyFamily, canonicalFamily] of expectedLegacyAliases) {
  assert.equal(
    legacyCandidateRejectedFamily(legacyFamily),
    canonicalFamily,
    `${legacyFamily} must map to ${canonicalFamily}`
  );
}
for (const family of STRATEGY_FAMILIES) {
  assert.equal(legacyCandidateRejectedFamily(family), family, `Canonical family changed: ${family}`);
}

const lifecycleHelper = sourceSection(server,
  "function strategyFamilyForLifecycleStatus",
  "function alphaSignatureForLifecycleStatus"
);
const sqlHelper = sourceSection(server,
  "function statusScopedLegacyFamilySql",
  "function searchYieldThresholds"
);
const searchYieldTool = sourceSection(server,
  '"strategy.search_yield_summary"',
  '"strategy.record_condition"'
);
const structuredLessonSearch = sourceSection(server,
  "async function structuredAlphaMatches",
  "function hasCoreBacktestMetrics"
);
const refinementHelper = sourceSection(runner,
  "function parentRefinementStrategyFamily",
  "function generateRiskSizingRefinementCandidate"
);

const checks = {
  imports_shared_classifier: server.includes("legacyCandidateRejectedFamily,")
    && server.includes('from "../../../services/strategy_family_classifier.mjs";'),
  compatibility_statuses_are_exact: server.includes(
    'const legacyFamilyCompatibilityStatuses = new Set(["candidate", "rejected"]);'
  ),
  aliases_are_exact: [...expectedLegacyAliases.keys()].every((family) => (
    server.includes(`  "${family}"`)
  )),
  visible_statuses_preserve_stored_family: lifecycleHelper.includes(
    "if (!legacyFamilyCompatibilityStatuses.has(status)) return family;"
  ),
  aliasing_delegates_to_shared_classifier: lifecycleHelper.includes(
    "return legacyCandidateRejectedFamily(family);"
  ),
  sql_scope_is_candidate_rejected_only: sqlHelper.includes(
    "IN ('candidate', 'rejected')"
  ) && sqlHelper.includes("ELSE ${familyExpression}"),
  condition_and_event_sql_use_scoped_family: (
    searchYieldTool.match(/\$\{lifecycleScopedFamilyExpression\} AS strategy_family/g) || []
  ).length === 2,
  event_status_resolves_through_variant: searchYieldTool.includes(
    "LEFT JOIN strategy s ON s.strategy_id = COALESCE(we.strategy_id, sv.strategy_id)"
  ),
  linked_lessons_load_associated_status: (
    server.match(/s\.current_status AS strategy_status/g) || []
  ).length >= 3 && server.includes(
    "LEFT JOIN strategy s ON s.strategy_id = COALESCE(l.strategy_id, lesson_variant.strategy_id)"
  ),
  structured_comparison_is_status_scoped: structuredLessonSearch.includes(
    "alphaSignatureForLifecycleStatus("
  ) && structuredLessonSearch.includes(
    "row.strategy_status"
  ) && structuredLessonSearch.includes("alpha_signature: rowAlpha"),
  vector_matches_are_enriched_not_rebuilt: server.includes(
    "strategy_status: row.strategy_status"
  ) && (server.match(/alphaSignatureForLifecycleStatus\(/g) || []).length === 2,
  refinement_imports_shared_alias: runner.includes("legacyCandidateRejectedFamily,"),
  refinement_alias_is_status_scoped: refinementHelper.includes(
    '["candidate", "rejected"].includes(lifecycleStatus)'
  ) && refinementHelper.includes("legacyCandidateRejectedFamily(storedFamily)"),
  both_refinement_paths_use_scoped_family: (
    runner.match(/const parentStrategyFamily = parentRefinementStrategyFamily\(condition, metadata\);/g) || []
  ).length === 2
};

const failures = Object.entries(checks).filter(([, passed]) => !passed).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({
  ok: true,
  contract: "legacy_strategy_family_scope",
  aliases: Object.fromEntries(expectedLegacyAliases),
  checks
}, null, 2));
