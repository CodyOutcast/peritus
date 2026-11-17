import {
  auditToolOutcomeOk,
  broadConditionPriority,
  buildConditionAlphaSignature,
  desiredLifecycleStatus,
  hasRunnableAgentActionIntent,
  isBetterFinalCandidate,
  localReoptimizationValues,
  normalizeTransferabilityScope,
  selectBroadCondition,
  selectForwardCondition,
  selectInitialScoutCells
} from "../../services/autonomous_loop/workflow_policy.mjs";

if (!auditToolOutcomeOk({ ok: true, data: { ok: true } })) {
  throw new Error("A successful audit transport and payload must pass.");
}
if (auditToolOutcomeOk({ ok: true, data: { ok: false } })) {
  throw new Error("A successful transport must not mask a failed audit payload.");
}
if (auditToolOutcomeOk({ ok: false, data: { ok: true } })) {
  throw new Error("A failed audit transport must not pass.");
}

if (desiredLifecycleStatus("rejected", ["rejected", "broad_approved"]) !== "candidate") {
  throw new Error("A strategy with pending condition work must remain candidate.");
}
if (desiredLifecycleStatus("candidate", ["rejected", "stored_for_review"]) !== "under_review") {
  throw new Error("Any stored-for-review condition must promote the automated lifecycle.");
}
if (desiredLifecycleStatus("active", ["rejected"]) !== "active") {
  throw new Error("Automated reconciliation must preserve human-controlled active status.");
}
if (desiredLifecycleStatus("candidate", ["rejected", "rejected"]) !== "rejected") {
  throw new Error("A strategy may be rejected only after all conditions are rejected.");
}

const hourValues = localReoptimizationValues({ name: "EntryStartHour", type: "int" }, 8, 3);
if (JSON.stringify(hourValues) !== JSON.stringify([7, 8, 9])) {
  throw new Error(`Unexpected local hour neighborhood: ${JSON.stringify(hourValues)}`);
}

const incumbent = {
  passed_gates: true,
  metrics: { robust_factor: 8, profit_factor: 1.4, trade_count: 500, relative_drawdown_pct: 8 }
};
const stronger = {
  passed_gates: true,
  metrics: { robust_factor: 9, profit_factor: 1.35, trade_count: 520, relative_drawdown_pct: 9 }
};
const failedSpike = {
  passed_gates: false,
  metrics: { robust_factor: 30, profit_factor: 2.5, trade_count: 80, relative_drawdown_pct: 2 }
};
const weakerPassingCandidate = {
  passed_gates: true,
  metrics: { robust_factor: 7, profit_factor: 1.6, trade_count: 700, relative_drawdown_pct: 5 }
};
if (!isBetterFinalCandidate(stronger, incumbent)) {
  throw new Error("Final re-optimization must prefer the stronger gate-passing robust factor.");
}
if (isBetterFinalCandidate(failedSpike, incumbent)) {
  throw new Error("A final candidate that fails hard gates must never be selected.");
}
if (isBetterFinalCandidate(weakerPassingCandidate, incumbent)) {
  throw new Error("A weaker gate-passing optimizer row must not replace a stronger final baseline or incumbent.");
}

if (!hasRunnableAgentActionIntent("strategy_idea_research") || hasRunnableAgentActionIntent("unknown_intent")) {
  throw new Error("Runnable queued action intent classification is incorrect.");
}

if (normalizeTransferabilityScope("all conditions") !== "universal_candidate") {
  throw new Error("Transferability scope aliases must normalize to the canonical policy keys.");
}

const scoutSymbols = ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "USTEC", "US500", "US30", "BTCUSD"];
const scoutTimeframes = ["M5", "M10", "M15", "M30", "H1"];
const cellKey = (cell) => `${cell.asset}_${cell.timeframe}`;

