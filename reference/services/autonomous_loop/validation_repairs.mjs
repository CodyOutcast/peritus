import {
  extractMql5Functions,
  loadMql5PrimitiveRegistry,
  validateMql5PrimitiveUsage
} from "../mql5_validation/mql5_primitives.mjs";
import { hasRiskStopInitGuard, repairPercentRiskRatio } from "../mql5_validation/mql5_risk_inputs.mjs";

export function normalizeGeneratedMagicDeclaration(source, magic) {
  const canonical = `const int Magic = ${magic};`;
  let found = false;
  const withoutMacros = String(source || "").replace(
    /^[ \t]*#define[ \t]+Magic\b[^\r\n]*(?:\r?\n|$)/gmi,
    ""
  );
  const normalized = withoutMacros.replace(
    /\b(?:(?:input|static|const)\s+)*(?:int|long|ulong)\s+Magic\s*=\s*[^;\r\n]+\s*;/gi,
    () => {
      if (found) return "";
      found = true;
      return canonical;
    }
  );
  return found ? normalized : insertAfterLeadingMetadata(normalized, canonical);
}

export function normalizeGeneratedTradePreamble(source, { magic, strategyComment }) {
  let normalized = normalizeGeneratedInitReturnConstants(
    normalizeGeneratedMagicDeclaration(source, magic)
  )
    .replace(/^[ \t]*#include\s*[<"]Trade[\\/]Trade\.mqh[>"][ \t]*(?:\r?\n|$)/gmi, "")
    .replace(/\b(?:static\s+)?CTrade\s+trade\s*;/gi, "")
    .replace(/\b(?:static\s+)?datetime\s+lastBarTime(?:\s*=\s*[^;\r\n]+)?\s*;/gi, "")
    .replace(/^[ \t]*#define[ \t]+StrategyComment\b[^\r\n]*(?:\r?\n|$)/gmi, "")
    .replace(/\b(?:(?:input|static|const)\s+)*string\s+StrategyComment\s*=\s*"[^"]*"\s*;/gi, "");
  const preamble = [
    "#include <Trade/Trade.mqh>",
    "CTrade trade;",
    "datetime lastBarTime = 0;",
    `const string StrategyComment = "${strategyComment}";`
  ].join("\n");
  normalized = insertAfterLeadingMetadata(normalized, preamble);
  return normalized.replace(/(?:\r?\n){3,}/g, "\n\n");
}

export function normalizeGeneratedInitReturnConstants(source) {
  return String(source || "").replace(/\bINIT_PARAMETERS_INVALID\b/g, "INIT_PARAMETERS_INCORRECT");
}

function insertAfterLeadingMetadata(source, addition) {
  const text = String(source || "");
  const metadata = text.match(/^\s*\/\*[\s\S]*?Strategy (?:ID|Name)\s*:[\s\S]*?\*\/\s*/i);
  if (!metadata) return `${addition}\n${text}`;
  return `${metadata[0].trimEnd()}\n${addition}\n${text.slice(metadata[0].length)}`;
}

export function applyDeterministicValidationRepairs(candidate, diagnostics = {}) {
  const errors = Array.isArray(diagnostics?.errors) ? diagnostics.errors : [];
  const repairableErrors = new Set([
    "avoids_banner_comment_boilerplate",
    "avoids_empty_property_boilerplate",
    "avoids_invalid_handle_boilerplate",
    "avoids_alternate_timeframes",
    "has_new_bar_gate",
    "uses_time_trade_server",
    "has_risk_stop_fraction_init_guard",
    "has_split_risk_ratio_half_step",
    "keeps_source_compact",
    "uses_canonical_mql5_primitives",
    "uses_single_execution_implementation"
  ]);
  if (!errors.some((error) => repairableErrors.has(error))) return null;

  const source = String(candidate?.source || "");
  let repaired = source;
  let parameterManifest = candidate?.parameter_manifest;
  const repairKinds = [];
  if (errors.includes("avoids_invalid_handle_boilerplate")) {
    const next = repaired
      .replace(/\b(int\s+[A-Za-z_]\w*\s*)=\s*INVALID_HANDLE\s*;/g, "$1;")
      .replace(
        /if\s*\(\s*([A-Za-z_]\w*)\s*!=\s*INVALID_HANDLE\s*\)\s*\{\s*IndicatorRelease\s*\(\s*\1\s*\)\s*;\s*\}/g,
        "IndicatorRelease($1);"
      )
      .replace(
        /if\s*\(\s*([A-Za-z_]\w*)\s*!=\s*INVALID_HANDLE\s*\)\s*IndicatorRelease\s*\(\s*\1\s*\)\s*;/g,
        "IndicatorRelease($1);"
      )
      .replace(
        /if\s*\(\s*([A-Za-z_]\w*)\s*==\s*INVALID_HANDLE\s*\)\s*\{\s*return\s*(?:\(\s*)?INIT_FAILED(?:\s*\))?\s*;\s*\}/g,
        ""
      )
      .replace(
        /if\s*\(\s*([A-Za-z_]\w*)\s*==\s*INVALID_HANDLE\s*\)\s*return\s*(?:\(\s*)?INIT_FAILED(?:\s*\))?\s*;/g,
        ""
      );
    if (next !== repaired) repairKinds.push("invalid_handle_cleanup");
    repaired = next;
  }
  if (errors.includes("avoids_banner_comment_boilerplate")) {
    const next = repaired.replace(/^[ \t]*\/\/[+\-=*]{6,}.*(?:\r?\n|$)/gm, "");
    if (next !== repaired) repairKinds.push("banner_comment_cleanup");
    repaired = next;
  }
  if (errors.includes("avoids_empty_property_boilerplate")) {
    const next = repaired.replace(/^[ \t]*#property\s+(?:copyright|link)\s+""[ \t]*(?:\r?\n|$)/gmi, "");
    if (next !== repaired) repairKinds.push("empty_property_cleanup");
    repaired = next;
  }
  if (errors.includes("avoids_alternate_timeframes")) {
    const next = repaired.replace(
      /\bPERIOD_(?:M1|M2|M3|M4|M5|M6|M10|M12|M15|M20|M30|H1|H2|H3|H4|H6|H8|H12|D1|W1|MN1)\b/g,
      "PERIOD_CURRENT"
    );
    if (next !== repaired) repairKinds.push("period_current_runtime_contract");
    repaired = next;
  }
  if (errors.includes("has_new_bar_gate")) {
    const next = moveNewBarGuardToOnTickStart(repaired);
    if (next !== repaired) repairKinds.push("new_bar_gate_ordering");
    repaired = next;
  }
  if (errors.includes("uses_time_trade_server")) {
    const next = repaired.replace(/\b(?:TimeCurrent|TimeLocal|TimeGMT)\s*\(\s*\)/g, "TimeTradeServer()");
    if (next !== repaired) repairKinds.push("server_time_runtime_contract");
    repaired = next;
  }
  if (errors.includes("has_risk_stop_fraction_init_guard")) {
    const next = insertCanonicalRiskStopInitGuard(repaired);
    if (next !== repaired) repairKinds.push("risk_stop_init_guard");
    repaired = next;
  }
  if (errors.includes("has_split_risk_ratio_half_step")) {
    const sizingRepair = repairPercentRiskRatio(repaired);
    if (sizingRepair) {
      repaired = sizingRepair.source;
      repairKinds.push("risk_ratio_half_step");
      parameterManifest = { ...parameterManifest, risk_to_stop_loss_ratio: sizingRepair.ratio };
    }
  }
  if (errors.includes("keeps_source_compact")) {
    const next = compactSourceFormatting(repaired);
    if (next !== repaired) repairKinds.push("source_formatting_compaction");
    repaired = next;
  }
  if (errors.includes("uses_canonical_mql5_primitives")) {
    const primitiveRepair = restoreDriftedCanonicalPrimitives(
      repaired,
      diagnostics?.primitive_usage?.findings
    );
    if (primitiveRepair.source !== repaired) repairKinds.push("canonical_primitive_registry_restore");
    repaired = primitiveRepair.source;
  }
  if (errors.includes("uses_single_execution_implementation")) {
    const next = removeUnusedExecutionHelpers(repaired, diagnostics?.execution_usage?.unused_helpers);
    if (next !== repaired) repairKinds.push("unused_execution_helper_cleanup");
    repaired = next;
  }

  if (repaired === source) return null;
  return {
    ...candidate,
    source: repaired,
    ...(parameterManifest ? { parameter_manifest: parameterManifest } : {}),
    source_origin: `${candidate.source_origin || "candidate"}+deterministic_validation_repair`,
    validation_repair_kinds: repairKinds
  };
}

function removeUnusedExecutionHelpers(source, unusedHelpers = []) {
  let repaired = String(source || "");
  const functions = extractMql5Functions(repaired);
  for (const name of Array.isArray(unusedHelpers) ? unusedHelpers : []) {
    const functionSource = functions.get(String(name || ""))?.source;
    if (functionSource) repaired = repaired.replace(functionSource, "");
  }
  return repaired.replace(/(?:\r?\n){3,}/g, "\n\n");
}

function insertCanonicalRiskStopInitGuard(source) {
  const text = String(source || "");
  if (!/\binput\s+double\s+RiskPercent\b/i.test(text) || !/\binput\s+double\s+StopLossPercent\b/i.test(text)) return text;
  if (hasRiskStopInitGuard(text)) return text;
  const onInit = extractMql5Functions(text).get("OnInit")?.source || "";
  if (!onInit) return text;
  const openBrace = onInit.indexOf("{");
  if (openBrace < 0) return text;
  const guard = "\n   if(RiskPercent <= 0.0 || StopLossPercent <= 0.0)\n      return INIT_PARAMETERS_INCORRECT;\n";
  const repairedOnInit = `${onInit.slice(0, openBrace + 1)}${guard}${onInit.slice(openBrace + 1)}`;
  return text.replace(onInit, repairedOnInit);
}

function compactSourceFormatting(source) {
  const text = String(source || "");
  let metadataPreserved = false;
  // Match literals first so comment markers inside them remain untouched.
  const withoutCommentSprawl = text.replace(/"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\/\*[\s\S]*?\*\/|\/\/[^\r\n]*/g, (block) => {
    if (!block.startsWith("/")) return block;
    if (!metadataPreserved && block.startsWith("/*") && /Strategy (?:ID|Name)\s*:/i.test(block)) {
      metadataPreserved = true;
      return block;
    }
    return block.replace(/[^\r\n]/g, " ");
  });
  const compacted = withoutCommentSprawl
    .split(/\r?\n/)
    .map((line) => line.replace(/[ \t]+$/g, ""))
    .join(text.includes("\r\n") ? "\r\n" : "\n")
    .replace(/(?:\r?\n){3,}/g, "\n\n");
  if (compacted.split(/\r?\n/).length <= 450) return compacted;
  return compacted.split(/\r?\n/)
    .filter((line, index, lines) => line.trim() || /\\$/.test(lines[index - 1] || ""))
    .join(text.includes("\r\n") ? "\r\n" : "\n");
}

export function applyDeterministicSemanticReviewRepairs(candidate, diagnostics = {}) {
  const issues = Array.isArray(diagnostics?.verification?.model_review?.issues)
    ? diagnostics.verification.model_review.issues
    : Array.isArray(diagnostics?.model_review?.issues)
      ? diagnostics.model_review.issues
      : [];
  if (!issues.some((issue) => String(issue?.code || "").toUpperCase() === "ENTRY_GUARD_ALWAYS_BLOCKS")) {
    return null;
  }

  const source = String(candidate?.source || "");
  const onTick = extractMql5Functions(source).get("OnTick")?.source || "";
  const isNewBar = extractMql5Functions(source).get("IsNewBar")?.source || "";
  const hasGuard = /\b(?:lastExitBarTime\s*==\s*currentBarOpenTime|currentBarOpenTime\s*==\s*lastExitBarTime)\b/.test(onTick);
  const recordsExitBar = /\blastExitBarTime\s*=\s*currentBarOpenTime\s*;/.test(source);
  const newBarTimestampIsAvailable = /\blastBarTime\s*=\s*[A-Za-z_]\w*\s*;/.test(isNewBar);
  const currentBarAssignments = source.match(/\bcurrentBarOpenTime\s*=(?!=)/g) || [];
  if (!hasGuard || !recordsExitBar || !newBarTimestampIsAvailable || currentBarAssignments.length !== 1) {
    return null;
  }

  const newBarGuard = /if\s*\(\s*!\s*IsNewBar\s*\(\s*\)\s*\)\s*(?:\{\s*return\s*;\s*\}|return\s*;)/;
  const match = onTick.match(newBarGuard);
  if (!match) return null;
  const repairedOnTick = onTick.replace(match[0], `${match[0]}\n   currentBarOpenTime = lastBarTime;`);

  return {
    ...candidate,
    source: source.replace(onTick, repairedOnTick),
    source_origin: `${candidate.source_origin || "candidate"}+deterministic_semantic_review_repair`,
    semantic_review_repair_kinds: ["initialize_same_bar_reentry_guard"]
  };
}

function restoreDriftedCanonicalPrimitives(source, findings = []) {
  const registry = loadMql5PrimitiveRegistry();
  let repaired = String(source || "");
  let restoredAny = false;

  for (const finding of Array.isArray(findings) ? findings : []) {
    if (finding?.code !== "primitive_implementation_drift") continue;
    const name = String(finding.function_name || "").trim();
    const primitive = registry.functions_by_name.get(name);
    const observed = extractMql5Functions(repaired).get(name);
    if (!primitive || !observed) continue;
    if (finding.primitive_id && finding.primitive_id !== primitive.primitive_id) continue;
    if (finding.source_file && finding.source_file !== primitive.source_file) continue;
    repaired = repaired.replace(observed.source, primitive.source);
    restoredAny = true;
  }

  if (!restoredAny) return { source: repaired };

  // Restored registry helpers can introduce canonical helper dependencies that
  // the drifted implementation did not use. Add only those directly referenced
  // registry functions, iterating to a bounded dependency closure.
  for (let pass = 0; pass < registry.functions_by_name.size; pass += 1) {
    const missing = validateMql5PrimitiveUsage(repaired).findings
      .filter((finding) => finding.code === "referenced_primitive_missing");
    if (!missing.length) break;
    let added = false;
    for (const finding of missing) {
      const primitive = registry.functions_by_name.get(String(finding.function_name || ""));
      if (!primitive || extractMql5Functions(repaired).has(primitive.name)) continue;
      repaired = `${repaired.trimEnd()}\n\n${primitive.source.trim()}\n`;
      added = true;
    }
    if (!added) break;
  }

  return { source: repaired };
}

function moveNewBarGuardToOnTickStart(source) {
  const functions = extractMql5Functions(source);
  const onTick = functions.get("OnTick")?.source || "";
  if (!onTick || !functions.has("IsNewBar") || !/\bdatetime\s+lastBarTime\s*=\s*0\s*;/i.test(source)) return source;

  const guardPattern = /if\s*\(\s*!\s*IsNewBar\s*\(\s*\)\s*\)\s*(?:\{\s*return\s*;\s*\}|return\s*;)/gi;
  const hasMovableGuard = guardPattern.test(onTick);
  guardPattern.lastIndex = 0;
  if (!hasMovableGuard && /\bIsNewBar\s*\(/i.test(onTick)) return source;

  const withoutOldGuards = onTick.replace(guardPattern, "");
  const openBrace = withoutOldGuards.indexOf("{");
  if (openBrace < 0) return source;
  const repairedOnTick = `${withoutOldGuards.slice(0, openBrace + 1)}\n   if(!IsNewBar())\n      return;${withoutOldGuards.slice(openBrace + 1)}`;
  return source.replace(onTick, repairedOnTick);
}
