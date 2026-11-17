import { compactCompileDiagnostics } from "../mql5_validation/compile_diagnostics.mjs";
import { blockingMql5SemanticModelIssues } from "../mql5_validation/source_verification_policy.mjs";

export const candidateIdeaPromptLimits = Object.freeze({
  allocator_chars: 4000,
  search_yield_chars: 12000,
  design_brief_chars: 2200,
  operator_idea_chars: 3000,
  memory_guidance_chars: 6500,
  recent_outcome_chars: 3000,
  generation_failure_chars: 3000,
  external_research_chars: 4000,
  family_classifier_chars: 6000,
  response_shape_chars: 4500,
  authoring_rules_chars: 6000,
  idea_rules_chars: 3500,
  user_message_chars: 65000
});

export const mql5FlashPreflightPromptLimits = Object.freeze({
  metadata_chars: 2200,
  evidence_chars: 2600,
  authoring_rules_chars: 1400,
  source_chars: 10000,
  response_shape_chars: 1000,
  user_message_chars: 18000
});

export const mql5SemanticReviewPromptLimits = Object.freeze({
  metadata_chars: 7000,
  evidence_chars: 7000,
  authoring_rules_chars: 3500,
  source_chars: 40000,
  response_shape_chars: 4000,
  user_message_chars: 60000
});

export const mql5RepairPromptLimits = Object.freeze({
  diagnostics_chars: 6000,
  primitive_guide_chars: 4000,
  metadata_chars: 5000,
  source_chars: 60000,
  user_message_chars: 90000
});

export function buildMql5FlashPreflightUserMessage({
  metadata = {},
  evidence = {},
  authoringRules = "",
  source = "",
  requestedShape = {}
} = {}) {
  const sections = [
    ["Declared strategy metadata (bounded excerpt):", boundedJsonExcerpt(metadata, mql5FlashPreflightPromptLimits.metadata_chars)],
    ["Compiler and deterministic semantic evidence (bounded excerpt):", boundedJsonExcerpt(
      compactSemanticEvidence(evidence),
      mql5FlashPreflightPromptLimits.evidence_chars
    )],
    ["Relevant authoring rules (bounded excerpt):", relevantAuthoringRulesExcerpt(
      authoringRules,
      mql5FlashPreflightPromptLimits.authoring_rules_chars
    )],
    ["MQL5 source excerpt (the senior approval review always receives the complete source):", compactMql5SourceExcerpt(
      source,
      mql5FlashPreflightPromptLimits.source_chars
    )],
    ["Required JSON shape:", completeResponseShape(requestedShape, mql5FlashPreflightPromptLimits.response_shape_chars)]
  ];
  const message = sections
    .map(([label, value]) => `${label}\n${value}`)
    .join("\n\n");
  if (message.length > mql5FlashPreflightPromptLimits.user_message_chars) {
    throw new Error("MQL5 Flash preflight prompt exceeded bounded payload policy; required response contracts must remain complete.");
  }
  return message;
}

export function buildMql5SemanticReviewUserMessage({
  metadata = {},
  evidence = {},
  authoringRules = "",
  source = "",
  requestedShape = {}
} = {}) {
  const completeSource = String(source || "");
  if (completeSource.length > mql5SemanticReviewPromptLimits.source_chars) {
    throw new Error(
      `MQL5 source exceeded semantic-review payload policy (${completeSource.length} > ${mql5SemanticReviewPromptLimits.source_chars} chars).`
    );
  }
  const sections = [
    ["Declared strategy metadata (bounded):", boundedJsonExcerpt(
      metadata,
      mql5SemanticReviewPromptLimits.metadata_chars
    )],
    ["Compiler and deterministic semantic evidence (bounded):", boundedJsonExcerpt(
      compactSemanticEvidence(evidence),
      mql5SemanticReviewPromptLimits.evidence_chars
    )],
    ["Relevant authoring rules (bounded):", relevantAuthoringRulesExcerpt(
      authoringRules,
      mql5SemanticReviewPromptLimits.authoring_rules_chars
    )],
    ["Complete MQL5 source:", completeSource],
    ["Required JSON shape:", completeResponseShape(
      requestedShape,
      mql5SemanticReviewPromptLimits.response_shape_chars
    )]
  ];
  const message = sections
    .map(([label, value]) => `${label}\n${value}`)
    .join("\n\n");
  if (message.length > mql5SemanticReviewPromptLimits.user_message_chars) {
    throw new Error(
      `MQL5 semantic-review prompt exceeded bounded payload policy (${message.length} > ${mql5SemanticReviewPromptLimits.user_message_chars} chars).`
    );
  }
  return message;
}

