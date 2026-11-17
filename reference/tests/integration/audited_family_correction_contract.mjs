import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const source = readFileSync(resolve("scripts/correct_audited_strategy_family_records.mjs"), "utf8");
const fixtures = JSON.parse(readFileSync(resolve("tests/fixtures/strategy_family_breakout_regressions.json"), "utf8"));
const expectedStrategies = [...new Set(fixtures.map((row) => row.strategy_id))];
const expectedVariants = fixtures.map((row) => row.variant_id);

assert.equal(expectedStrategies.length, 7);
assert.equal(expectedVariants.length, 8);
for (const strategyId of expectedStrategies) assert(source.includes(strategyId), `Missing correction target ${strategyId}.`);
for (const variantId of expectedVariants) assert(source.includes(variantId), `Missing correction variant ${variantId}.`);
assert.match(source, /current_status = 'rejected'/);
assert.match(source, /liveCondition.*status !== "rejected"/);
assert.match(source, /family_verdict_correction/);
assert.match(source, /source_and_historical_review_preserved: true/);
assert.match(source, /markLessonProjectionsPending/);
assert.match(source, /materializeAlphaCores/);
assert.match(source, /rollback_before/);
assert.match(source, /--rollback/);
assert.doesNotMatch(source, /UPDATE\s+strategy_condition/i);

console.log(JSON.stringify({
  ok: true,
  contract: "audited_family_correction",
  strategy_targets: expectedStrategies.length,
  variant_targets: expectedVariants.length,
  rejected_only: true,
  rollback_manifest: true,
  historical_source_preserved: true
}, null, 2));
