import { createServer } from "node:http";
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const localWorkRoot = join(workspaceRoot, "local_work", `budget_guard_smoke_unifuncs_depth_${Date.now()}`);
const calls = [];
const deepSearchTasks = new Map();
let mcpClient = null;

loadDotEnv(dotenvPath);
process.env.TIRO_BUDGET_UNIFUNCS_DAILY_USD = "10";
process.env.TIRO_BUDGET_UNIFUNCS_DAILY_REQUESTS = "20";
mkdirSync(localWorkRoot, { recursive: true });

const mockServer = createServer(async (request, response) => {
  const url = new URL(request.url || "/", "http://127.0.0.1");
  const body = await readRequestBody(request);
  const parsedBody = body ? JSON.parse(body) : null;
  calls.push({
    method: request.method,
    path: url.pathname,
    query: Object.fromEntries(url.searchParams.entries()),
    body: parsedBody
  });

  if (url.pathname === "/api/web-search/search") {
    return json(response, {
      code: 0,
      message: "OK",
      request_id: "smoke_unifuncs_web_request",
      data: {
        webPages: [
          {
            name: "Web smoke source",
            url: "https://example.com/unifuncs-web-smoke",
            snippet: "Realtime web search result."
          }
        ]
      }
    });
  }

  if (url.pathname === "/deepsearch/v1/create_task") {
    const query = parsedBody?.messages?.[0]?.content || "";
    if (/provider error/i.test(query)) {
      return json(response, {
        error: {
          message: "simulated provider rejection",
          code: -20000
        }
      });
    }
    const taskId = `smoke_deep_search_task_${deepSearchTasks.size + 1}`;
    deepSearchTasks.set(taskId, { query, polls: 0 });
    return json(response, {
      code: 0,
      data: { task_id: taskId, status: "pending" }
    });
  }

  if (url.pathname === "/deepsearch/v1/query_task") {
    const task = deepSearchTasks.get(url.searchParams.get("task_id"));
    if (!task) return json(response, { code: 404, message: "unknown task" });
    task.polls += 1;
    if (task.polls === 1) {
      return json(response, {
        code: 0,
        data: { task_id: url.searchParams.get("task_id"), status: "processing" }
      });
    }
    const content = /single usable source/i.test(task.query)
      ? "Opening range breakout entry, exit, stop, and backtest rules — see https://www.mql5.com/en/articles/12345"
      : "Deep search answer cites https://example.com/unifuncs-deep-search-smoke";
    return json(response, {
      code: 0,
      data: {
        task_id: url.searchParams.get("task_id"),
        status: "completed",
        result: { content }
      }
    });
  }

  if (url.pathname === "/deepresearch/v1/chat/completions") {
    return json(response, {
      id: "smoke_unifuncs_deep_research_request",
      model: parsedBody?.model,
      choices: [
        {
          message: {
            content: "Deep research report cites https://example.com/unifuncs-deep-research-smoke"
          }
        }
      ]
    });
  }

  json(response, { error: `unexpected path ${url.pathname}` }, 404);
});

