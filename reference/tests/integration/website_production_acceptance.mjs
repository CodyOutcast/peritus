const baseUrl = String(process.env.TIRO_WEBSITE_ACCEPTANCE_ORIGIN || "http://127.0.0.1:18889").replace(/\/$/, "");
const basePath = "/api/website/v2";
let requestNumber = 0;

const overview = await getJson(`${basePath}/overview`);
const publicationId = overview.body.meta.publication_id;
assertSuccess(overview, publicationId);

const strategies = await collectPages("strategies", publicationId);
const products = await collectPages("products", publicationId);
const methodology = await getJson(`${basePath}/methodology`);
const correlations = await getJson(`${basePath}/strategy-correlations`);
for (const response of [methodology, correlations]) assertSuccess(response, publicationId);

const strategyDetails = [];
for (const item of strategies.items) {
  const response = await getJson(`${basePath}/strategies/${encodeURIComponent(item.slug)}`);
  assertSuccess(response, publicationId);
  assert(response.body.data.slug === item.slug && response.body.data.name === item.name, `Strategy detail mismatch for ${item.slug}.`);
  strategyDetails.push(response.body.data);
}

const productDetails = [];
for (const item of products.items) {
  const response = await getJson(`${basePath}/products/${encodeURIComponent(item.slug)}`);
  assertSuccess(response, publicationId);
  assert(response.body.data.slug === item.slug && response.body.data.name === item.name, `Product detail mismatch for ${item.slug}.`);
  productDetails.push(response.body.data);
}

assert(strategies.items.length === overview.body.data.strategy_summary.published_count, "Overview and complete strategy pagination counts differ.");
assert(products.items.length === overview.body.data.product_summary.published_count, "Overview and complete product pagination counts differ.");
assert(new Set(strategies.items.map((item) => item.slug)).size === strategies.items.length, "Strategy pagination contains duplicate slugs.");
assert(new Set(products.items.map((item) => item.slug)).size === products.items.length, "Product pagination contains duplicate slugs.");

const strategySlugs = new Set(strategies.items.map((item) => item.slug));
const productSlugs = new Set(products.items.map((item) => item.slug));
for (const item of strategies.items) {
  assert(/^s-[a-hj-np-z2-9]{7}$/.test(item.slug), `Non-opaque strategy slug ${item.slug}.`);
  assert(/^[A-HJ-NP-Z2-9]{7}_[A-Z0-9]+_[A-Z0-9]+$/.test(item.name), `Non-opaque strategy name ${item.name}.`);
  for (const product of item.related_products || []) assert(productSlugs.has(product.slug), `Strategy ${item.slug} references unknown product ${product.slug}.`);
}
for (const item of products.items) {
  for (const strategy of item.construction?.public_strategies || []) assert(strategySlugs.has(strategy.slug), `Product ${item.slug} references unknown strategy ${strategy.slug}.`);
}
for (const slug of overview.body.data.featured.strategy_slugs) assert(strategySlugs.has(slug), `Unknown featured strategy ${slug}.`);
for (const slug of overview.body.data.featured.product_slugs) assert(productSlugs.has(slug), `Unknown featured product ${slug}.`);

const distribution = overview.body.data.strategy_summary.sharpe_ratio_distribution;
assert(distribution.total_strategy_count === strategies.items.length, "Sharpe total does not reconcile with catalog size.");
assert(distribution.computed_strategy_count + distribution.unavailable_strategy_count === distribution.total_strategy_count, "Sharpe computed and unavailable counts do not reconcile.");
assert(distribution.buckets.reduce((sum, item) => sum + item.count, 0) === distribution.computed_strategy_count, "Sharpe bucket counts do not reconcile.");
const histogram = distribution.continuous_histogram;
assert(histogram.scale.min === -1 && histogram.scale.max === 3 && histogram.bins.length === 8, "Sharpe histogram scale is invalid.");
assert(histogram.bins.reduce((sum, item) => sum + item.count, 0) + histogram.underflow.count + histogram.overflow.count === distribution.computed_strategy_count, "Sharpe histogram counts do not reconcile.");

assert(methodology.body.data.methodologies.some((item) => item.id === "methodology_public_monthly_snapshot_v4"), "The v4 public monthly methodology is absent.");
assert(correlations.body.data.summary.expected_pair_count === correlations.body.data.strategies.length * (correlations.body.data.strategies.length - 1) / 2, "Correlation expected-pair count is invalid.");
assert(correlations.body.data.summary.available_pair_count === correlations.body.data.cells.length, "Correlation available-pair count is invalid.");

