import { existsSync } from "node:fs";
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
const terminalRoot = "C:/MT5Pool/mt5-01";
const stamp = Date.now();

const client = new Client({
  name: "tiro-mt5-report-probe",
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
  const result = await client.callTool({ name, arguments: args }, undefined, { timeout });
  const text = result.content.find((part) => part.type === "text")?.text;
  return text ? JSON.parse(text) : null;
}

const variants = [
  {
    name: "terminal_root_no_extension",
    report_path: `${terminalRoot}/tiro_report_probe_${stamp}`
  },
  {
    name: "terminal_root_htm_extension",
    report_path: `${terminalRoot}/tiro_report_probe_${stamp}.htm`
  },
  {
    name: "terminal_subdir_no_extension",
    report_path: `${terminalRoot}/TiroReports/probe_${stamp}/report`
  },
  {
    name: "local_work_no_extension",
    report_path: join(workspaceRoot, "local_work", "runs", `probe_report_${stamp}`, "report")
  },
  {
    name: "local_work_xml_extension",
    report_path: join(workspaceRoot, "local_work", "runs", `probe_report_${stamp}`, "report.xml")
  },
  {
    name: "terminal_ini_root_no_extension",
    report_path: `${terminalRoot}/tiro_report_probe_terminal_ini_${stamp}`,
    ini_path: `${terminalRoot}/tiro_report_probe_${stamp}.ini`
  }
];

try {
  await client.connect(transport);
  const compile = await callJson("mt5.compile_mq5_temp", {
    build_id: `report_probe_${stamp}`,
    source_path: templatePath,
    file_name: "tiro_strategy_template",
    terminal_profile_id: "mt5-portable-01",
    timeout_ms: 60000
  });

  if (!compile?.ok || !compile.data?.ok) {
    throw new Error(`Compile failed before report probe: ${JSON.stringify(compile, null, 2)}`);
  }

  const results = [];
  for (const variant of variants) {
    const runId = `probe_report_${stamp}_${variant.name}`;
    const ini = await callJson("mt5.generate_ini", {
      run_id: runId,
      variant_id: "template",
      temporary_ex5_path: compile.data.mt5_expert_path || compile.data.temporary_ex5_path,
      symbol: "EURUSD",
      timeframe: "M15",
      from_date: "2026.06.01",
      to_date: "2026.06.02",
      model: "ohlc",
      report_path: variant.report_path,
      ini_path: variant.ini_path,
      terminal_profile_id: "mt5-portable-01"
    });
    if (!ini?.ok) {
      results.push({ name: variant.name, ok: false, phase: "generate_ini", error: ini });
      continue;
    }

    const run = await callJson(
      "mt5.run_test",
      {
        run_id: runId,
        ini_path: ini.data.ini_path,
        report_path: variant.report_path,
        terminal_profile_id: "mt5-portable-01",
        timeout_ms: 300000
      },
      360000
    );
    const data = run?.data || {};
    results.push({
      name: variant.name,
      ok: Boolean(run?.ok),
      exit_status: data.exit_status,
      timed_out: Boolean(data.timed_out),
      report_exists: Boolean(data.report_exists),
      mt5_report_exists: Boolean(data.mt5_report_exists),
      mt5_report_actual_path: data.mt5_report_actual_path || null,
      mt5_report_candidate_paths: data.mt5_report_candidate_paths || [],
      terminal_tail: data.recent_terminal_log_lines?.slice(-6) || [],
      tester_tail: data.recent_tester_log_lines?.slice(-6) || [],
      candidate_files_present: (data.mt5_report_candidate_paths || []).filter((path) => existsSync(path))
    });
  }

  const nativeReportVariants = results.filter((result) => result.report_exists || result.mt5_report_exists || result.candidate_files_present.length > 0);
  console.log(
    JSON.stringify(
      {
        ok: nativeReportVariants.length > 0,
        native_report_variant_count: nativeReportVariants.length,
        variants: results
      },
      null,
      2
    )
  );
  process.exitCode = nativeReportVariants.length > 0 ? 0 : 1;
} finally {
  await client.close();
  cleanupSmokeResidue(workspaceRoot);
}
