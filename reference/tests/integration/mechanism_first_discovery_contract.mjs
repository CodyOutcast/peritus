import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { randomBytes } from "node:crypto";
import vm from "node:vm";
import {
  DISCOVERY_VERSION, DISCOVERY_CORE_FIELDS, discoveryState, reserveDiscovery, recordDiscoveryProgress,
  discoveryInventionMessages, normalizeDiscoveryHypotheses, rememberDiscoveryHypotheses,
  discoveryGroundingInstructions, groundDiscoveryCandidate, discoverySources, discoveryPromptManifest
} from "../../services/autonomous_loop/discovery_policy.mjs";
import {
  enqueueResearchQuestion, seedFrontierQuestion, selectAgendaQuestion, agendaContext,
  frontierResearchPrompt, recordResearchEvidence, selectInspirationSources, cachedInspirationSources
} from "../../services/autonomous_loop/research_agenda.mjs";
import { SEARCH_ALLOCATION_MODES, scheduledSearchAllocationMode } from "../../services/autonomous_loop/search_allocation_policy.mjs";
import { candidateIdeaPolicyViolations, applyCandidateIdeaFamilyGuard } from "../../services/autonomous_loop/candidate_idea_policy.mjs";
import { requireCanonicalStrategyFamily } from "../../services/strategy_family_classifier.mjs";
import { normalizeResearchPlan } from "../../services/autonomous_loop/research_plan.mjs";

const symbols = ["EURUSD", "USDJPY", "US500"], timeframes = ["M15", "H1"];
const source = { source_id: "source-1", title: "Independent observation", url: "https://example.org/paper?utm_source=test",
  summary: "Reported adjustment behavior and a competing explanation", request_id: "request-1", secret_winner_stat: "LEAK_SOURCE" };
const draft = { question: "Does delayed price adjustment follow a completed reversal of an unusually persistent move?",
  economic_hypothesis: "A delayed adjustment after a persistent move predicts a finite continuation before invalidation.",
  observable_signal: "A completed-bar directional displacement after a persistent move",
  reference_structure: "The completed persistent directional sequence",
  non_replaceable_setup: "Persistent movement followed by a completed reversal",
  entry_trigger: "A second completed close confirms the reversed displacement",
  directional_behavior: "Symmetric bidirectional continuation of the reversed displacement",
  entry_time_structure: "Persistent move then completed reversal then confirmation",
  primary_exit: { mode: "price_invalidation", trigger: "A completed close erases the reversed displacement" },
  falsifier: "The predicted continuation fails consistently across independent declared conditions",
  applicable_assets: ["EURUSD", "USDJPY"], applicable_timeframes: ["M15", "H1"],
  applicability_rationale: "Completed price behavior applies to liquid FX", timeframe_compatibility: "Bar-relative horizon",
  source_ids: [], followup_questions: ["Which liquidity transitions distinguish delayed adjustment from simple noise?"] };
const initialSeed = allocation => ({ strategy_id: `S-${allocation}`, variant_id: `V-${allocation}`,
  allocator: { mode: "mechanism_discovery", allocation_number: allocation } });
const state = { search_recent_allocations: [{ cell_id: "EURUSD|M15|breakout", allocation_number: 4 }] };
let seed = reserveDiscovery(state, initialSeed(5));
assert.equal(seed.symbol, null);
assert.equal(seed.required_family, null);
assert.equal(seed.discovery.inspiration_mode, "open");
assert.equal(state.mechanism_discovery.condition_last_allocation["EURUSD|M15"], 4);
let messages = discoveryInventionMessages({ symbols, timeframes, discovery: { ...seed.discovery, winner: "LEAK_DISCOVERY" },
  history: [{ question: "Previous question", mechanism: "Previous conjecture", profit_factor: "LEAK_HISTORY" }], sources: [source],
  allocator: { score: "LEAK_ALLOCATOR" }, recent_outcomes: "LEAK_OUTCOMES" });
assert.doesNotMatch(JSON.stringify(messages), /LEAK_|Independent observation/);
assert.equal(messages.length, 2);
const restored = JSON.parse(JSON.stringify(state));
const secondSeed = reserveDiscovery(restored, initialSeed(15));
assert.equal(secondSeed.discovery.inspiration_mode, "research_seeded");
assert.equal(restored.mechanism_discovery.allocations[0].status, "interrupted");
messages = discoveryInventionMessages({ symbols, timeframes, discovery: secondSeed.discovery, sources: [source] });
assert.match(JSON.stringify(messages), /Independent observation/);
assert.doesNotMatch(JSON.stringify(messages), /LEAK_SOURCE/);

