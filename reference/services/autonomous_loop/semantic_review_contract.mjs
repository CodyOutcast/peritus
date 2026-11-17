export const semanticCorrectnessChecks = Object.freeze([
  "strategy_logic_matches_intent",
  "api_usage_correct",
  "trade_direction_logic_correct",
  "risk_and_order_logic_correct",
  "data_and_time_rules_correct"
]);

export function semanticReviewResponseContractErrors(value) {
  const errors = [];
  for (const key of ["approved", ...semanticCorrectnessChecks]) {
    if (typeof value?.[key] !== "boolean") errors.push(`${key}: expected boolean`);
  }
  if (!Array.isArray(value?.issues)) errors.push("issues: expected array");
  else value.issues.forEach((issue, index) => {
    if (!issue || typeof issue !== "object" || Array.isArray(issue)
      || typeof issue.message !== "string" || !issue.message.trim()) {
      errors.push(`issues[${index}]: expected an object with a non-empty evidenced message`);
    }
  });
  if (Array.isArray(value?.direction_bearing_mechanisms)) {
    value.direction_bearing_mechanisms.forEach((mechanism, index) => {
      if (typeof mechanism?.directional_magnitude_threshold_required !== "boolean") {
        errors.push(`direction_bearing_mechanisms[${index}].directional_magnitude_threshold_required: expected boolean`);
      }
    });
  }
  if (typeof value?.summary !== "string" || !value.summary.trim()) errors.push("summary: expected non-empty string");
  if (!["high", "medium", "low"].includes(value?.confidence)) errors.push("confidence: expected high, medium or low");
  // A negative verdict must supply evidence, rather than trigger blind source repair.
  if (errors.length === 0 && ["approved", ...semanticCorrectnessChecks].some((key) => value[key] === false)
    && value.issues.length === 0) errors.push("negative verdict requires an evidenced issue");
  return errors;
}

export function repairTransportRetryDelay(error, attempt) {
  if (attempt !== 0 || error?.retryable === false || error?.route_fallback_exhausted === true) return null;
  const transientStage = ["transport", "response_body_read"].includes(error?.failure_stage);
  const transientHttp = error?.failure_stage === "http_response"
    && [408, 429, 500, 502, 503, 504].includes(Number(error?.http_status));
  if (!transientStage && !transientHttp) return null;
  const retryAfter = Math.max(0, Number(error?.retry_after_ms) || 0);
  if (retryAfter > 30000) return null;
  return Math.max(1000, retryAfter);
}
