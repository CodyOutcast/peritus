import assert from "node:assert/strict";
import { summarizeForwardFailureEvidence, FORWARD_FAILURE_COOLDOWN_MS } from "../../services/autonomous_loop/forward_failure_rotation.mjs";
import { selectExploitSearchCell, selectCoverageSearchCell, selectMechanismDiscoverySearchCell } from "../../services/autonomous_loop/search_allocation_policy.mjs";

const nowMs = Date.parse("2026-10-17T03:00:00Z");
const row = (id, minutes, outcome = "rejected", extra = {}) => ({ asset: "USDJPY", timeframe: "H1",
  strategy_family: "volatility", strategy_id: `S${id}`, alpha_core_hash: `core${id}`,
  completed_at: new Date(nowMs - minutes * 60000).toISOString(), outcome, ...extra });
const key = "USDJPY|H1|volatility";
const failures = Array.from({ length: 5 }, (_, i) => row(i, i + 1));
const evidence = summarizeForwardFailureEvidence(failures, nowMs).get(key);
assert.equal(evidence.distinct_hypotheses, 5);
assert.ok(Date.parse(evidence.cooldown_until) > nowMs);
assert.equal(summarizeForwardFailureEvidence(failures.slice(0, 4), nowMs).get(key).cooldown_until, null);
assert.equal(summarizeForwardFailureEvidence(Array.from({ length: 12 }, (_, i) => row(1, i + 1)), nowMs).get(key).distinct_hypotheses, 1);
assert.equal(summarizeForwardFailureEvidence(Array.from({ length: 12 }, (_, i) => row(1, i + 1, "rejected", { alpha_core_hash: null })), nowMs).get(key).distinct_hypotheses, 1);
assert.equal(summarizeForwardFailureEvidence([...failures, row(9, 0, "forward_passed")], nowMs).get(key).cooldown_until, null);
assert.equal(summarizeForwardFailureEvidence([...failures, row(0, 0, "forward_passed")], nowMs).get(key).cooldown_until, null);
assert.equal(summarizeForwardFailureEvidence([...failures.slice(0, 4), row(9, 0, "failed")], nowMs).get(key).cooldown_until, null);
assert.equal(summarizeForwardFailureEvidence(failures, nowMs + FORWARD_FAILURE_COOLDOWN_MS).get(key).cooldown_until, null);
assert.equal(summarizeForwardFailureEvidence([...failures, row(9, -60, "forward_passed")], nowMs).get(key).passed, 0, "Future events cannot reset evidence.");

const cells = [{ cell_id: key, asset: "USDJPY", score: 100, forward_failure_evidence: evidence },
  { cell_id: "XAUUSD|M15|breakout", asset: "XAUUSD", score: 10 }];
const rotated = selectExploitSearchCell({ cells, nowMs });
assert.equal(rotated.cell_id, cells[1].cell_id, "Forward failure rotation must work even outside the duplicate score band.");
assert.equal(rotated.reason, "forward_failure_rotation");
assert.equal(rotated.leader_cell_id, key);
assert.equal(selectExploitSearchCell({ cells, nowMs: nowMs + FORWARD_FAILURE_COOLDOWN_MS }).cell_id, key);
assert.equal(selectExploitSearchCell({ cells: cells.map(c => ({ ...c, forward_failure_evidence: null })), nowMs }).cell_id, key);
const allCooling = selectExploitSearchCell({ cells: [cells[0]], nowMs });
assert.equal(allCooling.mode, "mechanism_discovery");
assert.equal(allCooling.reason, "forward_failure_all_cells_discovery");
assert.equal(selectExploitSearchCell({ cells: [], nowMs }), null);
assert.equal(selectCoverageSearchCell({ allocationNumber: 1, coveragePct: 100, symbols: ["USDJPY"], timeframes: ["H1"], families: ["volatility"] }).cell_id, key);
assert.equal(selectMechanismDiscoverySearchCell({ cells: [cells[0]] }).cell_id, key);
console.log(JSON.stringify({ ok: true, independent_hypotheses_only: true, technical_failures_excluded: true,
  successful_evidence_resets: true, temporary_rotation: true, coverage_and_discovery_preserved: true }));
