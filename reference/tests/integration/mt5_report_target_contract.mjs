import { existsSync, readFileSync, rmSync } from "node:fs";
import { dirname, extname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const localWorkRoot = join(workspaceRoot, "local_work");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const runId = `portfolio_MANUAL-ORB_CLASSIC__XAUUSD_M30-F82CE559_contract_${Date.now()}`;
const runDir = join(localWorkRoot, "runs", runId);
const localReportPath = join(runDir, "report.xml");
const client = new Client({ name: "tiro-mt5-report-target-contract", version: "0.1.0" });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: join(workspaceRoot, ".env"),
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: localWorkRoot
  }
});

function payload(result) {
  const text = result.content.find((item) => item.type === "text")?.text;
  const parsed = text ? JSON.parse(text) : null;
  if (!parsed?.ok) throw new Error(text || "MCP call failed");
  return parsed.data;
}

try {
  await client.connect(transport);
  const generated = payload(await client.callTool({
    name: "mt5.generate_ini",
    arguments: {
      run_id: runId,
      variant_id: "CONTRACT-V1",
      temporary_ex5_path: "TiroTemp/contract/contract.ex5",
      symbol: "XAUUSD",
      timeframe: "M30",
      from_date: "2020.01.01",
      to_date: "2026.06.23",
      report_path: localReportPath,
      terminal_profile_id: "mt5-portable-01"
    }
  }));
  const ini = readFileSync(generated.ini_path, "utf8");
  const reportLine = ini.split(/\r?\n/).find((line) => /^Report=/i.test(line));
  if (generated.report_path !== localReportPath) {
    throw new Error(`Local report contract changed: ${generated.report_path}`);
  }
  if (extname(generated.mt5_report_path)) {
    throw new Error(`MT5 native report target must be extensionless: ${generated.mt5_report_path}`);
  }
  if (!reportLine || /\.xml(?:$|\.)/i.test(reportLine)) {
    throw new Error(`MT5 INI report target must be extensionless: ${reportLine || "missing"}`);
  }
  if (generated.mt5_report_ini_value.length > 64 || generated.mt5_report_ini_value.includes(runId)) {
    throw new Error(`MT5 native report target must be compact and independent of readable run ID length: ${generated.mt5_report_ini_value}`);
  }
  for (const expected of [generated.mt5_report_path, `${generated.mt5_report_path}.htm`, `${generated.mt5_report_path}.html`, `${generated.mt5_report_path}.xml`]) {
    if (!generated.mt5_report_candidate_paths.includes(expected)) {
      throw new Error(`Missing native report discovery candidate: ${expected}`);
    }
  }
  console.log(JSON.stringify({
    ok: true,
    local_report_extension: extname(generated.report_path),
    mt5_report_extension: extname(generated.mt5_report_path),
    mt5_report_ini_length: generated.mt5_report_ini_value.length,
    candidate_count: generated.mt5_report_candidate_paths.length
  }, null, 2));
} finally {
  await client.close();
  if (existsSync(runDir)) rmSync(runDir, { recursive: true, force: true });
}
