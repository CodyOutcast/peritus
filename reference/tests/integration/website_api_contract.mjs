import { mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { activatePublication, rollbackPublication } from "../../services/website_api/publication_store.mjs";
import { createWebsiteApiServer } from "../../services/website_api/server.mjs";
import { PublicationValidationError, validateWebsitePublication } from "../../services/website_api/publication_schema.mjs";

const root = mkdtempSync(join(tmpdir(), "tiro-website-api-"));
let nowMs = Date.now();
const { server } = createWebsiteApiServer({
  bindHost: "127.0.0.1",
  port: 0,
  publicationRoot: root,
  destinationHosts: ["www.metasignalspro.com"],
  allowedOrigins: ["https://metamind.metasignalspro.com"],
  rateLimits: { minute: 1000, burst: 1000 },
  now: () => nowMs
});

try {
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const baseUrl = `http://127.0.0.1:${server.address().port}`;

  const unavailable = await fetchJson(`${baseUrl}/api/website/v1/overview`);
  assert(unavailable.response.status === 503 && unavailable.payload.code === "snapshot_unavailable", "Missing snapshots must return the public 503 problem shape.");
  assertProblem(unavailable, 503, "snapshot_unavailable");
  assert(unavailable.payload.type === "https://metamind.metasignalspro.com/problems/snapshot-unavailable", "Problem types must use the deployed MetaMind website namespace.");
  const invalidWithoutSnapshot = await fetchJson(`${baseUrl}/api/website/v1/overview?refresh=true`);
  assertProblem(invalidWithoutSnapshot, 400, "invalid_request");
  const unknownWithoutSnapshot = await fetchJson(`${baseUrl}/api/website/v1/private-status`);
  assertProblem(unknownWithoutSnapshot, 404, "not_found");

  const draft = buildFixture();
  const firstActivation = activatePublication({ root, snapshot: draft, approvedBy: "website-api-contract-test", destinationHosts: ["www.metasignalspro.com"] });
  assert(firstActivation.diff.strategies.added.length === 2 && firstActivation.diff.products.added.length === 1, "Initial activation must produce a reviewable publication diff.");
  const pointerPath = join(root, "active.json");
  const publicationPath = join(root, "publications", `${draft.publication.publication_id}.json`);
  const before = { pointer: statSync(pointerPath).mtimeMs, publication: statSync(publicationPath).mtimeMs, files: fileList(root) };

  const overview = await fetchJson(`${baseUrl}/api/website/v1/overview`, { headers: { Origin: "https://metamind.metasignalspro.com" } });
  assert(overview.response.status === 200, "Overview must return 200.");
  assert(overview.payload.meta.contract_version === "1.0", "Overview must use contract version 1.0.");
  assert((await fetchJson(`${baseUrl}/api/website/v2/overview`)).response.status === 404, "A legacy active snapshot must not be served through the v2 contract path.");
  assert(overview.payload.data.strategy_summary.published_count === 2, "Overview must come from the validated runtime projection.");
  assert(overview.response.headers.get("access-control-allow-origin") === "https://metamind.metasignalspro.com", "Approved MetaMind CORS origin must be echoed.");
  assert(overview.response.headers.get("cache-control") === "public, max-age=60, s-maxage=43200, stale-while-revalidate=86400", "The exact public cache policy must be present.");
  assert(overview.response.headers.get("last-modified"), "Last-Modified must be present.");
  assert(overview.response.headers.get("x-request-id") === overview.payload.meta.request_id, "Response and envelope request IDs must match.");

  const etag = overview.response.headers.get("etag");
  assert(/^"[A-Za-z0-9_-]+"$/.test(etag || ""), "ETag must be a strong quoted validator.");
  const notModified = await fetch(`${baseUrl}/api/website/v1/overview`, { headers: { "If-None-Match": etag } });
  assert(notModified.status === 304 && (await notModified.text()) === "", "Matching ETag must return a bodyless 304.");
  for (const header of ["etag", "cache-control", "last-modified", "x-request-id"]) assert(notModified.headers.get(header), `304 must include ${header}.`);
  const etagList = await fetch(`${baseUrl}/api/website/v1/overview`, { headers: { "If-None-Match": `"different", ${etag}` } });
  assert(etagList.status === 304, "If-None-Match validator lists must be supported.");

  nowMs = Date.parse(draft.publication.stale_after) + 1;
  const stale = await fetchJson(`${baseUrl}/api/website/v1/overview`);
  assert(stale.response.status === 200 && stale.payload.meta.status === "stale", "A stale runtime projection must remain available with stale metadata.");
  nowMs = Date.now();

  const firstPage = await fetchJson(`${baseUrl}/api/website/v1/strategies?limit=1`);
  assert(firstPage.payload.data.page.has_more && firstPage.payload.data.page.next_cursor, "Strategy pagination must return an opaque cursor.");
  const secondPage = await fetchJson(`${baseUrl}/api/website/v1/strategies?limit=1&cursor=${encodeURIComponent(firstPage.payload.data.page.next_cursor)}`);
  assert(secondPage.payload.data.items.length === 1 && secondPage.payload.data.items[0].slug !== firstPage.payload.data.items[0].slug, "Cursor pagination must advance deterministically.");

  const wrongFilterCursor = await fetchJson(`${baseUrl}/api/website/v1/strategies?limit=1&featured=true&cursor=${encodeURIComponent(firstPage.payload.data.page.next_cursor)}`);
  assert(wrongFilterCursor.response.status === 409 && wrongFilterCursor.payload.code === "publication_changed", "Cursors must be filter-specific.");
  const orderedFilters = await fetchJson(`${baseUrl}/api/website/v1/strategies?family=trend&family=mean-reversion&limit=1`);
  const reorderedFilters = await fetchJson(`${baseUrl}/api/website/v1/strategies?family=mean-reversion&family=trend&limit=1&cursor=${encodeURIComponent(orderedFilters.payload.data.page.next_cursor)}`);
  assert(reorderedFilters.response.status === 200, "Equivalent repeated-filter sets must remain cursor-compatible regardless of query order.");

  const detail = await fetchJson(`${baseUrl}/api/website/v1/strategies/example-trend-strategy`);
  assert(detail.response.status === 200 && detail.payload.data.evidence === null, "Strategy detail must return only its public projection.");
  assert(!("public_summary" in detail.payload.data) && !("rule_summary" in detail.payload.data) && !("logic_summary" in detail.payload.data), "Strategy detail must not expose any strategy-summary field.");
  const products = await fetchJson(`${baseUrl}/api/website/v1/products?category=expert_advisor`);
  assert(products.response.status === 200 && products.payload.data.items.length === 1, "Product filters must use public catalog fields.");
  const productDetail = await fetchJson(`${baseUrl}/api/website/v1/products/example-expert-advisor`);
  assert(productDetail.response.status === 200 && productDetail.payload.data.primary_evidence_id === null, "Product detail endpoint must return its exact public projection.");
  const correlations = await fetchJson(`${baseUrl}/api/website/v1/strategy-correlations`);
  assert(correlations.response.status === 200 && correlations.payload.data.summary.strategy_count === 0, "Strategies without approved monthly evidence must remain outside the matrix.");
  const methodology = await fetchJson(`${baseUrl}/api/website/v1/methodology`);
  assert(methodology.response.status === 200 && methodology.payload.data.correlation_definition.minimum_common_months === 12, "Methodology endpoint must be available.");

  const unknownParam = await fetchJson(`${baseUrl}/api/website/v1/overview?refresh=true`);
  assert(unknownParam.response.status === 400 && unknownParam.payload.code === "invalid_request", "Unknown query parameters must return 400.");
  const unknownFilter = await fetchJson(`${baseUrl}/api/website/v1/strategies?family=private-family`);
  assert(unknownFilter.response.status === 400 && unknownFilter.payload.code === "invalid_filter", "Unknown taxonomy values must return 400.");
  const privateRoute = await fetchJson(`${baseUrl}/api/status`);
  assert(privateRoute.response.status === 404 && privateRoute.payload.code === "not_found", "Management API routes must not exist on the website service.");
  const confusedPreflight = await fetch(`${baseUrl}/api/website/v10/overview`, { method: "OPTIONS", headers: { Origin: "https://metamind.metasignalspro.com" } });
  assert(confusedPreflight.status === 404, "CORS preflight matching must not confuse v1 with another path version.");
  const writeAttempt = await fetchJson(`${baseUrl}/api/website/v1/overview`, { method: "POST" });
  assert(writeAttempt.response.status === 405, "Website endpoints must reject write methods.");
  const unknownStrategy = await fetchJson(`${baseUrl}/api/website/v1/strategies/withdrawn-strategy`);
  assertProblem(unknownStrategy, 404, "not_found");
  const malformedCursor = await fetchJson(`${baseUrl}/api/website/v1/strategies?cursor=not_base64_json`);
  assertProblem(malformedCursor, 400, "invalid_cursor");

  const after = { pointer: statSync(pointerPath).mtimeMs, publication: statSync(publicationPath).mtimeMs, files: fileList(root) };
  assert(JSON.stringify(before) === JSON.stringify(after), "Public GET requests must not mutate publication files.");
  assert(!containsForbiddenKey(overview.payload) && !containsForbiddenKey(detail.payload), "Public responses must not contain forbidden implementation keys.");

  const leaky = structuredClone(draft);
  leaky.strategies[0].card.run_id = "canary-private-run";
  let rejected = false;
  try { validateWebsitePublication(leaky, { destinationHosts: ["www.metasignalspro.com"] }); }
  catch (error) { rejected = error instanceof PublicationValidationError || error?.name === "ZodError"; }
  assert(rejected, "Publication validation must reject unknown private fields.");

  const leakyValue = structuredClone(draft);
  leakyValue.strategies[0].card.name = "Forbidden private path C:\\private\\strategy.mq5";
  leakyValue.strategies[0].detail.name = leakyValue.strategies[0].card.name;
  assertValidationRejected(leakyValue, "Publication validation must recursively reject forbidden values as well as keys.");
  const hiddenUrl = structuredClone(draft);
  hiddenUrl.strategies[0].card.name = "Hidden https://internal.example/private URL";
  hiddenUrl.strategies[0].detail.name = hiddenUrl.strategies[0].card.name;
  assertValidationRejected(hiddenUrl, "Absolute URLs are allowed only in the contract's validated destination and media fields.");
  const monitoringWithoutDestination = structuredClone(draft);
  monitoringWithoutDestination.products[0].card.availability = { key: "monitoring", label: "Monitoring", as_of: monitoringWithoutDestination.products[0].card.availability.as_of };
  monitoringWithoutDestination.products[0].detail.availability = structuredClone(monitoringWithoutDestination.products[0].card.availability);
  monitoringWithoutDestination.products[0].card.destination = null;
  monitoringWithoutDestination.products[0].detail.destination = null;
  validateWebsitePublication(monitoringWithoutDestination, { destinationHosts: ["www.metasignalspro.com"] });
  const availableWithoutDestination = structuredClone(monitoringWithoutDestination);
  availableWithoutDestination.products[0].card.availability = { key: "available", label: "Available", as_of: availableWithoutDestination.products[0].card.availability.as_of };
  availableWithoutDestination.products[0].detail.availability = structuredClone(availableWithoutDestination.products[0].card.availability);
  assertValidationRejected(availableWithoutDestination, "Commercially available products must retain a validated destination.");
  const nonUtc = structuredClone(draft);
  nonUtc.publication.data_as_of = nonUtc.publication.data_as_of.replace("Z", "+08:00");
  assertValidationRejected(nonUtc, "Public timestamps must use UTC Z notation.");
  const evidenceDraft = buildEvidenceFixture();
  validateWebsitePublication(evidenceDraft, { destinationHosts: ["www.metasignalspro.com"] });
  const wrongDrawdown = structuredClone(evidenceDraft);
  wrongDrawdown.strategies[0].detail.evidence.curve.points[2].drawdown_pct = 0;
  assertValidationRejected(wrongDrawdown, "Published curve drawdowns must be recalculated and verified.");
  const wrongMetric = structuredClone(evidenceDraft);
  wrongMetric.strategies[0].detail.evidence.metrics.total_return_pct = 80;
  wrongMetric.strategies[0].card.evidence.metrics.total_return_pct = 80;
  assertValidationRejected(wrongMetric, "Primary metrics must match the published curve.");
  const percentFraction = structuredClone(evidenceDraft);
  percentFraction.strategies[0].detail.evidence.metrics.positive_months_pct = 0.5;
  percentFraction.strategies[0].card.evidence.metrics.positive_months_pct = 0.5;
  assertValidationRejected(percentFraction, "Published percentages must use percentage points rather than fractions.");
  const missingMonthlyMethod = structuredClone(evidenceDraft);
  missingMonthlyMethod.publication.monthly_return_methodology_id = null;
  assertValidationRejected(missingMonthlyMethod, "Monthly series must remain blocked without an explicit approved methodology release.");
  const correlationDraft = buildCorrelationFixture();
  validateWebsitePublication(correlationDraft, { destinationHosts: ["www.metasignalspro.com"] });
  const inventedCorrelation = structuredClone(correlationDraft);
  inventedCorrelation.correlations.cells[0].correlation = 0.5;
  inventedCorrelation.correlations.summary.average_correlation = 0.5;
  inventedCorrelation.correlations.summary.average_abs_correlation = 0.5;
  inventedCorrelation.correlations.summary.median_abs_correlation = 0.5;
  inventedCorrelation.correlations.summary.minimum_correlation = 0.5;
  inventedCorrelation.correlations.summary.maximum_correlation = 0.5;
  inventedCorrelation.overview.correlation_summary.average_abs_correlation = 0.5;
  for (const entry of inventedCorrelation.strategies) {
    entry.detail.correlation_peers[0].correlation = 0.5;
    entry.card.correlation_summary.average_abs_correlation = 0.5;
    entry.detail.correlation_summary.average_abs_correlation = 0.5;
    entry.card.correlation_summary.max_abs_correlation = 0.5;
    entry.detail.correlation_summary.max_abs_correlation = 0.5;
  }
  assertValidationRejected(inventedCorrelation, "Correlation cells must be recalculated from the approved public monthly series.");

  const pointerBeforeFailedActivation = readFileSync(pointerPath, "utf8");
  const invalidActivation = structuredClone(draft);
  invalidActivation.publication.publication_id = "pub_contract_invalid_20260713";
  invalidActivation.strategies[0].card.run_id = "run_private_canary";
  let activationRejected = false;
  try { activatePublication({ root, snapshot: invalidActivation, approvedBy: "website-api-contract-test", destinationHosts: ["www.metasignalspro.com"] }); }
  catch { activationRejected = true; }
  assert(activationRejected && readFileSync(pointerPath, "utf8") === pointerBeforeFailedActivation, "Failed publication validation must leave the active pointer unchanged.");

  writeFileSync(pointerPath, "{\"publication_id\":\"broken\"}\n", "utf8");
  const lastKnownGood = await fetchJson(`${baseUrl}/api/website/v1/overview`);
  assert(lastKnownGood.response.status === 200 && lastKnownGood.payload.meta.publication_id === draft.publication.publication_id, "A validated last-known-good snapshot must survive a transient publisher pointer failure.");
  writeFileSync(pointerPath, pointerBeforeFailedActivation, "utf8");

  const secondDraft = structuredClone(draft);
  secondDraft.publication.publication_id = "pub_contract_test_20260713";
  secondDraft.publication.built_at = new Date(Date.now() - 10 * 60 * 1000).toISOString();
  secondDraft.publication.data_as_of = new Date(Date.now() - 20 * 60 * 1000).toISOString();
  const secondActivation = activatePublication({ root, snapshot: secondDraft, approvedBy: "website-api-contract-test", destinationHosts: ["www.metasignalspro.com"] });
  assert(secondActivation.diff.from_publication_id === draft.publication.publication_id, "Subsequent activation diff must identify the prior publication.");
  const supersededCursor = await fetchJson(`${baseUrl}/api/website/v1/strategies?limit=1&cursor=${encodeURIComponent(firstPage.payload.data.page.next_cursor)}`);
  assertProblem(supersededCursor, 409, "publication_changed");
  rollbackPublication({ root, publicationId: draft.publication.publication_id, destinationHosts: ["www.metasignalspro.com"] });
  const rolledBack = await fetchJson(`${baseUrl}/api/website/v1/overview`);
  assert(rolledBack.payload.meta.publication_id === draft.publication.publication_id, "Rollback must atomically restore the complete prior publication.");

  await verifyUnauthenticatedBoundary();
  await verifyRateAndPayloadLimits();

  process.stdout.write(`${JSON.stringify({
    ok: true,
    service: "metamind-website-api",
    publication_id: overview.payload.meta.publication_id,
    endpoints_verified: 7,
    side_effect_free: true,
    management_route_isolated: true,
    stale_and_last_known_good_verified: true,
    activation_and_rollback_verified: true,
    website_authentication_intentionally_disabled: true,
    leak_value_scanning_verified: true
  }, null, 2)}\n`);
} finally {
  await new Promise((resolve) => server.close(resolve));
  rmSync(root, { recursive: true, force: true });
}

async function verifyUnauthenticatedBoundary() {
  const publicRoot = mkdtempSync(join(tmpdir(), "tiro-website-public-"));
  let publicServer;
  try {
    const publicDraft = buildFixture();
    publicDraft.publication.publication_id = "pub_unauthenticated_contract_20260713";
    activatePublication({ root: publicRoot, snapshot: publicDraft, approvedBy: "website-api-contract-test", destinationHosts: ["www.metasignalspro.com"] });
    const started = await startServer({
      publicationRoot: publicRoot,
      destinationHosts: ["www.metasignalspro.com"],
      rateLimits: { minute: 1000, burst: 1000 }
    });
    publicServer = started.server;
    const anonymous = await fetchJson(`${started.baseUrl}/api/website/v1/overview`);
    assert(anonymous.response.status === 200, "Website publication GET routes must allow anonymous access.");
    const ignoredAuthorization = await fetchJson(`${started.baseUrl}/api/website/v1/overview`, { headers: { Authorization: "Bearer management-token-must-not-expand-website-boundary" } });
    assert(ignoredAuthorization.response.status === 200 && ignoredAuthorization.payload.meta.publication_id === anonymous.payload.meta.publication_id, "Authorization headers must not change public website behavior.");
    for (const path of ["/api/status", "/api/control", "/healthz", "/metrics", "/docs", "/api/logs/agent_steps"]) {
      const withoutHeader = await fetchJson(`${started.baseUrl}${path}`);
      assertProblem(withoutHeader, 404, "not_found");
      const withHeader = await fetchJson(`${started.baseUrl}${path}`, { headers: { Authorization: "Bearer any-value" } });
      assertProblem(withHeader, 404, "not_found");
    }
  } finally {
    if (publicServer) await new Promise((resolve) => publicServer.close(resolve));
    rmSync(publicRoot, { recursive: true, force: true });
  }
}

async function verifyRateAndPayloadLimits() {
  const limitRoot = mkdtempSync(join(tmpdir(), "tiro-website-limits-"));
  let currentServer;
  try {
    const limitDraft = buildFixture();
    limitDraft.publication.publication_id = "pub_limit_contract_20260713";
    activatePublication({ root: limitRoot, snapshot: limitDraft, approvedBy: "website-api-contract-test", destinationHosts: ["www.metasignalspro.com"] });
    let started = await startServer({ publicationRoot: limitRoot, destinationHosts: ["www.metasignalspro.com"], rateLimits: { minute: 1, burst: 1 } });
    currentServer = started.server;
    assert((await fetch(`${started.baseUrl}/api/website/v1/overview`)).status === 200, "First request must fit within the rate limit.");
    const limited = await fetchJson(`${started.baseUrl}/api/website/v1/overview`);
    assertProblem(limited, 429, "rate_limited");
    assert(Number(limited.response.headers.get("retry-after")) >= 1 && limited.payload.retry_after_seconds >= 1, "Rate-limit responses must include bounded retry guidance.");
    await new Promise((resolve) => currentServer.close(resolve));
    currentServer = null;

    started = await startServer({ publicationRoot: limitRoot, destinationHosts: ["www.metasignalspro.com"], maxResponseBytes: 128, rateLimits: { minute: 1000, burst: 1000 } });
    currentServer = started.server;
    const oversized = await fetchJson(`${started.baseUrl}/api/website/v1/overview`);
    assertProblem(oversized, 500, "internal_error");
    assert(!/128|byte|path|snapshot/i.test(oversized.payload.detail), "Payload-limit failures must remain sanitized.");
  } finally {
    if (currentServer) await new Promise((resolve) => currentServer.close(resolve));
    rmSync(limitRoot, { recursive: true, force: true });
  }
}

async function startServer(options) {
  const created = createWebsiteApiServer({ bindHost: "127.0.0.1", port: 0, ...options });
  await new Promise((resolve, reject) => {
    created.server.once("error", reject);
    created.server.listen(0, "127.0.0.1", resolve);
  });
  return { server: created.server, baseUrl: `http://127.0.0.1:${created.server.address().port}` };
}

function assertProblem(result, status, code) {
  assert(result.response.status === status && result.payload.status === status && result.payload.code === code, `Expected ${status} ${code}.`);
  for (const key of ["type", "title", "detail", "instance", "request_id"]) assert(typeof result.payload[key] === "string" && result.payload[key], `Problem response must include ${key}.`);
  assert(result.response.headers.get("content-type") === "application/problem+json; charset=utf-8", "Problem responses must use application/problem+json.");
}

function assertValidationRejected(snapshot, message) {
  let rejected = false;
  try { validateWebsitePublication(snapshot, { destinationHosts: ["www.metasignalspro.com"] }); }
  catch (error) { rejected = error instanceof PublicationValidationError || error?.name === "ZodError"; }
  assert(rejected, message);
}

function buildEvidenceFixture() {
  const snapshot = buildFixture();
  snapshot.publication.publication_id = "pub_evidence_contract_20260713";
  const methodologyId = "methodology_public_monthly_v1";
  const evidenceId = "evidence_public_backtest_01";
  const curve = {
    availability: "available",
    basis: "normalized_index",
    unit: "index_points",
    base_value: 100,
    sampling: { source_point_count: 3, returned_point_count: 3, downsampled: false, method: "none" },
    points: [
      { date: "2025-01-01", value: 100, drawdown_pct: 0 },
      { date: "2025-07-01", value: 120, drawdown_pct: 0 },
      { date: "2026-01-01", value: 108, drawdown_pct: 10 }
    ]
  };
  const monthlyPoints = Array.from({ length: 12 }, (_, index) => ({
    month: `2025-${String(index + 1).padStart(2, "0")}`,
    return_pct: index % 2 === 0 ? 1 : -1
  }));
  const elapsedDays = 365;
  const metrics = {
    total_return_pct: 8,
    annualized_return_pct: 100 * (1.08 ** (365.2425 / elapsedDays) - 1),
    max_drawdown_pct: 10,
    profit_factor: null,
    trade_count: null,
    win_rate_pct: null,
    positive_months_pct: 50,
    return_over_max_drawdown: 0.8
  };
  const evidence = {
    availability: "available",
    evidence_id: evidenceId,
    mode: "backtest",
    freshness: "snapshot",
    label: "Approved historical evaluation",
    period: { start: "2025-01-01", end: "2026-01-01" },
    as_of: "2026-01-02T01:00:00Z",
    observed_through: "2026-01-01T23:59:59Z",
    calculated_at: "2026-01-02T01:00:00Z",
    stale_after: "2027-01-01T00:00:00Z",
    delay_minutes: null,
    scope: "strategy",
    source: { provider: "tiro", label: "Approved Tiro evaluation snapshot" },
    benchmark: null,
    performance_basis: { return_basis: "net", fees: "included", costs: "included", reinvestment: "included", currency: null, leverage_note: null },
    metrics,
    metric_windows: [{ key: "full", label: "Full approved period", period: { start: "2025-01-01", end: "2026-01-01" }, metrics }],
    curve,
    monthly_returns: { availability: "available", unit: "percent", method: "monthly_net_return", points: monthlyPoints },
    methodology_id: methodologyId,
    methodology_summary: "Approved historical evaluation and canonical monthly-return method.",
    assumptions: ["The normalized curve begins at 100 and includes approved costs."],
    disclosure: "Historical evaluation is not live performance and does not predict future results."
  };
  const cardSummary = Object.fromEntries(["availability", "evidence_id", "mode", "freshness", "label", "period", "as_of", "delay_minutes", "metrics", "methodology_id", "disclosure"].map((key) => [key, structuredClone(evidence[key])]));
  snapshot.strategies[0].card.evidence = cardSummary;
  snapshot.strategies[0].card.curve = structuredClone(curve);
  snapshot.strategies[0].detail.evidence = evidence;
  snapshot.strategies[0].detail.methodology = { id: methodologyId, label: "Historical evaluation", summary: "Approved public historical-evaluation methodology." };
  snapshot.overview.strategy_summary.with_approved_evidence_count = 1;
  snapshot.overview.strategy_summary.with_monthly_returns_count = 1;
  snapshot.overview.strategy_summary.evidence_modes = [{ key: "backtest", label: "Backtest", count: 1, share_pct: 100 }];
  snapshot.overview.evidence_summary = {
    earliest_period_start: "2025-01-01",
    latest_period_end: "2026-01-01",
    latest_as_of: "2026-01-02T01:00:00Z",
    published_curve_count: 1,
    published_monthly_series_count: 1
  };
  snapshot.publication.monthly_return_methodology_id = methodologyId;
  snapshot.methodology.methodologies = [{
    id: methodologyId,
    label: "Historical evaluation",
    evidence_mode: "backtest",
    summary: "Approved historical evaluation using the canonical public monthly-return method.",
    return_basis: "net",
    fees: "included",
    costs: "included",
    reinvestment: "included",
    data_frequency: "monthly",
    curve_basis: "normalized_index",
    assumptions: ["Monthly values use the explicitly approved canonical public method."],
    limitations: ["Historical results do not predict future outcomes."],
    disclosure: "Historical evaluation is not live performance and does not predict future results.",
    effective_from: "2025-01-01"
  }];
  return snapshot;
}

function buildCorrelationFixture() {
  const snapshot = buildEvidenceFixture();
  snapshot.publication.publication_id = "pub_correlation_contract_20260713";
  const firstEvidence = snapshot.strategies[0].detail.evidence;
  const secondEvidence = structuredClone(firstEvidence);
  secondEvidence.evidence_id = "evidence_public_backtest_02";
  secondEvidence.label = "Approved second historical evaluation";
  const summaryKeys = ["availability", "evidence_id", "mode", "freshness", "label", "period", "as_of", "delay_minutes", "metrics", "methodology_id", "disclosure"];
  snapshot.strategies[1].card.evidence = Object.fromEntries(summaryKeys.map((key) => [key, structuredClone(secondEvidence[key])]));
  snapshot.strategies[1].card.curve = structuredClone(secondEvidence.curve);
  snapshot.strategies[1].detail.evidence = secondEvidence;
  snapshot.strategies[1].detail.methodology = structuredClone(snapshot.strategies[0].detail.methodology);
  snapshot.overview.strategy_summary.with_approved_evidence_count = 2;
  snapshot.overview.strategy_summary.with_monthly_returns_count = 2;
  snapshot.overview.strategy_summary.evidence_modes[0].count = 2;
  snapshot.overview.evidence_summary.published_curve_count = 2;
  snapshot.overview.evidence_summary.published_monthly_series_count = 2;
  const computedAt = snapshot.publication.data_as_of;
  const cell = {
    row_slug: "example-trend-strategy",
    column_slug: "example-reversion-strategy",
    correlation: 1,
    common_month_count: 12,
    overlap_start: "2025-01-01",
    overlap_end: "2025-12-31",
    computed_at: computedAt
  };
  snapshot.correlations.strategies = snapshot.strategies.map((entry) => ({
    slug: entry.card.slug,
    name: entry.card.name,
    family: entry.card.family,
    display_order: entry.card.display_order
  }));
  snapshot.correlations.cells = [cell];
  snapshot.correlations.data_through = "2025-12-31";
  snapshot.correlations.computed_at = computedAt;
  snapshot.correlations.summary = {
    strategy_count: 2,
    expected_pair_count: 1,
    available_pair_count: 1,
    coverage_pct: 100,
    average_correlation: 1,
    average_abs_correlation: 1,
    median_abs_correlation: 1,
    minimum_correlation: 1,
    maximum_correlation: 1
  };
  snapshot.overview.correlation_summary = {
    eligible_strategy_count: 2,
    expected_pair_count: 1,
    available_pair_count: 1,
    coverage_pct: 100,
    average_abs_correlation: 1,
    data_through: "2025-12-31"
  };
  for (let index = 0; index < snapshot.strategies.length; index += 1) {
    const entry = snapshot.strategies[index];
    const peer = snapshot.strategies[1 - index];
    entry.card.correlation_summary = { available: true, peer_count: 1, average_abs_correlation: 1, max_abs_correlation: 1, data_through: "2025-12-31" };
    entry.detail.correlation_summary = structuredClone(entry.card.correlation_summary);
    entry.detail.correlation_peers = [{
      strategy_slug: peer.card.slug,
      strategy_name: peer.card.name,
      correlation: 1,
      common_month_count: 12,
      overlap_start: "2025-01-01",
      overlap_end: "2025-12-31",
      computed_at: computedAt
    }];
  }
  return snapshot;
}

function buildFixture() {
  const now = Date.now();
  const builtAt = new Date(now - 30 * 60 * 1000).toISOString();
  const dataAsOf = new Date(now - 60 * 60 * 1000).toISOString();
  const staleAfter = new Date(now + 7 * 24 * 60 * 60 * 1000).toISOString();
  const today = dataAsOf.slice(0, 10);
  const emptyMetrics = () => ({
    total_return_pct: null,
    annualized_return_pct: null,
    max_drawdown_pct: null,
    profit_factor: null,
    trade_count: null,
    win_rate_pct: null,
    positive_months_pct: null,
    return_over_max_drawdown: null
  });
  const unavailableEvidence = () => ({
    availability: "not_published",
    evidence_id: null,
    mode: null,
    freshness: null,
    label: null,
    period: null,
    as_of: null,
    delay_minutes: null,
    metrics: emptyMetrics(),
    methodology_id: null,
    disclosure: null
  });
  const unavailableCurve = () => ({
    availability: "not_published",
    basis: "normalized_index",
    unit: "index_points",
    base_value: 100,
    sampling: { source_point_count: 0, returned_point_count: 0, downsampled: false, method: "none" },
    points: []
  });
  const family = (key, label) => ({ key, label });
  const market = { key: "foreign-exchange", label: "Foreign exchange", instruments: [] };
  const productRef = { slug: "example-expert-advisor", name: "Example Expert Advisor", category: "expert_advisor" };

  function strategyEntry(slug, name, familyValue, order, featured) {
    const base = {
      slug,
      name,
      kind: "individual_strategy",
      family: familyValue,
      markets: [market],
      horizon: { key: "intraday", label: "Intraday" },
      public_stage: { key: "used_in_product", label: "Used in product", as_of: today },
      related_products: [productRef],
      featured,
      display_order: order,
      updated_at: dataAsOf,
      correlation_summary: { available: false, peer_count: 0, average_abs_correlation: null, max_abs_correlation: null, data_through: null }
    };
    return {
      card: { ...base, evidence: unavailableEvidence(), curve: unavailableCurve() },
      detail: { ...base, evidence: null, public_notes: [], methodology: null, correlation_peers: [] }
    };
  }

  const strategies = [
    strategyEntry("example-trend-strategy", "Example trend strategy", family("trend", "Trend"), 10, true),
    strategyEntry("example-reversion-strategy", "Example reversion strategy", family("mean-reversion", "Mean reversion"), 20, false)
  ];
  const construction = {
    kind: "multi_strategy",
    label: "Multi-strategy",
    total_strategy_count: 2,
    public_strategy_count: 2,
    public_strategies: strategies.map((entry) => ({ slug: entry.card.slug, name: entry.card.name, family: entry.card.family })),
    family_distribution: [
      { key: "trend", label: "Trend", count: 1, share_pct: 50 },
      { key: "mean-reversion", label: "Mean reversion", count: 1, share_pct: 50 }
    ],
    market_distribution: [{ key: "foreign-exchange", label: "Foreign exchange", count: 2, share_pct: 100 }]
  };
  const productBase = {
    slug: "example-expert-advisor",
    name: "Example Expert Advisor",
    category: "expert_advisor",
    category_label: "Expert Advisor",
    provider: { key: "metasignals_pro", label: "MetaSignals Pro" },
    public_summary: "Fictional approved product summary used only by the isolated website API contract test.",
    markets: [market],
    availability: { key: "coming_soon", label: "Coming soon", as_of: today },
    destination: { href: "https://www.metasignalspro.com/example-product", label: "View on MetaSignals Pro", provider: "metasignals_pro", external: true },
    media: null,
    construction,
    featured: true,
    display_order: 10,
    updated_at: dataAsOf
  };

  return {
    publication: {
      publication_id: "pub_contract_test_20260712",
      contract_version: "1.0",
      state: "draft",
      built_at: builtAt,
      approved_at: null,
      published_at: null,
      data_as_of: dataAsOf,
      stale_after: staleAfter,
      content_sha256: null,
      approved_by: null,
      status_before_stale: "current",
      monthly_return_methodology_id: null
    },
    overview: {
      strategy_summary: {
        published_count: 2,
        used_in_product_count: 2,
        with_approved_evidence_count: 0,
        with_monthly_returns_count: 0,
        stages: [{ key: "used_in_product", label: "Used in product", count: 2, share_pct: 100 }],
        families: [
          { key: "trend", label: "Trend", count: 1, share_pct: 50 },
          { key: "mean-reversion", label: "Mean reversion", count: 1, share_pct: 50 }
        ],
        markets: [{ key: "foreign-exchange", label: "Foreign exchange", count: 2, share_pct: 100 }],
        horizons: [{ key: "intraday", label: "Intraday", count: 2, share_pct: 100 }],
        evidence_modes: []
      },
      product_summary: {
        published_count: 1,
        categories: [{ key: "expert_advisor", label: "Expert Advisor", count: 1, share_pct: 100 }],
        providers: [{ key: "metasignals_pro", label: "MetaSignals Pro", count: 1, share_pct: 100 }],
        construction_kinds: [{ key: "multi_strategy", label: "Multi-strategy", count: 1, share_pct: 100 }],
        markets: [{ key: "foreign-exchange", label: "Foreign exchange", count: 1, share_pct: 100 }],
        with_track_record_count: 0
      },
      correlation_summary: { eligible_strategy_count: 0, expected_pair_count: 0, available_pair_count: 0, coverage_pct: 0, average_abs_correlation: null, data_through: null },
      evidence_summary: { earliest_period_start: null, latest_period_end: null, latest_as_of: null, published_curve_count: 0, published_monthly_series_count: 0 },
      research_footprint: [],
      featured: { strategy_slugs: ["example-trend-strategy"], product_slugs: ["example-expert-advisor"] }
    },
    strategies,
    products: [{
      card: { ...productBase, evidence: unavailableEvidence(), curve: unavailableCurve() },
      detail: { ...productBase, evidence: [], primary_evidence_id: null, public_notes: [], correlation: null }
    }],
    correlations: {
      matrix_id: "matrix_contract_test_01",
      method: "pearson_monthly_return",
      basis: "aligned_monthly_returns",
      series_policy: "approved_review_snapshot",
      minimum_common_months: 12,
      data_through: today,
      computed_at: dataAsOf,
      strategies: [],
      cells: [],
      summary: { strategy_count: 0, expected_pair_count: 0, available_pair_count: 0, coverage_pct: 0, average_correlation: null, average_abs_correlation: null, median_abs_correlation: null, minimum_correlation: null, maximum_correlation: null },
      disclosure: "No public correlation cells are published in this fictional contract fixture."
    },
    methodology: {
      metric_definitions: [],
      evidence_mode_definitions: [],
      correlation_definition: {
        method: "pearson_monthly_return",
        label: "Monthly-return correlation",
        definition: "Pearson correlation over aligned approved calendar-month return observations.",
        minimum_common_months: 12,
        interpretation: "Values describe similarity within the approved observation period.",
        limitation: "Observed correlation can change and does not guarantee future diversification."
      },
      methodologies: []
    }
  };
}

async function fetchJson(url, options) {
  const response = await fetch(url, options);
  return { response, payload: JSON.parse(await response.text()) };
}

function fileList(rootPath) {
  return readdirSync(rootPath, { recursive: true, withFileTypes: true }).filter((entry) => entry.isFile()).map((entry) => join(entry.parentPath || entry.path, entry.name)).sort();
}

function containsForbiddenKey(value) {
  const pattern = /run_id|condition_id|variant_id|artifact_id|human_notes|logic_summary|rule_summary|mq5|source_uri|token|password/i;
  if (Array.isArray(value)) return value.some(containsForbiddenKey);
  if (!value || typeof value !== "object") return false;
  return Object.entries(value).some(([key, child]) => pattern.test(key) || containsForbiddenKey(child));
}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}
