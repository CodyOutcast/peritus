import { refinedBackboneTunables } from "../../services/autonomous_loop/refinement_edits.mjs";
import { conditionSourcePaths, conditionResearchEligibilitySql } from "../../services/strategy_results.mjs";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { createHash } from "node:crypto";
import pg from "pg";
import { conditionInputParameters, validateCrossConditionParameters } from "../../services/autonomous_loop/condition_parameters.mjs";
import { crossConditionAdaptationQuery, crossConditionAdaptationClaimId, claimCrossConditionAdaptationSql } from "../../services/autonomous_loop/cross_condition_adaptation.mjs";
import { refinementRetryEligibilitySql, REFINEMENT_RECOVERY_VERSION } from "../../services/autonomous_loop/research_scheduling.mjs";
import { coarseOptimizerValues, boundOptimizerParameters } from "../../services/autonomous_loop/optimizer_ranges.mjs";
import { historicalResearchManifest } from "../../services/autonomous_loop/research_plan.mjs";
import { normalizeMql5FunctionSource } from "../../services/mql5_validation/mql5_primitives.mjs";
import { normalizeGeneratedTradePreamble } from "../../services/autonomous_loop/validation_repairs.mjs";
import { replaceMql5SourceHeader } from "../../services/mql5_validation/source_header.mjs";
import { terminalCandidateFailure } from "../../services/autonomous_loop/candidate_failure_policy.mjs";
import { ModelJsonParseError } from "../../services/autonomous_loop/model_json.mjs";

const runner = fs.readFileSync("services/autonomous_loop/runner.mjs", "utf8");
const section = (start, end) => runner.slice(runner.indexOf(start), runner.indexOf(end, runner.indexOf(start) + start.length));
const evaluate = (code, name, context = {}) => vm.runInNewContext(`${code}\n${name}`, {conditionSourcePaths,...context});
const fullHash = source => createHash("sha256").update(source).digest("hex");
const applyHeader = evaluate(section("function applyHeaderMetadata", "function validationArgs"), "applyHeaderMetadata", {
  normalizeGeneratedTradePreamble, replaceMql5SourceHeader,
  magicNumber: evaluate(section("function magicNumber", "function shortHash"), "magicNumber", { createHash }),
  safeId: value => String(value || "item").replace(/[^A-Za-z0-9_.-]/g, "_")
});
const extract = evaluate(section("function extractMqlInputs", "function buildOptimizationSearchPlan"), "extractMqlInputs");
const applyDefaults = evaluate(section("function applyInputDefaults", "function sourceWithMt5OptimizerRanges"), "applyInputDefaults", {
  escapeRegExp: value => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), formatMqlValue: value => typeof value === "string" ? JSON.stringify(value) : String(value)
});
const source = "input int ATRPeriod = 288;\ninput int SessionHour = 8;\ninput double RiskPercent = 1.0;\ninput bool UseFilters = true;\nvoid OnTick(){ EvaluateOriginalSignal(ATRPeriod); }";
const inputs = extract(source);
const condition = { strategy_id: "fixture", variant_id: "fixture-V1", condition_id: "target", asset: "USDJPY", timeframe: "H1",
  default_parameters_json: { inputs: { ATRPeriod: 24, SessionHour: 8, RiskPercent: 1, UseFilters: true } },
  optimized_parameters_json: { SessionHour: 10 }, final_parameters_json: { SessionHour: 11 },
  broad_metrics_json: { profit_factor: 0.95, trade_count: 500 },
  adaptation_peer: { condition_id: "peer", asset: "XAUUSD", timeframe: "M5", broad_metrics: { profit_factor: 1.4, trade_count: 600 } }
};
assert.equal(conditionInputParameters(inputs, condition).ATRPeriod, 24);
assert.equal(conditionInputParameters(inputs, condition, "forward").SessionHour, 10);
assert.equal(conditionInputParameters(inputs, condition, "refinement").SessionHour, 11);
assert.equal(conditionInputParameters(inputs, {}).ATRPeriod, 288, "Legacy conditions fall back to source defaults.");
assert.throws(() => conditionInputParameters(inputs, { default_parameters_json: { inputs: { ATRPeriod: 24.1 } } }), /Invalid/);
assert.throws(() => conditionInputParameters(inputs, { default_parameters_json: { inputs: { RemovedInput: 1 } } }), /absent/);
const legacy = { default_parameters_json: { inputs: { RemovedInput: 14, ATRPeriod: 24 } }, optimized_parameters_json: { RemovedInput: 13 } };
const rebaseline = conditionInputParameters(inputs, legacy, "rebaseline");
assert.equal(rebaseline.ATRPeriod, 24);
assert.equal(rebaseline.RemovedInput, undefined, "Only a fresh legacy rebaseline may omit obsolete input names.");
assert.throws(() => conditionInputParameters(inputs, legacy, "forward"), /absent/);
assert.throws(() => conditionInputParameters(inputs, { ...legacy, parameter_manifest_json: { research_plan: {} } }, "rebaseline"), /absent/);

