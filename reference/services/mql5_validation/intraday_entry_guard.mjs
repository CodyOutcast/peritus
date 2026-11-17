import { extractMql5Functions, normalizeMql5FunctionSource } from "./mql5_primitives.mjs";

export const INTRADAY_ENTRY_GUARD_CONTRACT = [
  "Intraday-entry session-safety contract:",
  "This candidate declares an intraday entry-time/session constraint, so new entries must also respect the broker's actual trading sessions.",
  "Copy the canonical IsSafeBrokerEntryTime() primitive. At the very start of OnTick use `bool safeBrokerEntryTime = IsSafeBrokerEntryTime(); if(!safeBrokerEntryTime) DeleteStrategyOrders();` so unsafe pending orders are cancelled on every tick, then keep the normal IsNewBar gate.",
  "After all exit/position-management logic but before signal generation or order placement, use exactly `if(!safeBrokerEntryTime) return;`.",
  "This fixed 20-minute open/close buffer is execution safety, not an alpha filter: it must remain active when UseFilters=false, it must not block exits, and it is not a tunable input."
].join("\n");

export function candidateHasIntradayEntryTimeFilter(candidate = {}) {
  const filters = Array.isArray(candidate.filters) ? candidate.filters : [];
  if (filters.some((filter) => hasTimingLanguage(stringify(filter)))) return true;

  const manifest = candidate.parameter_manifest && typeof candidate.parameter_manifest === "object"
    ? candidate.parameter_manifest
    : {};
  const entryManifestText = Object.entries(manifest)
    .filter(([key]) => /thesis|filter|entry|optimization/i.test(key))
    .map(([key, value]) => `${key} ${stringify(value)}`)
    .join(" ");
  if (hasEntryTimingParameter(entryManifestText)) return true;

  const backboneRules = candidate.backbone_rules && typeof candidate.backbone_rules === "object"
    ? candidate.backbone_rules
    : {};
  const entryRulesText = Object.entries(backboneRules)
    .filter(([key]) => /buy|sell|entry|trade|signal|rule/i.test(key))
    .map(([, value]) => stringify(value))
    .join(" ");
  if (hasEntryTimingLanguage(entryRulesText)) return true;

  const narrative = [
    candidate.rule_summary,
    candidate.logic_summary,
    candidate.filter_rationale
  ].map(stringify).join(" ");
  return hasEntryTimingLanguage(narrative);
}

export function intradayEntryGuardPrompt(candidate = {}) {
  return candidateHasIntradayEntryTimeFilter(candidate) ? INTRADAY_ENTRY_GUARD_CONTRACT : "";
}

export function validateIntradayEntryGuard(source, candidate = {}) {
  const required = candidateHasIntradayEntryTimeFilter(candidate);
  if (!required) return { ok: true, required: false, errors: [] };

  const onTick = extractMql5Functions(source).get("OnTick")?.source || "";
  const normalized = normalizeMql5FunctionSource(onTick);
  const cleanupText = "bool safeBrokerEntryTime=IsSafeBrokerEntryTime();if(!safeBrokerEntryTime)DeleteStrategyOrders();";
  const entryBlockText = "if(!safeBrokerEntryTime)return;";
  const cleanupIndex = normalized.indexOf(cleanupText);
  const entryBlockIndex = normalized.indexOf(entryBlockText);
  const errors = [];

  if (cleanupIndex < 0 || entryBlockIndex < 0) {
    errors.push("missing_intraday_entry_session_guard");
  } else {
    const newBarIndex = normalized.indexOf("if(!IsNewBar())");
    if (newBarIndex < 0 || cleanupIndex > newBarIndex) {
      errors.push("intraday_entry_session_cleanup_not_tick_level");
    }
    if (newBarIndex < 0 || entryBlockIndex < newBarIndex) {
      errors.push("intraday_entry_session_guard_before_new_bar");
    }

    const beforeGuard = normalized.slice(0, entryBlockIndex);
    const afterGuard = normalized.slice(entryBlockIndex + entryBlockText.length);
    if (/\bExecute(?:Buy|Sell)(?:Market|Stop|Limit)\s*\(/.test(beforeGuard)) {
      errors.push("intraday_entry_session_guard_after_entry_execution");
    }
    if (/\bCloseStrategyPositions(?:AndOrders)?\s*\(/.test(afterGuard)) {
      errors.push("intraday_entry_session_guard_blocks_exit_logic");
    }
  }

  return {
    ok: errors.length === 0,
    required: true,
    buffer_minutes: 20,
    errors
  };
}

function hasTimingLanguage(value) {
  return /\b(session(?:\s*window)?|time\s*window|entry\s*(?:time|hour|window)|trading\s*hours?|liquid\s*hours?|server\s*(?:time|hour)|market\s*(?:open|close)|opening\s*range|start\s*(?:time|hour)|end\s*(?:time|hour))\b/i.test(value)
    || /\b\d{1,2}:\d{2}\s*(?:-|–|to)\s*\d{1,2}:\d{2}\b/i.test(value)
    || /\b(?:hour|minute)\s*(?:>=|<=|>|<|between)\b/i.test(value)
    || /(?:entry|session)(?:start|end)?(?:hour|minute|time|window)/i.test(value.replace(/[_\s-]+/g, ""));
}

function hasEntryTimingLanguage(value) {
  const text = String(value || "");
  const entryLanguage = /\b(entr(?:y|ies)|enter|place(?:s|d|ment)?|open(?:s|ed|ing)?\s+(?:a\s+)?(?:trade|position|order)|trade(?:s|d)?\s+(?:only|during|between|at|after|before)|eligib(?:le|ility)|allow(?:ed|s)?|signal)\b/i.test(text);
  return entryLanguage && hasTimingLanguage(text);
}

function hasEntryTimingParameter(value) {
  const compact = String(value || "").replace(/[_\s-]+/g, "");
  return /\b(?:Entry|Session)(?:Start|End)?(?:Hour|Minute|Time|Window)\b/i.test(compact)
    || /\b(?:Trading|Liquid)(?:Start|End)?(?:Hour|Minute|Time|Window)\b/i.test(compact);
}

function stringify(value) {
  if (typeof value === "string") return value;
  if (value === null || value === undefined) return "";
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}