export function buildMql5RepairUserMessage({
  instructions = [],
  issueKind = "candidate",
  diagnostics = {},
  primitiveGuide = "",
  candidate = {}
} = {}) {
  const source = String(candidate?.source || "");
  if (source.length > mql5RepairPromptLimits.source_chars) {
    throw new Error(`MQL5 source exceeded repair payload policy (${source.length} > ${mql5RepairPromptLimits.source_chars} chars).`);
  }
  const metadata = { ...candidate };
  delete metadata.source;
  const responseShape = { source: "<complete repaired MQL5 source>" };
  const sections = [
    (Array.isArray(instructions) ? instructions : [instructions]).filter(Boolean).join("\n"),
    `Issue kind: ${String(issueKind || "candidate")}`,
    `Diagnostics (bounded):\n${boundedJsonExcerpt(
      issueKind === "compile" ? compactCompileDiagnostics(diagnostics, source) : compactRepairDiagnostics(diagnostics, candidate),
      mql5RepairPromptLimits.diagnostics_chars
    )}`,
    `Reusable MQL5 primitive excerpts (bounded):\n${boundedTextExcerpt(primitiveGuide, mql5RepairPromptLimits.primitive_guide_chars)}`,
    `Current candidate metadata (bounded):\n${boundedJsonExcerpt(metadata, mql5RepairPromptLimits.metadata_chars)}`,
    `Current MQL5 source (${source.length} chars):\n${source}`,
    `Required compact JSON response shape:\n${JSON.stringify(responseShape, null, 2)}`
  ];
  const message = sections.filter(Boolean).join("\n\n");
  if (message.length > mql5RepairPromptLimits.user_message_chars) {
    throw new Error(`MQL5 repair prompt exceeded bounded payload policy (${message.length} > ${mql5RepairPromptLimits.user_message_chars} chars).`);
  }
  return message;
}

export function compactMql5SourceExcerpt(source, maxChars = mql5FlashPreflightPromptLimits.source_chars) {
  const compact = String(source || "")
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("//"))
    .join("\n");
  return boundedTextExcerpt(compact, maxChars);
}

export function boundedTextExcerpt(value, maxChars) {
  const text = String(value || "");
  const limit = Math.max(200, Math.trunc(Number(maxChars) || 0));
  if (text.length <= limit) return text;
  const marker = `\n/* ... ${text.length - limit} characters omitted by prompt budget ... */\n`;
  const available = Math.max(0, limit - marker.length);
  const headChars = Math.ceil(available * 0.7);
  const tailChars = Math.max(0, available - headChars);
  return `${text.slice(0, headChars)}${marker}${tailChars ? text.slice(-tailChars) : ""}`;
}

export function boundedJsonExcerpt(value, maxChars, options = {}) {
  return boundedTextExcerpt(JSON.stringify(compactPromptValue(value, 0, options), null, 2), maxChars);
}

export function assembleCandidateIdeaUserMessage(parts = []) {
  const message = (Array.isArray(parts) ? parts : [parts]).filter(Boolean).join("\n");
  if (message.length > candidateIdeaPromptLimits.user_message_chars) {
    throw new Error(
      `Candidate-idea prompt exceeded bounded payload policy (${message.length} > ${candidateIdeaPromptLimits.user_message_chars} chars).`
    );
  }
  return message;
}

