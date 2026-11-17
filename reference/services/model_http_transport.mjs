import { request } from "undici";
import { randomUUID } from "node:crypto";

// Avoid native fetch's hidden 300-second headers limit. Caller abort bounds total time.
export async function modelHttpRequest(url, { timeoutMs = 180000, ...options } = {}) {
  const response = await request(url, {
    ...options,
    headersTimeout: timeoutMs,
    bodyTimeout: timeoutMs,
    maxRedirections: 0
  });
  return {
    status: response.statusCode,
    ok: response.statusCode >= 200 && response.statusCode < 300,
    headers: new Headers(response.headers),
    headers_received_at: Date.now(),
    text: () => response.body.text()
  };
}

export function isRetryableModelProviderFailure(error) {
  if (error?.route_fallback_exhausted || error?.retryable === false) return false;
  return ["transport", "response_body_read", "provider_envelope_parse"].includes(error?.failure_stage)
    || [408, 409, 425, 429, 500, 502, 503, 504].includes(Number(error?.http_status));
}

export function parseModelProviderEnvelope(text) {
  try {
    const json = JSON.parse(text);
    const choice = json?.choices?.[0];
    if (!json || typeof json !== "object" || Array.isArray(json)
      || !Array.isArray(json.choices) || !choice || typeof choice !== "object" || Array.isArray(choice)) {
      throw new Error("Missing completion choice.");
    }
    return json;
  } catch {
    const error = new Error("Model provider returned an invalid completion envelope.");
    error.failure_stage = "provider_envelope_parse";
    throw error;
  }
}

// Shared by the worker and management API. State is bounded to their configured routes.
export function createModelProviderFallback({ now = Date.now } = {}) {
  const states = new Map();
  const windowMs = 10 * 60 * 1000;
  const cooldownMs = 5 * 60 * 1000;
  return async function run(modelConfig, attempt, { onAttempt = () => {}, onFallback = () => {}, onRecovered = () => {} } = {}) {
    modelConfig = { ...modelConfig, operation_id: modelConfig.operation_id || randomUUID() };
    const fallback = modelConfig.route_fallback;
    const key = `${modelConfig.base_url}:${modelConfig.model}`;
    const state = states.get(key) || { failures: [], until: 0, probing: false };
    if (modelConfig.provider === "deepinfra") states.set(key, state);
    const bypass = modelConfig.provider === "deepinfra" && fallback && (state.until > now() || state.probing);
    const probe = modelConfig.provider === "deepinfra" && !bypass && state.until > 0;
    async function call(config) {
      const attemptKey = `${config.base_url}:${config.model}`;
      const attemptState = config.provider === "deepinfra"
        ? states.get(attemptKey) || { failures: [], until: 0, probing: false }
        : null;
      if (attemptState) states.set(attemptKey, attemptState);
      onAttempt(config);
      try {
        const payload = await attempt(config);
        if (config.provider === "deepinfra") {
          // A successful transport followed by a completion/schema error is not an outage.
          Object.assign(attemptState, { failures: [], until: 0 });
        }
        return { payload, modelConfig: config };
      } catch (error) {
        error.model_provider ||= config.provider;
        if (error.failure_stage === "http_response" && !isRetryableModelProviderFailure(error)) error.retryable = false;
        if (config.provider === "deepinfra") {
          if (isRetryableModelProviderFailure(error)) {
            attemptState.failures = attemptState.failures.filter(time => now() - time <= windowMs).concat(now()).slice(-3);
            if (probe || attemptState.failures.length >= 3) attemptState.until = now() + cooldownMs;
          } else if (["model_completion", "model_json_parse", "model_response_validation"].includes(error.failure_stage)) {
            Object.assign(attemptState, { failures: [], until: 0 });
          }
        }
        throw error;
      }
    }
    if (probe) state.probing = true;
    try {
      if (!bypass) {
        try { return await call(modelConfig); }
        catch (error) {
          if (!fallback || !isRetryableModelProviderFailure(error)) throw error;
          onFallback(modelConfig, fallback, error, "provider_failure");
        }
      } else {
        onFallback(modelConfig, fallback, null, "provider_cooldown");
      }
      const fallbackConfig = { ...modelConfig, ...fallback, route_fallback: null, fallback_from_provider: modelConfig.provider };
      try {
        const result = await call(fallbackConfig);
        onRecovered(fallbackConfig);
        return result;
      } catch (error) {
        // Outer task retries may repair output, but must not restart an exhausted provider chain.
        error.route_fallback_exhausted = true;
        error.retryable = false;
        throw error;
      }
    } finally {
      if (probe) state.probing = false;
    }
  };
}

export const modelProviderFallback = createModelProviderFallback();

// Allow-listed codes only; never log nested messages, URLs or headers.
export function modelTransportErrorCode(error) {
  const seen = new Set();
  for (let current = error; current && !seen.has(current); current = current.cause) {
    seen.add(current);
    const code = String(current.code || current.name || "");
    if (/^(UND_ERR_[A-Z_]+|E[A-Z0-9_]+|AbortError|TimeoutError)$/.test(code)) return code;
  }
  return "UNKNOWN_TRANSPORT_ERROR";
}
