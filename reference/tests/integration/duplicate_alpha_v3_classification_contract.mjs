import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import * as alphaCore from "../../services/alpha_core_v3.mjs";

const serverPath = resolve("openclaw/plugins/tiro-tools/server.mjs");
const server = readFileSync(serverPath, "utf8");
const alphaCatalogRepair = readFileSync(resolve("scripts/repair_vectorize_memory_indexes.mjs"), "utf8");
const alphaCoreSource = readFileSync(resolve("services/alpha_core_v3.mjs"), "utf8");

function functionDeclaration(source, name) {
  const expression = new RegExp(`^(?:async\\s+)?function\\s+${name}\\s*\\(`, "m");
  const match = expression.exec(source);
  assert.ok(match, `Missing pure de-duplication helper: ${name}`);
  const tail = source.slice(match.index);
  const nextFunction = /\n(?:async\s+)?function\s+[A-Za-z_$][\w$]*\s*\(/g;
  nextFunction.lastIndex = match[0].length;
  const next = nextFunction.exec(tail);
  return next ? tail.slice(0, next.index) : tail;
}

function loadPureServerHelpers(source) {
  const names = [
    "compactText",
    "plainObject",
    "hasObjectKeys",
    "stringList",
    "normalizeComparableText",
    "tokenSet",
    "jaccardText",
    "arrayOverlapScore",
    "alphaLifecycleCohort",
    "alphaLifecycleCohortRank",
    "structuredAlphaEvidence",
    "acceptedV1AlphaCatalogEligible"
  ];
  const declarations = names.map((name) => functionDeclaration(source, name)).join("\n");
  const factory = new Function(
    "alphaCore",
    `"use strict";
const {
  canonicalAlphaCoreComponents,
  canonicalAlphaFingerprint,
  canonicalAlphaTokenCount,
  effectiveAlphaSignature,
  hasNontrivialAlphaCore
} = alphaCore;
const alphaPortfolioReferenceStatuses = new Set(["under_review", "standby", "active", "watchlist", "retired"]);
${declarations}
return { ${names.join(", ")} };`
  );
  return factory(alphaCore);
}

const helpers = { ...alphaCore, ...loadPureServerHelpers(server) };

function loadPureRepairHelpers(source) {
  const names = [
    "alphaLifecycleCohort",
    "alphaLifecycleCohortRank",
    "validatedVectorListPage",
    "recoverableVectorListError",
    "listAllVectorIdsSnapshot",
    "sanitizeError"
  ];
  const declarations = names.map((name) => functionDeclaration(source, name)).join("\n");
  const factory = new Function(
    "createHash",
    `"use strict";
const vectorListPageSize = 1000;
const vectorListMaxAttempts = 3;
const vectorListPageDelayMs = 200;
const vectorListCursorExpiryGuardMs = 5000;
${declarations}
return { ${names.join(", ")} };`
  );
  return factory(createHash);
}

const repairHelpers = loadPureRepairHelpers(alphaCatalogRepair);

function signature({
  family = "breakout",
  backbone,
  entry,
  reference,
  setup,
  entryTimeStructure,
  buy,
  sell,
  direction = "bidirectional",
  asset = "EURUSD",
  timeframe = "M15",
  filters = [],
  exits = [],
  primaryExit,
  exitRule
}) {
  return {
    family,
    backbone,
    entry_rule: entry,
    ...(reference ? { reference_structure: reference } : {}),
    ...(setup ? { non_replaceable_setup: setup } : {}),
    ...(entryTimeStructure ? { entry_time_structure: entryTimeStructure } : {}),
    direction,
    asset,
    timeframe,
    filters,
    exits,
    ...(primaryExit ? { primary_exit: primaryExit } : {}),
    rules: {
      buy,
      sell,
      ...(exitRule ? { exit: exitRule } : {})
    }
  };
}

const duplicateFixtures = [
  {
    name: "Session/Asian Range Breakout",
    candidate: signature({
      family: "breakout",
      backbone: "AsiaSessionRangeBreakout",
      entry: "Enter after a completed candle closes outside the Asian session range.",
      buy: "Buy when the completed candle closes above the Asian session high.",
      sell: "Sell when the completed candle closes below the Asian session low.",
      asset: "XAUUSD",
      timeframe: "H1",
      filters: ["ATR volatility floor"],
      exits: ["two ATR protective stop"]
    }),
    historical: signature({
      family: "breakout scalping",
      backbone: "SessionRangeBreakoutATR",
      entry: "Enter after a completed bar closes beyond the session range.",
      buy: "Buy when the completed bar closes above the session range high.",
      sell: "Sell when the completed bar closes below the session range low.",
      asset: "EURUSD",
      timeframe: "M15",
      filters: ["spread filter"],
      exits: ["server time exit"]
    }),
    distinct: signature({
      family: "breakout",
      backbone: "MovingAverageAccelerationBreakout",
      entry: "Enter when fast and slow moving-average separation expands after a crossover.",
      buy: "Buy when the fast moving average crosses above the slow average with positive acceleration.",
      sell: "Sell when the fast moving average crosses below the slow average with negative acceleration."
    })
  },
  {
    name: "Donchian Squeeze/Contraction",
    candidate: signature({
      backbone: "DonchianSqueezeBreakout",
      entry: "Break out of a Donchian channel after its width compresses.",
      buy: "Buy above the 20 bar Donchian high after a 12 bar channel squeeze.",
      sell: "Sell below the 20 bar Donchian low after a 12 bar channel squeeze.",
      asset: "GBPUSD",
      timeframe: "H4"
    }),
    historical: signature({
      backbone: "DonchianContractionBreakout",
      entry: "Break beyond a Donchian channel following width contraction.",
      buy: "Buy above the 55 period Donchian high after a 25 period channel contraction.",
      sell: "Sell below the 55 period Donchian low after a 25 period channel contraction.",
      asset: "EURUSD",
      timeframe: "M30"
    }),
    distinct: signature({
      backbone: "ATRImpulseBreakout",
      entry: "Trade an impulsive candle whose true range exceeds recent ATR without using a channel.",
      buy: "Buy when a bullish candle range exceeds two ATR.",
      sell: "Sell when a bearish candle range exceeds two ATR."
    })
  },
  {
    name: "SMA/ATR Deviation Mean Reversion",
    candidate: signature({
      family: "mean reversion",
      backbone: "ATRDeviationMeanReversion",
      entry: "Fade a close displaced from its simple moving average by an ATR multiple.",
      buy: "Buy when close is more than 2 ATR below the 50 period SMA.",
      sell: "Sell when close is more than 2 ATR above the 50 period SMA.",
      asset: "USDJPY",
      timeframe: "H1"
    }),
    historical: signature({
      family: "mean_reversion",
      backbone: "SMAATRDeviationMeanReversion",
      entry: "Fade price deviation from a simple moving average measured in average true range.",
      buy: "Buy when close is more than 1.5 average true range below the 100 bar simple moving average.",
      sell: "Sell when close is more than 1.5 average true range above the 100 bar simple moving average.",
      asset: "EURUSD",
      timeframe: "M15"
    }),
    distinct: signature({
      family: "mean reversion",
      backbone: "RSIDivergenceReversal",
      entry: "Fade confirmed price and RSI divergence at a swing extreme.",
      buy: "Buy after bullish RSI divergence confirms at a swing low.",
      sell: "Sell after bearish RSI divergence confirms at a swing high."
    })
  },
  {
    name: "NR7 Breakout",
    candidate: signature({
      backbone: "NR7Breakout",
      entry: "Trade a break of the narrowest range candle of the previous seven bars.",
      buy: "Buy above the NR7 candle high.",
      sell: "Sell below the NR7 candle low.",
      asset: "XAUUSD",
      timeframe: "H4"
    }),
    historical: signature({
      backbone: "NarrowRangeSevenBreakout",
      entry: "Trade beyond the prior bar when it has the smallest range among seven completed bars.",
      buy: "Buy above the narrow range seven bar high.",
      sell: "Sell below the narrow range seven bar low.",
      asset: "EURUSD",
      timeframe: "M15"
    }),
    distinct: signature({
      backbone: "ThreeBarMomentumBreakout",
      entry: "Trade continuation after three consecutive directional closes.",
      buy: "Buy above the third consecutive bullish candle.",
      sell: "Sell below the third consecutive bearish candle."
    })
  },
  {
    name: "Daily Pivot Breakout",
    candidate: signature({
      backbone: "DailyPivotBreakout",
      entry: "Trade a completed close through the previous daily pivot level.",
      buy: "Buy when close crosses above the prior day pivot.",
      sell: "Sell when close crosses below the prior day pivot.",
      asset: "USDCAD",
      timeframe: "H1"
    }),
    historical: signature({
      backbone: "PriorDayPivotBreak",
      entry: "Trade a completed bar break of the prior session daily pivot.",
      buy: "Buy when the completed bar closes above yesterday's pivot.",
      sell: "Sell when the completed bar closes below yesterday's pivot.",
      asset: "EURUSD",
      timeframe: "M30"
    }),
    distinct: signature({
      backbone: "WeeklyOpenBreakout",
      entry: "Trade a completed close through the current weekly open after consolidation.",
      buy: "Buy when close breaks above the weekly open.",
      sell: "Sell when close breaks below the weekly open."
    })
  },
  {
    name: "Daily Range Breakout",
    candidate: signature({
      backbone: "DailyRangeCloseBreakout",
      entry: "Trade a completed close beyond the previous day's high or low.",
      buy: "Buy when the completed candle closes above the prior daily high.",
      sell: "Sell when the completed candle closes below the prior daily low.",
      asset: "AUDUSD",
      timeframe: "H4"
    }),
    historical: signature({
      backbone: "PreviousDayRangeExpansion",
      entry: "Trade a completed bar outside yesterday's range.",
      buy: "Buy when the completed bar closes above yesterday's high.",
      sell: "Sell when the completed bar closes below yesterday's low.",
      asset: "EURUSD",
      timeframe: "M15"
    }),
    distinct: signature({
      backbone: "InsideBarBreakout",
      entry: "Trade a break of the immediately preceding inside bar.",
      buy: "Buy above the inside bar high.",
      sell: "Sell below the inside bar low."
    })
  }
];

const duplicateEvidence = [];
for (const fixture of duplicateFixtures) {
  const duplicate = helpers.structuredAlphaEvidence(
    fixture.candidate,
    fixture.historical,
    fixture.candidate.entry_rule,
    fixture.historical.entry_rule
  );
  const distinct = helpers.structuredAlphaEvidence(
    fixture.candidate,
    fixture.distinct,
    fixture.candidate.entry_rule,
    fixture.distinct.entry_rule
  );
  assert.ok(
    Number(duplicate.core_score) > Number(distinct.core_score),
    `${fixture.name} must score closer to its renamed/parameter-varied historical equivalent than to a materially different alpha.`
  );
  assert.ok(
    Number(duplicate.core_score) >= 0.35 || duplicate.exact_core_match === true,
    `${fixture.name} must not fall into the clear-pass region: ${JSON.stringify(duplicate)}`
  );
  assert.ok(
    distinct.exact_core_match !== true && Number(distinct.core_score) < 0.82,
    `${fixture.name} must not strongly block its materially distinct control: ${JSON.stringify(distinct)}`
  );
  duplicateEvidence.push({
    name: fixture.name,
    duplicate_core_score: duplicate.core_score,
    distinct_core_score: distinct.core_score,
    distinct_band: Number(distinct.core_score) < 0.35 ? "clear_pass" : "adjudicate",
    exact_core_match: duplicate.exact_core_match === true
  });
}

{
  const base = signature({
    backbone: "DonchianContractionBreakout",
    reference: "The high and low of a completed Donchian contraction range.",
    setup: "Require a multi-bar volatility contraction before the range break.",
    entry: "Break beyond a Donchian channel after width contraction.",
    entryTimeStructure: "Enter on the first completed bar after the contraction releases.",
    buy: "Buy above the 20 bar Donchian high after a 10 bar contraction.",
    sell: "Sell below the 20 bar Donchian low after a 10 bar contraction.",
    asset: "EURUSD",
    timeframe: "M15",
    filters: ["ATR above 0.001"],
    exits: ["Emergency protective stop after an abnormal price gap."],
    primaryExit: {
      mode: "time_boundary",
      trigger: "Exit after 8 completed bars."
    }
  });
  const renamedParameterCrossMarketVariant = signature({
    backbone: "DonchianContractionBreakout",
    reference: "The high and low of a completed Donchian contraction range.",
    setup: "Require a multi-bar volatility contraction before the range break.",
    entry: "Break beyond a Donchian channel after width contraction.",
    entryTimeStructure: "Enter on the first completed bar after the contraction releases.",
    buy: "Buy above the 55 bar Donchian high after a 24 bar contraction.",
    sell: "Sell below the 55 bar Donchian low after a 24 bar contraction.",
    asset: "XAUUSD",
    timeframe: "H4",
    filters: ["ADX above 22"],
    exits: ["Catastrophic broker-close protection."],
    primaryExit: {
      mode: "time_boundary",
      trigger: "Exit after 24 completed bars."
    }
  });
  base.strategy_name = "QuietChannelExpansion";
  renamedParameterCrossMarketVariant.strategy_name = "GoldMomentumLaunch";
  assert.equal(
    helpers.canonicalAlphaFingerprint(base),
    helpers.canonicalAlphaFingerprint(renamedParameterCrossMarketVariant),
    "Parameters, asset, timeframe, filters, numeric exit values, and safety exits must not create a new lifecycle-core fingerprint."
  );
  assert.deepEqual(
    helpers.canonicalAlphaPrimaryExit(base),
    {
      mode: "time boundary",
      trigger: "exit after numeric completed bars.",
      explicit: true
    },
    "The explicit primary thesis exit must be canonicalized independently from safety exits."
  );
  const baseCore = helpers.canonicalAlphaCoreComponents(base);
  assert.equal(baseCore.primary_exit_mode, "time boundary");
  assert.equal(baseCore.primary_exit_trigger, "exit after numeric completed bars.");

  const noDeclaredExit = { ...base, exits: [] };
  delete noDeclaredExit.primary_exit;
  const safetyOnlyExit = {
    ...noDeclaredExit,
    exits: ["Emergency protective stop after an abnormal price gap."]
  };
  assert.equal(
    helpers.canonicalAlphaFingerprint(noDeclaredExit),
    helpers.canonicalAlphaFingerprint(safetyOnlyExit),
    "A safety-only exit must not manufacture lifecycle-core novelty when no primary thesis exit is declared."
  );
  assert.equal(helpers.canonicalAlphaPrimaryExit(safetyOnlyExit).trigger, "");

  const priceInvalidationExit = {
    ...base,
    primary_exit: {
      mode: "price_invalidation",
      trigger: "Exit when a completed close returns inside the contracted channel."
    }
  };
  assert.notEqual(
    helpers.canonicalAlphaFingerprint(base),
    helpers.canonicalAlphaFingerprint(priceInvalidationExit),
    "A materially different primary-exit mode and trigger must create a different lifecycle core."
  );
  const exitEvidence = helpers.structuredAlphaEvidence(base, priceInvalidationExit);
  assert.ok(
    exitEvidence.material_core_fields.includes("primary_exit")
      && Number(exitEvidence.dimension_scores.primary_exit) < 1,
    `Primary-exit differences must be visible as material structured evidence: ${JSON.stringify(exitEvidence)}`
  );
  const modeOnlyDifference = {
    ...base,
    primary_exit: {
      mode: "price_invalidation",
      trigger: base.primary_exit.trigger
    }
  };
  assert.notEqual(
    helpers.canonicalAlphaFingerprint(base),
    helpers.canonicalAlphaFingerprint(modeOnlyDifference),
    "Primary-exit mode must independently participate in the lifecycle-core hash."
  );
  const triggerOnlyBase = {
    ...base,
    primary_exit: {
      mode: "price_invalidation",
      trigger: "Exit when a completed close returns inside the contracted channel."
    }
  };
  const triggerOnlyDifference = {
    ...triggerOnlyBase,
    primary_exit: {
      mode: "price_invalidation",
      trigger: "Exit when an opposite completed signal crosses the reference structure."
    }
  };
  assert.notEqual(
    helpers.canonicalAlphaFingerprint(triggerOnlyBase),
    helpers.canonicalAlphaFingerprint(triggerOnlyDifference),
    "Primary-exit trigger must independently participate in the lifecycle-core hash."
  );

  for (const [field, changedValue] of [
    ["non_replaceable_setup", "Require a failed upside break and a completed re-entry inside the range before trading."],
    ["entry_time_structure", "Enter only after an overnight-to-London two-stage event sequence completes."]
  ]) {
    const changed = { ...base, [field]: changedValue };
    assert.notEqual(
      helpers.canonicalAlphaFingerprint(base),
      helpers.canonicalAlphaFingerprint(changed),
      `A material ${field} change must create a different lifecycle core.`
    );
    const evidence = helpers.structuredAlphaEvidence(base, changed);
    const evidenceField = field === "non_replaceable_setup" ? "setup" : field;
    assert.ok(
      evidence.material_core_fields.includes(evidenceField)
        && Number(evidence.dimension_scores[evidenceField]) < 1,
      `${field} must participate in structured lifecycle-core evidence.`
    );
  }

  const contextEvidence = helpers.structuredAlphaEvidence(base, {
    ...base,
    timeframe: "H4"
  });
  assert.ok(
    contextEvidence.exact_core_match === true && Number(contextEvidence.context_score) < 1,
    "A timeframe-only change must preserve the core-alpha match while remaining distinct in context reporting."
  );
  const cleanCoreText = helpers.canonicalAlphaCoreText(base);
  assert.doesNotMatch(cleanCoreText, /EURUSD|M15|ATR above|protective stop|20 bar|10 bar|8 completed bars/i);
  assert.match(cleanCoreText, /donchian|contraction|breakout/i);
  assert.match(cleanCoreText, /primary exit mode time boundary/i);
}

{
  for (const status of ["under_review", "standby", "active", "watchlist", "retired"]) {
    assert.equal(
      helpers.alphaLifecycleCohort(status),
      "portfolio_reference",
      `${status} must protect its lifecycle core as portfolio-reference evidence.`
    );
    assert.equal(repairHelpers.alphaLifecycleCohort(status), "portfolio_reference");
  }
  assert.equal(helpers.alphaLifecycleCohort("candidate"), "candidate");
  assert.equal(helpers.alphaLifecycleCohort("rejected"), "rejected");
  assert.equal(helpers.alphaLifecycleCohort("candidate", "stored_for_review"), "portfolio_reference");
  assert.equal(helpers.alphaLifecycleCohort("unexpected_status"), "unknown");
  assert.ok(
    helpers.alphaLifecycleCohortRank("portfolio_reference")
      > helpers.alphaLifecycleCohortRank("candidate")
      && helpers.alphaLifecycleCohortRank("candidate")
        > helpers.alphaLifecycleCohortRank("rejected"),
    "Canonical ownership must prefer portfolio-reference evidence over research-only records."
  );
}

{
  const listPage = ({
    ids,
    total = ids.length,
    truncated = false,
    cursor = "",
    expires = "2099-01-01T00:00:00.000Z"
  }) => ({
    result: {
      count: ids.length,
      totalCount: total,
      isTruncated: truncated,
      vectors: ids.map((id) => ({ id })),
      ...(truncated ? { nextCursor: cursor, cursorExpirationTimestamp: expires } : {})
    }
  });
  assert.deepEqual(
    repairHelpers.validatedVectorListPage(
      listPage({ ids: ["vector-a"], total: 2, truncated: true, cursor: "cursor-a" }),
      { now_ms: 0, seen_cursors: new Set() }
    ),
    {
      ids: ["vector-a"],
      count: 1,
      total_count: 2,
      is_truncated: true,
      next_cursor: "cursor-a",
      cursor_expiration: "2099-01-01T00:00:00.000Z"
    }
  );
  assert.throws(
    () => repairHelpers.validatedVectorListPage({
      result: { count: 1, totalCount: 2, isTruncated: true, vectors: [{ id: "vector-a" }] }
    }, { now_ms: 0, seen_cursors: new Set() }),
    /omitted nextCursor/,
    "A truncated page without a cursor must abort the snapshot before deletion."
  );
  assert.throws(
    () => repairHelpers.validatedVectorListPage(
      listPage({ ids: ["vector-a"], total: 2, truncated: true, cursor: "cursor-a" }),
      { now_ms: 0, seen_cursors: new Set(["cursor-a"]) }
    ),
    /repeated a pagination cursor/
  );

  const calls = [];
  const waits = [];
  const snapshot = await repairHelpers.listAllVectorIdsSnapshot({
    expectedIds: new Set(["vector-a", "vector-b"]),
    maxAttempts: 3,
    pageDelayMs: 0,
    wait: async (delay) => waits.push(delay),
    listPage: async (query, context) => {
      calls.push({ ...context, cursor: query.get("cursor") || null });
      if (context.attempt === 1 && context.page === 2) {
        throw new Error('HTTP 400: [{"code":40052,"message":"List vectors cursor appears to be corrupted"}]');
      }
      if (context.page === 1) {
        return listPage({
          ids: ["vector-a"],
          total: 2,
          truncated: true,
          cursor: context.attempt === 1 ? "corrupt-cursor" : "fresh-cursor"
        });
      }
      return listPage({ ids: ["vector-b"], total: 2 });
    }
  });
  assert.equal(snapshot.attempts, 2);
  assert.equal(snapshot.pages, 2);
  assert.deepEqual([...snapshot.ids], ["vector-a", "vector-b"]);
  assert.deepEqual(
    calls,
    [
      { attempt: 1, page: 1, cursor: null },
      { attempt: 1, page: 2, cursor: "corrupt-cursor" },
      { attempt: 2, page: 1, cursor: null },
      { attempt: 2, page: 2, cursor: "fresh-cursor" }
    ],
    "Cloudflare 40052 must discard the partial snapshot and restart from a fresh cursor."
  );
  assert.ok(waits.some((delay) => delay > 0), "A bounded restart must include backoff.");

  let incompleteAttempts = 0;
  await assert.rejects(
    () => repairHelpers.listAllVectorIdsSnapshot({
      maxAttempts: 2,
      pageDelayMs: 0,
      wait: async () => {},
      listPage: async () => {
        incompleteAttempts += 1;
        return listPage({ ids: ["vector-a"], total: 2 });
      }
    }),
    /snapshot was incomplete/,
    "An incomplete advertised snapshot must never reach deletion."
  );
  assert.equal(incompleteAttempts, 2, "Incomplete cardinality should receive only the bounded fresh-snapshot restart.");

  let missingExpectedAttempts = 0;
  await assert.rejects(
    () => repairHelpers.listAllVectorIdsSnapshot({
      expectedIds: new Set(["vector-a", "expected-v3"]),
      maxAttempts: 2,
      pageDelayMs: 0,
      wait: async () => {},
      listPage: async () => {
        missingExpectedAttempts += 1;
        return listPage({ ids: ["vector-a"], total: 1 });
      }
    }),
    /omitted 1 expected vector/,
    "A complete snapshot missing any authoritative V3 id must never reach deletion."
  );
  assert.equal(missingExpectedAttempts, 2);
}

{
  const sparse = helpers.effectiveAlphaSignature({}, {
    strategy_family: "breakout scalping",
    backbone_name: "SessionRangeBreakoutATR",
    rule_summary: "Enter after a completed close beyond the Asian session high or low.",
    backbone_rules: {
      buy: "Buy above the Asian session high.",
      sell: "Sell below the Asian session low."
    },
    filters: ["spread filter"],
    intended_asset: "EURUSD",
    intended_timeframe: "M15"
  });
  assert.ok(Object.keys(sparse).length > 0);
  assert.ok(helpers.canonicalAlphaCoreText(sparse).length > 20);
  assert.match(
    helpers.canonicalAlphaCoreText(sparse),
    /session|range|breakout/,
    "A signatureless historical row must derive searchable core-alpha evidence from existing columns."
  );
}

{
  assert.equal(
    helpers.acceptedV1AlphaCatalogEligible({
      parent_variant_id: "",
      duplicate_alpha_check: {
        policy_version: "v3",
        final_decision: "pass"
      }
    }),
    true,
    "A newly accepted core alpha must receive one clean alpha-catalog vector."
  );
  assert.equal(
    helpers.acceptedV1AlphaCatalogEligible({
      parent_variant_id: "PARENT-V1",
      duplicate_alpha_check: {
        policy_version: "v3",
        final_decision: "pass"
      }
    }),
    false,
    "A refinement that retains an existing alpha must not create another catalog vector."
  );
  assert.equal(
    helpers.acceptedV1AlphaCatalogEligible({
      parent_variant_id: "",
      duplicate_alpha_check: {
        policy_version: "v3",
        final_decision: "block"
      }
    }),
    false,
    "A blocked candidate must never enter the alpha catalog."
  );
}

{
  const alphaSignature = {
    family: "breakout scalping",
    backbone: "DonchianSqueezeBreakout",
    reference_structure: "Donchian channel high and low after width compression",
    non_replaceable_setup: "Donchian width must contract for several completed bars before release.",
    entry_rule: "Enter on a completed close beyond the compressed Donchian channel.",
    direction: "bidirectional",
    entry_time_structure: "Enter on the first completed release bar after the contraction sequence.",
    asset: "EURUSD",
    timeframe: "M15",
    filters: ["ATR floor", "spread limit"],
    primary_exit: {
      mode: "time_boundary",
      trigger: "Exit after 8 completed bars."
    },
    exits: ["Exit after 8 completed bars.", "Emergency safety flatten at broker close."],
    rules: {
      buy: "Buy above the 20 bar Donchian high after 12 bars of compression.",
      sell: "Sell below the 20 bar Donchian low after 12 bars of compression.",
      exit: "Exit after 8 bars.",
      spread_filter: "Require spread below 15 points."
    }
  };
  const row = {
    alpha_signature_json: alphaSignature,
    strategy_family: "breakout scalping",
    backbone_name: "DonchianSqueezeBreakout",
    rule_summary: alphaSignature.entry_rule,
    backbone_rules_json: alphaSignature.rules,
    logic_summary: "Donchian contraction breakout."
  };
  const repairProfile = alphaCore.materializedAlphaCore(row.alpha_signature_json, row);
  assert.equal(
    repairProfile.embedding_text,
    helpers.canonicalAlphaCoreText(alphaSignature, row.logic_summary),
    "Historical indexing and live candidate queries must embed byte-identical canonical core text."
  );
  assert.equal(
    repairProfile.core_hash,
    helpers.canonicalAlphaFingerprint(alphaSignature, row.logic_summary),
    "Historical indexing and live candidate queries must produce the same exact-match core hash."
  );
}

const structuredSearch = server.slice(
  server.indexOf("async function structuredAlphaMatches"),
  server.indexOf("function hasCoreBacktestMetrics")
);
const memorySearch = server.slice(
  server.indexOf('"memory.search_similar_alpha"'),
  server.indexOf('"memory.write_event"')
);

assert.ok(
  !structuredSearch.includes("WHERE s.alpha_signature_json <> '{}'::jsonb")
    && !structuredSearch.includes("WHERE sv.alpha_signature_json <> '{}'::jsonb")
    && structuredSearch.includes("effectiveAlphaSignature")
    && structuredSearch.includes("WITH condition_evidence AS")
    && structuredSearch.includes("best_condition_status")
    && structuredSearch.includes("condition_status_counts_json")
    && structuredSearch.includes("cohort_catalog_matches")
    && structuredSearch.includes("catalog_hydration"),
  "Full-history retrieval must derive sparse signatures and attach live lifecycle/condition evidence by cohort."
);
assert.ok(
  memorySearch.includes("alpha_catalog")
    && memorySearch.includes("core_policy_version: alphaCorePolicyVersion")
    && memorySearch.includes("alphaCatalogProfile")
    && memorySearch.includes("embedAlphaCoreText")
    && memorySearch.includes("Promise.allSettled")
    && memorySearch.includes("hydrateAlphaCatalogVectorMatches")
    && memorySearch.includes('lifecycle_authority === "postgres_live"')
    && memorySearch.includes("cohortEvidence")
    && memorySearch.includes('decisionSignal = "adjudicate_learning_delta"'),
  "The duplicate search must hydrate semantic matches from live PostgreSQL lifecycle evidence and decide by cohort."
);
assert.ok(
  !/performance|profit.factor|drawdown|trade.count/i.test(alphaCoreSource),
  "Clean alpha-catalog text must exclude performance and lifecycle noise."
);
assert.ok(
  alphaCatalogRepair.includes('process.argv.includes("--alpha-catalog")')
    && alphaCatalogRepair.includes('process.argv.includes("--apply")')
    && alphaCatalogRepair.includes('process.argv.includes("--prune-legacy-alpha")')
    && alphaCatalogRepair.includes('process.argv.includes("--prune-legacy-alpha-only")')
    && alphaCatalogRepair.includes("if (apply && !pruneLegacyAlphaOnly && !materializeAlphaCoresOnly)")
    && alphaCatalogRepair.includes("async function loadAlphaCatalog")
    && alphaCatalogRepair.includes("FROM strategy s")
    && alphaCatalogRepair.includes("FROM strategy_variant sv")
    && !alphaCatalogRepair.includes("WHERE s.alpha_signature_json <> '{}'::jsonb")
    && !alphaCatalogRepair.includes("WHERE sv.alpha_signature_json <> '{}'::jsonb")
    && alphaCatalogRepair.includes("alpha_catalog_duplicate_rows_collapsed")
    && alphaCatalogRepair.includes("index += 25")
    && alphaCatalogRepair.includes('from "../services/alpha_core_v3.mjs"')
    && alphaCatalogRepair.includes('process.argv.includes("--materialize-alpha-cores-only")')
    && alphaCatalogRepair.includes("materializeAlphaCatalogRows")
    && alphaCatalogRepair.includes("alpha_core_components_json")
    && alphaCatalogRepair.includes("primary_exit_mode")
    && alphaCatalogRepair.includes("entry_time_structure")
    && alphaCatalogRepair.includes("lifecycle_cohort_at_index"),
  "The reindexer must cover sparse history and emit byte-compatible V3 exit/lifecycle metadata in bounded batches."
);
assert.ok(
  (server.match(/persistAcceptedV1AlphaCatalogEntry/g) || []).length >= 2
    && server.includes("strategy.alpha_catalog_vector")
    && server.includes("assertFreshAlphaCoreClaimAvailable")
    && server.includes("pg_advisory_xact_lock(hashtextextended")
    && server.includes('error.code = "ALPHA_CORE_INDEX_INCOMPLETE"')
    && server.includes("s.alpha_core_policy_version = $2")
    && server.includes("sv.alpha_core_policy_version = $2")
    && server.includes('error.code = "ALPHA_CORE_CLAIM_CONFLICT"')
    && server.includes('persistence_policy: "strategy_db_commit_preserved"'),
  "Future accepted core alphas must atomically claim the exact core, then upsert one clean vector best-effort without rolling back strategy persistence."
);
assert.ok(
  alphaCatalogRepair.includes("/^alpha_[a-f0-9]{32}$/i")
    && alphaCatalogRepair.includes("/^alpha_v3_[a-f0-9]{32}$/i")
    && alphaCatalogRepair.includes("!expectedV3Ids.has(id)")
    && alphaCatalogRepair.includes("waitForVectorizeMutation(finalMutation)")
    && functionDeclaration(alphaCatalogRepair, "waitForVectorizeMutation").includes("/info")
    && alphaCatalogRepair.includes("cursorExpirationTimestamp")
    && alphaCatalogRepair.includes("vectorListMaxAttempts")
    && alphaCatalogRepair.includes("expectedIds: expectedV3Ids")
    && alphaCatalogRepair.includes("Refusing alpha-catalog prune because")
    && functionDeclaration(alphaCatalogRepair, "pruneLegacyAlphaCatalogVectors").indexOf("listAllVectorIdsSnapshot")
      < functionDeclaration(alphaCatalogRepair, "pruneLegacyAlphaCatalogVectors").indexOf("deleteIds"),
  "Pruning must use a complete, restartable snapshot, verify every expected V3 id, and only then delete exact legacy/stale-V3 namespaces."
);

console.log(JSON.stringify({
  ok: true,
  contract: "duplicate_alpha_v3_classification",
  duplicate_fixtures: duplicateEvidence,
  checks: {
    known_false_negatives_ranked_correctly: true,
    contextual_numeric_safety_fingerprint_invariant: true,
    primary_exit_setup_time_structure_materiality: true,
    lifecycle_cohort_classification: true,
    sparse_history_effective_signature: true,
    full_history_query_contract: true,
    clean_alpha_catalog_vector_contract: true,
    historical_alpha_catalog_index_contract: true,
    historical_live_canonical_hash_alignment: true,
    future_alpha_catalog_upsert_policy: true
  }
}, null, 2));
