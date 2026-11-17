import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { requireCanonicalStrategyFamily } from "../services/strategy_family_classifier.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");

const args = parseArgs(process.argv.slice(2));
if (args.help || !args.spec) {
  printUsage();
  process.exit(args.help ? 0 : 1);
}

const specPath = resolve(workspaceRoot, args.spec);
if (!existsSync(specPath)) {
  throw new Error(`Spec file does not exist: ${specPath}`);
}

const spec = normalizeSpec(readJson(specPath), args);
if (args.dryRun) {
  console.log(JSON.stringify({ ok: true, mode: "dry_run", spec_path: specPath, spec }, null, 2));
  process.exit(0);
}

const client = new Client({
  name: "tiro-backtest-pipeline",
  version: "0.1.0"
});

const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: dotenvPath,
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: join(workspaceRoot, "local_work")
  }
});

const stepResults = [];

try {
  await client.connect(transport);
  await writeEvent("pipeline.started", "started", {
    spec_path: specPath,
    run_id: spec.run_id,
    symbol: spec.symbol,
    timeframe: spec.timeframe,
    source_path: spec.source_path || null
  });

  let source = spec.source || null;
  if (!source && spec.source_path) {
    source = readFileSync(resolve(workspaceRoot, spec.source_path), "utf8");
  }
  if (source && spec.apply_metadata_to_template) {
    source = applyMetadataToTemplate(source, spec);
  }

  if (source) {
    const validation = await callStep("strategy.validate_mq5_rules", {
      source,
      strategy_id: spec.strategy_id,
      variant_id: spec.variant_id,
      strategy_name: spec.strategy_name,
      strategy_family: spec.strategy_family,
      intended_asset: spec.intended_asset || spec.symbol,
      intended_timeframe: spec.intended_timeframe || spec.timeframe,
      rule_summary: spec.rule_summary,
      backbone_name: spec.backbone_name,
      backbone_narrative: spec.backbone_narrative,
      backbone_rules: spec.backbone_rules,
      filters: spec.filters,
      filter_rationale: spec.filter_rationale,
      parameter_manifest: spec.parameter_manifest
    });
    if (!validation.data?.ok && !spec.allow_rule_violations) {
      throw new Error(`Strategy rule validation failed: ${JSON.stringify(validation.data?.errors || validation.data, null, 2)}`);
    }
  } else {
    throw new Error("Spec must provide source or source_path.");
  }

  const compile = await callStep("mt5.compile_mq5_temp", {
    build_id: spec.build_id || `${spec.run_id}_build`,
    strategy_id: spec.strategy_id,
    variant_id: spec.variant_id,
    source,
    source_path: !source && spec.source_path ? resolve(workspaceRoot, spec.source_path) : undefined,
    file_name: spec.file_name || `${spec.strategy_id}_${spec.variant_id}`,
    terminal_profile_id: spec.terminal_profile_id,
    timeout_ms: spec.compile_timeout_ms
  }, spec.compile_timeout_ms + 30000);
  if (!compile.data?.ok) {
    throw new Error(`Compile failed: ${JSON.stringify(compile.data?.diagnostics || compile.data, null, 2)}`);
  }

  const semanticValidation = await callStep("strategy.validate_mq5_semantics", { source }, 60000);
  if (semanticValidation.data?.ok !== true) {
    throw new Error(`MQL5 semantic validation failed: ${JSON.stringify(semanticValidation.data, null, 2)}`);
  }
  if (!spec.source_verification) {
    throw new Error("Spec must provide an approved source_verification for the exact source before any backtest can run.");
  }
  await callStep("strategy.assert_source_verification", {
    source,
    strategy_family: spec.strategy_family,
    source_verification: spec.source_verification
  }, 60000);

  const reportPath = resolve(workspaceRoot, spec.report_path || join("local_work", "runs", spec.run_id, "report.xml"));
  const ini = await callStep("mt5.generate_ini", {
    run_id: spec.run_id,
    variant_id: spec.variant_id,
    temporary_ex5_path: compile.data.mt5_expert_path || compile.data.temporary_ex5_path,
    symbol: spec.symbol,
    timeframe: spec.timeframe,
    from_date: spec.from_date,
    to_date: spec.to_date,
    model: spec.model,
    optimization: Boolean(spec.optimization),
    deposit: spec.deposit,
    currency: spec.currency,
    leverage: spec.leverage,
    report_path: reportPath,
    terminal_profile_id: spec.terminal_profile_id,
    visual: Boolean(spec.visual),
    use_local: spec.use_local,
    use_remote: spec.use_remote,
    use_cloud: spec.use_cloud,
    shutdown_terminal: spec.shutdown_terminal,
    replace_report: spec.replace_report
  });

  const run = await callStep("mt5.run_test", {
    run_id: spec.run_id,
    ini_path: ini.data.ini_path,
    terminal_profile_id: spec.terminal_profile_id,
    timeout_ms: spec.run_timeout_ms,
    report_path: reportPath,
    strategy_id: spec.strategy_id,
    variant_id: spec.variant_id,
    run_type: spec.run_type
  }, spec.run_timeout_ms + 60000);
  if (run.data?.timed_out || run.data?.exit_status !== 0 || !run.data?.report_exists) {
    throw new Error(`MT5 run failed: ${JSON.stringify(run.data, null, 2)}`);
  }

  if (spec.optimization || spec.run_type === "optimization") {
    const parsedOptimization = await callStep("report.parse_optimization", {
      report_path: reportPath,
      run_id: spec.run_id,
      strategy_id: spec.strategy_id,
      variant_id: spec.variant_id,
      symbol: spec.symbol,
      timeframe: spec.timeframe,
      from_date: spec.from_date,
      to_date: spec.to_date,
      model: spec.model,
      expected_initial_deposit: spec.deposit,
      test_standard_version: spec.test_standard_version,
      upload_to_cos: spec.upload_to_cos
    }, 120000);

    const budgetStatus = await callStep("system.budget_status", {}, 60000);
    await writeEvent("pipeline.completed", "completed", {
      run_id: spec.run_id,
      report_path: run.data.report_path,
      optimization_rows_path: parsedOptimization.data.rows_path,
      pareto_candidates_path: parsedOptimization.data.pareto_candidates_path,
      optimization_row_count: parsedOptimization.data.row_count,
      cloudflare_budget: budgetStatus.data?.budget?.usage?.by_provider?.cloudflare || null
    });

    console.log(JSON.stringify({
      ok: true,
      run_id: spec.run_id,
      strategy_id: spec.strategy_id,
      variant_id: spec.variant_id,
      report_path: run.data.report_path,
      optimization_rows_path: parsedOptimization.data.rows_path,
      pareto_candidates_path: parsedOptimization.data.pareto_candidates_path,
      optimization_row_count: parsedOptimization.data.row_count,
      pareto_candidate_count: parsedOptimization.data.pareto_candidate_count,
      budget: budgetStatus.data?.budget || null,
      steps: stepResults
    }, null, 2));
  } else {
    const parsed = await callStep("report.parse_backtest_xml", {
      report_path: reportPath,
      run_id: spec.run_id,
      strategy_id: spec.strategy_id,
      variant_id: spec.variant_id,
      symbol: spec.symbol,
      timeframe: spec.timeframe,
      from_date: spec.from_date,
      to_date: spec.to_date,
      model: spec.model,
      run_type: spec.run_type,
      window_label: spec.window_label,
      expected_initial_deposit: spec.deposit,
      test_standard_version: spec.test_standard_version,
      upload_to_cos: spec.upload_to_cos
    }, 120000);

    const trait = await callStep("report.build_trait_sheet", {
      run_id: spec.run_id,
      strategy_id: spec.strategy_id,
      metrics_path: parsed.data.metrics_path,
      trades_path: parsed.data.trades_path,
      equity_curve_path: parsed.data.equity_curve_path,
      summary: spec.summary,
      upload_to_cos: spec.upload_to_cos
    }, 120000);

    let storedSource = null;
    if (source && spec.store_canonical_source && !spec.skip_write) {
      storedSource = await callStep("strategy.write_mq5", {
        strategy_id: spec.strategy_id,
        variant_id: spec.variant_id,
        source,
        strategy_name: spec.strategy_name,
        strategy_family: spec.strategy_family,
        intended_asset: spec.intended_asset || spec.symbol,
        intended_timeframe: spec.intended_timeframe || spec.timeframe,
        rule_summary: spec.rule_summary,
        logic_summary: spec.logic_summary,
        backbone_name: spec.backbone_name,
        backbone_narrative: spec.backbone_narrative,
        backbone_rules: spec.backbone_rules,
        backbone_tunables: spec.backbone_tunables,
        filters: spec.filters,
        filter_rationale: spec.filter_rationale,
        parameter_manifest: spec.parameter_manifest,
        alpha_signature: spec.alpha_signature,
        source_verification: spec.source_verification,
        run_id: spec.run_id,
        run_type: spec.run_type,
        symbol: spec.symbol,
        timeframe: spec.timeframe,
        from_date: spec.from_date,
        to_date: spec.to_date,
        model: spec.model,
        metrics: parsed.data.metrics,
        run_manifest: {
          test_standard: {
            version: spec.test_standard_version,
            initial_deposit: spec.deposit
          },
          report_path: parsed.data.report_path,
          metrics_path: parsed.data.metrics_path,
          trades_path: parsed.data.trades_path,
          equity_curve_path: parsed.data.equity_curve_path,
          manifest_path: parsed.data.manifest_path,
          trait_sheet_path: trait.data.trait_sheet_path || null
        },
        window_label: spec.window_label
      }, 120000);
    }

    const budgetStatus = await callStep("system.budget_status", {}, 60000);
    await writeEvent("pipeline.completed", "completed", {
      run_id: spec.run_id,
      report_path: run.data.report_path,
      metrics_path: parsed.data.metrics_path,
      trait_sheet_path: trait.data.trait_sheet_path,
      trade_count: parsed.data.trade_count,
      canonical_source_stored: Boolean(storedSource),
      cloudflare_budget: budgetStatus.data?.budget?.usage?.by_provider?.cloudflare || null
    });

    console.log(JSON.stringify({
      ok: true,
      run_id: spec.run_id,
      strategy_id: spec.strategy_id,
      variant_id: spec.variant_id,
      report_path: run.data.report_path,
      parsed_metrics_path: parsed.data.metrics_path,
      parsed_trades_path: parsed.data.trades_path,
      trait_sheet_path: trait.data.trait_sheet_path,
      trade_count: parsed.data.trade_count,
      trait_summary: trait.data.summary,
      canonical_source_stored: Boolean(storedSource),
      budget: budgetStatus.data?.budget || null,
      steps: stepResults
    }, null, 2));
  }
} catch (error) {
  try {
    await writeEvent("pipeline.failed", "failed", {
      run_id: spec.run_id,
      message: sanitizeErrorMessage(error),
      completed_steps: stepResults.map((step) => step.name)
    });
  } catch {
    // Best-effort failure recording only.
  }
  throw error;
} finally {
  await client.close();
}

