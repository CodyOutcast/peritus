import { memoryHeadroomStatus } from "../../services/mt5_tools/resource_guard.mjs";

const lowFreeMemory = memoryHeadroomStatus({ used_pct: 94, free_gb: 0.29 }, { minFreeGb: 0.3 });
if (lowFreeMemory.ok || !/memory_free_gb=0\.29/.test(lowFreeMemory.reason || "")) {
  throw new Error(`Free memory below 0.3 GB must block MT5: ${JSON.stringify(lowFreeMemory)}`);
}

const healthy = memoryHeadroomStatus({ used_pct: 94, free_gb: 0.3 }, { minFreeGb: 0.3 });
if (!healthy.ok) throw new Error(`Healthy MT5 memory headroom was rejected: ${JSON.stringify(healthy)}`);

const fallbackHardCap = memoryHeadroomStatus({ used_pct: 93 }, { minFreeGb: 0.3, hardMaxUsedPct: 92 });
if (fallbackHardCap.ok) throw new Error(`Hard memory cap must block MT5 when free memory is unavailable: ${JSON.stringify(fallbackHardCap)}`);

for (const missing of [null, undefined, "", "   ", false, -1, [], [1], {}]) {
  const lowUsage = memoryHeadroomStatus({ free_gb: missing, used_pct: 60 });
  if (!lowUsage.ok || lowUsage.free_gb !== null) throw new Error("Missing free memory must use the percentage fallback, not become zero GB.");
  if (memoryHeadroomStatus({ free_gb: missing, used_pct: 93 }).ok) throw new Error("Missing free memory must retain the usage cap.");
}

console.log(JSON.stringify({ ok: true, low_free_memory: lowFreeMemory, healthy, fallback_hard_cap: fallbackHardCap }, null, 2));
