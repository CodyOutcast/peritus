function finiteNumber(value) {
  if (!["number", "string"].includes(typeof value) || (typeof value === "string" && !value.trim())) return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}

export function memoryHeadroomStatus(memory, {
  minFreeGb = 0.3,
  maxUsedPct = 90,
  hardMaxUsedPct = 92
} = {}) {
  const freeGb = finiteNumber(memory?.free_gb);
  const usedPct = finiteNumber(memory?.used_pct);
  const minimum = Math.max(0, Number(minFreeGb) || 0);
  const belowFreeFloor = freeGb !== null && freeGb < minimum;
  const aboveHardCap = freeGb === null && usedPct !== null && usedPct >= Number(hardMaxUsedPct);
  const aboveSoftCapWithoutFreeReading = freeGb === null && usedPct !== null && usedPct >= Number(maxUsedPct);
  const ok = !belowFreeFloor && !aboveHardCap && !aboveSoftCapWithoutFreeReading;
  return {
    ok,
    free_gb: freeGb,
    used_pct: usedPct,
    min_free_gb: minimum,
    reason: ok
      ? null
      : belowFreeFloor
        ? `memory_free_gb=${freeGb} minimum_free_gb=${minimum}`
        : `memory_used_pct=${usedPct}`
  };
}