const conditionScout = selectInitialScoutCells({
  candidate: { symbol: "EURUSD", timeframe: "M15", transferability_scope: "condition_specific" },
  symbols: scoutSymbols,
  timeframes: scoutTimeframes,
  maxCells: 5
});
if (conditionScout.map(cellKey).join(",") !== "EURUSD_M15") {
  throw new Error(`Condition-specific scope must test only the primary scout: ${JSON.stringify(conditionScout)}`);
}

const assetScout = selectInitialScoutCells({
  candidate: { symbol: "XAUUSD", timeframe: "M15", transferability_scope: "asset_specific" },
  symbols: scoutSymbols,
  timeframes: scoutTimeframes,
  maxCells: 5
});
if (assetScout.map(cellKey).join(",") !== "XAUUSD_M15,XAUUSD_M10,XAUUSD_M30") {
  throw new Error(`Asset-specific scope must test adjacent timeframes on the same asset: ${JSON.stringify(assetScout)}`);
}

const timeframeScout = selectInitialScoutCells({
  candidate: { symbol: "GBPUSD", timeframe: "M15", transferability_scope: "timeframe_specific", transferability_rationale: "Scale-normalized completed-bar structure across liquid markets." },
  symbols: scoutSymbols,
  timeframes: scoutTimeframes,
  maxCells: 4
});
if (timeframeScout.map(cellKey).join(",") !== "GBPUSD_M15,EURUSD_M15,XAUUSD_M15,USDJPY_M15") {
  throw new Error(`Timeframe-specific scope must test representative assets on the same timeframe: ${JSON.stringify(timeframeScout)}`);
}

const universalScout = selectInitialScoutCells({
  candidate: { symbol: "EURUSD", timeframe: "M5", transferability_scope: "universal_candidate", transferability_rationale: "Scale-normalized completed-bar structure across liquid markets." },
  symbols: scoutSymbols,
  timeframes: scoutTimeframes,
  maxCells: 5
});
if (universalScout.map(cellKey).join(",") !== "EURUSD_M5,EURUSD_M15,XAUUSD_M15,USDJPY_H1,USTEC_M15") {
  throw new Error(`Universal scope must use a small diversity basket after the primary scout: ${JSON.stringify(universalScout)}`);
}

const restrictedScout = selectInitialScoutCells({
  candidate: { symbol: "EURUSD", timeframe: "M15", transferability_scope: "universal_candidate", transferability_rationale: "Scale-normalized completed-bar structure across liquid markets." },
  symbols: ["XAUUSD"],
  timeframes: ["M5"],
  maxCells: 5
});
if (restrictedScout.map(cellKey).join(",") !== "XAUUSD_M5") {
  throw new Error(`Initial scout selection must respect configured symbols/timeframes and fall back safely: ${JSON.stringify(restrictedScout)}`);
}

const now = Date.parse("2026-06-25T06:00:00.000Z");
const weakFresh = {
  condition_id: "weak-fresh",
  broad_profit_factor: 1.11,
  broad_robust_factor: 3,
  broad_trade_count: 900,
  updated_at: "2026-06-25T05:00:00.000Z"
};
const strongFresh = {
  condition_id: "strong-fresh",
  broad_profit_factor: 1.45,
  broad_robust_factor: 10,
  broad_trade_count: 700,
  updated_at: "2026-06-25T04:00:00.000Z"
};
if (selectBroadCondition([weakFresh, strongFresh], now)?.condition_id !== "strong-fresh") {
  throw new Error("Broad-condition selection must prefer stronger evidence within the normal lane.");
}

const aged = {
  ...weakFresh,
  condition_id: "aged",
  updated_at: "2026-06-21T05:00:00.000Z"
};
if (!broadConditionPriority(aged, now).aged || selectBroadCondition([strongFresh, aged], now)?.condition_id !== "aged") {
  throw new Error("Broad-condition aging protection must prevent starvation after 72 hours.");
}

