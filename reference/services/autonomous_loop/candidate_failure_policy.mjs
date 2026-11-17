export function terminalCandidateFailure(error, { errorCode, stage } = {}) {
  const source = error instanceof Error ? error : new Error(String(error || "Candidate processing failed."));
  if (source.tiro_failure_scope === "candidate" && source.terminal === true) return source;
  const wrapped = new Error(source.message, { cause: source });
  wrapped.name = "TerminalCandidateFailure";
  wrapped.stack = source.stack || wrapped.stack;
  wrapped.purpose = source.purpose || null;
  wrapped.finish_reason = source.finish_reason || null;
  wrapped.failure_stage = source.failure_stage || null;
  for (const key of ["model_provider", "max_tokens", "max_tokens_env", "model_response_signature", "model_request_signature", "request_signature", "signature", "http_status", "retry_after_ms"]) {
    if (source[key] !== undefined) wrapped[key] = source[key];
  }
  wrapped.tiro_failure_scope = "candidate";
  wrapped.tiro_error_code = String(errorCode || "candidate_processing_failed");
  wrapped.tiro_failure_stage = String(stage || "candidate_processing");
  wrapped.terminal = true;
  return wrapped;
}

export function terminalCandidateFailureDetails(error) {
  if (error?.tiro_failure_scope !== "candidate" || error?.terminal !== true) return null;
  return {
    error_code: String(error.tiro_error_code || "candidate_processing_failed"),
    failure_stage: String(error.tiro_failure_stage || "candidate_processing"),
    terminal: true
  };
}