let rebaselineInputs;
let rebaselineStored;
const baselineCycle = evaluate(section("async function runConditionStandardRebaselineCycle", "async function runConditionOptimizationCycle"), "runConditionStandardRebaselineCycle", {
  localWorkRoot: "fixture", join: (...parts) => parts.join("/"), readJson: () => ({}), readText: () => source, existsSync: () => true,
  testStandardEvidence: () => ({ test_standard_version: "10k_v1", initial_deposit: 10000 }),
  writeHeartbeat: () => {}, appendLog: () => {}, safeWriteEvent: async () => {}, extractMqlInputs: extract, conditionInputParameters,
  candidateFromConditionSource: (_condition, _metadata, source) => ({ source }), safeId: value => value,
  dateTimeStamp: () => "fixture", compileMcpTimeoutMs: () => 1000, cleanupTemporaryCompileArtifacts: () => {},
  hasCoreMetrics: () => true, isNearMissBroad: () => false, sanitizeError: error => error.message,
  callTool: async (_client, name, args) => {
    if (name === "mt5.compile_mq5_temp") { assert.equal(args.source, source); return { data: { ok: true } }; }
    if (name === "strategy.update_condition") rebaselineStored = args;
    return {};
  },
  runBacktest: async (_client, _config, _candidate, _compile, options) => { rebaselineInputs = options.expertParameters; return {}; },
  recordBroadScoutResult: async (_client, _config, _candidate, _backtest, options) => {
    assert.equal(options.defaultInputParameters.RemovedInput, undefined);
    assert.equal(options.defaultInputParameters.ATRPeriod, 24);
    return { broad_outcome: "broad_approved", evaluation: { metrics: { profit_factor: 1.4, trade_count: 500 } }, run_id: "fixture" };
  }
});
const baselineResult = await baselineCycle({}, {}, { ...condition, ...legacy }, 1);
assert.equal(baselineResult.result, "completed");
assert.equal(rebaselineInputs.find(input => input.name === "ATRPeriod").value, 24);
assert(!rebaselineInputs.some(input => input.name === "RemovedInput"));
assert.equal(Object.keys(rebaselineStored.optimized_parameters).length, 0);
assert.equal(Object.keys(rebaselineStored.final_parameters).length, 0);
assert.equal(Object.keys(rebaselineStored.forward_metrics).length, 0, "Legacy evidence must be cleared before promotion after the fresh baseline.");
assert.deepEqual(Array.from(baselineResult.obsolete_legacy_baseline_inputs), ["RemovedInput"]);

