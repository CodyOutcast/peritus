import { createHash } from "node:crypto";
import { researchStopLossPercent } from "./asset_stop_defaults.mjs";

const INDEX_ASSETS = ["US500", "US30", "USTEC"];
const text = value => String(value || "").trim();
const list = values => [...new Set((Array.isArray(values) ? values : []).map(value => text(value).toUpperCase()).filter(Boolean))];
export const researchCellKey = cell => `${cell.asset}|${cell.timeframe}`;
export const candidateResearchPlan = candidate => candidate?.parameter_manifest?.research_plan?.version === 1 ? candidate.parameter_manifest.research_plan : null;

// Optimization, forward and final sources describe one selected condition.
// Their tuned defaults must not reactivate an old broad plan or its baseline.
export function historicalResearchManifest(manifest) {
  if (!manifest?.research_plan && !manifest?.condition_adaptation) return manifest || {};
  const { research_plan, condition_adaptation, ...rest } = manifest;
  return { ...rest,
    ...(research_plan ? { research_plan_provenance: research_plan } : {}),
    ...(condition_adaptation ? { condition_adaptation_provenance: condition_adaptation } : {})
  };
}

export function normalizeResearchPlan(raw, candidate, { symbols = [], timeframes = [], initialCap = 5, followupCap = 5, operatorIdea = null, required = false } = {}) {
  if (!raw) {
    if (required) throw new Error("New ideas require parameter_manifest.research_plan with explicit applicability and initial conditions.");
    return null;
  }
  if (raw.version != null && Number(raw.version) !== 1) throw new Error("Unsupported research plan version.");
  const primaryAsset = text(candidate.intended_asset || candidate.symbol).toUpperCase();
  const primaryFrame = text(candidate.intended_timeframe || candidate.timeframe).toUpperCase();
  const assets = list(raw.applicability?.assets);
  const frames = list(raw.applicability?.timeframes);
  const configuredAssets = new Set(list(symbols));
  const configuredFrames = new Set(list(timeframes));
  if (!assets.length || !frames.length || !assets.includes(primaryAsset) || !frames.includes(primaryFrame)) throw new Error("Research applicability must include the declared primary asset and timeframe.");
  const unknownAssets = assets.filter(asset => configuredAssets.size && !configuredAssets.has(asset));
  const unknownFrames = frames.filter(frame => configuredFrames.size && !configuredFrames.has(frame));
  if (unknownAssets.length || unknownFrames.length) throw new Error(`Research plan includes unconfigured markets/timeframes: markets [${unknownAssets.join(", ")}], timeframes [${unknownFrames.join(", ")}]. Use configured markets [${[...configuredAssets].join(", ")}] and timeframes [${[...configuredFrames].join(", ")}].`);
  if (!text(raw.applicability?.rationale) || !text(raw.applicability?.timeframe_compatibility)) throw new Error("Research plan requires mechanism and timeframe-compatibility rationales.");
  const longOnly = candidate.index_long_only === true || /^long[_ -]?only\b/i.test(text(candidate.alpha_signature?.directional_behavior));
  if (longOnly && assets.some(asset => !INDEX_ASSETS.includes(asset))) throw new Error("Long-only research must stay inside the approved equity-index universe.");
  const operatorAssets = explicitOperatorAssets(operatorIdea, list(symbols));
  if (operatorAssets.length && assets.some(asset => !operatorAssets.includes(asset))) throw new Error("Research applicability violates the operator's explicit market restriction.");
  const seen = new Set();
  const normalizeCells = (values, phase, cap) => {
    if (!Array.isArray(values) || values.length > cap) throw new Error(`Research ${phase} conditions exceed the configured cap (${cap}).`);
    return values.map(value => {
      const cell = { asset: text(value.asset).toUpperCase(), timeframe: text(value.timeframe).toUpperCase(), reason: text(value.reason), parameters: value.parameters || {}, phase };
      if (!assets.includes(cell.asset) || !frames.includes(cell.timeframe) || !cell.reason) throw new Error("Each planned condition needs a permitted market, timeframe and reason.");
      if (!cell.parameters || Array.isArray(cell.parameters) || typeof cell.parameters !== "object") throw new Error("Planned parameters must be an object.");
      if (Object.values(cell.parameters).some(value => !["string", "number", "boolean"].includes(typeof value) || (typeof value === "number" && !Number.isFinite(value)))) throw new Error("Planned parameters must be finite scalar values.");
      assertResearchOverrideNames(cell.parameters, candidate.parameter_manifest);
      const key = researchCellKey(cell);
      if (seen.has(key)) throw new Error(`Duplicate research condition: ${key}`);
      seen.add(key);
      return cell;
    });
  };
  const initial = normalizeCells(raw.initial_conditions, "initial", Math.max(1, initialCap));
  const followup = normalizeCells(raw.followup_conditions || [], "followup", Math.max(0, followupCap));
  if (assets.length > 1 && initialCap > 1 && new Set(initial.map(cell => cell.asset)).size < 2) throw new Error("A multi-market hypothesis needs independent initial representatives from at least two permitted markets.");
  if (JSON.stringify({ applicability: raw.applicability, conditions: [...initial, ...followup].map(({ asset, timeframe, parameters }) => ({ asset, timeframe, parameters })) }).length > 6000) throw new Error("Research applicability/default context exceeds its 6000-character verification budget.");
  if (!initial.length || researchCellKey(initial[0]) !== `${primaryAsset}|${primaryFrame}`) throw new Error("The first research condition must be the declared primary condition.");
  if (operatorAssets.length <= initialCap && operatorAssets.some(asset => !initial.some(cell => cell.asset === asset))) throw new Error("Every explicitly permitted operator market needs an independent initial representative test.");
  const thesis = operatorIdea ? [operatorIdea.title, operatorIdea.thesis, operatorIdea.notes].filter(Boolean).join("\n") : text(raw.thesis) || candidate.logic_summary || candidate.rule_summary;
  if (!thesis) throw new Error("Research plan needs its original hypothesis.");
  return {
    version: 1, thesis: thesis.slice(0, 4000),
    origin: { kind: operatorIdea ? "operator" : raw.origin?.kind || "autonomous", inbox_id: operatorIdea?.inbox_id || raw.origin?.inbox_id || null },
    applicability: { assets, timeframes: frames, session_constraints: text(raw.applicability.session_constraints), rationale: text(raw.applicability.rationale), timeframe_compatibility: text(raw.applicability.timeframe_compatibility) },
    initial_conditions: initial, followup_conditions: followup,
    max_attempts: Math.max(initial.length + followup.length, Math.max(1, initialCap) + Math.max(0, followupCap)), max_attempts_per_condition: 2
  };
}