const batch = normalizeDiscoveryHypotheses({ hypotheses: [draft], no_idea_reason: "" }, { symbols, timeframes });
seed.discovery.hypotheses = batch.hypotheses;
rememberDiscoveryHypotheses(state, seed);
assert.equal(state.mechanism_discovery.novelty_history[0].status, "untested_sketch");
assert.equal(normalizeDiscoveryHypotheses({ hypotheses: [], no_idea_reason: "No coherent mechanism" }, { symbols, timeframes }).hypotheses.length, 0);
assert.throws(() => normalizeDiscoveryHypotheses({ hypotheses: [] }, { symbols, timeframes }), /requires a reason/);
assert.throws(() => normalizeDiscoveryHypotheses({ hypotheses: [draft, structuredClone(draft)] }, { symbols, timeframes }), /repeats/);
assert.throws(() => normalizeDiscoveryHypotheses({ hypotheses: [{ ...draft, applicable_assets: ["UNKNOWN"] }] }, { symbols, timeframes }), /unsupported/);
assert.throws(() => normalizeDiscoveryHypotheses({ hypotheses: [{ ...draft, source_ids: ["invented-source"] }] }, { symbols, timeframes }), /unknown source/);
assert.throws(() => normalizeDiscoveryHypotheses({ hypotheses: [{ ...draft, directional_behavior: "long_only" }] }, { symbols, timeframes }), /directional/);
assert.throws(() => normalizeDiscoveryHypotheses({ hypotheses: [{ ...draft, observable_signal: "VWAP displacement" }] }, { symbols, timeframes }), /violates policy/);
assert.equal(normalizeDiscoveryHypotheses({ hypotheses: [{ ...draft, source_ids: ["source-1"] }] }, { symbols, timeframes, sources: [source] }).hypotheses.length, 1);

function groundedRaw(currentSeed = seed) {
  const original = currentSeed.discovery.hypotheses[0];
  return { strategy_id: currentSeed.strategy_id, variant_id: currentSeed.variant_id,
    strategy_name: "Original(Vincent)_EURUSD_M15", strategy_family: "momentum", filters: [], source: "",
    primary_exit_mode: original.primary_exit.mode,
    alpha_signature: { ...Object.fromEntries(DISCOVERY_CORE_FIELDS.map(key => [key, original[key]])),
      primary_exit: { trigger: original.primary_exit.trigger, mode: original.primary_exit.mode } },
    parameter_manifest: { discovery_selection: { draft_id: original.draft_id,
      selection_rationale: "Coherent testable mechanism; no performance ranking",
      primary_condition_options: ["EURUSD|M15", "USDJPY|H1"] },
      research_plan: { version: 1, thesis: original.economic_hypothesis,
        applicability: { assets: ["EURUSD", "USDJPY"], timeframes: ["M15", "H1"] },
        initial_conditions: [{ asset: "EURUSD", timeframe: "M15", reason: "Independent representative", parameters: {} },
          { asset: "USDJPY", timeframe: "H1", reason: "Equally suitable independent representative", parameters: {} }], followup_conditions: [] } } };
}
let raw = groundDiscoveryCandidate(groundedRaw(), seed, state);
assert.equal(raw.symbol, "USDJPY", "Use the less recently researched equally suitable condition");
assert.equal(raw.timeframe, "H1");
assert.equal(raw.strategy_name, "Original(Vincent)_USDJPY_H1");
assert.deepEqual(raw.parameter_manifest.discovery_provenance.original_draft, batch.hypotheses[0]);
assert.equal(raw.parameter_manifest.discovery_provenance.unselected_status, "untested_sketch");
assert.equal(discoveryPromptManifest(raw.parameter_manifest).discovery_provenance, undefined);
assert.equal(discoveryPromptManifest(raw.parameter_manifest).research_plan.thesis, draft.economic_hypothesis);
assert.ok(raw.parameter_manifest.discovery_provenance, "Prompt projection must preserve stored provenance");
for (const key of DISCOVERY_CORE_FIELDS) {
  raw = groundedRaw(); raw.alpha_signature[key] += " silently changed";
  assert.throws(() => groundDiscoveryCandidate(raw, seed, state), /immutable/);
}
raw = groundedRaw(); raw.parameter_manifest.research_plan.thesis = "Familiar winner";
assert.throws(() => groundDiscoveryCandidate(raw, seed, state), /causal thesis/);
raw = groundedRaw(); raw.parameter_manifest.research_plan.applicability.assets.push("US500");
assert.throws(() => groundDiscoveryCandidate(raw, seed, state), /widened/);
raw = groundedRaw(); raw.parameter_manifest.discovery_selection.primary_condition_options = ["US500|H1"];
assert.throws(() => groundDiscoveryCandidate(raw, seed, state), /declared initial conditions/);
assert.equal(groundDiscoveryCandidate({ parameter_manifest: { discovery_selection: { skip_reason: "All inadmissible" } } }, seed, state), null);