const plan = evaluate(section("function buildOptimizationSearchPlan", "function buildFinalReoptimizationPlan"), "buildOptimizationSearchPlan", {
  approvedTunableNames: () => new Set(["ATRPeriod"]), fixedParameterNames: () => new Set(), riskParameterNames: () => new Set(["RiskPercent"]),
  buildOptimizationContext: () => ({}), coarseValuesForInput: coarseOptimizerValues, parameterPriority: () => 1, boundOptimizerParameters
});
let optimizerParameters;
let optimizerPlan;
let stored;
let diagnosticOnly = false;
let refinementCondition;
const optimize = evaluate(section("async function runConditionOptimizationCycle", "async function failConditionOptimizationClosed"), "runConditionOptimizationCycle", {
  localWorkRoot: "fixture", join: (...parts) => parts.join("/"), readJson: () => ({ parameter_manifest: {} }),
  readText: () => source, existsSync: () => true, writeHeartbeat: () => {}, appendLog: () => {}, safeWriteEvent: async () => {},
  extractMqlInputs: extract, objectOrDefault: (value, fallback) => value || fallback, conditionInputParameters,
  buildOptimizationSearchPlan: plan, evaluateOptimizedMetrics: () => ({ passed: true, reason: "passed" }),
  runMt5OptimizationBacktestWithRetry: async (_client, _config, _condition, actualSource, defaults, searchPlan) => {
    assert.equal(actualSource, source, "Shared source must remain untouched.");
    optimizerParameters = defaults; optimizerPlan = searchPlan;
    if (diagnosticOnly) return { bestDiagnostic: { parameters: { ...defaults, ATRPeriod: 18 }, metrics: { profit_factor: 1.25, trade_count: 500 } }, rows: [], manifest: {} };
    return { bestOverall: { parameters: defaults, metrics: { profit_factor: 1.4, trade_count: 500 } }, rows: [], manifest: {} };
  }, finishConditionOptimization: async (_client, _config, _condition, outcome) => { stored = outcome; },
  handleOptimizationNearMiss: async (_client, _config, actualCondition) => { refinementCondition = actualCondition; }
});
await optimize({}, { maxOptimizationParameters: 3, maxOptimizationValuesPerParameter: 5, mt5OptimizerMaxPasses: 125 }, condition, 1);
assert.equal(optimizerParameters.ATRPeriod, 24);
assert.deepEqual(Array.from(optimizerPlan.parameters[0].values), [12, 18, 24, 30, 36]);
assert.equal(stored.optimizedParameters.ATRPeriod, 24);
assert.equal(optimizerPlan.starting_parameters.ATRPeriod, 24);
diagnosticOnly = true;
await optimize({}, { maxOptimizationParameters: 3, maxOptimizationValuesPerParameter: 5, mt5OptimizerMaxPasses: 125 }, condition, 2);
assert.equal(stored.status, "rejected");
assert.equal(stored.optimizedParameters.ATRPeriod, 18);
assert.equal(refinementCondition.optimized_parameters_json.ATRPeriod, 18, "Inline refinement must use the parameters that produced the diagnostic metrics.");

const allowed = new Set(["ATRPeriod", "SessionHour"]);
const baselineSource = applyDefaults(source, conditionInputParameters(inputs, condition));
const baselineInputs = extract(baselineSource);
// Production duration inputs must remain valid when the response includes
// unchanged defaults as well as when adapting the duration to another market.
const timingInputs = extract("input int RangeMinutes = 60;\ninput int PivotMaxAgeMinutes = 960;\ninput int HoldHours = 48;\ninput int SessionHour = 8;\ninput int EntryStartMinute = 0;");
const timingAllowed = new Set(timingInputs.map(input => input.name));
for (const parameters of [
  { RangeMinutes: 60, PivotMaxAgeMinutes: 960, HoldHours: 48, SessionHour: 9, EntryStartMinute: 0 },
  { RangeMinutes: 90, PivotMaxAgeMinutes: 1440, HoldHours: 72 },
  { SessionHour: 0, EntryStartMinute: 59 }
]) validateCrossConditionParameters({ parameters, change_rationale: "Adapt the target horizon or session." }, timingInputs, timingAllowed);
for (const parameters of [
  { RangeMinutes: 0 }, { PivotMaxAgeMinutes: -1 }, { HoldHours: 0 },
  { SessionHour: -1 }, { SessionHour: 24 }, { EntryStartMinute: -1 }, { EntryStartMinute: 60 }
]) assert.throws(() => validateCrossConditionParameters({ parameters, change_rationale: "Invalid timing" }, timingInputs, timingAllowed), /Invalid (duration|session) input/);
for (const parameters of [{ RiskPercent: 2 }, { UseFilters: false }, { ATRPeriod: 24 }, { ATRPeriod: 0 }, { SessionHour: 24 }, { ATRPeriod: 24.5 }]) {
  assert.throws(() => validateCrossConditionParameters({ parameters, change_rationale: "fixture" }, baselineInputs, allowed));
}
assert.throws(() => validateCrossConditionParameters({ parameters: { A: 2, B: 2, C: 2, D: 2 }, change_rationale: "Too many changes" },
  ["A", "B", "C", "D"].map(name => ({ name, type: "int", value: 1 })), new Set(["A", "B", "C", "D"])), /at most three/);
