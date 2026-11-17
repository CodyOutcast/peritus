function boundedInteger(value, fallback, minimum, maximum) {
  const number = Number(value);
  if (!Number.isFinite(number)) return fallback;
  return Math.max(minimum, Math.min(maximum, Math.trunc(number)));
}

export function mt5RunAttemptLimit(configuredValue, overrideValue) {
  return boundedInteger(overrideValue ?? configuredValue, 2, 1, 4);
}

function optimizerGridCapacity(label, maxParameters, maxValuesPerParameter, maxPasses) {
  const parameterCount = Number(maxParameters);
  const valueCount = Number(maxValuesPerParameter);
  const passCap = Number(maxPasses);
  if (!Number.isInteger(parameterCount) || parameterCount < 0) {
    throw new Error(`${label} optimizer max parameters must be a non-negative integer.`);
  }
  if (!Number.isInteger(valueCount) || valueCount < 2) {
    throw new Error(`${label} optimizer max values per parameter must be an integer of at least 2.`);
  }
  if (!Number.isInteger(passCap) || passCap < 1) {
    throw new Error(`${label} optimizer pass cap must be a positive integer.`);
  }

  const potentialPasses = parameterCount === 0 ? 0 : valueCount ** parameterCount;
  if (!Number.isSafeInteger(potentialPasses) || potentialPasses > passCap) {
    throw new Error(
      `${label} optimizer configuration can request ${potentialPasses} passes `
      + `(${valueCount}^${parameterCount}), above its configured cap ${passCap}.`
    );
  }
  return potentialPasses;
}

export function assertOptimizerPolicyConfig(config) {
  return {
    initial_max_planned_passes: optimizerGridCapacity(
      "Initial",
      config?.maxOptimizationParameters,
      config?.maxOptimizationValuesPerParameter,
      config?.mt5OptimizerMaxPasses
    ),
    final_max_planned_passes: optimizerGridCapacity(
      "Final",
      config?.maxFinalReoptimizationParameters,
      config?.maxFinalReoptimizationValuesPerParameter,
      config?.mt5FinalOptimizerMaxPasses
    )
  };
}
