import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..");
const lessonPath = resolve(process.argv[2] || "");
if (!process.argv[2]) throw new Error("Usage: node scripts/replay_local_lesson.mjs <lesson.json>");

const row = JSON.parse(readFileSync(lessonPath, "utf8"));
const client = new Client({ name: "tiro-lesson-replay", version: "0.1.0" });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs")],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: join(workspaceRoot, ".env"),
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: join(workspaceRoot, "local_work")
  }
});

try {
  await client.connect(transport);
  const result = await client.callTool({
    name: "memory.write_lesson",
    arguments: {
      lesson_id: row.lesson_id,
      strategy_id: row.strategy_id || undefined,
      variant_id: row.variant_id || undefined,
      text: row.text,
      tags: row.tags || [],
      alpha_signature: row.alpha_signature || {},
      similar_strategy_ids: row.similar_strategy_ids || [],
      duplicate_alpha_verdict: row.duplicate_alpha_verdict || "",
      confidence: row.confidence || "observed_once",
      evidence: row.evidence || {}
    }
  }, undefined, { timeout: 180000 });
  const text = result.content.find((part) => part.type === "text")?.text || "";
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok) throw new Error(`Lesson replay failed: ${text}`);
  console.log(JSON.stringify({
    ok: true,
    lesson_id: payload.data?.lesson_id,
    cos_uri: payload.data?.cos_uri,
    vectorize_mutation_id: payload.data?.vectorize_mutation_id,
    db: payload.data?.db
  }, null, 2));
} finally {
  await client.close();
}