const backlog = { topics: [] };
const first = enqueueResearchQuestion(backlog, { question: draft.question, unresolved_gap: draft.question });
assert.equal(first.admitted, true);
assert.equal(enqueueResearchQuestion(backlog, { question: draft.question.replace("price", "EURUSD M15 price") }).admitted, false);
assert.equal(enqueueResearchQuestion(backlog, { question: "An entirely reworded version", unresolved_gap: draft.question },
  { semanticParentId: first.topic.topic_id }).admitted, false);
const revisit = enqueueResearchQuestion(backlog, { question: draft.question,
  known_findings: "Independent reported observations distinguish the first explanation",
  unresolved_gap: "Does a liquidity transition distinguish inventory adjustment from forced execution?",
  parent_question_id: first.topic.topic_id });
assert.equal(revisit.admitted, true);
assert.equal(revisit.topic.parent_question_id, first.topic.topic_id);
seedFrontierQuestion(backlog);
assert.equal(backlog.topics.length, 2, "Do not continually add bootstrap questions");
assert.equal(selectAgendaQuestion(backlog, "frontier").topic_id, first.topic.topic_id);
first.topic.status = "searched";
assert.equal(selectAgendaQuestion(backlog, "frontier").topic_id, revisit.topic.topic_id);
backlog.topics.push({ topic_id: "target", query: "Targeted research", priority: 1000, status: "queued" });
assert.equal(selectAgendaQuestion(backlog, "frontier").topic_id, revisit.topic.topic_id);
assert.equal(selectAgendaQuestion(backlog, "targeted").topic_id, "target");
assert.match(frontierResearchPrompt({ agenda_context: agendaContext(backlog, revisit.topic) }), /competing causal explanations/);
assert.equal(recordResearchEvidence(backlog, revisit.topic, [source]).new_sources, 1);
assert.equal(recordResearchEvidence(backlog, revisit.topic, [{ ...source, source_id: "different-provider-id", url: "https://www.example.org/paper?utm_medium=repeat" }]).new_sources, 0);
assert.equal(revisit.topic.last_evidence_delta.semantic_novelty_established, false);
assert.equal(selectInspirationSources(backlog, [source, { source_id: "fresh", url: "https://example.org/fresh", title: "Fresh" }])[0].source_id, "fresh");

