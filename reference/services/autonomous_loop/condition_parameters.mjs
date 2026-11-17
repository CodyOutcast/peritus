// A condition's measured baseline takes precedence over the shared source's
// authoring defaults. Selected parameters then take precedence at later stages.
export function conditionInputParameters(inputs, condition, stage = "broad") {
  const parameters = Object.fromEntries(inputs.map(input => [input.name, input.value]));
  const maps = [condition?.default_parameters_json?.inputs];
  if (["optimization", "forward", "final", "refinement"].includes(stage)) maps.push(condition?.optimized_parameters_json);
  if (["final", "refinement"].includes(stage)) maps.push(condition?.final_parameters_json);
  for (const values of maps) {
    if (!values) continue;
    for (const [name, value] of Object.entries(values)) {
      const input = inputs.find(item => item.name === name);
      if (!input) {
        const manifests = [condition?.default_parameters_json?.parameter_manifest, condition?.parameter_manifest_json];
        // Old evidence is discarded by the existing standard-rebaseline flow.
        // Obsolete names cannot be sent to MT5 or carried into its new evidence.
        if (stage === "rebaseline" && !manifests.some(manifest => manifest?.research_plan || manifest?.research_plan_provenance)) continue;
        throw new Error(`Condition parameter is absent from its source: ${name}`);
      }
      assertConditionInputValue(input, value);
      parameters[name] = value;
    }
  }
  return parameters;
}

export function assertConditionInputValue(input, value) {
  const type = input.type;
  const valid = type === "bool" ? typeof value === "boolean"
    : type === "string" ? typeof value === "string"
    : typeof value === "number" && Number.isFinite(value)
      && (!["int", "long", "uint", "ulong"].includes(type) || Number.isSafeInteger(value))
      && (!["uint", "ulong"].includes(type) || value >= 0);
  if (!valid) throw new Error(`Invalid condition parameter value: ${input.name}`);
}

export function validateCrossConditionParameters(response, inputs, allowedNames, { requireDiagnosis = false } = {}) {
  const responseKeys = requireDiagnosis ? ["parameters", "change_rationale", "mismatch_diagnosis"] : ["parameters", "change_rationale"];
  if (!response || Object.keys(response).some(key => !responseKeys.includes(key))) {
    throw new Error("Cross-condition adaptation must return only parameters and change_rationale.");
  }
  const values = response?.parameters;
  if (!values || typeof values !== "object" || Array.isArray(values) || !Object.keys(values).length
      || typeof response.change_rationale !== "string" || !response.change_rationale.trim()) {
    throw new Error("Cross-condition adaptation requires justified parameter changes.");
  }
  let changed = 0;
  for (const [name, value] of Object.entries(values)) {
    const input = inputs.find(item => item.name === name);
    if (!input || !allowedNames.has(name)) throw new Error(`Cross-condition adaptation cannot change input: ${name}`);
    assertConditionInputValue(input, value);
    // Plural units describe durations (e.g. RangeMinutes, PivotMaxAgeMinutes),
    // not clock components such as SessionHour or EntryStartMinute.
    if (/(?:hours|minutes)$/i.test(name) && value <= 0) throw new Error(`Invalid duration input: ${name}`);
    if (/(?:hour|minute)$/i.test(name) && (value < 0 || value >= (/hour$/i.test(name) ? 24 : 60))) throw new Error(`Invalid session input: ${name}`);
    if (/period|lookback|bars/i.test(name) && value < 1) throw new Error(`Invalid lookback input: ${name}`);
    if (value !== input.value) changed += 1;
  }
  if (!changed) throw new Error("Cross-condition adaptation must change a permitted input; do not repeat the baseline.");
  if (changed > 3) throw new Error("Cross-condition adaptation may change at most three thesis inputs.");
  if (requireDiagnosis) {
    const diagnosis = response.mismatch_diagnosis;
    if (!diagnosis || Object.keys(diagnosis).some(key => !["kind","observed_evidence","expected_effect"].includes(key))
      || !["session_alignment","horizon_scale","volatility_scale"].includes(diagnosis.kind)
      || typeof diagnosis.observed_evidence !== "string" || !diagnosis.observed_evidence.trim()
      || typeof diagnosis.expected_effect !== "string" || !diagnosis.expected_effect.trim()) {
      throw new Error("Cross-condition adaptation requires an observed settings mismatch and its expected effect.");
    }
  }
  return response;
}