export function explicitOperatorAssets(idea, configured = []) {
  if (!idea) return [];
  const notes = [idea.thesis, idea.notes].filter(Boolean).join(". ");
  const clauses = notes.match(/(?:only\s+(?:try|test|trade|use)[^.]*|(?:this\s+is\s+)?for\s+[^.]*?\bonly\b)/gi) || [];
  const named = clauses.flatMap(clause => configured.filter(asset => new RegExp(`\\b${asset}\\b`, "i").test(clause)));
  if (named.length) return list(named);
  if (clauses.some(clause => /\b(?:indices|indexes|indicies|equity.index)\b/i.test(clause))) return INDEX_ASSETS.filter(asset => !configured.length || configured.includes(asset));
  return [];
}

export function researchPlanAllowsCell(plan, cell) {
  return plan.applicability.assets.includes(text(cell.asset).toUpperCase()) && plan.applicability.timeframes.includes(text(cell.timeframe).toUpperCase());
}

export function createResearchProgress(plan, sourceHash, previous = null) {
  const definitionHash = createHash("sha256").update(JSON.stringify(plan)).digest("hex");
  if (previous) {
    if (previous.source_sha256 !== sourceHash || previous.definition_sha256 !== definitionHash) throw new Error("Research progress cannot be reused after source or frozen plan changes.");
    return previous;
  }
  return { version: 1, definition: plan, definition_sha256: definitionHash, source_sha256: sourceHash, status: "pending", attempts: 0, cells: [...plan.initial_conditions, ...plan.followup_conditions].map(cell => ({ ...cell, status: "pending", attempts: 0 })), summary_note_published: false, summary_note_attempts: 0 };
}

export function startResearchCell(progress, cell) {
  const copy = structuredClone(progress);
  const target = copy.cells.find(item => researchCellKey(item) === researchCellKey(cell));
  if (!target || ["completed", "skipped"].includes(target.status)) throw new Error("Research condition is absent or already finished.");
  if (copy.attempts >= copy.definition.max_attempts || target.attempts >= copy.definition.max_attempts_per_condition) throw new Error("Research attempt budget exhausted.");
  copy.attempts += 1; target.attempts += 1; target.status = "running"; copy.status = "in_progress";
  return copy;
}

export function finishResearchCell(progress, result) {
  const copy = structuredClone(progress);
  const cell = copy.cells.find(item => researchCellKey(item) === researchCellKey(result));
  if (!cell || cell.status !== "running") throw new Error("Research result has no claimed condition.");
  const metrics = result.evaluation?.metrics;
  const empirical = result.broad_outcome !== "failed" && result.run_id && metrics && metrics.profit_factor != null && metrics.trade_count != null && Number.isFinite(Number(metrics.profit_factor)) && Number.isFinite(Number(metrics.trade_count));
  cell.status = empirical ? "completed" : "failed";
  cell.result = empirical ? { run_id: result.run_id, broad_outcome: result.broad_outcome, evaluation: result.evaluation, asset: result.asset, timeframe: result.timeframe, strategy_status: result.strategy_status } : null;
  cell.error = empirical ? null : result.message || result.reason || "No usable empirical result was produced.";
  return copy;
}