// Exercise real runner orchestration with in-memory providers. No network, MT5,
// credentials, application-state edits, or paid model calls are used.
const runner = readFileSync(new URL("../../services/autonomous_loop/runner.mjs", import.meta.url), "utf8");
function definition(name, source = runner) {
  const match = new RegExp(`^(?:async )?function ${name}\\(`, "m").exec(source);
  assert.ok(match, name);
  const rest = source.slice(match.index), end = /\n(?:async )?function \w+\(/.exec(rest);
  return end ? rest.slice(0, end.index) : rest;
}
const normalizationVm = { candidateIdeaPolicyViolations, applyCandidateIdeaFamilyGuard,
  requireCanonicalStrategyFamily, normalizeResearchPlan,
  config: { symbols, timeframes, initialScoutMaxCells: 5, broadExpansionMaxCells: 5 },
  stringOrDefault: (value, fallback) => typeof value === "string" && value.trim() ? value : fallback,
  objectOrDefault: (value, fallback) => value && typeof value === "object" && !Array.isArray(value) ? value : fallback,
  normalizeTransferabilityScope: value => value || "condition_specific", normalizeSource: value => value || "",
  candidateUsesIndexLongOnly: () => false, simpleRuleSummary: value => value, normalizeFilters: value => value,
  sanitizeResearchText: (value, max) => String(value || "").slice(0, max),
  defaultTransferabilityRationale: () => "Explicit thesis compatibility", deriveAlphaSignature: () => ({}) };
vm.createContext(normalizationVm);
for (const name of ["assertGeneratedCandidateShape", "requireNonEmptyString", "requirePlainObject", "requireStringArray",
  "normalizeCandidate", "normalizeCandidateIdea"]) vm.runInContext(definition(name), normalizationVm);
const completeRaw = groundedRaw();
delete completeRaw.source;
Object.assign(completeRaw, { intended_asset: "EURUSD", intended_timeframe: "M15", rule_summary: "Trade a confirmed directional displacement",
  logic_summary: draft.economic_hypothesis, backbone_name: "Delayed adjustment", backbone_narrative: draft.economic_hypothesis,
  filter_rationale: "No optional filter", backbone_tunables: {}, backbone_rules: {
    buy: "Buy a confirmed upward displacement after reversal", sell: "Sell a confirmed downward displacement after reversal",
    exit: draft.primary_exit.trigger } });
completeRaw.alpha_signature.exits = [draft.primary_exit.trigger];
Object.assign(completeRaw.parameter_manifest.research_plan.applicability, {
  rationale: draft.applicability_rationale, timeframe_compatibility: draft.timeframe_compatibility });
Object.assign(completeRaw.parameter_manifest, { thesis_inputs: [], risk_execution_inputs: ["RiskPercent", "StopLossPercent"],
  fixed_standard_parameters: ["PERIOD_CURRENT", "PRICE_CLOSE"] });
const fullyPlaced = groundDiscoveryCandidate(completeRaw, seed, state);
const fullyNormalized = normalizationVm.normalizeCandidateIdea(fullyPlaced,
  { ...seed, symbol: fullyPlaced.symbol, timeframe: fullyPlaced.timeframe, required_family: null });
assert.equal(fullyNormalized.symbol, "USDJPY");
assert.equal(fullyNormalized.parameter_manifest.discovery_provenance.original_draft.core_hash, batch.hypotheses[0].core_hash);
assert.equal(fullyNormalized.alpha_spec_locked, true);
const steps = [], events = [], records = [];
let liveSeed, empty = false;
const config = { symbols, timeframes, searchExplorationPct: 70, mechanismDiscoveryPct: 10,
  mechanismFirstDiscoveryEnabled: true, modelGenerationAttempts: 1, fromDate: "2020.01.01", toDate: "2025.01.01" };
const context = { DISCOVERY_VERSION, SEARCH_ALLOCATION_MODES, scheduledSearchAllocationMode, randomBytes,
  discoveryState, reserveDiscovery, recordDiscoveryProgress, discoveryInventionMessages, normalizeDiscoveryHypotheses,
  rememberDiscoveryHypotheses, discoverySources, groundDiscoveryCandidate,
  dateTimeStamp: () => "20261112000000", nowIso: () => "2026-11-12T00:00:00.000Z",
  writeLoopState: () => {}, appendLog: row => events.push(row), writeDiscoveryProvenance: (state, seed) => records.push(JSON.parse(JSON.stringify({ state, seed }))),
  updateCurrentWorkItem: () => {}, writeHeartbeat: () => {}, safeWriteEvent: async () => {},
  loadSearchYieldSummary: async () => { throw new Error("Discovery must not load winner rankings before invention"); },
  fetchMemoryGuidance: async () => { steps.push("memory"); return []; },
  reasoningModelConfig: () => ({ api_key: "fixture" }),
  deepSeekJson: async () => { steps.push("invention"); return { hypotheses: empty ? [] : [draft], no_idea_reason: empty ? "No coherent hypothesis" : "" }; },
  generateCandidateStageWithRetries: async (config, seed, options) => options.normalize(await options.generate(config, "")),
  generateCandidateIdea: async (_, seed) => { steps.push("grounding"); return groundedRaw(seed); },
  normalizeCandidateIdea: value => value,
  queueResearchQuestions: async () => {}, queueMeasuredConditionQuestion: async () => {}, candidateResearchPlan: value => value.parameter_manifest?.research_plan,
  terminalCandidateFailureDetails: () => null, sanitizeError: value => String(value),
  cleanObject: value => value, exploitSaturationWindow: () => 90,
  duplicateCheckWithLearningLineage: value => value, recordDuplicateGateOutcome: () => {},
  duplicateConceptForCandidate: () => "fixture mechanism",
  checkDuplicateAlpha: async () => { steps.push("duplicate_gate"); return { duplicate_alpha_verdict: "possible_duplicate", match_cohort: "portfolio_reference" }; },
  generateCandidateSourceWithRetries: async () => { throw new Error("Source generation must not bypass a duplicate block"); }
};
vm.createContext(context);
for (const name of ["buildAllocatedCycleSeed", "runMechanismFirstDiscovery", "recordSearchAllocationOutcome", "processCandidatePipeline", "runResearchCycle"]) vm.runInContext(definition(name), context);
const firstDiscoveryAllocation = Array.from({ length: 100 }, (_, index) => index + 1).find(allocationNumber =>
  scheduledSearchAllocationMode({ allocationNumber, coveragePct: 70, mechanismDiscoveryPct: 10 }) === "mechanism_discovery");
const liveState = { fresh_candidate_allocations: firstDiscoveryAllocation - 1, total_cycles: 10 };
liveSeed = await context.buildAllocatedCycleSeed(null, config, liveState, 10);
assert.equal(liveSeed.allocator.cell_id, null);
const result = await context.runResearchCycle(null, config, liveState, 10, liveSeed);
assert.equal(result.strategy_status, "duplicate_skipped");
assert.deepEqual(steps, ["invention", "memory", "grounding", "duplicate_gate"]);
assert.equal(liveState.search_recent_allocations[0].outcome, "duplicate_block");
assert.equal(liveState.mechanism_discovery.allocations[0].status, "completed");
assert.equal(records.at(-1).seed.discovery.hypotheses[0].economic_hypothesis, draft.economic_hypothesis);

steps.length = 0;
context.discoveryResearchTopic = () => ({ topic_id: "frontier-fixture", query: "Unresolved participation question", kind: "frontier" });
context.fetchExternalResearchGuidance = async () => { steps.push("research_sources"); return [source]; };
context.readResearchBacklog = () => ({ topics: [] });
context.selectInspirationSources = selectInspirationSources;
context.cachedInspirationSources = cachedInspirationSources;
context.recordResearchEvidence = recordResearchEvidence;
context.writeResearchBacklog = () => {};
const seededSeed = reserveDiscovery(liveState, initialSeed(firstDiscoveryAllocation + 10));
assert.equal(seededSeed.discovery.inspiration_mode, "research_seeded");
await context.runResearchCycle(null, config, liveState, 20, seededSeed);
assert.deepEqual(steps, ["research_sources", "invention", "memory", "grounding", "duplicate_gate"]);

// A provider-not-due result must reuse genuine observations, not winner memory
// or an unrelated question's purported findings. No additional provider call.
const cacheBacklog = { topics: [{ topic_id: "observed", status: "searched", last_searched_at: new Date().toISOString(),
  observation_notes: [{ ...source, summary: "Reported participation changes precede delayed price adjustment." }] }], source_usage: {} };
const unseenQuestion = { topic_id: "unseen", question: "A different unresolved question", kind: "frontier" };
cacheBacklog.topics.push(unseenQuestion);
context.discoveryResearchTopic = () => unseenQuestion;
context.readResearchBacklog = () => cacheBacklog;
context.fetchExternalResearchGuidance = async () => { steps.push("research_sources"); return []; };
const fallbackState = { fresh_candidate_allocations: 200, mechanism_discovery: { next_ordinal: 1 } };
const fallbackSeed = reserveDiscovery(fallbackState, initialSeed(201));
steps.length = 0;
await context.runResearchCycle(null, config, fallbackState, 21, fallbackSeed);
assert.deepEqual(steps, ["research_sources", "invention", "memory", "grounding", "duplicate_gate"]);
assert.equal(fallbackSeed.discovery.source_origin, "research_agenda_cache");
assert.equal(fallbackSeed.discovery.source_observations.length, 1);
assert.equal(unseenQuestion.reported_findings, undefined, "Inspiration does not answer an unresearched question");
assert.equal(unseenQuestion.status, undefined);
assert.ok(cacheBacklog.source_usage[discoverySources([source])[0].identity].uses > 0);

// Empty and expired caches defer before any invention/model or grounding call.
context.readResearchBacklog = () => ({ topics: [], source_usage: {} });
const deferredState = { fresh_candidate_allocations: 210, mechanism_discovery: { next_ordinal: 1 } };
const deferredSeed = reserveDiscovery(deferredState, initialSeed(211));
steps.length = 0;
const deferred = await context.runResearchCycle(null, config, deferredState, 22, deferredSeed);
assert.equal(deferred.strategy_status, "discovery_research_deferred");
assert.deepEqual(steps, ["research_sources"]);
assert.equal(deferredState.mechanism_discovery.allocations[0].defer_reason, "research_observations_unavailable");
assert.equal(deferredState.mechanism_discovery.allocations[0].source_count, 0);
const cacheNow = Date.parse("2026-11-14T00:00:00Z");
assert.equal(cachedInspirationSources({ topics: [{ last_searched_at: "2026-10-01T00:00:00Z",
  observation_notes: [source] }] }, { nowMs: cacheNow, maxAgeHours: 24 }).length, 0);
assert.equal(cachedInspirationSources({ topics: [{ last_searched_at: "2026-11-14T00:00:00Z",
  observation_notes: [{ source_id: "empty", url: "https://example.org/empty", summary: "" }] }] }, { nowMs: cacheNow }).length, 0);

// Rotate across the full observation cache, not merely its first four rows.
const rotationCache = { topics: [{ last_searched_at: "2026-11-14T00:00:00Z", observation_notes:
  Array.from({ length: 6 }, (_, i) => ({ ...source, source_id: `cached-${i}`, url: `https://example.org/${i}` })) }], source_usage: {} };
for (let i = 0; i < 4; i++) rotationCache.source_usage[`example.org/${i}`] = { last_used_at: "2026-11-14T00:00:00Z" };
assert.equal(cachedInspirationSources(rotationCache, { nowMs: cacheNow })[0].source_id, "cached-4");

empty = true; steps.length = 0;
const emptyState = { fresh_candidate_allocations: firstDiscoveryAllocation - 1 };
const emptySeed = await context.buildAllocatedCycleSeed(null, config, emptyState, 10);
assert.equal((await context.runResearchCycle(null, config, emptyState, 10, emptySeed)).strategy_status, "discovery_no_hypothesis");
assert.deepEqual(steps, ["invention"]);
assert.equal(emptyState.search_recent_allocations[0].cell_id, "");
assert.equal(emptyState.search_recent_allocations[0].outcome, "discovery_no_hypothesis");
assert.equal(emptyState.mechanism_discovery.allocations[0].empirical_evidence, false);
assert.equal(emptyState.mechanism_discovery.review.settled_allocations, 1);
context.recordSearchAllocationOutcome(emptyState, emptySeed, { strategy_status: "discovery_no_hypothesis" }, config, {});
assert.equal(emptyState.mechanism_discovery.review.settled_allocations, 1, "Review counter must be idempotent");
const modes = Array.from({ length: 100 }, (_, index) => scheduledSearchAllocationMode({ allocationNumber: index + 1, coveragePct: 70, mechanismDiscoveryPct: 10 }));
assert.equal(modes.filter(mode => mode === "mechanism_discovery").length, 10);
assert.equal(modes.filter(mode => mode === "coverage").length, 70);
assert.equal(modes.filter(mode => mode === "exploit").length, 20);

const agenda = { topics: [] }, toolCalls = [];
const agendaConfig = { researchBacklogEnabled: true, researchBacklogMaxTopics: 20,
  mechanismFirstDiscoveryEnabled: true, symbols, timeframes, knowledgeRefreshLimit: 5,
  knowledgeRefreshCacheTtlHours: 720, unifuncsMaxDepth: 5, externalResearchCacheTtlHours: 336 };
const agendaVm = { enqueueResearchQuestion, seedFrontierQuestion, selectAgendaQuestion, agendaContext,
  frontierResearchPrompt, readResearchBacklog: () => agenda, writeJson: () => {}, researchBacklogPath: "in-memory",
  utcDay: () => "2026-11-12", nowIso: () => "2026-11-12T00:00:00Z", sanitizeError: String,
  appendLog: row => events.push(row), knowledgeRefreshAssetContext: () => "Liquid market", knowledgeRefreshTimeframeContext: () => "Clock horizon",
  normalizeDeepResearchDepth: value => value || "deep_search", unifuncsModelForDepth: () => "s3-pro",
  seedResearchBacklog: (_, backlog) => backlog.topics.push({ topic_id: "targeted", query: "Targeted session question", status: "queued", priority: 80 }),
  safeCallTool: async (_, tool, args) => { toolCalls.push({ tool, args }); return { ok: true, data: { matches: [] } }; }
};
vm.createContext(agendaVm);
for (const name of ["writeResearchBacklog", "queueResearchQuestions", "nextResearchBacklogTopic", "knowledgeRefreshTopic",
  "knowledgeRefreshSearchArgs", "knowledgeRefreshOutputPrompt", "externalResearchQuery", "externalResearchSearchArgs"]) vm.runInContext(definition(name), agendaVm);
assert.equal(agendaVm.knowledgeRefreshTopic(agendaConfig, 1, 1).kind, "targeted");
const frontier = agendaVm.knowledgeRefreshTopic(agendaConfig, 2, 2);
assert.equal(frontier.kind, "frontier");
assert.equal(frontier.symbol, null);
const refreshArgs = agendaVm.knowledgeRefreshSearchArgs(agendaConfig, frontier, "deep_search");
assert.match(refreshArgs.output_prompt, /competing causal explanations/);
assert.ok(refreshArgs.important_keywords.every(value => typeof value === "string"));
const researchSeed = { frontier_topic: frontier, symbol: "LEAK_FORCED_ASSET", timeframe: "LEAK_FORCED_FRAME" };
assert.doesNotMatch(agendaVm.externalResearchQuery(researchSeed), /LEAK_/);
const researchArgs = agendaVm.externalResearchSearchArgs(agendaConfig, researchSeed, frontier.query, 4, 336, { research_depth: "deep_search" });
assert.doesNotMatch(researchArgs.output_prompt, /LEAK_/);
await agendaVm.queueResearchQuestions(null, agendaConfig, ["Which session transitions distinguish persistence from transient noise?"], "fixture");
assert.equal(toolCalls.filter(row => row.tool === "memory.upsert_note").length, 1);
assert.equal(toolCalls.at(-1).args.metadata.empirical_evidence, false);
agenda.question_admissions.count = 12;
const callsBeforeCap = toolCalls.length;
await agendaVm.queueResearchQuestions(null, agendaConfig, ["Which new observation distinguishes the alternate causal account?"], "fixture");
assert.equal(toolCalls.length, callsBeforeCap, "Question indexing must stay bounded");
const pendingTarget = { topic_id: "pending-target", status: "queued", kind: "targeted" };
agenda.topics.push(pendingTarget, ...Array.from({ length: 30 }, (_, index) => ({ topic_id: `frontier-${index}`, kind: "frontier", status: "searched" })));
agendaVm.writeResearchBacklog(agendaConfig, agenda);
assert.ok(agenda.topics.some(row => row.topic_id === "pending-target"), "Frontier churn cannot evict pending targeted research");
assert.ok(agenda.topics.length <= 20);

const server = readFileSync(new URL("../../openclaw/plugins/tiro-tools/server.mjs", import.meta.url), "utf8");
const qualityVm = { plainObject: value => value && typeof value === "object" ? value : {},
  hostTitle: url => new URL(url).hostname, nonLatinLetterRatio: () => 0, process: { env: {} },
  positiveNumber: (value, fallback) => Number(value) > 0 ? Number(value) : fallback };
vm.createContext(qualityVm);
vm.runInContext(definition("unifuncsSourceQuality", server), qualityVm);
const observationSource = { url: "https://independent.example/paper", title: "Participation and delayed adjustment",
  metadata: { content: "Empirical observations from a measured dataset quantify inventory adjustment and price impact. ".repeat(15) } };
assert.ok(qualityVm.unifuncsSourceQuality(observationSource, "participation delayed adjustment", "en", "market_observations").score >= 2);
assert.ok(qualityVm.unifuncsSourceQuality(observationSource, "participation delayed adjustment", "en").score < 2,
  "Frontier scoring must not silently alter ordinary strategy-source scoring");
assert.ok(qualityVm.unifuncsSourceQuality({ url: "https://fxroboteasy.com/promotion", metadata: { content: "Buy this amazing robot now. ".repeat(50) } },
  "participation delayed adjustment", "en", "market_observations").score < 2);
console.log(JSON.stringify({ ok: true, independent_prompt_projection: true, immutable_thesis: true,
  semantic_question_revisit: true, source_reuse_tracking: true, restart_accounting: true,
  empty_attempt_recorded: true, duplicate_gate_before_source: true, allocation: "20/70/10", external_calls: 0 }));
