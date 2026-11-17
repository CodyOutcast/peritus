import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  centeredIntegerOptimizerValues,
  optimizerRangeStep,
  optimizerRangeValueCount
} from "../../services/autonomous_loop/optimizer_ranges.mjs";
import {
  assertOptimizerPolicyConfig,
  mt5RunAttemptLimit
} from "../../services/autonomous_loop/optimizer_policy.mjs";

const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8");
const selector = readFileSync(resolve("services/autonomous_loop/optimization_selection.mjs"), "utf8");
const tools = readFileSync(resolve("openclaw/plugins/tiro-tools/server.mjs"), "utf8");

const affectedAtrValues = [5, 8, 10, 13, 15];
const affectedAtrStep = optimizerRangeStep(affectedAtrValues, "int");
const affectedAtrNativeValueCount = optimizerRangeValueCount(affectedAtrValues[0], affectedAtrValues.at(-1), affectedAtrStep);
const affectedStrategyEstimatedPasses = affectedAtrNativeValueCount * 5 * 5;
const correctedAtrValues = centeredIntegerOptimizerValues(10, 5);
const correctedAtrStep = optimizerRangeStep(correctedAtrValues, "int");
const correctedAtrNativeValueCount = optimizerRangeValueCount(correctedAtrValues[0], correctedAtrValues.at(-1), correctedAtrStep);
const validPolicy = assertOptimizerPolicyConfig({
  maxOptimizationParameters: 3,
  maxOptimizationValuesPerParameter: 5,
  mt5OptimizerMaxPasses: 125,
  maxFinalReoptimizationParameters: 3,
  maxFinalReoptimizationValuesPerParameter: 3,
  mt5FinalOptimizerMaxPasses: 45
});
let unsafePolicyRejected = false;
try {
  assertOptimizerPolicyConfig({
    maxOptimizationParameters: 3,
    maxOptimizationValuesPerParameter: 6,
    mt5OptimizerMaxPasses: 125,
    maxFinalReoptimizationParameters: 3,
    maxFinalReoptimizationValuesPerParameter: 3,
    mt5FinalOptimizerMaxPasses: 45
  });
} catch {
  unsafePolicyRejected = true;
}

