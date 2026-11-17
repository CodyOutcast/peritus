import {
  requireCanonicalStrategyFamily,
  unambiguousBreakoutFamilyFromSpecification
} from "../strategy_family_classifier.mjs";

export function candidateIdeaPolicyViolations(candidate = {}) {
  const text = candidatePolicyText(candidate);
  const violations = [];
  if (/\b(?:open|high|low|close)\s*\[\s*0\s*\]/i.test(text)) {
    violations.push("current_bar_price_signal");
  }
  if (/\b(?:ivolume|copytickvolume|copyrealvolume|tick[_ -]?volume|real[_ -]?volume|vwap|vwma|volume[- ]weighted(?:\s+(?:average(?:\s+price)?|moving\s+average))?|volume[_ -]?(?:spike|surge|filter|confirmation|threshold|ratio|profile|imbalance|average|mean|sma|zscore|percentile))\b/i.test(text)) {
    violations.push("volume_data");
  }
  if (/\b(?:icustom\s*\(|custom indicator|external indicator|third[- ]party indicator|#import|dll|webrequest|socket|databaseopen)\b/i.test(text)) {
    violations.push("external_dependency");
  }
  if (/\b(?:calendarvalue|calendarevent|economic calendar|news feed|sentiment feed|external data)\b/i.test(text)) {
    violations.push("external_data");
  }
  if (/\b(?:onnx|tensorflow|pytorch|xgboost|random forest|lstm|neural network|machine learning)\b/i.test(text)) {
    violations.push("machine_learning");
  }
  const fixedParameters = candidate?.parameter_manifest?.fixed_standard_parameters;
  if (Array.isArray(fixedParameters) && fixedParameters.some((value) => /\bPERIOD_(?!CURRENT\b)[A-Z0-9]+\b/i.test(String(value)))) {
    violations.push("alternate_timeframe_parameter");
  }
  return [...new Set(violations)];
}

export function applyCandidateIdeaFamilyGuard(candidate = {}, seed = {}) {
  const guardedFamily = unambiguousBreakoutFamilyFromSpecification(candidate);
  if (!guardedFamily) return candidate;
  const requiredFamily = seed?.required_family
    ? requireCanonicalStrategyFamily(seed.required_family, "required strategy_family")
    : "";
  if (requiredFamily && requiredFamily !== guardedFamily) {
    throw new Error(
      `Candidate idea family contradiction: executable rules are unambiguously ${guardedFamily}, ` +
      `but search allocation requires ${requiredFamily}. Regenerate the idea without changing the allocated family.`
    );
  }
  const declaredFamily = requireCanonicalStrategyFamily(candidate.strategy_family, "candidate strategy_family");
  if (declaredFamily === guardedFamily) return candidate;
  return {
    ...candidate,
    strategy_family: guardedFamily,
    alpha_signature: {
      ...(candidate.alpha_signature && typeof candidate.alpha_signature === "object" ? candidate.alpha_signature : {}),
      family: guardedFamily
    },
    idea_family_guard: {
      previous_strategy_family: declaredFamily,
      strategy_family: guardedFamily,
      reason: "unambiguous_outward_pre_entry_boundary_breach"
    }
  };
}

function candidatePolicyText(candidate) {
  const selected = {
    rule_summary: candidate.rule_summary,
    logic_summary: candidate.logic_summary,
    backbone_name: candidate.backbone_name,
    backbone_narrative: candidate.backbone_narrative,
    backbone_rules: candidate.backbone_rules,
    filters: candidate.filters,
    alpha_signature: candidate.alpha_signature
  };
  return stripNegativePolicyStatements(JSON.stringify(selected).toLowerCase());
}

function stripNegativePolicyStatements(text) {
  const prohibitedVolumeTerm = String.raw`(?:` + [
    String.raw`(?:session\s+|anchored\s+)?(?:vwap|vwma)`,
    String.raw`volume[- ]weighted(?:\s+(?:average(?:\s+price)?|moving\s+average|price))?`,
    String.raw`(?:all\s+)?(?:tick[_ -]?|real[_ -]?)?volume(?:\s+(?:data|filter|input|series|signal|calculation)s?)?`
  ].join("|") + String.raw`)`;
  const negatedVolumeList = new RegExp(
    String.raw`\b(?:no|without|does not use|do not use|excluding|exclude|avoid|avoids)\s+` +
      String.raw`(?:(?:any|an?|the)\s+)?${prohibitedVolumeTerm}` +
      String.raw`(?:\s*(?:,|and|or)\s*(?:(?:any|an?|the)\s+)?${prohibitedVolumeTerm})*`,
    "gi"
  );
  return String(text || "")
    .replace(/\b(?:no|without|never use|never read|do not use|do not read|avoid|avoids)\s+(?:open|high|low|close)\s*\[\s*0\s*\]/gi, " ")
    .replace(negatedVolumeList, " ")
    .replace(/\b(?:no|without|does not use|do not use|excluding|exclude|avoid|avoids)\s+(?:any\s+)?(?:tick[_ -]?|real[_ -]?)?volume(?:\s+(?:data|filter|input))?/gi, " ")
    .replace(/\b(?:no|without|does not use|do not use|excluding|exclude|avoid|avoids)\s+(?:any\s+)?(?:external|custom|third[- ]party)\s+(?:data|indicator|dependency|feed)s?/gi, " ")
    .replace(/\b(?:no|without|does not use|do not use|excluding|exclude|avoid|avoids)\s+(?:any\s+)?(?:machine learning|news|sentiment|economic calendar)/gi, " ");
}
