const INTEGER_PARAMETER_TYPES = new Set(["int", "long", "uint", "ulong"]);

export function limitOptimizerValues(values, defaultValue, maxValues = 5) {
  const incumbent = Number(defaultValue);
  const limit = Math.max(1, Math.trunc(Number(maxValues)) || 1);
  const candidates = [...new Set([incumbent, ...(values || []).map(Number)])]
    .filter(Number.isFinite)
    .sort((left, right) => Math.abs(left - incumbent) - Math.abs(right - incumbent) || left - right);
  return candidates.slice(0, limit).sort((left, right) => left - right);
}

export function coarseOptimizerValues(input, maxValues = 5) {
  const value = Number(input.value);
  if (!Number.isFinite(value)) return [];
  const integerType = INTEGER_PARAMETER_TYPES.has(String(input.type).toLowerCase());
  let values;
  if (/hour|minute/i.test(input.name)) {
    const maximum = /hour/i.test(input.name) ? (integerType ? 23 : 24 - 1e-6) : (integerType ? 59 : 60 - 1e-6);
    values = /hour/i.test(input.name)
      ? [-2, -1, 0, 1, 2].map((offset) => value + offset)
      : [0, 30, value];
    values = values.map((item) => integerType ? Math.round(item) : Number(item.toFixed(6)))
      .filter((item) => item >= 0 && item <= maximum);
  } else if (integerType) {
    values = centeredIntegerOptimizerValues(value, maxValues);
  } else {
    const base = Math.abs(value) || 1;
    values = [base * 0.5, base * 0.75, value, base * 1.25, base * 1.5]
      .map((item) => Number(item.toFixed(6)));
  }
  return limitOptimizerValues(values, value, maxValues);
}

// Replan before the native optimizer is launched. Lower-priority dimensions
// are narrowed first, keeping the incumbent in every requested value list.
export function boundOptimizerParameters(parameters, { defaults = {}, maxValues = 5, maxPasses = 125 } = {}) {
  const cap = Math.trunc(Number(maxPasses));
  if (!Number.isSafeInteger(cap) || cap < 1) throw new Error("Optimizer pass cap must be a positive safe integer.");
  const adjustments = [];
  const bounded = (parameters || []).map((parameter) => {
    const value = Number(defaults[parameter.name] ?? parameter.default_value ?? parameter.starting_value);
    if (!Number.isFinite(value)) throw new Error(`Optimizer incumbent is not numeric: ${parameter.name}.`);
    const values = limitOptimizerValues(parameter.values, value, maxValues);
    if (values.length !== parameter.values?.length) {
      adjustments.push({ parameter_name: parameter.name, reason: "value_cap", requested_values: parameter.values, values });
    }
    return { ...parameter, default_value: value, values };
  });
  const capacity = () => bounded.reduce((product, parameter) => {
    if (parameter.values.length < 2) return product;
    const step = optimizerRangeStep(parameter.values, parameter.type);
    return product * optimizerRangeValueCount(parameter.values[0], parameter.values.at(-1), step);
  }, 1);
  while (capacity() > cap) {
    const parameter = bounded.filter((item) => item.values.length > 1)
      .sort((left, right) => Number(right.priority || 0) - Number(left.priority || 0)
        || right.values.length - left.values.length || right.name.localeCompare(left.name))[0];
    if (!parameter) throw new Error("Optimizer grid cannot be bounded.");
    const requestedValues = parameter.values;
    parameter.values = limitOptimizerValues(requestedValues, parameter.default_value, requestedValues.length - 1);
    adjustments.push({ parameter_name: parameter.name, reason: "pass_cap", requested_values: requestedValues, values: parameter.values });
  }
  return {
    parameters: bounded.filter((parameter) => parameter.values.length > 1),
    estimated_passes: capacity(),
    adjustments
  };
}

export function centeredIntegerOptimizerValues(value, maxValues = 5) {
  const center = Math.max(1, Math.round(Number(value)));
  if (!Number.isFinite(center)) return [];
  const step = Math.max(1, Math.floor(Math.abs(center) * 0.25));
  const candidates = [...new Set([-2, -1, 0, 1, 2]
    .map((offset) => Math.max(1, center + offset * step)))];
  const limit = Math.max(2, Math.trunc(Number(maxValues)) || 2);
  return candidates
    .sort((left, right) => Math.abs(left - center) - Math.abs(right - center) || left - right)
    .slice(0, limit)
    .sort((left, right) => left - right);
}

export function optimizerRangeStep(values, type) {
  const ordered = [...new Set((Array.isArray(values) ? values : [])
    .map((value) => Number(value))
    .filter(Number.isFinite))]
    .sort((left, right) => left - right);
  if (ordered.length < 2) return null;

  const deltas = [];
  for (let index = 1; index < ordered.length; index += 1) {
    const delta = ordered[index] - ordered[index - 1];
    if (delta > 0) deltas.push(delta);
  }
  if (!deltas.length) return null;

  // ParameterSetRange only supports a uniform start/step/stop range. Using the
  // smallest gap from an irregular coarse list can invent extra optimizer
  // values and push the Cartesian grid over its configured pass budget. The
  // average-span floor guarantees that the native range is never denser than
  // the list the search planner requested.
  const span = ordered.at(-1) - ordered[0];
  const densityFloor = span / (ordered.length - 1);
  const boundedStep = Math.max(Math.min(...deltas), densityFloor);
  if (INTEGER_PARAMETER_TYPES.has(String(type || "").toLowerCase())) {
    const tolerance = Math.max(1, Math.abs(boundedStep)) * 1e-12;
    return Math.max(1, Math.ceil(boundedStep - tolerance));
  }
  return boundedStep;
}

export function optimizerRangeValueCount(start, stop, step) {
  const numericStart = Number(start);
  const numericStop = Number(stop);
  const numericStep = Number(step);
  if (![numericStart, numericStop, numericStep].every(Number.isFinite) || numericStep <= 0 || numericStop < numericStart) {
    return 0;
  }
  const quotient = (numericStop - numericStart) / numericStep;
  const nearestInteger = Math.round(quotient);
  const tolerance = Math.max(1, Math.abs(quotient)) * 1e-9;
  const intervals = Math.abs(quotient - nearestInteger) <= tolerance
    ? nearestInteger
    : Math.floor(quotient);
  return Math.max(1, intervals + 1);
}
