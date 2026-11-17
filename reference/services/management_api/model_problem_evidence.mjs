// A provider failure is copied into runner, terminal and database events.
// Count its canonical call once, while retaining distinct retries and signatures.
export function modelProblemEvidence(entries, { eventOf, timeOf, purposeOf }) {
  const messageOf = entry => String(entry.message || entry.payload?.message || "").trim();
  const keyOf = entry => JSON.stringify([timeOf(entry), purposeOf(entry), entry.request_signature || entry.payload?.request_signature, entry.failure_stage, messageOf(entry)]);
  const calls = new Map();
  for (const entry of entries.filter(entry => eventOf(entry) === "model.call_failed")) {
    if (!calls.has(keyOf(entry))) calls.set(keyOf(entry), { ...entry, related_strategy_ids: [] });
  }
  const canonical = [...calls.values()].sort((a, b) => Date.parse(timeOf(b)) - Date.parse(timeOf(a)));
  const seen = new Set();
  return entries.map(entry => eventOf(entry) === "model.call_failed" ? calls.get(keyOf(entry)) : entry).filter(entry => {
    const event = eventOf(entry);
    if (event === "model.call_failed") {
      const key = keyOf(entry);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    }
    const message = messageOf(entry);
    if (!/ended before a model response|truncated before valid json/i.test(message)) return true;
    const purpose = purposeOf(entry);
    const match = canonical.find(call => {
      const elapsed = Date.parse(timeOf(entry)) - Date.parse(timeOf(call));
      if (elapsed < 0 || elapsed > 10000) return false;
      if (purpose && purpose !== purposeOf(call)) return false;
      const original = messageOf(call);
      return original && (message.includes(original) || original.includes(message));
    });
    if (match) {
      const strategy = entry.strategy_id || entry.seed?.strategy_id || entry.payload?.strategy_id;
      if (strategy && !match.related_strategy_ids.includes(strategy)) match.related_strategy_ids.push(strategy);
    }
    return !match;
  });
}
