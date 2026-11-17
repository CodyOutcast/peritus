import {
  canonicalOptimizationParameterName,
  isBetterOptimizationDiagnosticRow,
  isBetterOptimizationPromotionRow,
  isOptimizationNearMissRow,
  isOptimizationRiskSizingRow,
  optimizationDiagnosticTier
} from "../../services/autonomous_loop/optimization_selection.mjs";

const loopConfig = {
  optimizationMinTradeCount: 400,
  nearMissOptimizationMinProfitFactor: 1.2,
  maxRelativeDrawdownPct: 40,
  riskSizingDrawdownMaxMultiplier: 2,
  riskSizingMaxRelativeDrawdownPct: 0
};

const lowTradeSpike = {
  metrics: {
    profit_factor: 30,
    trade_count: 20,
    robust_factor: 129.69
  },
  passed_gates: false
};

const promotionEligible = {
  metrics: {
    profit_factor: 1.35,
    trade_count: 420,
    robust_factor: 7.98
  },
  passed_gates: true
};

const nearMiss = {
  metrics: {
    profit_factor: 1.28,
    trade_count: 420,
    robust_factor: 5.74
  },
  passed_gates: false
};

const drawdownOnlyMiss = {
  metrics: {
    profit_factor: 1.42,
    trade_count: 610,
    robust_factor: 10.38,
    relative_drawdown_pct: 58
  },
  passed_gates: false
};

if (isBetterOptimizationPromotionRow(lowTradeSpike, null)) {
  throw new Error("Low-trade RF spike must not be promotion-eligible.");
}

if (!isBetterOptimizationPromotionRow(promotionEligible, lowTradeSpike)) {
  throw new Error("Promotion-eligible row must beat a low-trade spike for optimized selection.");
}

if (!isOptimizationNearMissRow(nearMiss, loopConfig)) {
  throw new Error("A near-floor profitable candidate should remain near-miss evidence.");
}

if (isOptimizationNearMissRow(lowTradeSpike, loopConfig)) {
  throw new Error("Tiny-sample PF spike must not become near-miss evidence.");
}

if (!isBetterOptimizationDiagnosticRow(nearMiss, lowTradeSpike, loopConfig)) {
  throw new Error("Near-miss evidence should be preferred over a tiny-sample PF spike.");
}

if (optimizationDiagnosticTier(lowTradeSpike, loopConfig) >= optimizationDiagnosticTier(nearMiss, loopConfig)) {
  throw new Error("Diagnostic tier should rank near-miss evidence above tiny samples.");
}

if (!isOptimizationRiskSizingRow(drawdownOnlyMiss, loopConfig)) {
  throw new Error("Drawdown-only optimization failures should be risk-sizing diagnostic evidence.");
}

if (isOptimizationNearMissRow(drawdownOnlyMiss, loopConfig)) {
  throw new Error("Drawdown-only failures must not be treated as ordinary clean near misses.");
}

if (!isBetterOptimizationDiagnosticRow(drawdownOnlyMiss, lowTradeSpike, loopConfig)) {
  throw new Error("Risk-sizing diagnostics should beat tiny-sample PF spikes.");
}

const mqlInputs = [
  { name: "EntryStartHour", type: "int" },
  { name: "EntryEndHour", type: "int" },
  { name: "ExitHour", type: "int" }
];

if (canonicalOptimizationParameterName("entry_start_hour", mqlInputs) !== "EntryStartHour") {
  throw new Error("MT5 optimizer row params must map normalized parser keys back to canonical MQL input names.");
}

if (canonicalOptimizationParameterName("Entry End Hour", mqlInputs) !== "EntryEndHour") {
  throw new Error("Spaced optimizer row params must map back to canonical MQL input names.");
}

if (canonicalOptimizationParameterName("recovery_factor", mqlInputs) !== null) {
  throw new Error("Optimizer metrics must not be mistaken for tunable MQL inputs.");
}

console.log(JSON.stringify({
  ok: true,
  low_trade_spike_promotion_eligible: isBetterOptimizationPromotionRow(lowTradeSpike, null),
  near_miss_tier: optimizationDiagnosticTier(nearMiss, loopConfig),
  risk_sizing_tier: optimizationDiagnosticTier(drawdownOnlyMiss, loopConfig),
  low_trade_spike_tier: optimizationDiagnosticTier(lowTradeSpike, loopConfig),
  normalized_parameter_name: canonicalOptimizationParameterName("entry_start_hour", mqlInputs)
}, null, 2));
