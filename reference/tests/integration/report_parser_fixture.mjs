import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const fixturePath = join(workspaceRoot, "tests", "fixtures", "mt5_reports", "simple_report.xml");

const client = new Client({
  name: "tiro-report-parser-smoke",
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

try {
  await client.connect(transport);
  const result = await client.callTool(
    {
      name: "report.parse_backtest_xml",
      arguments: {
        report_path: fixturePath,
        run_id: "fixture_simple_report",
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
  if (!payload?.ok) {
    throw new Error(`Report parser failed: ${text || "missing result text"}`);
  }
  if (payload.data.metrics.total_net_profit !== 243.5 || payload.data.trade_count !== 2 || payload.data.equity_point_count !== 2) {
    throw new Error(`Unexpected parser payload: ${JSON.stringify(payload, null, 2)}`);
  }
  if (payload.data.metrics.initial_deposit !== 10000 || payload.data.metrics.test_standard_version !== "10k_v1") {
    throw new Error(`Test-standard evidence was not persisted: ${JSON.stringify(payload.data.metrics, null, 2)}`);
  }
  const mismatchResult = await client.callTool(
    {
      name: "report.parse_backtest_xml",
      arguments: {
        report_path: fixturePath,
        run_id: "fixture_simple_report_mismatch",
        expected_initial_deposit: 9999,
        test_standard_version: "mismatch_fixture",
        upload_to_cos: false
      }
    },
    undefined,
    { timeout: 60000 }
  );
  const mismatchText = mismatchResult.content.find((part) => part.type === "text")?.text;
  const mismatchPayload = mismatchText ? JSON.parse(mismatchText) : null;
  if (mismatchPayload?.ok !== false || mismatchPayload.data?.failure_reason !== "initial_deposit_standard_mismatch") {
    throw new Error(`Expected deposit mismatch to fail closed: ${mismatchText || "missing result text"}`);
  }
  console.log(
    JSON.stringify(
      {
        ok: true,
        request_id: payload.request_id,
        metrics_path: payload.data.metrics_path,
        trade_count: payload.data.trade_count,
        equity_point_count: payload.data.equity_point_count
      },
      null,
      2
    )
  );
} finally {
  await client.close();
  cleanupSmokeResidue(workspaceRoot);
}
