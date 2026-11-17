import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const runner = readFileSync(resolve("services", "autonomous_loop", "runner.mjs"), "utf8");
const server = readFileSync(resolve("openclaw", "plugins", "tiro-tools", "server.mjs"), "utf8");

const refinementStart = runner.indexOf("async function generateRefinementCandidate");
const refinementEnd = runner.indexOf("\nfunction validateNearMissRefinementResponse", refinementStart);
const refinement = runner.slice(refinementStart, refinementEnd);
const deepSeekJsonStart = runner.indexOf("async function deepSeekJson");
const deepSeekJsonEnd = runner.indexOf("\nasync function deepSeekChatWithRouteFallback", deepSeekJsonStart);
const deepSeekJson = runner.slice(deepSeekJsonStart, deepSeekJsonEnd);

assert.match(
  runner,
  /failedRefinementCooldownHours:\s*numberEnv\("TIRO_AUTONOMOUS_FAILED_REFINEMENT_COOLDOWN_HOURS",\s*24\)/,
  "Normal near-miss refinements need a bounded default cooldown after failure."
);
assert.match(
  runner,
  /function rejectedNearMissToolArgs[\s\S]*?failed_refinement_cooldown_hours:\s*loopConfig\.failedRefinementCooldownHours/,
  "The normal rejected-condition selector must enable failed-refinement cooldown filtering."
);
assert.match(
  runner,
  /fetchRiskSizingAuditCondition[\s\S]*?failed_refinement_cooldown_hours:\s*loopConfig\.riskSizingFailedRefinementCooldownHours[\s\S]*?failed_refinement_stage:\s*"optimization_risk_sizing"/,
  "Risk-sizing refinements must keep their stage-specific cooldown override."
);
assert.match(
  server,
  /failed_refinement\.payload_json->>'condition_id' = sc\.condition_id[\s\S]*?failed_refinement\.created_at >= now\(\) - \(\$15::numeric \* interval '1 hour'\)/,
  "The condition query must enforce cooldown by condition and workflow-event age."
);
assert.match(refinement, /validateResponse:\s*validateRefinementResponse/);
assert.match(refinement, /validateNearMissRefinementResponse\(response, \{ requireFilterEvaluation \}\)/);
assert.match(refinement, /complete refined \.mq5 source/);
assert.doesNotMatch(refinement, /JSON\.stringify\(candidateJsonShape\(\)/);
assert.match(refinement, /attempt < 2/);
assert.match(refinement, /model\.response_validation_retry_recovered/);
assert.match(refinement, /source: response\?\.source/);
assert.doesNotMatch(refinement, /\.\.\.response,/);
assert.match(deepSeekJson, /failure_stage = "model_response_validation"/);
assert.match(deepSeekJson, /schema_validation_failed: true/);

console.log(JSON.stringify({
  ok: true,
  default_failed_refinement_cooldown_hours: 24,
  stage_specific_risk_sizing_cooldown: true,
  aligned_model_contract: true,
  bounded_shape_retry: true,
  redacted_validation_signature: true
}, null, 2));