assert.throws(() => validateCrossConditionParameters({ parameters: { ATRPeriod: 20 }, source: "replacement", change_rationale: "fixture" }, baselineInputs, allowed), /only parameters/);
let modelCalls = 0;
let invalid = false;
let recoverInvalid = false;
let transportFailure = false;
const retryEvents = [];
const metadata = { strategy_family: "breakout", parameter_manifest: { thesis_inputs: [...allowed], fixed_inputs: ["UseFilters"],
  research_plan: { thesis: "fixture", applicability: { assets: ["XAUUSD", "USDJPY"], timeframes: ["M5", "H1"] } } } };
const generate = evaluate(section("async function generateCrossConditionAdaptationCandidate", "async function generateRefinementCandidate"), "generateCrossConditionAdaptationCandidate", {
  strategyNameForCondition: evaluate(section("function strategyNameForCondition", "function durablePortfolioRebalanceResult"), "strategyNameForCondition"),
  metadataForCondition: () => metadata,
  ModelJsonParseError, appendLog: event => retryEvents.push(event), sanitizeError: error => error.message, modelCallFailureDetails: () => ({}),
  candidateFromConditionSource: () => ({ strategy_name: "Example(V1)_XAUUSD_M5", strategy_family: "breakout", parameter_manifest: { ...metadata.parameter_manifest, research_plan: undefined, research_plan_provenance: metadata.parameter_manifest.research_plan } }),
  refinedBackboneTunables, extractMqlInputs: extract, fixedParameterNames: () => new Set(["UseFilters"]), riskParameterNames: () => new Set(["RiskPercent"]),
  collectNamedValues: (values, set) => { for (const value of values || []) set.add(value); }, conditionInputParameters,
  routineModelConfig: (_config, _temperature, options) => ({ ...options, json_schema: options.jsonSchema, api_key: "fixture" }), objectOrDefault: (value, fallback) => value || fallback,
  validateCrossConditionParameters, normalizeCandidate: value => ({ ...value, source: applyHeader(value.source, value) }), applyHeaderMetadata: applyHeader, applyInputDefaults: applyDefaults, fullHash, normalizeMql5FunctionSource,
  deepSeekJson: async (config, messages, budget) => {
    modelCalls++;
    budget.remaining--;
    if (transportFailure) throw Object.assign(new Error("Unavailable"), { failure_stage: "transport" });
    assert(messages[1].content.includes('"asset":"XAUUSD"'));
    assert(messages[1].content.includes('"value":24'));
    assert.match(messages[0].content, /only the permitted_inputs names/);
    assert(messages[1].content.includes('"required":["ATRPeriod","SessionHour"]'));
    const parameters = invalid || recoverInvalid ? { RiskPercent: 2 } : { ATRPeriod: 20, SessionHour: 9 };
    if (recoverInvalid) recoverInvalid = false;
    try { return config.validateResponse({ parameters, change_rationale: "Use the target's liquid session and horizon.",
      mismatch_diagnosis: { kind: "horizon_scale", observed_evidence: "Target H1 uses 24 bars; the peer M5 horizon has a different clock duration.", expected_effect: "Align the target horizon while retaining the measured signal." } }); }
    catch (error) { error.failure_stage = "model_response_validation"; throw error; }
  }
});
const seed = { strategy_id: "fixture", variant_id: "fixture-V2", parent_variant_id: "fixture-V1", symbol: "USDJPY", timeframe: "H1" };
const adapted = await generate({ modelMaxTokens: 3000 }, seed, condition, baselineSource);
assert.equal(modelCalls, 1);
assert.equal(adapted.transferability_scope, "condition_specific");
assert.equal(adapted.strategy_name, "Example(V1)_USDJPY_H1");
assert.match(adapted.source, /Strategy Name: Example\(V1\)_USDJPY_H1/);
assert.doesNotMatch(adapted.source, /Strategy Name: Example\(V1\)_XAUUSD_M5/);
assert.equal(adapted.parameter_manifest.research_plan, undefined);
assert.equal(adapted.parameter_manifest.condition_adaptation.baseline_parameters.ATRPeriod, 24);
assert.equal(adapted.source, applyHeader(applyDefaults(baselineSource, { ATRPeriod: 20, SessionHour: 9 }), adapted));
assert(adapted.source.includes("void OnTick(){ EvaluateOriginalSignal(ATRPeriod); }"));
assert(adapted.source.includes("RiskPercent = 1"));
const checkSource = evaluate(section("function assertConditionAdaptationSource", "async function generateRefinementCandidate"), "assertConditionAdaptationSource", {
  extractMqlInputs: extract, applyInputDefaults: applyDefaults, fullHash, normalizeMql5FunctionSource
});
checkSource(adapted);
checkSource({ ...adapted, source: applyHeader(adapted.source, adapted) });
checkSource({ ...adapted, source: `// New condition header\n${adapted.source}` });
assert.throws(() => checkSource({ ...adapted, source: adapted.source.replace("EvaluateOriginalSignal", "DifferentSignal") }), /structural/);
assert.throws(() => checkSource({ ...adapted, source: adapted.source.replace("RiskPercent = 1", "RiskPercent = 2") }), /structural/);
assert.throws(() => checkSource({ ...adapted, source: adapted.source.replace("ATRPeriod = 20", "ATRPeriod = 30") }), /selected parameter/);
const historical = historicalResearchManifest(adapted.parameter_manifest);
assert.equal(historical.condition_adaptation, undefined, "Later optimizer/final work must not reactivate the earlier adaptation baseline.");
assert.equal(historical.condition_adaptation_provenance.selected_parameters.ATRPeriod, 20);
invalid = true;
await assert.rejects(generate({ modelMaxTokens: 3000 }, seed, condition, baselineSource), /cannot change/);
assert.equal(modelCalls, 3, "Invalid parameter responses share a two-attempt budget.");
invalid = false;
recoverInvalid = true;
const recoveredAdaptation = await generate({ modelMaxTokens: 3000 }, seed, condition, baselineSource);
assert.equal(modelCalls, 5);
assert.equal(recoveredAdaptation.source, adapted.source);
assert.equal(retryEvents.at(-1).event, "model.response_validation_retry_recovered");
transportFailure = true;
await assert.rejects(generate({ modelMaxTokens: 3000 }, seed, condition, baselineSource), /Unavailable/);
assert.equal(modelCalls, 6, "Transport fallback must not gain an extra caller retry.");

