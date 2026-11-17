import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const templatePath = join(workspaceRoot, "templates", "mql5", "tiro_strategy_template.mq5");
const runId = "smoke_template_run";

const client = new Client({
  name: "tiro-mt5-run-smoke",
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

async function callJson(name, args, timeout = 60000) {
  const result = await client.callTool(
    {
      name,
      arguments: args
    },
    undefined,
    {
      timeout
    }
  );
  const text = result.content.find((part) => part.type === "text")?.text;
  return text ? JSON.parse(text) : null;
}

try {
  await client.connect(transport);
  const compile = await callJson("mt5.compile_mq5_temp", {
    build_id: "smoke_template_run_build",
    source_path: templatePath,
    file_name: "tiro_strategy_template",
    terminal_profile_id: "mt5-portable-01",
    timeout_ms: 60000
  });

  if (!compile?.ok || !compile.data?.ok) {
    throw new Error(`Compile failed before run smoke: ${JSON.stringify(compile, null, 2)}`);
  }

  const reportPath = join(workspaceRoot, "local_work", "runs", runId, "report.xml");
  const ini = await callJson("mt5.generate_ini", {
    run_id: runId,
    variant_id: "template",
    temporary_ex5_path: compile.data.mt5_expert_path || compile.data.temporary_ex5_path,
    symbol: "EURUSD",
    timeframe: "M15",
    from_date: "2026.06.01",
    to_date: "2026.06.02",
    model: "ohlc",
    report_path: reportPath
  });

  if (!ini?.ok) {
    throw new Error(`INI generation failed: ${JSON.stringify(ini, null, 2)}`);
  }

  const run = await callJson(
    "mt5.run_test",
    {
      run_id: runId,
      ini_path: ini.data.ini_path,
      report_path: reportPath,
      terminal_profile_id: "mt5-portable-01",
      timeout_ms: 300000
    },
    360000
  );

  if (!run?.ok || run.data?.timed_out || run.data?.exit_status !== 0 || !run.data?.report_exists) {
    throw new Error(`MT5 run smoke failed: ${JSON.stringify(run, null, 2)}`);
  }

  const parsed = await callJson("report.parse_backtest_xml", {
    report_path: reportPath,
    run_id: `${runId}_native_parse`,
    upload_to_cos: false
  });

  if (!parsed?.ok || parsed.data?.trade_count < 1 || parsed.data?.equity_point_count < 1) {
    throw new Error(`Native MT5 report parse failed: ${JSON.stringify(parsed, null, 2)}`);
  }

  const trait = await callJson("report.build_trait_sheet", {
    run_id: `${runId}_native_parse`,
    metrics_path: parsed.data.metrics_path,
    trades_path: parsed.data.trades_path,
    equity_curve_path: parsed.data.equity_curve_path,
    upload_to_cos: false
  });

  if (!trait?.ok || trait.data?.traits?.trade_count < 1) {
    throw new Error(`Native MT5 trait sheet failed: ${JSON.stringify(trait, null, 2)}`);
  }

  console.log(
    JSON.stringify(
      {
        ok: true,
        request_id: run.request_id,
        exit_status: run.data.exit_status,
        signal: run.data.signal,
        launch_fallback: run.data.launch_fallback,
        killed_reason: run.data.killed_reason,
        fatal_log_match: run.data.fatal_log_match,
        report_path: run.data.report_path,
        report_exists: run.data.report_exists,
        mt5_report_actual_path: run.data.mt5_report_actual_path,
        parsed_metrics_path: parsed.data.metrics_path,
        parsed_trades_path: parsed.data.trades_path,
        trait_sheet_path: trait.data.trait_sheet_path,
        parsed_trade_count: parsed.data.trade_count,
        trait_trade_count: trait.data.traits.trade_count,
        terminal_log_path: run.data.terminal_log_path,
        terminal_log_file_path: run.data.terminal_log_file_path,
        tester_log_path: run.data.tester_log_path,
        tester_log_file_path: run.data.tester_log_file_path,
        duration_ms: run.data.duration_ms
      },
      null,
      2
    )
  );
} finally {
  await client.close();
  cleanupSmokeResidue(workspaceRoot);
}