try {
  await listen(mockServer);
  const port = mockServer.address().port;
  const baseUrl = `http://127.0.0.1:${port}`;

  mcpClient = new Client({
    name: "tiro-unifuncs-depth-contract",
    version: "0.1.0"
  });
  const transport = new StdioClientTransport({
    command: process.execPath,
    args: [serverPath],
    env: {
      ...process.env,
      TIRO_DOTENV_PATH: dotenvPath,
      TIRO_WORKSPACE_ROOT: workspaceRoot,
      TIRO_LOCAL_WORK_ROOT: localWorkRoot,
      UNIFUNCS_API_KEY: "sk-smoke-unifuncs-contract",
      UNIFUNCS_BASE_URL: baseUrl,
      UNIFUNCS_DEEP_SEARCH_TRANSPORT: "async_task",
      UNIFUNCS_DEEP_SEARCH_ASYNC_MODEL: "s3-pro",
      UNIFUNCS_DEEP_SEARCH_POLL_INTERVAL_MS: "10",
      UNIFUNCS_DEEP_SEARCH_TIMEOUT_MS: "5000",
      UNIFUNCS_DEEP_RESEARCH_MODEL: "u3-pro",
      UNIFUNCS_MAX_DEPTH: "5",
      TIRO_COST_UNIFUNCS_WEB_SEARCH_USD_PER_REQUEST: "0",
      TIRO_COST_UNIFUNCS_DEEP_SEARCH_USD_PER_REQUEST: "0.1",
      TIRO_COST_UNIFUNCS_DEEP_RESEARCH_USD_PER_REQUEST: "0.5"
    }
  });
  await mcpClient.connect(transport);

  const web = await callResearch({
    query: `unifuncs web depth smoke ${Date.now()}`,
    research_depth: "web_search",
    limit: 1,
    reuse_cache: false,
    force_refresh: true
  });
  assertDepth(web, "web_search", "/api/web-search/search", null);

  const deepSearch = await callResearch({
    query: `unifuncs deep search depth smoke ${Date.now()}`,
    research_depth: "deep_search",
    cost_justification: "Smoke contract verifies that deep_search routes to the real deep-search product.",
    limit: 1,
    reuse_cache: false,
    force_refresh: true,
    reference_style: "link",
    max_depth: 12,
    domain_scope: ["example.com"],
    important_urls: ["https://example.com/reference"],
    important_keywords: ["parameter robustness", "failure modes"]
  });
  assertDepth(deepSearch, "deep_search", "/deepsearch/v1/create_task", "s3-pro", 5);

  const partiallyAccepted = await callResearch({
    query: `single usable source opening range breakout ${Date.now()}`,
    research_depth: "deep_search",
    cost_justification: "Contract verifies that one individually strong source is retained instead of discarding the whole paid result.",
    limit: 1,
    reuse_cache: false,
    force_refresh: true,
    language: "en"
  });
  if (!partiallyAccepted.data.response_quality?.accepted
    || !partiallyAccepted.data.response_quality?.partially_accepted
    || partiallyAccepted.data.response_quality?.target_met) {
    throw new Error(`One strong source was not partially accepted: ${JSON.stringify(partiallyAccepted.data.response_quality)}`);
  }

  const deepResearch = await callResearch({
    query: `unifuncs deep research depth smoke ${Date.now()}`,
    research_depth: "deep_research",
    cost_justification: "Smoke contract verifies that deep_research routes to the real deep-research product.",
    limit: 1,
    reuse_cache: false,
    force_refresh: true,
    output_type: "summary",
    output_length: 1000,
    plan_approval: false
  });
  assertDepth(deepResearch, "deep_research", "/deepresearch/v1/chat/completions", "u3-pro", 5);

  const rejected = await callResearchPayload({
    query: `unifuncs provider error smoke ${Date.now()}`,
    research_depth: "deep_search",
    cost_justification: "Smoke contract verifies that provider error responses are recorded as failed attempts.",
    limit: 1,
    reuse_cache: false,
    force_refresh: true,
    important_keywords: ["provider error"]
  });
  if (rejected.ok !== false || !/provider returned an error/i.test(rejected.errors?.[0]?.message || "")) {
    throw new Error(`Expected provider error response to fail cleanly: ${JSON.stringify(rejected, null, 2)}`);
  }

  const callSummary = summarizeCalls(calls);
  if (callSummary.web.method !== "GET" || callSummary.web.query.count !== "1") {
    throw new Error(`Web Search request did not use the expected GET/count contract: ${JSON.stringify(callSummary.web)}`);
  }
  if (callSummary.deepSearchCreate.method !== "POST" || callSummary.deepSearchCreate.body.model !== "s3-pro" || callSummary.deepSearchCreate.body.max_depth !== 5 || callSummary.deepSearchCreate.body.messages?.[0]?.content === undefined) {
    throw new Error(`Deep Search request did not use the expected async task-creation contract: ${JSON.stringify(callSummary.deepSearchCreate)}`);
  }
  if (!Array.isArray(callSummary.deepSearchCreate.body.domain_scope)
    || callSummary.deepSearchCreate.body.content_verification !== true
    || !Array.isArray(callSummary.deepSearchCreate.body.important_urls)
    || !Array.isArray(callSummary.deepSearchCreate.body.important_keywords)) {
    throw new Error(`Deep Search request did not conform to the documented async schema: ${JSON.stringify(callSummary.deepSearchCreate.body)}`);
  }
  if (callSummary.deepSearchQuery.method !== "GET" || !callSummary.deepSearchQuery.query.task_id) {
    throw new Error(`Deep Search task was not polled with its task ID: ${JSON.stringify(callSummary.deepSearchQuery)}`);
  }
  if (callSummary.deepResearch.method !== "POST" || callSummary.deepResearch.body.model !== "u3-pro" || callSummary.deepResearch.body.max_depth !== 5 || callSummary.deepResearch.body.output_type !== "summary") {
    throw new Error(`Deep Research request did not use the expected chat-completions contract: ${JSON.stringify(callSummary.deepResearch)}`);
  }

  const budget = budgetEntries(localWorkRoot);
  const services = budget.map((entry) => entry.service);
  for (const service of ["web_search", "deep_search", "deep_research"]) {
    if (!services.includes(service)) {
      throw new Error(`Budget ledger did not record UniFuncs service ${service}: ${JSON.stringify(services)}`);
    }
  }
  if (!budget.some((entry) => entry.provider === "unifuncs" && entry.service === "deep_search" && entry.status === "error")) {
    throw new Error(`Budget ledger did not mark provider rejection as an error: ${JSON.stringify(budget)}`);
  }

  console.log(JSON.stringify({
    ok: true,
    endpoints: {
      web_search: web.data.endpoint,
      deep_search: deepSearch.data.endpoint,
      deep_research: deepResearch.data.endpoint
    },
    services
  }, null, 2));
} finally {
  if (mcpClient) await mcpClient.close().catch(() => {});
  await close(mockServer);
  process.env.TIRO_LOCAL_WORK_ROOT = localWorkRoot;
  cleanupSmokeResidue(workspaceRoot);
  if (existsSync(localWorkRoot)) rmSync(localWorkRoot, { recursive: true, force: true });
}