async function callStep(name, arguments_, timeout = 60000) {
  const startedAt = Date.now();
  const payload = await callJson(name, cleanObject(arguments_), timeout);
  const step = {
    name,
    ok: Boolean(payload?.ok),
    request_id: payload?.request_id || null,
    duration_ms: Date.now() - startedAt
  };
  stepResults.push(step);
  if (!payload?.ok) {
    throw new Error(`${name} failed: ${JSON.stringify(payload, null, 2)}`);
  }
  return payload;
}

async function callJson(name, arguments_, timeout = 60000) {
  const result = await client.callTool(
    { name, arguments: arguments_ },
    undefined,
    { timeout }
  );
  const text = result.content.find((part) => part.type === "text")?.text;
  return text ? JSON.parse(text) : null;
}

async function writeEvent(state, status, payload) {
  return callJson("memory.write_event", {
    event_id: `pipeline_${safeId(spec.run_id)}_${safeId(state)}`,
    strategy_id: spec.strategy_id,
    variant_id: spec.variant_id,
    state,
    status,
    payload
  }, 60000);
}

function normalizeSpec(raw, cliArgs) {
  for (const key of ["strategy_id", "variant_id", "symbol", "timeframe", "from_date", "to_date"]) {
    if (!raw[key]) throw new Error(`Spec missing required field: ${key}`);
  }
  const strategyFamily = String(raw.strategy_family || "").trim();
  if (strategyFamily !== "portfolio_ea") {
    requireCanonicalStrategyFamily(strategyFamily, "spec strategy_family");
  }
  const runId = raw.run_id || `${safeId(raw.strategy_id)}_${safeId(raw.variant_id)}_${new Date().toISOString().replace(/[:.]/g, "-")}`;
  const deposit = Number(raw.deposit || 10000);
  const testStandardVersion = raw.test_standard_version || "10k_v1";
  if (Math.abs(deposit - 10000) > 0.01 || testStandardVersion !== "10k_v1") {
    throw new Error("New backtest pipeline executions must use test_standard_version=10k_v1 with deposit=10000.");
  }
  return {
    ...raw,
    strategy_family: strategyFamily,
    run_id: runId,
    model: raw.model || "ohlc",
    run_type: raw.run_type || "broad_characterization",
    terminal_profile_id: raw.terminal_profile_id || "mt5-portable-01",
    compile_timeout_ms: Number(raw.compile_timeout_ms || cliArgs.compileTimeoutMs || 60000),
    run_timeout_ms: Number(raw.run_timeout_ms || cliArgs.runTimeoutMs || 300000),
    deposit,
    test_standard_version: testStandardVersion,
    currency: raw.currency || "USD",
    leverage: Number(raw.leverage || 100),
    upload_to_cos: cliArgs.noCos ? false : raw.upload_to_cos !== false,
    skip_write: Boolean(raw.skip_write),
    store_canonical_source: Boolean(raw.store_canonical_source),
    use_local: raw.use_local !== false,
    use_remote: Boolean(raw.use_remote),
    use_cloud: Boolean(raw.use_cloud),
    shutdown_terminal: raw.shutdown_terminal !== false,
    replace_report: raw.replace_report !== false,
    window_label: raw.window_label || "full",
    summary: raw.summary || ""
  };
}