const publicBodies = JSON.stringify({ overview: overview.body.data, strategies: strategies.items, strategyDetails, products: products.items, productDetails, methodology: methodology.body.data, correlations: correlations.body.data });
assert(!/robust_factor/i.test(publicBodies), "A v2 success body exposes Robust Factor.");
assert(!/\btiro\b/i.test(publicBodies), "A v2 success body exposes retired Tiro branding.");
assert(!/(?:run_id|variant_id|condition_id|artifact_id|component_id|logic_summary|rule_summary|human_notes|mq5|source_uri)/i.test(publicBodies), "A v2 success body exposes a forbidden implementation key.");

const etag = overview.response.headers.get("etag");
assert(/^"[A-Za-z0-9_-]+"$/.test(etag || ""), "Overview ETag is not a strong quoted validator.");
assert(overview.response.headers.get("cache-control") === "public, max-age=60, s-maxage=43200, stale-while-revalidate=86400", "Cache-Control does not match the contract.");
assert(overview.response.headers.get("last-modified"), "Last-Modified is missing.");
assert(overview.response.headers.get("vary") === "Accept-Encoding", "Vary must be Accept-Encoding for a server-side request without Origin.");
assert(overview.response.headers.get("x-request-id") === overview.body.meta.request_id, "Header and envelope request IDs differ.");
const notModified = await fetch(`${baseUrl}${basePath}/overview`, { headers: acceptanceHeaders({ "If-None-Match": etag }) });
assert(notModified.status === 304 && await notModified.text() === "", "Matching If-None-Match did not return a bodyless 304.");
for (const header of ["etag", "cache-control", "last-modified", "x-request-id"]) assert(notModified.headers.get(header), `304 is missing ${header}.`);

const legacy = await getJson("/api/website/v1/overview");
assertProblem(legacy, 404, "not_found");
const invalid = await getJson(`${basePath}/overview?unknown=true`);
assertProblem(invalid, 400, "invalid_request");
const missing = await getJson(`${basePath}/strategies/s-2222222`);
assertProblem(missing, 404, "not_found");

console.log(JSON.stringify({
  ok: true,
  origin: baseUrl,
  publication_id: publicationId,
  published_at: overview.body.meta.published_at,
  contract_version: overview.body.meta.contract_version,
  strategies: strategies.items.length,
  strategy_pages: strategies.pages,
  strategy_details_verified: strategyDetails.length,
  products: products.items.length,
  product_pages: products.pages,
  product_details_verified: productDetails.length,
  sharpe_computed: distribution.computed_strategy_count,
  sharpe_unavailable: distribution.unavailable_strategy_count,
  correlation_population_returned: correlations.body.data.strategies.length,
  correlation_cells_returned: correlations.body.data.cells.length,
  forbidden_public_matches: 0,
  v1_retired: true,
  conditional_304_verified: true,
  cache_contract_verified: true
}, null, 2));

async function collectPages(resource, expectedPublicationId) {
  const items = [];
  let cursor = null;
  let pages = 0;
  let declaredTotal = null;
  do {
    const query = new URLSearchParams({ limit: "50" });
    if (cursor) query.set("cursor", cursor);
    const result = await getJson(`${basePath}/${resource}?${query}`);
    assertSuccess(result, expectedPublicationId);
    pages += 1;
    declaredTotal ??= result.body.data.page.total_count;
    assert(result.body.data.page.total_count === declaredTotal, `${resource} total changed during pagination.`);
    items.push(...result.body.data.items);
    cursor = result.body.data.page.next_cursor;
  } while (cursor);
  assert(items.length === declaredTotal, `${resource} pagination returned ${items.length} of ${declaredTotal}.`);
  return { items, pages };
}

async function getJson(path) {
  const response = await fetch(`${baseUrl}${path}`, { headers: acceptanceHeaders() });
  return { response, body: JSON.parse(await response.text()) };
}

function acceptanceHeaders(extra = {}) {
  // Production trusts the reverse proxy for client IPs. Rotate reserved TEST-NET
  // addresses in this direct-origin verifier so an exhaustive catalog audit does
  // not weaken or trip the real per-client burst controls.
  const clientBatch = Math.floor(requestNumber++ / 20) + 1;
  return { "X-Forwarded-For": `198.51.100.${clientBatch}`, ...extra };
}

function assertSuccess(result, expectedPublicationId) {
  assert(result.response.status === 200, `Expected 200, received ${result.response.status}.`);
  assert(result.body.meta.contract_version === "2.0", "Response contract version is not 2.0.");
  assert(result.body.meta.publication_id === expectedPublicationId, "Response publication ID is inconsistent.");
}

function assertProblem(result, status, code) {
  assert(result.response.status === status && result.body.status === status && result.body.code === code, `Expected ${status} ${code}.`);
  assert(result.response.headers.get("content-type") === "application/problem+json; charset=utf-8", "Problem content type is invalid.");
}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}