const checks = {
  mcp_ini_supports_optimization: tools.includes("optimization: z.boolean().default(false)")
    && tools.includes('${keys.optimization || "Optimization"}=${spec.optimization ? "1" : "0"}'),
  runner_uses_mt5_optimizer_mode: runner.includes("async function runMt5OptimizationBacktest")
    && runner.includes("optimization: true")
    && runner.includes('run_type: "optimization"')
    && runner.includes('"report.parse_optimization"'),
  optimizer_ranges_are_temp_source_only: runner.includes("function sourceWithMt5OptimizerRanges")
    && runner.includes("ParameterSetRange")
    && runner.includes("mt5.compile_mq5_temp")
    && runner.includes('source already defines OnTesterInit()'),
  optimizer_ini_writes_native_expert_parameters: tools.includes("expert_parameters:")
    && tools.includes('${keys.expert_parameters || "ExpertParameters"}=${expertParametersPath.ini_value}')
    && runner.includes("expert_parameters: optimizerExpertParameters(ranges)"),
  optimizer_profile_expert_parameters_are_cleaned: tools.includes("function cleanupMt5ExpertParametersProfileFile")
    && tools.includes("mt5.expert_parameters.cleaned")
    && tools.includes("cleanupMt5ExpertParametersProfileFile(profile, run_id, iniFields, context)"),
  optimizer_scaffold_uses_paired_tester_hooks: runner.includes("int OnTesterInit()")
    && runner.includes("return ok ? INIT_SUCCEEDED : INIT_FAILED;")
    && runner.includes("void OnTesterDeinit()")
    && runner.includes('if (/\\bOnTesterDeinit\\s*\\(/.test(text)) return null;'),
  optimizer_scaffold_preserves_numeric_overload_types: runner.includes("function formatMqlOptimizerRangeValue")
    && runner.includes("formatMqlOptimizerRangeValue(range.value, range.type)")
    && runner.includes("formatMqlOptimizerRangeValue(range.step, range.type)"),
  optimizer_is_bounded_and_gate_selected: runner.includes("optimizerRangesFromParameters(searchPlan.parameters")
    && runner.includes("mt5OptimizerMaxPasses")
    && runner.includes("estimatedOptimizerPasses(ranges)")
    && runner.includes("isBetterOptimizationPromotionRow")
    && runner.includes("isBetterOptimizationDiagnosticRow"),
  irregular_integer_range_does_not_expand_pass_grid: affectedAtrNativeValueCount <= affectedAtrValues.length
    && affectedStrategyEstimatedPasses <= 125,
  coarse_integer_grid_is_uniform_centered_and_full_budget: JSON.stringify(correctedAtrValues) === JSON.stringify([6, 8, 10, 12, 14])
    && correctedAtrNativeValueCount === correctedAtrValues.length
    && correctedAtrNativeValueCount * 5 * 5 === 125
    && runner.includes("coarseOptimizerValues(input, maxValues)"),
  optimizer_manifest_exposes_range_normalization: runner.includes("requested_passes: requestedPasses")
    && runner.includes("normalized_ranges: normalizedRanges"),
  optimizer_uses_adaptive_timeout_not_single_run_timeout: runner.includes("function mt5OptimizerRunTimeoutMs")
    && runner.includes("mt5OptimizerTimeoutPerPassMs")
    && runner.includes("const optimizerTimeoutMs = mt5OptimizerRunTimeoutMs")
    && runner.includes("timeout_ms: optimizerTimeoutMs")
    && runner.includes("optimizerTimeoutMs + 60000")
    && runner.includes("timeout_ms: optimizerTimeoutMs"),
  final_reoptimization_uses_final_window_optimizer: runner.includes("async function runMt5OptimizationBacktestWithRetry")
    && runner.includes('runIdPrefix: "finaloptmt5"')
    && runner.includes("fromDate: loopConfig.finalFromDate")
    && runner.includes("toDate: loopConfig.finalToDate")
    && runner.includes("evaluator: evaluateFinalMetrics")
    && runner.includes("finalOptimizer: true"),
  optimizer_retries_once_then_fails_closed: runner.includes("const mt5OptimizerMaxAttempts = 2")
    && runner.includes("attempt <= mt5OptimizerMaxAttempts")
    && runner.includes('event: `${eventPrefix}_retry`')
    && runner.includes("failConditionOptimizationClosed")
    && runner.includes('error_code: "mt5_optimizer_failed_closed"')
    && runner.includes('mt5_optimizer_failure_policy: "retry_once_then_fail_closed"'),
  optimizer_retry_has_one_owner_and_two_total_launches: mt5RunAttemptLimit(undefined, 1) === 1
    && mt5RunAttemptLimit(undefined, undefined) === 2
    && runner.includes("optimizerTimeoutMs + 60000, { maxAttempts: 1 }")
    && tools.includes('const optimizerDirectFallbackBlocked = run_type === "optimization"')
    && tools.includes("!optimizerDirectFallbackBlocked &&")
    && tools.includes('&& run_type !== "optimization"'),
  optimizer_config_fails_fast_above_pass_cap: validPolicy.initial_max_planned_passes === 125
    && validPolicy.final_max_planned_passes === 27
    && unsafePolicyRejected
    && runner.includes("assertOptimizerPolicyConfig(config)"),
  final_optimizer_preserves_stronger_baseline: runner.includes("isBetterFinalCandidate(mt5FinalOptimizer.bestOverall, currentRow)")
    && runner.includes('policy: "strongest_gate_passing_baseline_incumbent_or_optimizer"')
    && runner.includes('source: "native_mt5_optimizer"'),
  optimizer_fallback_paths_removed: !runner.includes("fallback_to_sequential_sweep")
    && !runner.includes("fallback_to_coordinate_search")
    && !runner.includes("mt5OptimizerFallbackEnabled")
    && !runner.includes("async function runOptimizationBacktest")
    && !runner.includes("shouldStopParameterSweep"),
  final_without_tunables_uses_baseline_confirmation: runner.includes("if (searchPlan.parameters.length)")
    && runner.includes('searchPlan.method = "baseline_confirmation_no_tunables"'),
  drawdown_alias_is_consistent: runner.includes('"drawdown"')
    && selector.includes('"drawdown"')
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, checks }, null, 2));
