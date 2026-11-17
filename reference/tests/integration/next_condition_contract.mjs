import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");

const client = new Client({
  name: "tiro-next-condition-contract",
  version: "0.1.0"
});

const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: join(workspaceRoot, ".env"),
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: join(workspaceRoot, "local_work")
  }
});

function parsePayload(result) {
  const text = result.content.find((part) => part.type === "text")?.text;
  if (!text) throw new Error("strategy.next_condition returned no text payload.");
  return JSON.parse(text);
}

try {
  await client.connect(transport);
  const payload = parsePayload(await client.callTool({
    name: "strategy.next_condition",
    arguments: {
      statuses: ["forward_passed"],
      limit: 10,
      reconcile_broad_approved: false
    }
  }));

  if (!payload.ok) {
    throw new Error(`strategy.next_condition failed: ${JSON.stringify(payload, null, 2)}`);
  }
  const conditions = payload.data?.conditions;
  if (!Array.isArray(conditions)) throw new Error("conditions must be an array.");
  for (const condition of conditions) {
    if (condition.status !== "forward_passed") {
      throw new Error(`Unexpected condition status: ${condition.status}`);
    }
    if (condition.lifecycle_status !== "candidate") {
      throw new Error(`Pending condition has invalid lifecycle status: ${condition.lifecycle_status}`);
    }
  }

  const broadPayload = parsePayload(await client.callTool({
    name: "strategy.next_condition",
    arguments: {
      statuses: ["broad_approved"],
      limit: 10,
      reconcile_broad_approved: false
    }
  }));
  if (!broadPayload.ok || !Array.isArray(broadPayload.data?.conditions)) {
    throw new Error(`Broad condition selection failed: ${JSON.stringify(broadPayload, null, 2)}`);
  }

  console.log(JSON.stringify({
    ok: true,
    pending_final_reoptimization_count: conditions.length,
    condition_ids: conditions.map((condition) => condition.condition_id),
    broad_condition_count: broadPayload.data.conditions.length,
    first_broad_condition: broadPayload.data.conditions[0]?.condition_id || null,
    first_broad_profit_factor: broadPayload.data.conditions[0]?.broad_profit_factor || null
  }, null, 2));
} finally {
  await client.close();
}