export function completeResponseShape(value, maxChars) {
  const serialized = JSON.stringify(value, null, 2);
  if (serialized.length > maxChars) {
    throw new Error(`Required JSON response shape exceeds prompt budget (${serialized.length} > ${maxChars}); response contracts must never be truncated.`);
  }
  return serialized;
}

export function compactRepairDiagnostics(diagnostics, candidate = {}) {
  const verification = diagnostics?.verification
    || (diagnostics?.static_analysis ? diagnostics : null);
  if (!verification) return diagnostics;
  const issues = Array.isArray(verification.model_review?.issues) ? verification.model_review.issues : [];
  const blockingIssues = new Set(blockingMql5SemanticModelIssues(issues, candidate));
  // Put the actual defect ahead of large successful rule/catalog evidence.
  return {
    failure_reason: diagnostics.failure_reason,
    failed_model_checks: verification.failed_model_checks,
    model_review: {
      // Advisory notes must not become source-edit instructions. In particular,
      // removing a redundant-looking guard can undo completed-bar safety.
      issues: issues.filter((issue) => !issue?.severity || blockingIssues.has(issue)),
      summary: verification.model_review?.summary,
      approved: verification.model_review?.approved
    },
    compiler: compactCompileDiagnostics(verification.compiler || {}),
    rule_errors: verification.rule_validation?.errors || [],
    static_findings: verification.static_analysis?.findings || verification.static_analysis?.errors || [],
    source_sha256: verification.source_sha256
  };
}

function compactSemanticEvidence(evidence) {
  const value = evidence && typeof evidence === "object" ? evidence : {};
  const compiler = value.compiler && typeof value.compiler === "object" ? value.compiler : {};
  const staticAnalysis = value.static_analysis && typeof value.static_analysis === "object"
    ? value.static_analysis
    : {};
  const docsMcp = value.docs_mcp && typeof value.docs_mcp === "object" ? value.docs_mcp : {};
  return {
    flash_preflight_findings: value.flash_preflight_findings,
    compiler: {
      ok: compiler.ok,
      errors: compiler.errors,
      warnings: compiler.warnings,
      diagnostic_lines: compiler.diagnostic_lines
    },
    static_analysis: {
      ok: staticAnalysis.ok,
      api_names: staticAnalysis.api_names,
      findings: staticAnalysis.findings,
      documentation_evidence: staticAnalysis.documentation_evidence
    },
    docs_mcp: {
      ok: docsMcp.ok,
      skipped: docsMcp.skipped,
      reason: docsMcp.reason,
      documents: docsMcp.documents
    },
    source_input_defaults: value.source_input_defaults,
    selected_parameters: value.selected_parameters,
    parameter_verification_context: value.parameter_verification_context
  };
}

function compactPromptValue(value, depth = 0, options = {}) {
  const maxStringChars = Math.max(80, Number(options.maxStringChars || 320));
  const maxArrayItems = Math.max(1, Number(options.maxArrayItems || 8));
  const maxObjectEntries = Math.max(1, Number(options.maxObjectEntries || 24));
  if (value === null || value === undefined || typeof value === "boolean" || typeof value === "number") {
    return value;
  }
  if (typeof value === "string") {
    const compact = value.replace(/\s+/g, " ").trim();
    return compact.length > maxStringChars ? `${compact.slice(0, maxStringChars - 3)}...` : compact;
  }
  if (depth >= 4) return "[nested evidence omitted]";
  if (Array.isArray(value)) {
    return value.slice(0, maxArrayItems).map((item) => compactPromptValue(item, depth + 1, options));
  }
  if (typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value)
        .slice(0, maxObjectEntries)
        .map(([key, item]) => [key, compactPromptValue(item, depth + 1, options)])
    );
  }
  return String(value);
}

function relevantAuthoringRulesExcerpt(value, maxChars) {
  const lines = String(value || "")
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line.startsWith("-") && /(semantic|api|buffer|copy|risk|lot|stop|direction|long|short|entry|exit|session|time|order|position|filter|parameter|bar)/i.test(line));
  return boundedTextExcerpt(lines.join("\n"), maxChars);
}
