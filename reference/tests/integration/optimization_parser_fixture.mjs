import { readFileSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const fixturePath = join(workspaceRoot, "tests", "fixtures", "mt5_reports", "simple_optimization.xml");
const spreadsheetFixturePath = join(workspaceRoot, "tests", "fixtures", "mt5_reports", "spreadsheet_optimization.xml");
const isolatedLocalWorkRoot = join(workspaceRoot, "local_work", "test_harness", "optimization_parser_fixture");

const client = new Client({
  name: "tiro-optimization-parser-smoke",
  version: "0.1.0"
});

const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: dotenvPath,
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: isolatedLocalWorkRoot
  }
});

try {
  await client.connect(transport);
  const result = await client.callTool(
    {
      name: "report.parse_optimization",
      arguments: {
        report_path: fixturePath,
        run_id: "fixture_simple_optimization",
        expected_initial_deposit: 10000,
        test_standard_version: "10k_v1",
        upload_to_cos: false
      }
    },
    undefined,
    { timeout: 60000 }
  );
  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok || payload.data.row_count !== 3 || payload.data.pareto_candidate_count < 1) {
    throw new Error(`Optimization parser failed: ${text || "missing result text"}`);
  }
  const rows = JSON.parse(readFileSync(payload.data.rows_path, "utf8"));
  if (rows.some((row) => row.metrics?.initial_deposit !== 10000 || row.metrics?.test_standard_version !== "10k_v1")) {
    throw new Error(`Optimization rows lost their test-standard evidence: ${JSON.stringify(rows, null, 2)}`);
  }
  const spreadsheetResult = await client.callTool(
    {
      name: "report.parse_optimization",
      arguments: {
        report_path: spreadsheetFixturePath,
        run_id: "fixture_spreadsheet_optimization",
        upload_to_cos: false
      }
    },
    undefined,
    { timeout: 60000 }
  );
  const spreadsheetText = spreadsheetResult.content.find((part) => part.type === "text")?.text;
  const spreadsheetPayload = spreadsheetText ? JSON.parse(spreadsheetText) : null;
  if (!spreadsheetPayload?.ok || spreadsheetPayload.data.row_count !== 2 || spreadsheetPayload.data.pareto_candidate_count < 1) {
    throw new Error(`Spreadsheet optimization parser failed: ${spreadsheetText || "missing result text"}`);
  }
  console.log(
    JSON.stringify(
      {
        ok: true,
        request_id: payload.request_id,
        rows_path: payload.data.rows_path,
        row_count: payload.data.row_count,
        pareto_candidate_count: payload.data.pareto_candidate_count,
        spreadsheet: {
          request_id: spreadsheetPayload.request_id,
          rows_path: spreadsheetPayload.data.rows_path,
          row_count: spreadsheetPayload.data.row_count,
          pareto_candidate_count: spreadsheetPayload.data.pareto_candidate_count
        }
      },
      null,
      2
    )
  );
} finally {
  await client.close();
  rmSync(isolatedLocalWorkRoot, { recursive: true, force: true });
}
