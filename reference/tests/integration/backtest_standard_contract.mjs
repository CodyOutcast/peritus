import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const read = (path) => readFileSync(resolve(path), "utf8");
const runner = read("services/autonomous_loop/runner.mjs");
const tools = read("openclaw/plugins/tiro-tools/server.mjs");
const pipeline = read("scripts/run_backtest_pipeline.mjs");
const template = read("templates/mql5/tiro_strategy_template.mq5");
const primitive = read("templates/mql5/primitives/core_helpers.mq5");
const environment = JSON.parse(read("config/environment.json"));

assert.match(runner, /const defaultAutonomousDeposit = 10000;/);
assert.match(runner, /const defaultTestStandardVersion = "10k_v1";/);
assert.match(runner, /defaultTestStandardVersion.*requires TIRO_AUTONOMOUS_DEPOSIT=/);
assert.equal((runner.match(/\.\.\.testStandardParseArgs\(loopConfig\)/g) || []).length, 5);
assert.match(runner, /required_initial_deposit: loopConfig\.deposit/);
assert.match(runner, /condition\.test_standard_rebaseline_selected/);
assert.match(runner, /conditionEvidenceMatchesTestStandard/);
assert.match(runner, /version === expected\.test_standard_version/);
assert.match(runner, /status: passed \? "broad_approved" : "rejected"/);

assert.match(tools, /deposit: z\.number\(\)\.default\(10000\)/);
assert.match(tools, /initial_deposit_standard_mismatch/);
assert.match(tools, /no_complete_fresh_same_standard_parsed_evidence/);
assert.match(tools, /test_standard_version: z\.string\(\)\.min\(1\)\.optional\(\)/);
assert.match(tools, /const versionMismatch = Boolean\(test_standard_version\) && evidenceStandardVersion !== test_standard_version;/);

assert.match(pipeline, /raw\.deposit \|\| 10000/);
assert.match(pipeline, /must use test_standard_version=10k_v1 with deposit=10000/);
assert.equal(environment.default_deposit, 10000);

for (const source of [template, primitive]) {
  assert.match(source, /lots\s*=\s*MathMax\s*\(\s*lots\s*,\s*minLot\s*\)\s*;/);
  assert.doesNotMatch(source, /if\s*\(\s*lots\s*<\s*minLot\s*\)\s*return\s+0/);
}

console.log(JSON.stringify({
  ok: true,
  test_standard_version: "10k_v1",
  initial_deposit: 10000,
  same_standard_promotion_gate: true,
  same_standard_weekly_backfill: true,
  canonical_minimum_lot_floor_preserved: true
}, null, 2));