async function callResearch(args) {
  const payload = await callResearchPayload(args);
  if (!payload?.ok) {
    throw new Error(`research.web_search failed: ${JSON.stringify(payload, null, 2)}`);
  }
  return payload;
}

async function callResearchPayload(args) {
  const result = await mcpClient.callTool(
    {
      name: "research.web_search",
      arguments: args
    },
    undefined,
    { timeout: 90000 }
  );
  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;
  return payload;
}

function assertDepth(payload, researchDepth, path, model, maxDepth = null) {
  if (payload.data.research_depth !== researchDepth || payload.data.source_category !== researchDepth || payload.data.service !== researchDepth) {
    throw new Error(`Unexpected depth metadata for ${researchDepth}: ${JSON.stringify(payload.data, null, 2)}`);
  }
  if (payload.data.endpoint?.path !== path) {
    throw new Error(`Unexpected endpoint for ${researchDepth}: ${JSON.stringify(payload.data.endpoint)}`);
  }
  if ((payload.data.model || null) !== model) {
    throw new Error(`Unexpected model for ${researchDepth}: ${payload.data.model}`);
  }
  if ((payload.data.max_depth || null) !== maxDepth) {
    throw new Error(`Unexpected max_depth for ${researchDepth}: ${payload.data.max_depth}`);
  }
  if (payload.data.paid_provider_called !== true) {
    throw new Error(`Expected provider call for ${researchDepth}.`);
  }
}

function summarizeCalls(allCalls) {
  return {
    web: allCalls.find((call) => call.path === "/api/web-search/search"),
    deepSearchCreate: allCalls.find((call) => call.path === "/deepsearch/v1/create_task"),
    deepSearchQuery: allCalls.find((call) => call.path === "/deepsearch/v1/query_task"),
    deepResearch: allCalls.find((call) => call.path === "/deepresearch/v1/chat/completions")
  };
}

function budgetEntries(root) {
  const ledgerRoot = join(root, "budget", "provider_usage");
  if (!existsSync(ledgerRoot)) return [];
  return readFileSync(join(ledgerRoot, ledgerFileName(ledgerRoot)), "utf8")
    .split(/\r?\n/)
    .filter(Boolean)
    .map((line) => JSON.parse(line))
    .filter((entry) => entry.provider === "unifuncs");
}

function ledgerFileName(ledgerRoot) {
  const files = readDirNames(ledgerRoot).filter((name) => /^\d{8}\.jsonl$/.test(name));
  if (!files.length) throw new Error("No budget ledger file written.");
  return files.sort().at(-1);
}

function readDirNames(path) {
  return existsSync(path) ? readdirSync(path) : [];
}

function readRequestBody(request) {
  return new Promise((resolveRead, rejectRead) => {
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => resolveRead(Buffer.concat(chunks).toString("utf8")));
    request.on("error", rejectRead);
  });
}

function json(response, body, status = 200) {
  response.writeHead(status, { "Content-Type": "application/json" });
  response.end(JSON.stringify(body));
}

function listen(server) {
  return new Promise((resolveListen, rejectListen) => {
    server.once("error", rejectListen);
    server.listen(0, "127.0.0.1", () => {
      server.off("error", rejectListen);
      resolveListen();
    });
  });
}

function close(server) {
  if (!server.listening) return Promise.resolve();
  return new Promise((resolveClose) => server.close(resolveClose));
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const index = trimmed.indexOf("=");
    if (index < 0) continue;
    const key = trimmed.slice(0, index).trim();
    let value = trimmed.slice(index + 1).trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    }
    if (key && process.env[key] === undefined) process.env[key] = value;
  }
}