function applyMetadataToTemplate(source, spec) {
  const replacements = [
    ["Strategy ID", spec.strategy_id],
    ["Variant ID", spec.variant_id],
    ["Strategy Name", spec.strategy_name || spec.strategy_id],
    ["Strategy Family", spec.strategy_family || ""],
    ["Intended Asset", spec.intended_asset || spec.symbol],
    ["Intended Timeframe", spec.intended_timeframe || spec.timeframe],
    ["Rule", spec.rule_summary || ""]
  ].filter(([, value]) => value);

  let updated = source;
  for (const [label, value] of replacements) {
    const pattern = new RegExp(`^(${escapeRegExp(label)}\\s*:\\s*).*$`, "m");
    updated = pattern.test(updated)
      ? updated.replace(pattern, `$1${value}`)
      : updated.replace(/\/\*/, `/*\n${label}: ${value}`);
  }
  return updated;
}

function parseArgs(argv) {
  const parsed = {
    help: false,
    dryRun: false,
    noCos: false,
    spec: null,
    compileTimeoutMs: null,
    runTimeoutMs: null
  };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--help" || arg === "-h") parsed.help = true;
    else if (arg === "--dry-run") parsed.dryRun = true;
    else if (arg === "--no-cos") parsed.noCos = true;
    else if (arg === "--spec") parsed.spec = argv[++index];
    else if (arg.startsWith("--spec=")) parsed.spec = arg.slice("--spec=".length);
    else if (arg === "--compile-timeout-ms") parsed.compileTimeoutMs = argv[++index];
    else if (arg === "--run-timeout-ms") parsed.runTimeoutMs = argv[++index];
    else if (!parsed.spec) parsed.spec = arg;
    else throw new Error(`Unknown argument: ${arg}`);
  }
  return parsed;
}

function readJson(path) {
  return JSON.parse(readFileSync(path, "utf8"));
}

function cleanObject(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return value;
  return Object.fromEntries(Object.entries(value).filter(([, child]) => child !== undefined));
}

function safeId(value, fallback = "item") {
  return String(value || fallback).replace(/[^A-Za-z0-9_.-]/g, "_");
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function sanitizeErrorMessage(error) {
  return String(error?.message || error)
    .replace(/(password|passwd|pwd|secret|token|api[_-]?key|authorization|auth|dsn|login|account)\s*[:=]\s*[^,\s;}]+/gi, "$1=<redacted>")
    .slice(0, 500);
}

function printUsage() {
  console.log(`Usage: node scripts/run_backtest_pipeline.mjs --spec config/backtest_pipeline.example.json [--dry-run] [--no-cos]`);
}
