import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const memoryId = `smoke_memory_${Date.now()}`;
const text = "Tiro smoke memory note: EURUSD M15 trend-following candidates must avoid tick volume and external news inputs.";

const client = new Client({
  name: "tiro-memory-smoke",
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

async function call(name, args, timeout = 60000) {
  const result = await client.callTool({ name, arguments: args }, undefined, { timeout });
  const textResult = result.content.find((part) => part.type === "text")?.text;
  return textResult ? JSON.parse(textResult) : null;
}

try {
  await client.connect(transport);
  const upsert = await call("memory.upsert_note", {
    memory_id: memoryId,
    kind: "smoke_note",
    text,
    metadata: { source: "memory_smoke" }
  });
  if (!upsert?.ok) {
    throw new Error(`memory.upsert_note failed: ${JSON.stringify(upsert, null, 2)}`);
  }
  if (upsert.data?.db?.lesson_recorded) {
    throw new Error(`memory.upsert_note should not record generic notes as lessons: ${JSON.stringify(upsert, null, 2)}`);
  }

  await new Promise((resolveDelay) => setTimeout(resolveDelay, 1500));
  const query = await call("memory.query", {
    query: "EURUSD M15 strategy without volume data",
    top_k: 3
  });
  if (!query?.ok) {
    throw new Error(`memory.query failed: ${JSON.stringify(query, null, 2)}`);
  }

  const lesson = await call("memory.write_lesson", {
    text: "A smoke-tested EURUSD M15 idea should record whether it avoided forbidden volume and external data inputs.",
    tags: ["smoke", "memory"],
    alpha_signature: {
      asset: "EURUSD",
      timeframe: "M15",
      family: "trend following",
      backbone: "smoke memory contract",
      entry_rule: "completed candle trend-following smoke entry without volume",
      exits: ["server_time_exit"],
      filters: ["no volume", "no news"],
      rules: {
        buy: "Buy when the completed candle closes above the 14-bar trend reference.",
        sell: "Sell when the completed candle closes below the 14-bar trend reference.",
        exit: "Exit at the configured server-time boundary."
      }
    },
    confidence: "observed_once",
    evidence: {
      source: "memory_smoke",
      metrics: {
        profit_factor: 1.08,
        trade_count: 520,
        robust_factor: 1.82
      }
    }
  });
  if (!lesson?.ok || !lesson.data?.db?.recorded) {
    throw new Error(`memory.write_lesson failed: ${JSON.stringify(lesson, null, 2)}`);
  }
  if (!lesson.data?.learning_profile || lesson.data.learning_profile.guidance_score === undefined) {
    throw new Error(`memory.write_lesson did not return an enriched learning profile: ${JSON.stringify(lesson, null, 2)}`);
  }

  const filteredSearch = await call("memory.search", {
    query: "EURUSD M15 trend-following lesson no volume no news",
    top_k: 1,
    filters: {
      tags: ["smoke", "memory"],
      asset: "EURUSD",
      timeframe: "M15",
      min_guidance_score: 20
    }
  });
  if (!filteredSearch?.ok || !filteredSearch.data?.matches?.length) {
    throw new Error(`memory.search did not retrieve the filtered smoke lesson: ${JSON.stringify(filteredSearch, null, 2)}`);
  }

  const similar = await call("memory.search_similar_alpha", {
    summary: "EURUSD M15 completed-candle trend-following entry without volume or news inputs.",
    alpha_signature: {
      asset: "EURUSD",
      timeframe: "M15",
      family: "trend following",
      backbone: "differently named continuation hypothesis",
      entry_rule: "completed candle trend-following smoke entry without volume",
      exits: ["server_time_exit"],
      filters: ["no volume", "no news"],
      rules: {
        buy: "Buy when the completed candle closes above the 21-bar trend reference.",
        sell: "Sell when the completed candle closes below the 21-bar trend reference.",
        exit: "Exit at the configured server-time boundary."
      }
    },
    top_k: 3
  });
  if (!similar?.ok) {
    throw new Error(`memory.search_similar_alpha failed: ${JSON.stringify(similar, null, 2)}`);
  }
  if (similar.data?.best_structured_score === undefined || similar.data?.best_vector_score === undefined) {
    throw new Error(`memory.search_similar_alpha did not report structured/vector scores: ${JSON.stringify(similar, null, 2)}`);
  }
  if (similar.data?.duplicate_alpha_verdict !== "possible_duplicate") {
    throw new Error(`memory.search_similar_alpha did not detect the exact smoke alpha duplicate: ${JSON.stringify(similar, null, 2)}`);
  }
  if (
    !["complete", "postgres_fallback", "semantic_match_only"].includes(similar.data?.check_status)
    || similar.data?.search_health?.postgres?.status !== "ok"
    || typeof similar.data?.fallback_used !== "boolean"
  ) {
    throw new Error(`memory.search_similar_alpha did not report a conclusive hybrid-search status: ${JSON.stringify(similar, null, 2)}`);
  }
  if (
    Number(similar.data?.best_lesson_score || 0) <= 0
    || Number(similar.data?.best_structured_score || 0) < Number(similar.data?.structured_duplicate_threshold || 1)
    || Number(similar.data?.scan_counts?.lesson || 0) < 1
  ) {
    throw new Error(`memory.search_similar_alpha did not detect renamed parameter-only alpha through PostgreSQL rule structure: ${JSON.stringify(similar, null, 2)}`);
  }
  const lifecycleCohorts = ["portfolio_reference", "candidate", "rejected", "unknown"];
  if (
    similar.data?.policy_version !== "v3"
    || similar.data?.core_policy_version !== "v3_exit_lifecycle_r1"
    || lifecycleCohorts.some((cohort) => !similar.data?.cohort_evidence?.[cohort])
    || lifecycleCohorts.some((cohort) => !(cohort in (similar.data?.exact_core_match_by_cohort || {})))
  ) {
    throw new Error(`memory.search_similar_alpha did not return complete V3 lifecycle evidence: ${JSON.stringify(similar, null, 2)}`);
  }
  if ((similar.data?.decision_matches || []).some((match) => (
    match?.metadata?.record_kind === "lesson"
    || !lifecycleCohorts.includes(match?.metadata?.lifecycle_cohort)
  ))) {
    throw new Error(`Lesson or unclassified evidence entered the hard lifecycle decision set: ${JSON.stringify(similar, null, 2)}`);
  }
  const exactLifecycleChecks = {};
  for (const [cohort, disposition] of [
    ["portfolio_reference", "discard_duplicate"],
    ["candidate", "route_existing_candidate"],
    ["rejected", "route_rejected_refinement"]
  ]) {
    const reference = (similar.data?.decision_matches || []).find((match) => (
      match?.metadata?.lifecycle_cohort === cohort
      && match?.metadata?.alpha_signature
    ));
    if (!reference) {
      throw new Error(`memory.search_similar_alpha did not provide a live ${cohort} reference for exact-route verification.`);
    }
    const exactCheck = await call("memory.search_similar_alpha", {
      summary: `Exact lifecycle-route verification for ${cohort}.`,
      alpha_signature: reference.metadata.alpha_signature,
      top_k: 3
    });
    if (
      !exactCheck?.ok
      || exactCheck.data?.binary_recommendation !== "block"
      || exactCheck.data?.match_cohort !== cohort
      || exactCheck.data?.candidate_disposition !== disposition
      || exactCheck.data?.exact_core_match_by_cohort?.[cohort] !== true
      || exactCheck.data?.decision_signal !== `block_exact_core_${cohort}`
    ) {
      throw new Error(`Exact ${cohort} lifecycle route was incorrect: ${JSON.stringify(exactCheck, null, 2)}`);
    }
    exactLifecycleChecks[cohort] = {
      decision_signal: exactCheck.data.decision_signal,
      candidate_disposition: exactCheck.data.candidate_disposition,
      matched_strategy_id: exactCheck.data.matched_strategy_id
    };
  }

  console.log(
    JSON.stringify(
      {
        ok: true,
        memory_id: upsert.data.memory_id,
        lesson_id: lesson.data.lesson_id,
        cos_uri: upsert.data.cos_uri,
        query_count: query.data.count,
        filtered_search_count: filteredSearch.data.count,
        filtered_search_source: filteredSearch.data.matches[0]?.source || "vectorize",
        similar_count: similar.data.matches.length,
        structured_similar_count: similar.data.structured_matches.length,
        duplicate_check_status: similar.data.check_status,
        duplicate_policy_version: similar.data.policy_version,
        duplicate_core_policy_version: similar.data.core_policy_version,
        duplicate_decision_signal: similar.data.decision_signal,
        duplicate_match_cohort: similar.data.match_cohort,
        duplicate_candidate_disposition: similar.data.candidate_disposition,
        duplicate_decision_match_count: similar.data.decision_matches.length,
        exact_lifecycle_checks: exactLifecycleChecks,
        duplicate_search_health: similar.data.search_health,
        duplicate_scan_counts: similar.data.scan_counts,
        learning_profile: lesson.data.learning_profile,
        embedding_dimensions: query.data.embedding_dimensions
      },
      null,
      2
    )
  );
} finally {
  await client.close();
  cleanupSmokeResidue(workspaceRoot);
}
