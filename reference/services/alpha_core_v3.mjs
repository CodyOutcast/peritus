import { createHash } from "node:crypto";

export const alphaCorePolicyVersion = "v3_exit_lifecycle_r1";

function plainObject(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function hasObjectKeys(value) {
  return Object.keys(plainObject(value)).length > 0;
}

function firstNonEmptyObject(...values) {
  return values.map(plainObject).find(hasObjectKeys) || {};
}

function firstNonEmptyList(...values) {
  for (const value of values) {
    const list = Array.isArray(value)
      ? value
      : value === undefined || value === null || value === ""
        ? []
        : [value];
    if (list.length) return list;
  }
  return [];
}

function compactText(value, maxLength = 500) {
  const text = String(value ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "";
  return text.length > maxLength
    ? `${text.slice(0, Math.max(0, maxLength - 3))}...`
    : text;
}

function stringList(value, limit = 12) {
  const source = Array.isArray(value)
    ? value
    : value === undefined || value === null
      ? []
      : [value];
  return [...new Set(source.map((item) => compactText(item, 120)).filter(Boolean))].slice(0, limit);
}

function sha256Text(value) {
  return createHash("sha256").update(String(value ?? "")).digest("hex");
}

export function effectiveAlphaSignature(value, record = {}) {
  const alpha = plainObject(value);
  const alphaRules = firstNonEmptyObject(alpha.rules, alpha.backbone_rules);
  const rules = hasObjectKeys(alphaRules)
    ? alphaRules
    : firstNonEmptyObject(record.backbone_rules, record.backbone_rules_json);
  const rawFilters = firstNonEmptyList(alpha.filters, record.filters, record.filters_json);
  const filters = rawFilters
    .map((filter) => typeof filter === "string"
      ? filter
      : filter?.name || filter?.rule || filter?.condition || "")
    .filter(Boolean);
  const alphaExits = firstNonEmptyList(alpha.exits, alpha.exit_rules);
  const exits = stringList(alphaExits.length ? alphaExits : record.exits, 12);
  const family = compactText(
    alpha.family || alpha.strategy_family || record.strategy_family,
    160
  );
  const backbone = compactText(
    alpha.backbone || alpha.backbone_name || record.backbone_name,
    240
  );
  const entryRule = compactText(
    alpha.entry_trigger
      || alpha.entry_rule
      || alpha.entry
      || record.entry_rule
      || record.rule_summary
      || record.logic_summary,
    1200
  );
  const asset = compactText(alpha.asset || record.intended_asset || record.asset, 80);
  const timeframe = compactText(alpha.timeframe || record.intended_timeframe || record.timeframe, 40);

  return Object.fromEntries(Object.entries({
    ...alpha,
    ...(family && !alpha.family && !alpha.strategy_family ? { family } : {}),
    ...(backbone && !alpha.backbone && !alpha.backbone_name ? { backbone } : {}),
    ...(entryRule && !alpha.entry_trigger && !alpha.entry_rule && !alpha.entry ? { entry_rule: entryRule } : {}),
    ...(hasObjectKeys(rules) && !hasObjectKeys(alphaRules) ? { rules } : {}),
    ...(filters.length && firstNonEmptyList(alpha.filters).length === 0 ? { filters } : {}),
    ...(exits.length
      && firstNonEmptyList(alpha.exits).length === 0
      && firstNonEmptyList(alpha.exit_rules).length === 0
      ? { exits }
      : {}),
    ...(asset && !alpha.asset ? { asset } : {}),
    ...(timeframe && !alpha.timeframe ? { timeframe } : {})
  }).filter(([, entry]) => entry !== undefined && entry !== null && entry !== ""));
}

export function canonicalAlphaText(value) {
  const text = typeof value === "string" ? value : JSON.stringify(value);
  return String(text || "")
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/([A-Z]+)([A-Z][a-z])/g, "$1 $2")
    .replace(/[_/\\|:-]+/g, " ")
    .replace(/\b(?:M1|M2|M3|M4|M5|M6|M10|M12|M15|M20|M30|H1|H2|H3|H4|H6|H8|H12|D1|W1|MN1)\b/gi, " timeframe ")
    .replace(/\b\d+(?:\.\d+)?\b/g, " numeric ")
    .toLowerCase()
    .replace(/\b(?:squeeze|compressed|compression|consolidation)\b/g, "contraction")
    .replace(/\bprior\b/g, "previous")
    .replace(/\b(?:vol|volatility)\b/g, "volatility")
    .replace(/\b(?:sma|ema|ma)\b/g, "moving average")
    .replace(/\s+/g, " ")
    .trim();
}

export function canonicalAlphaFamily(value) {
  const text = canonicalAlphaText(value);
  if (!text) return "";
  if (text.includes("mean reversion") || text.includes("reversal") || text.includes("fade")) return "mean reversion";
  if (text.includes("breakout") || text.includes("range break")) return "breakout";
  if (text.includes("trend")) return "trend following";
  if (text.includes("momentum")) return "momentum";
  if (text.includes("carry")) return "carry";
  if (text.includes("arbitrage")) return "arbitrage";
  return text;
}

export function isSafetyOnlyExitText(value) {
  const text = canonicalAlphaText(value);
  if (!text) return false;
  return /\b(?:safety flatten|emergency|protective stop|hard stop|stop loss|catastrophic|broker close|margin protection)\b/.test(text)
    && !/\b(?:primary|thesis|invalidation|realization|structure break|opposite signal|volatility reversal|trailing)\b/.test(text);
}

export function inferPrimaryExitMode(value) {
  const text = canonicalAlphaText(value);
  if (!text) return "";
  if (/\b(?:price invalidation|invalidat|opposite signal|re enter|return inside|cross back)\b/.test(text)) return "price invalidation";
  if (/\b(?:structure break|swing break|range failure|channel failure|support break|resistance break)\b/.test(text)) return "structure break";
  if (/\b(?:volatility reversal|volatility contraction|volatility collapse|atr reversal)\b/.test(text)) return "volatility reversal";
  if (/\b(?:completed bar trailing|bar trailing|trail(?:ing)? (?:the )?(?:completed )?bar|previous bar trail)\b/.test(text)) return "completed bar trailing";
  if (/\b(?:time boundary|time exit|session (?:end|close)|close (?:at|after|on)|after numeric (?:completed )?(?:bar|bars)|holding period|end of day)\b/.test(text)) return "time boundary";
  return "legacy unspecified";
}

export function canonicalAlphaPrimaryExit(alphaSignature) {
  const alpha = plainObject(alphaSignature);
  const explicit = plainObject(alpha.primary_exit);
  let mode = canonicalAlphaText(
    explicit.mode
      || alpha.primary_exit_mode
      || alpha.exit_mode
  );
  let trigger = canonicalAlphaText(
    explicit.trigger
      || explicit.rule
      || alpha.primary_exit_trigger
  );
  const explicitExitProvided = Boolean(mode || trigger);

  if (!trigger) {
    const rules = firstNonEmptyObject(alpha.rules, alpha.backbone_rules);
    const exits = firstNonEmptyList(alpha.exits, alpha.exit_rules);
    const candidates = [
      rules.exit,
      ...exits
    ];
    const primary = candidates.find((candidate) => {
      const text = canonicalAlphaText(candidate);
      return text && !isSafetyOnlyExitText(text);
    });
    trigger = canonicalAlphaText(primary);
  }
  if (!mode && trigger) mode = inferPrimaryExitMode(trigger);
  if (mode === "other" && !trigger) mode = "";
  return {
    mode,
    trigger,
    explicit: explicitExitProvided
  };
}

export function isCoreAlphaRuleKey(value) {
  const key = canonicalAlphaText(value);
  if (!key) return false;
  return !/\b(?:exit|take profit|stop loss|trailing|risk|lot|position size|money management|filter|spread|cooldown|session start|session end|entry window|time window|trading hours)\b/.test(key);
}

export function canonicalAlphaRuleText(alphaSignature) {
  const alpha = plainObject(alphaSignature);
  const rules = firstNonEmptyObject(alpha.rules, alpha.backbone_rules);
  return Object.entries(rules)
    .sort(([left], [right]) => left.localeCompare(right))
    .filter(([key]) => isCoreAlphaRuleKey(key))
    .map(([key, value]) => {
      const text = typeof value === "string" ? value : JSON.stringify(value);
      return `${canonicalAlphaText(key)} ${canonicalAlphaText(text)}`.trim();
    })
    .filter(Boolean)
    .join(" ");
}

export function canonicalAlphaCoreComponents(alphaSignature, fallbackSummary = "") {
  const alpha = effectiveAlphaSignature(alphaSignature);
  const family = canonicalAlphaFamily(alpha.family || alpha.strategy_family);
  const backbone = canonicalAlphaText(alpha.backbone || alpha.backbone_name);
  const reference = canonicalAlphaText(
    alpha.reference_structure || alpha.reference || alpha.reference_level
  );
  const setup = canonicalAlphaText(
    alpha.non_replaceable_setup || alpha.setup || alpha.setup_structure
  );
  const entryTrigger = canonicalAlphaText(
    alpha.entry_trigger || alpha.entry_rule || alpha.entry
  );
  const direction = canonicalAlphaText(
    alpha.direction || alpha.directional_behavior
  );
  const entryTimeStructure = canonicalAlphaText(
    alpha.entry_time_structure || alpha.time_structure || alpha.entry_timing_structure
  );
  const primaryExit = canonicalAlphaPrimaryExit(alpha);
  const rules = canonicalAlphaRuleText(alpha);
  const logic = canonicalAlphaText(fallbackSummary);
  return {
    core_policy_version: alphaCorePolicyVersion,
    family,
    backbone,
    reference,
    setup,
    entry_trigger: entryTrigger,
    direction,
    entry_time_structure: entryTimeStructure,
    primary_exit_mode: primaryExit.mode,
    primary_exit_trigger: primaryExit.trigger,
    primary_exit_explicit: primaryExit.explicit,
    rules,
    logic: !reference && !setup && !entryTrigger && !rules ? logic : ""
  };
}

export function canonicalAlphaCoreParts(alphaSignature, fallbackSummary = "") {
  const core = canonicalAlphaCoreComponents(alphaSignature, fallbackSummary);
  return [
    `policy ${alphaCorePolicyVersion}`,
    core.reference ? `reference ${core.reference}` : "",
    core.setup ? `setup ${core.setup}` : "",
    core.entry_trigger ? `trigger ${core.entry_trigger}` : "",
    core.direction ? `direction ${core.direction}` : "",
    core.entry_time_structure ? `entry time structure ${core.entry_time_structure}` : "",
    core.rules ? `rules ${core.rules}` : "",
    core.primary_exit_mode ? `primary exit mode ${core.primary_exit_mode}` : "",
    core.primary_exit_trigger ? `primary exit trigger ${core.primary_exit_trigger}` : "",
    core.logic ? `logic ${core.logic}` : ""
  ].filter(Boolean);
}

export function canonicalAlphaCoreText(alphaSignature, fallbackSummary = "") {
  return canonicalAlphaCoreParts(alphaSignature, fallbackSummary).join("\n").slice(0, 6000);
}

export function canonicalAlphaFingerprint(alphaSignature, fallbackSummary = "") {
  const parts = canonicalAlphaCoreParts(alphaSignature, fallbackSummary);
  return parts.length ? sha256Text(parts.join("|")) : "";
}

export function canonicalAlphaTokenCount(value) {
  return canonicalAlphaText(value).split(/\s+/).filter(Boolean).length;
}

export function hasNontrivialAlphaCore(components) {
  const core = plainObject(components);
  const material = [core.reference, core.setup, core.entry_trigger, core.rules].filter(Boolean);
  return material.some((value) => canonicalAlphaTokenCount(value) >= 2) || material.length >= 2;
}

export function materializedAlphaCore(alphaSignature, record = {}) {
  const effective = effectiveAlphaSignature(alphaSignature, record);
  const fallbackSummary = record.logic_summary || record.summary || "";
  const components = canonicalAlphaCoreComponents(effective, fallbackSummary);
  const embeddingText = canonicalAlphaCoreText(effective, fallbackSummary);
  return {
    alpha_signature: effective,
    policy_version: alphaCorePolicyVersion,
    core_hash: canonicalAlphaFingerprint(effective, fallbackSummary),
    core_components: components,
    embedding_text: hasNontrivialAlphaCore(components) ? embeddingText : "",
    nontrivial: hasNontrivialAlphaCore(components)
  };
}