const optimizedConditions = [
  {
    condition_id: "strategy-a-weaker",
    strategy_id: "strategy-a",
    asset: "EURUSD",
    in_sample_robust_factor: 5,
    in_sample_profit_factor: 1.4,
    in_sample_trade_count: 500
  },
  {
    condition_id: "strategy-a-stronger",
    strategy_id: "strategy-a",
    asset: "EURUSD",
    in_sample_robust_factor: 7,
    in_sample_profit_factor: 1.5,
    in_sample_trade_count: 450
  },
  {
    condition_id: "strategy-b",
    strategy_id: "strategy-b",
    asset: "EURUSD",
    in_sample_robust_factor: 4,
    in_sample_profit_factor: 1.35,
    in_sample_trade_count: 600
  }
];
const blockedForward = selectForwardCondition(optimizedConditions, [{
  condition_id: "strategy-a-pending",
  strategy_id: "strategy-a",
  asset: "EURUSD"
}]);
if (blockedForward.selected?.condition_id !== "strategy-b") {
  throw new Error("A complete strategy/asset cohort must remain forward-testable while another cohort is still optimizing.");
}
if (blockedForward.rejected.length !== 0 || blockedForward.blocked.length !== 2) {
  throw new Error("Incomplete cohorts must not select or reject an in-sample winner prematurely.");
}
const completedForward = selectForwardCondition(optimizedConditions, []);
if (completedForward.selected?.condition_id !== "strategy-a-stronger") {
  throw new Error("Forward selection must choose the strongest result after its strategy/asset cohort is complete.");
}
if (!completedForward.rejected.some((condition) => condition.condition_id === "strategy-a-weaker")) {
  throw new Error("The weaker condition in a completed cohort must be superseded.");
}
if (completedForward.rejected.some((condition) => condition.condition_id === "strategy-b")) {
  throw new Error("Conditions from different strategies must never supersede each other solely because they share an asset.");
}

const alphaSignature = buildConditionAlphaSignature({
  condition: {
    asset: "usdjpy",
    timeframe: "h1",
    strategy_family: "breakout",
    variant_name: "V3",
    change_rationale: "Preserve the breakout thesis."
  },
  metadata: {
    alpha_signature: {
      reference_structure: "prior completed daily range",
      entry_trigger: "completed bar closes beyond the range",
      directional_behavior: "bidirectional trend continuation",
      exits: ["completed-bar return inside the broken range"]
    }
  },
  filters: ["ADX"]
});
if (alphaSignature.asset !== "USDJPY" || alphaSignature.timeframe !== "H1" || alphaSignature.filters[0] !== "ADX") {
  throw new Error(`Condition alpha signature construction is invalid: ${JSON.stringify(alphaSignature)}`);
}
if (
  alphaSignature.reference_structure !== "prior completed daily range"
  || alphaSignature.entry_trigger !== "completed bar closes beyond the range"
  || alphaSignature.directional_behavior !== "bidirectional trend continuation"
  || alphaSignature.exits[0] !== "completed-bar return inside the broken range"
) {
  throw new Error(`Condition alpha signature lost V2 core/exit semantics: ${JSON.stringify(alphaSignature)}`);
}

console.log(JSON.stringify({
  ok: true,
  audit_payload_failure_propagated: !auditToolOutcomeOk({ ok: true, data: { ok: false } }),
  hour_values: hourValues,
  pending_lifecycle: desiredLifecycleStatus("rejected", ["rejected", "broad_approved"]),
  broad_selection: selectBroadCondition([weakFresh, strongFresh], now)?.condition_id,
  aged_selection: selectBroadCondition([strongFresh, aged], now)?.condition_id,
  transferability_scouts: {
    condition_specific: conditionScout.map(cellKey),
    asset_specific: assetScout.map(cellKey),
    timeframe_specific: timeframeScout.map(cellKey),
    universal_candidate: universalScout.map(cellKey)
  },
  forward_selection: completedForward.selected?.condition_id,
  blocked_forward_count: blockedForward.blocked.length,
  alpha_signature: alphaSignature
}, null, 2));
