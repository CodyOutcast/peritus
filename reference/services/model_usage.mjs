export function deepSeekCompatibleActualUsage(responseJson) {
  const usage = responseJson?.usage || {};
  const providerReportedCostUsd = finiteNonNegative(
    usage.estimated_cost
      ?? usage.estimated_cost_usd
      ?? responseJson?.inference_status?.cost
  );

  return {
    provider_request_id: responseJson?.id || responseJson?.request_id || null,
    usage: compactUsage({
      request_units: 1,
      input_tokens: usage.prompt_tokens,
      input_cache_hit_tokens: usage.prompt_cache_hit_tokens
        ?? usage.prompt_tokens_details?.cached_tokens,
      input_cache_miss_tokens: usage.prompt_cache_miss_tokens,
      output_tokens: usage.completion_tokens,
      reasoning_tokens: usage.completion_tokens_details?.reasoning_tokens,
      total_tokens: usage.total_tokens,
      provider_reported_cost_usd: providerReportedCostUsd
    })
  };
}

function compactUsage(value) {
  return Object.fromEntries(
    Object.entries(value).filter(([, item]) => item !== undefined && item !== null)
  );
}

function finiteNonNegative(value) {
  if (value === undefined || value === null || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}
