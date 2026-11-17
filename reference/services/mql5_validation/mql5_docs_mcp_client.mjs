import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

export const MQL5_HELP_MCP_COMMIT = "5be8c67b424407b1188ff96816eef49a722d1f64";
export const MQL5_HELP_MCP_REPOSITORY = "https://github.com/caoshuo594/mql5-help-mcp";

export async function queryMql5DocumentationMcp(apiNames, options = {}) {
  const names = [...new Set((Array.isArray(apiNames) ? apiNames : []).map(String).filter(Boolean))].slice(0, options.maxQueries || 8);
  if (!names.length) return { ok: true, provider: "mql5-help-mcp", repository: MQL5_HELP_MCP_REPOSITORY, documents: [] };

  const command = options.command || process.env.TIRO_MQL5_DOCS_MCP_COMMAND || (process.platform === "win32" ? "npx.cmd" : "npx");
  const args = options.args || [
    "-y",
    `github:caoshuo594/mql5-help-mcp#${MQL5_HELP_MCP_COMMIT}`
  ];
  const client = new Client({ name: "tiro-mql5-docs-review", version: "0.1.0" });
  const transport = new StdioClientTransport({
    command,
    args,
    env: { ...process.env }
  });
  let connected = false;

  try {
    await withTimeout(client.connect(transport), options.connectTimeoutMs || 60000, "MQL5 documentation MCP connection timed out.");
    connected = true;
    const tools = await withTimeout(client.listTools(), options.queryTimeoutMs || 30000, "MQL5 documentation MCP tool listing timed out.");
    const available = new Set(tools.tools.map((tool) => tool.name));
    const queryTool = available.has("smart_query") ? "smart_query" : (available.has("search") ? "search" : "");
    if (!queryTool) throw new Error(`MQL5 documentation MCP has no supported query tool. Available: ${[...available].join(", ")}`);

    const documents = [];
    for (const api of names) {
      const result = await withTimeout(client.callTool({
        name: queryTool,
        arguments: queryTool === "smart_query"
          ? { query: `${api} MQL5 function signature parameter order return value buffers`, mode: "quick" }
          : { query: api, limit: 5 }
      }), options.queryTimeoutMs || 30000, `MQL5 documentation query timed out for ${api}.`);
      documents.push({
        api,
        tool: queryTool,
        content: toolText(result).slice(0, options.maxCharsPerDocument || 5000)
      });
    }
    return {
      ok: true,
      provider: "mql5-help-mcp",
      repository: MQL5_HELP_MCP_REPOSITORY,
      pinned_commit: MQL5_HELP_MCP_COMMIT,
      command,
      documents
    };
  } catch (error) {
    return {
      ok: false,
      provider: "mql5-help-mcp",
      repository: MQL5_HELP_MCP_REPOSITORY,
      pinned_commit: MQL5_HELP_MCP_COMMIT,
      error: error instanceof Error ? error.message : String(error),
      documents: []
    };
  } finally {
    try {
      if (connected) await withTimeout(client.close(), 5000, "MQL5 documentation MCP close timed out.");
      else await withTimeout(transport.close(), 5000, "MQL5 documentation MCP transport close timed out.");
    } catch {
      // Optional documentation enrichment must not hide the primary verification result.
    }
  }
}

function toolText(result) {
  return (result?.content || [])
    .filter((part) => part?.type === "text")
    .map((part) => part.text || "")
    .join("\n");
}

async function withTimeout(promise, timeoutMs, message) {
  let timeout;
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => {
        timeout = setTimeout(() => reject(new Error(message)), timeoutMs);
      })
    ]);
  } finally {
    clearTimeout(timeout);
  }
}