export function researchPlanSummary(progress) {
  const initial = progress.cells.filter(cell => cell.phase === "initial");
  const completed = progress.cells.filter(cell => cell.status === "completed");
  const approved = completed.filter(cell => cell.result?.broad_outcome === "broad_approved");
  const unfinished = progress.cells.filter(cell => !["completed", "skipped"].includes(cell.status));
  const pending = !progress.blocked_reason && unfinished.some(cell => cell.attempts < progress.definition.max_attempts_per_condition) && progress.attempts < progress.definition.max_attempts;
  const status = pending ? "pending" : unfinished.length ? "incomplete_technical_failure" : approved.length ? "promising_conditions_found" : "no_support_within_plan";
  return { status, complete: !pending && !unfinished.length, terminal: !pending, applicability: progress.definition.applicability, initial_conditions: initial.length, initial_completed: initial.filter(cell => cell.status === "completed").length, completed_conditions: completed.length, approved_conditions: approved.length, untested_conditions: progress.cells.filter(cell => cell.attempts === 0).length, technical_failures: unfinished.filter(cell => ["failed", "running"].includes(cell.status)).length, attempts: progress.attempts, max_attempts: progress.definition.max_attempts, run_ids: completed.map(cell => cell.result.run_id), memory_summary_published: Boolean(progress.summary_note_published), memory_summary_pending: !pending && !progress.summary_note_published && Number(progress.summary_note_attempts || 0) < 2 };
}

export function eligibleResearchCells(progress, phase = "initial") {
  if (progress.attempts >= progress.definition.max_attempts) return [];
  return progress.cells.filter(cell => cell.phase === phase && !["completed", "skipped"].includes(cell.status) && cell.attempts < progress.definition.max_attempts_per_condition);
}

export function closeUnpromisingFollowups(progress, expansionEligible) {
  const copy = structuredClone(progress);
  if (!expansionEligible && copy.cells.filter(cell => cell.phase === "initial").every(cell => cell.status === "completed" || cell.attempts >= copy.definition.max_attempts_per_condition)) {
    for (const cell of copy.cells.filter(cell => cell.phase === "followup" && cell.status === "pending")) { cell.status = "skipped"; cell.skip_reason = "No initial evidence justified follow-up; the original thesis is retained."; }
  }
  return copy;
}

export function researchCellDefaults(candidate, cell, inputs) {
  const defaults = Object.fromEntries(inputs.map(input => [input.name, input.value]));
  const stopLossPercent = researchStopLossPercent(candidate, cell.asset);
  if (stopLossPercent !== null) {
    const stopInput = inputs.find(input => input.name === "StopLossPercent");
    if (!stopInput || stopInput.type !== "double") throw new Error("Asset stop defaults require a numeric StopLossPercent input declared as double.");
    defaults.StopLossPercent = stopLossPercent;
  }
  assertResearchOverrideNames(cell.parameters, candidate.parameter_manifest);
  for (const [name, value] of Object.entries(cell.parameters || {})) {
    if (!(name in defaults)) throw new Error(`Research override is not an existing thesis input: ${name}`);
    const input = inputs.find(item => item.name === name);
    if (["int", "long", "uint", "ulong"].includes(input.type) && (!Number.isInteger(value) || (["uint", "ulong"].includes(input.type) && value < 0))) throw new Error(`Invalid research integer input: ${name}`);
    if (["double", "float"].includes(input.type) && (typeof value !== "number" || !Number.isFinite(value))) throw new Error(`Invalid research numeric input: ${name}`);
    if (input.type === "bool" && typeof value !== "boolean") throw new Error(`Invalid research boolean input: ${name}`);
    defaults[name] = value;
  }
  return defaults;
}

function assertResearchOverrideNames(parameters, manifest = {}) {
  const allowed = new Set(manifest?.thesis_inputs || []);
  const forbidden = new Set(["RiskPercent", "StopLossPercent", "UseFilters", ...(manifest?.risk_execution_inputs || [])]);
  for (const name of Object.keys(parameters || {})) {
    if (!allowed.has(name) || forbidden.has(name)) {
      throw new Error(`Research override must name a declared thesis input: ${name}. Omit fixed, filter-only and risk/execution defaults from planned overrides.`);
    }
  }
}

export function researchSummaryText(progress) {
  return [
    `Research hypothesis: ${progress.definition.thesis}`,
    `Verified implementation SHA-256: ${progress.source_sha256}; plan SHA-256: ${progress.definition_sha256}`,
    `Applies to ${progress.definition.applicability.assets.join(", ")} / ${progress.definition.applicability.timeframes.join(", ")}. ${progress.definition.applicability.session_constraints}`,
    `Compatibility: ${progress.definition.applicability.timeframe_compatibility}`,
    ...progress.cells.map(cell => `${researchCellKey(cell)}: ${cell.status}${cell.result ? `; run ${cell.result.run_id}; PF ${cell.result.evaluation.metrics.profit_factor}; trades ${cell.result.evaluation.metrics.trade_count}` : ""}${cell.error ? `; technical failure ${cell.error}` : ""}`),
    `Plan outcome: ${researchPlanSummary(progress).status}. Evidence concerns only the tested implementation and conditions; untested conditions and other implementations remain unproven. Continue existing same-core work; material changes require linked descendants. Do not repeat completed tests unchanged.`
  ].join("\n");
}