// A parameter-only adaptation must not buy a source rewrite that its structural
// guard will reject. Exercise the production repair entry point for every lane.
let repairModelCalls = 0;
const repair = evaluate(section("async function repairCandidate", "function relabelFreeCandidateFromSemanticReview"), "repairCandidate", {
  terminalCandidateFailure,
  routineModelConfig: () => { repairModelCalls++; throw new Error("Unexpected paid repair"); }
});
for (const issue_kind of ["validation", "compile", "source_semantic_verification"]) {
  await assert.rejects(repair({}, adapted, { issue_kind }), error =>
    error.tiro_error_code === "candidate_condition_adaptation_source_repair_blocked");
}
assert.equal(repairModelCalls, 0);

// A durable adaptation claim must also receive a terminal event on failures and
// lifecycle-core skips, so reporting cannot leave completed work as "started".
const outcomeEvents=[];
let adaptationThrows=true;
const handleAdaptation=evaluate(section("async function handleConditionNearMiss", "function isNearMissForward"),"handleConditionNearMiss",{
  crossConditionAdaptationClaimId,
  REFINEMENT_RECOVERY_VERSION,
  nextUnusedRefinementVariantId:()=>"fixture-V2",variantNumber:()=>2,localWorkRoot:"fixture",
  conditionSourcePaths:()=>({source:"source"}),existsSync:()=>true,readText:()=>"source",
  applyInputDefaults:value=>value,conditionInputParameters:()=>({}),extractMqlInputs:()=>[],
  writeHeartbeat:()=>{},appendLog:()=>{},fullHash:()=>"hash",safeId:value=>value,
  safeWriteEvent:async(_client,event)=>outcomeEvents.push(event),
  callTool:async()=>({data:{db:{recorded:true}}}),
  generateCrossConditionAdaptationCandidate:async()=>{if(adaptationThrows)throw new Error("Structural source change");return {alpha_signature:{}};},
  safeCallTool:async()=>({ok:true,data:{same_core:false}}),sanitizeError:error=>error.message,
  normalizeCandidate:value=>value,metadataForCondition:()=>({}),candidateFromConditionSource:()=>({alpha_signature:{}})
});
const eventCondition={...condition,source_verified_sha256:"hash"};
await handleAdaptation({}, {maxRefinementVariantsPerStrategy:3},eventCondition,{},1,"cross_condition_adaptation",true);
assert.equal(outcomeEvents.filter(e=>e.state==="autonomous_loop.cross_condition_adaptation").at(-1).status,"failed");
adaptationThrows=false;outcomeEvents.length=0;
await handleAdaptation({}, {maxRefinementVariantsPerStrategy:3},eventCondition,{},1,"cross_condition_adaptation",true);
assert.equal(outcomeEvents.filter(e=>e.state==="autonomous_loop.cross_condition_adaptation").at(-1).status,"skipped");

