import { createHash } from "node:crypto";

export function approvedSourceVerification(source, strategyFamily = "") {
  const canonical = String(source || "").endsWith("\n") ? String(source || "") : `${source}\n`;
  return {
    approved: true,
    verified_at: new Date().toISOString(),
    source_sha256: createHash("sha256").update(canonical).digest("hex"),
    compiler: {
      clean: true,
      errors: 0,
      warnings: 0,
      diagnostic_lines: []
    },
    static_analysis: {
      ok: true,
      findings: [],
      documentation_evidence: []
    },
    documentation: {
      official_catalog: [],
      mcp: { ok: false, skipped: true, reason: "test_fixture" }
    },
    model_review: {
      approved: true,
      confidence: "high",
      strategy_logic_matches_intent: true,
      api_usage_correct: true,
      trade_direction_logic_correct: true,
      risk_and_order_logic_correct: true,
      data_and_time_rules_correct: true,
      observed_strategy_logic: "Test fixture source.",
      ...(strategyFamily
        ? {
          observed_strategy_family: strategyFamily,
          strategy_family_matches_source: true
        }
        : {}),
      api_assessments: [],
      issues: [],
      summary: "Approved verification fixture for persistence contract testing."
    }
  };
}