// Exercise the production SQL in isolated PostgreSQL temporary tables. No
// production rows, reports, memory notes or files are created by this fixture.
if (process.argv.includes("--db")) {
  process.loadEnvFile(".env");
  const dsn = process.env.POSTGRES_DSN;
  const values = Object.fromEntries(dsn.replace(/^pgsql:(?:\/\/)?/i, "").split(";").map(part => { const at = part.indexOf("="); return [part.slice(0, at), part.slice(at + 1)]; }));
  const client = new pg.Client(/^postgres(?:ql)?:\/\//i.test(dsn) ? { connectionString: dsn } : {
    host: values.host, port: Number(values.port || 5432), database: values.dbname, user: values.user, password: values.password,
    ssl: /require|true/i.test(values.sslmode || values.ssl || "") ? { rejectUnauthorized: false } : undefined
  });
  await client.connect();
  try {
    await client.query("BEGIN");
    await client.query("SET LOCAL statement_timeout = '10s'");
    await client.query("CREATE TEMP TABLE strategy (LIKE public.strategy INCLUDING DEFAULTS) ON COMMIT DROP");
    await client.query("CREATE TEMP TABLE strategy_variant (LIKE public.strategy_variant INCLUDING DEFAULTS) ON COMMIT DROP");
    await client.query("CREATE TEMP TABLE strategy_condition (LIKE public.strategy_condition INCLUDING DEFAULTS) ON COMMIT DROP");
    await client.query("CREATE TEMP TABLE workflow_event (LIKE public.workflow_event INCLUDING DEFAULTS) ON COMMIT DROP");
    await client.query("CREATE UNIQUE INDEX ON workflow_event(event_id)");
    await client.query("INSERT INTO strategy(strategy_id,name,current_status) VALUES('fixture','fixture','candidate')");
    await client.query("INSERT INTO strategy_variant(variant_id,strategy_id,mq5_cos_uri,mq5_sha256,source_verified_sha256,source_verification_json) VALUES('fixture-V1','fixture','fixture','hash','hash','{\"approved\":true}')");
    await client.query(`INSERT INTO strategy_condition(condition_id,strategy_id,variant_id,asset,timeframe,status,broad_profit_factor,broad_trade_count)
      VALUES('peer','fixture','fixture-V1','XAUUSD','M5','broad_approved',1.4,500),
            ('target','fixture','fixture-V1','USDJPY','H1','rejected',0.95,500)`);
    const selected = async () => (await client.query(crossConditionAdaptationQuery, [1.1, 400, 24, 25, 1.3, 400, 40, 3])).rows;
    assert.equal((await selected()).length, 0, "Broad-stage support alone must not open adaptation.");
    await client.query("UPDATE strategy_condition SET status='optimized_passed',in_sample_profit_factor=1.4,in_sample_trade_count=500 WHERE condition_id='peer'");
    assert.equal((await selected())[0].condition_id, "target");
    await client.query("UPDATE strategy_condition SET broad_profit_factor=0,broad_trade_count=0,broad_metrics_json='{\"profit_factor\":0,\"trade_count\":0}' WHERE condition_id='target'");
    assert.equal((await selected()).length, 1, "Known zero trades can justify a session/horizon diagnostic with a working peer.");
    await client.query("UPDATE strategy_condition SET broad_profit_factor=NULL WHERE condition_id='target'");
    assert.equal((await selected()).length, 0, "Missing evidence never justifies adaptation.");
    await client.query("UPDATE strategy_condition SET broad_profit_factor=0.7,broad_trade_count=500 WHERE condition_id='target'");
    assert.equal((await selected()).length, 0, "Clearly unsupported targets do not consume adaptation effort.");
    await client.query("UPDATE strategy_condition SET broad_profit_factor=0.95 WHERE condition_id='target'");
    await client.query("UPDATE strategy_condition SET status='rejected' WHERE condition_id='peer'");
    assert.equal((await selected()).length, 0, "A failing peer is insufficient evidence.");
    await client.query("UPDATE strategy_condition SET status='optimized_passed' WHERE condition_id='peer'");
    await client.query("UPDATE strategy SET current_status='active'");
    assert.equal((await selected()).length, 0, "Active portfolio strategies are not rewritten by this research lane.");
    await client.query("UPDATE strategy SET current_status='candidate'");
    await client.query("UPDATE strategy_variant SET source_verified_sha256='different'");
    assert.equal((await selected()).length, 0);
    await client.query("UPDATE strategy_variant SET source_verified_sha256='hash'");
    await client.query("UPDATE strategy_condition SET parameter_search_plan_json='{\"failure_control\":{\"terminal\":true}}' WHERE condition_id='target'");
    assert.equal((await selected()).length, 0, "Infrastructure failures cannot be disguised as weak-performance adaptation.");
    await client.query("UPDATE strategy_condition SET parameter_search_plan_json='{}' WHERE condition_id='target'");
    await client.query("INSERT INTO workflow_event(event_id,strategy_id,state,status,payload_json) VALUES('claim','fixture','autonomous_loop.cross_condition_adaptation','started','{}')");
    assert.equal((await selected()).length, 0, "A crash after claim consumes the single bounded attempt.");
    await client.query("UPDATE workflow_event SET payload_json='{\"condition_id\":\"target\"}' WHERE event_id='claim'");
    await client.query(`INSERT INTO strategy_condition(condition_id,strategy_id,variant_id,asset,timeframe,status,broad_profit_factor,broad_trade_count)
      VALUES('second_target','fixture','fixture-V1','EURUSD','H1','rejected',0.95,500)`);
    await client.query("INSERT INTO strategy_variant(variant_id,strategy_id,parent_variant_id,mq5_cos_uri,mq5_sha256) VALUES('fixture-V2','fixture','fixture-V1','fixture','child_hash')");
    assert.equal((await selected())[0].condition_id,"second_target","A spent target and existing child must not veto another asset.");
    await client.query("INSERT INTO strategy_variant(variant_id,strategy_id,parent_variant_id,mq5_cos_uri,mq5_sha256) VALUES('fixture-V3','fixture','fixture-V2','fixture','third_hash')");
    assert.equal((await selected()).length,0,"Another asset must not bypass a spent global V1-V3 cap.");
    await client.query("DELETE FROM strategy_variant WHERE variant_id='fixture-V3'");
    const claimId=crossConditionAdaptationClaimId({strategy_id:"fixture",asset:"EURUSD"});
    const claimArgs=[claimId,"fixture","fixture-V1","autonomous_loop.cross_condition_adaptation","started",JSON.stringify({condition_id:"second_target",target_asset:"EURUSD"})];
    assert.equal((await client.query(claimCrossConditionAdaptationSql,claimArgs)).rowCount,1);
    assert.equal((await client.query(claimCrossConditionAdaptationSql,claimArgs)).rowCount,0,"A repeated claim must never overwrite or re-open spent work.");
    assert.equal((await selected()).length,0);

    // Execute the actual normal near-miss query against isolated temporary
    // tables: V3 descended from V1 while the rejected condition remains on V2.
    const server = fs.readFileSync("openclaw/plugins/tiro-tools/server.mjs", "utf8");
    const handler = server.slice(server.indexOf('"strategy.next_condition",'), server.indexOf("function canRefineRejectedCondition"));
    const template = /const result = await client\.query\(\s*`([\s\S]*?)`,/.exec(handler)?.[1];
    assert.ok(template, "Exercise the production near-miss SQL");
    const sql = template.replace("${conditionResearchEligibilitySql}", conditionResearchEligibilitySql)
      .replace("${refinementRetryEligibilitySql}", refinementRetryEligibilitySql);
    await client.query("INSERT INTO strategy(strategy_id,name,current_status) VALUES('cap-fixture','cap fixture','candidate')");
    await client.query(`INSERT INTO strategy_variant(variant_id,strategy_id,parent_variant_id,mq5_cos_uri,mq5_sha256)
      VALUES('cap-fixture-V1','cap-fixture',NULL,'fixture','hash'),('cap-fixture-V2','cap-fixture','cap-fixture-V1','fixture','hash')`);
    await client.query(`INSERT INTO strategy_condition(condition_id,strategy_id,variant_id,asset,timeframe,status,in_sample_profit_factor,in_sample_trade_count,in_sample_robust_factor,forward_profit_factor,forward_trade_count)
      VALUES('cap-target','cap-fixture','cap-fixture-V2','US30','H1','rejected',1.4,500,2,1.1,341)`);
    const nearMissArgs = [["rejected"],250,true,1.05,1.05,1.3,1.2,320,40,1.1,320,400,100,false,24,null,3];
    const nearMissIds = async () => (await client.query(sql, nearMissArgs)).rows.map(row => row.condition_id);
    assert.ok((await nearMissIds()).includes("cap-target"), "Remaining V3 budget permits the V2 parent");
    await client.query("INSERT INTO strategy_variant(variant_id,strategy_id,parent_variant_id,mq5_cos_uri,mq5_sha256) VALUES('cap-fixture-V3','cap-fixture','cap-fixture-V1','fixture','hash')");
    assert.equal((await nearMissIds()).includes("cap-target"),false,"A sibling V3 exhausts the cap even without a V2 child");
    nearMissArgs[16]=4;
    assert.ok((await nearMissIds()).includes("cap-target"),"An explicitly larger cap remains available");
    nearMissArgs[16]=3; nearMissArgs[2]=false; nearMissArgs[0]=["optimized_passed"];
    await client.query("UPDATE strategy_condition SET status='optimized_passed' WHERE condition_id='cap-target'");
    assert.ok((await nearMissIds()).includes("cap-target"),"The cap does not filter ordinary non-refinement queue reads");
    nearMissArgs[2]=true;nearMissArgs[16]=4;nearMissArgs[0]=["rejected"];
    await client.query("UPDATE strategy_condition SET status='rejected' WHERE condition_id='cap-target'");
    const retryPayload=JSON.stringify({condition_id:"cap-target",parent_variant_id:"cap-fixture-V2",parent_source_sha256:"hash",stage:"forward_test",reason:"refinement_changes_lifecycle_core",refinement_policy_version:REFINEMENT_RECOVERY_VERSION});
    await client.query("INSERT INTO workflow_event(event_id,strategy_id,variant_id,state,status,payload_json) VALUES('skipped1','cap-fixture','cap-fixture-V2','autonomous_loop.refinement','skipped',$1)",[retryPayload]);
    assert.equal((await nearMissIds()).includes("cap-target"),false,"A skip receives the same cooldown as a failure");
    await client.query("UPDATE workflow_event SET created_at=now()-interval '25 hours' WHERE event_id='skipped1'");
    assert.ok((await nearMissIds()).includes("cap-target"),"One skipped attempt can retry after cooldown");
    await client.query("INSERT INTO workflow_event(event_id,strategy_id,variant_id,state,status,payload_json,created_at) VALUES('skipped2','cap-fixture','cap-fixture-V2','autonomous_loop.refinement','failed',$1,now()-interval '25 hours')",[retryPayload]);
    assert.equal((await nearMissIds()).includes("cap-target"),false,"Two settled unsuccessful attempts exhaust recovery even after cooldown");
    await client.query("UPDATE strategy_variant SET mq5_sha256='newhash' WHERE variant_id='cap-fixture-V2'");
    assert.ok((await nearMissIds()).includes("cap-target"),"Fresh parent source evidence permits a new bounded recovery");
  } finally {
    await client.query("ROLLBACK");
    await client.end();
  }
}
console.log(JSON.stringify({ ok: true, condition_handoff: true, optimizer_center: 24, parameter_only_adaptation: true, database_fixture: process.argv.includes("--db") }));
