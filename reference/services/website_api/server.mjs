import { createHash, randomBytes } from "node:crypto";
import { createServer } from "node:http";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createPublicationStore, SnapshotUnavailableError } from "./publication_store.mjs";
import { LEGACY_PUBLIC_BASE_PATH, PUBLIC_BASE_PATH } from "./publication_schema.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || join(__dirname, "..", ".."));
const defaultPublicationRoot = resolve(process.env.TIRO_WEBSITE_PUBLICATION_ROOT || join(workspaceRoot, "website_publications"));
const publicWebsiteOrigin = "https://metamind.metasignalspro.com";
const defaultAllowedOrigins = [
  publicWebsiteOrigin,
  "https://metasignalspro.com",
  "https://www.metasignalspro.com"
];
const stageValues = ["validated", "used_in_product", "monitored", "archived"];
const productCategories = ["expert_advisor", "darwinex_portfolio"];
const productProviders = ["metasignals_pro", "darwinex"];
const availabilityValues = ["available", "monitoring", "closed", "coming_soon"];
const constructionValues = ["single_strategy", "multi_strategy", "portfolio_system"];

export function createWebsiteApiServer(options = {}) {
  const config = {
    bindHost: options.bindHost || process.env.TIRO_WEBSITE_BIND || "127.0.0.1",
    port: Number(options.port ?? process.env.TIRO_WEBSITE_PORT ?? 18889),
    publicationRoot: resolve(options.publicationRoot || defaultPublicationRoot),
    destinationHosts: options.destinationHosts || csvEnv("TIRO_WEBSITE_DESTINATION_HOSTS"),
    mediaHosts: options.mediaHosts || csvEnv("TIRO_WEBSITE_MEDIA_HOSTS"),
    allowedOrigins: new Set(options.allowedOrigins || csvEnv("TIRO_WEBSITE_ALLOWED_ORIGINS", defaultAllowedOrigins)),
    maxResponseBytes: Number(options.maxResponseBytes ?? process.env.TIRO_WEBSITE_MAX_RESPONSE_BYTES ?? 2 * 1024 * 1024),
    trustProxy: options.trustProxy ?? process.env.TIRO_WEBSITE_TRUST_PROXY === "true",
    now: options.now || Date.now
  };
  const store = createPublicationStore({
    root: config.publicationRoot,
    destinationHosts: config.destinationHosts,
    mediaHosts: config.mediaHosts
  });
  const rateLimiter = createRateLimiter(options.rateLimits);

  const server = createServer(async (req, res) => {
    const requestId = `req_${randomBytes(12).toString("base64url")}`;
    applyCors(req, res, config.allowedOrigins);
    try {
      const url = new URL(req.url || "/", `http://${req.headers.host || "127.0.0.1"}`);
      const basePath = requestBasePath(url.pathname);
      if (!basePath) throw problem(404, "not_found", "Not found", "The requested public resource was not found.");
      if (req.method === "OPTIONS") return handleOptions(req, res, url, requestId, config.allowedOrigins, basePath);
      validateRequestShape(url, basePath);
      if (req.method !== "GET") throw problem(405, "invalid_request", "Method not allowed", "Website API endpoints accept GET requests only.");
      const retryAfter = rateLimiter.check(clientAddress(req, config.trustProxy));
      if (retryAfter !== null) {
        res.setHeader("Retry-After", String(retryAfter));
        throw problem(429, "rate_limited", "Rate limit exceeded", "Too many requests. Try again shortly.", { retry_after_seconds: retryAfter });
      }
      const snapshot = store.loadActive();
      if (basePath !== snapshotBasePath(snapshot)) throw problem(404, "not_found", "Not found", "The requested public resource was not found.");
      const data = routeRequest(snapshot, url, basePath);
      sendSuccess(req, res, snapshot, url, data, requestId, config.maxResponseBytes, config.now);
    } catch (error) {
      if (res.writableEnded) return;
      if (error instanceof SnapshotUnavailableError) {
        return sendProblem(res, req.url || "/", requestId, problem(503, "snapshot_unavailable", "Projection unavailable", "No valid public runtime projection is available.", { retry_after_seconds: 300 }));
      }
      if (error instanceof PublicApiProblem) return sendProblem(res, req.url || "/", requestId, error);
      sendProblem(res, req.url || "/", requestId, problem(500, "internal_error", "Internal error", "The public API could not complete the request."));
    }
  });

  return { server, config, store };
}

function validateRequestShape(url, basePath) {
  const path = url.pathname;
  if (path === `${basePath}/overview` || path === `${basePath}/methodology`) {
    rejectUnknownParams(url, []);
    return;
  }
  if (path === `${basePath}/strategies`) {
    rejectUnknownParams(url, ["family", "market", "stage", "product", "featured", "sort", "limit", "cursor"]);
    repeated(url, "family", 10);
    repeated(url, "market", 10);
    repeated(url, "stage", 10, stageValues);
    single(url, "product");
    optionalBoolean(url, "featured");
    optionalEnum(url, "sort", ["display_order", "name", "updated_at"], "display_order");
    parseLimit(url);
    validateCursorSyntax(url);
    return;
  }
  if (path.startsWith(`${basePath}/strategies/`)) {
    rejectUnknownParams(url, []);
    detailSlug(path, `${basePath}/strategies/`);
    return;
  }
  if (path === `${basePath}/strategy-correlations`) {
    rejectUnknownParams(url, ["strategy", "product"]);
    const requested = repeated(url, "strategy", 25);
    const product = single(url, "product");
    if (requested.length && requested.length < 2) throw problem(400, "invalid_filter", "Invalid filter", "strategy must be supplied at least twice.");
    if (requested.length && product) throw problem(400, "invalid_filter", "Invalid filter", "strategy and product are mutually exclusive.");
    return;
  }
  if (path === `${basePath}/products`) {
    rejectUnknownParams(url, ["category", "provider", "availability", "construction", "market", "featured", "sort", "limit", "cursor"]);
    repeated(url, "category", 10, productCategories);
    repeated(url, "provider", 10, productProviders);
    repeated(url, "availability", 10, availabilityValues);
    repeated(url, "construction", 10, constructionValues);
    repeated(url, "market", 10);
    optionalBoolean(url, "featured");
    optionalEnum(url, "sort", ["display_order", "name", "updated_at"], "display_order");
    parseLimit(url);
    validateCursorSyntax(url);
    return;
  }
  if (path.startsWith(`${basePath}/products/`)) {
    rejectUnknownParams(url, []);
    detailSlug(path, `${basePath}/products/`);
    return;
  }
  throw problem(404, "not_found", "Not found", "The requested public resource was not found.");
}

function routeRequest(snapshot, url, basePath) {
  const path = url.pathname;
  if (path === `${basePath}/overview`) {
    rejectUnknownParams(url, []);
    return snapshot.overview;
  }
  if (path === `${basePath}/strategies`) return listStrategies(snapshot, url);
  if (path.startsWith(`${basePath}/strategies/`)) {
    rejectUnknownParams(url, []);
    const slugValue = detailSlug(path, `${basePath}/strategies/`);
    const item = snapshot.strategies.find((entry) => entry.detail.slug === slugValue);
    if (!item) throw problem(404, "not_found", "Not found", "The requested public strategy was not found.");
    return item.detail;
  }
  if (path === `${basePath}/strategy-correlations`) return strategyCorrelations(snapshot, url);
  if (path === `${basePath}/products`) return listProducts(snapshot, url);
  if (path.startsWith(`${basePath}/products/`)) {
    rejectUnknownParams(url, []);
    const slugValue = detailSlug(path, `${basePath}/products/`);
    const item = snapshot.products.find((entry) => entry.detail.slug === slugValue);
    if (!item) throw problem(404, "not_found", "Not found", "The requested public product was not found.");
    return item.detail;
  }
  if (path === `${basePath}/methodology`) {
    rejectUnknownParams(url, []);
    return snapshot.methodology;
  }
  throw problem(404, "not_found", "Not found", "The requested public resource was not found.");
}

function listStrategies(snapshot, url) {
  const accepted = ["family", "market", "stage", "product", "featured", "sort", "limit", "cursor"];
  rejectUnknownParams(url, accepted);
  const families = repeated(url, "family", 10);
  const markets = repeated(url, "market", 10);
  const stages = repeated(url, "stage", 10, stageValues);
  const product = single(url, "product");
  const featured = optionalBoolean(url, "featured");
  const sort = optionalEnum(url, "sort", ["display_order", "name", "updated_at"], "display_order");
  const limit = parseLimit(url);
  const productRecord = product ? snapshot.products.find((entry) => entry.card.slug === product) : null;
  validateKnownValues(families, snapshot.overview.strategy_summary.families, "family");
  validateKnownValues(markets, snapshot.overview.strategy_summary.markets, "market");
  if (product && !productRecord) throw problem(400, "invalid_filter", "Invalid filter", "product must identify a published product.");
  const productStrategies = productRecord ? new Set(productRecord.card.construction.public_strategies.map((item) => item.slug)) : null;

  let items = snapshot.strategies.map((entry) => entry.card).filter((item) => {
    return (!families.length || families.includes(item.family.key))
      && (!markets.length || item.markets.some((market) => markets.includes(market.key)))
      && (!stages.length || stages.includes(item.public_stage.key))
      && (!productStrategies || productStrategies.has(item.slug))
      && (featured === null || item.featured === featured);
  });
  items = sortRecords(items, sort);
  const filterKey = stableFilterKey({ families, markets, stages, product, featured, sort });
  const pageResult = paginate(items, url, limit, snapshot.publication.publication_id, filterKey);
  return {
    applied_filters: { families, markets, stages, product, featured, sort },
    available_filters: {
      families: snapshot.overview.strategy_summary.families,
      markets: snapshot.overview.strategy_summary.markets,
      stages: snapshot.overview.strategy_summary.stages
    },
    items: pageResult.items,
    page: pageResult.page
  };
}

function listProducts(snapshot, url) {
  const accepted = ["category", "provider", "availability", "construction", "market", "featured", "sort", "limit", "cursor"];
  rejectUnknownParams(url, accepted);
  const categories = repeated(url, "category", 10, productCategories);
  const providers = repeated(url, "provider", 10, productProviders);
  const availability = repeated(url, "availability", 10, availabilityValues);
  const construction = repeated(url, "construction", 10, constructionValues);
  const markets = repeated(url, "market", 10);
  const featured = optionalBoolean(url, "featured");
  const sort = optionalEnum(url, "sort", ["display_order", "name", "updated_at"], "display_order");
  const limit = parseLimit(url);
  validateKnownValues(markets, snapshot.overview.product_summary.markets, "market");

  let items = snapshot.products.map((entry) => entry.card).filter((item) => {
    return (!categories.length || categories.includes(item.category))
      && (!providers.length || providers.includes(item.provider.key))
      && (!availability.length || availability.includes(item.availability.key))
      && (!construction.length || construction.includes(item.construction.kind))
      && (!markets.length || item.markets.some((market) => markets.includes(market.key)))
      && (featured === null || item.featured === featured);
  });
  items = sortRecords(items, sort);
  const filterKey = stableFilterKey({ categories, providers, availability, construction, markets, featured, sort });
  const pageResult = paginate(items, url, limit, snapshot.publication.publication_id, filterKey);
  return {
    applied_filters: { categories, providers, availability, construction, markets, featured, sort },
    groups: [
      { key: "expert_advisor", label: "Expert Advisors", count: snapshot.products.filter((entry) => entry.card.category === "expert_advisor").length },
      { key: "darwinex_portfolio", label: "Darwinex portfolios", count: snapshot.products.filter((entry) => entry.card.category === "darwinex_portfolio").length }
    ],
    items: pageResult.items,
    page: pageResult.page
  };
}

function strategyCorrelations(snapshot, url) {
  rejectUnknownParams(url, ["strategy", "product"]);
  const requested = repeated(url, "strategy", 25);
  const product = single(url, "product");
  if (requested.length && requested.length < 2) throw problem(400, "invalid_filter", "Invalid filter", "strategy must be supplied at least twice.");
  if (requested.length && product) throw problem(400, "invalid_filter", "Invalid filter", "strategy and product are mutually exclusive.");

  let selected = null;
  let selectionKind = "catalog";
  if (requested.length) {
    selected = new Set(requested);
    selectionKind = "requested";
    if (selected.size < 2) throw problem(400, "invalid_filter", "Invalid filter", "strategy must identify at least two distinct public strategies.");
  }
  if (product) {
    const record = snapshot.products.find((entry) => entry.card.slug === product);
    if (!record) throw problem(400, "invalid_filter", "Invalid filter", "product must identify a published product.");
    selected = new Set(record.card.construction.public_strategies.map((item) => item.slug));
    selectionKind = "product";
  }
  if (selectionKind === "requested") {
    const available = new Set(snapshot.correlations.strategies.map((item) => item.slug));
    for (const value of selected) if (!available.has(value)) throw problem(400, "invalid_filter", "Invalid filter", `strategy ${value} is not eligible for the public matrix.`);
  }

  const eligibleStrategies = selected
    ? snapshot.correlations.strategies.filter((item) => selected.has(item.slug))
    : snapshot.correlations.strategies;
  const totalEligibleCount = eligibleStrategies.length;
  const strategies = eligibleStrategies.slice(0, 25);
  const slugs = new Set(strategies.map((item) => item.slug));
  const cells = snapshot.correlations.cells.filter((cell) => slugs.has(cell.row_slug) && slugs.has(cell.column_slug));
  const truncated = totalEligibleCount > strategies.length;
  return {
    ...snapshot.correlations,
    strategies,
    cells,
    summary: summarizeCorrelations(strategies.length, cells),
    disclosure: truncated
      ? `This matrix shows the deterministic first 25 of ${totalEligibleCount} correlation-eligible public strategies. Correlation does not predict future relationships.`
      : snapshot.correlations.disclosure
  };
}

function summarizeCorrelations(strategyCount, cells) {
  const values = cells.map((item) => item.correlation);
  const absolute = values.map(Math.abs).sort((a, b) => a - b);
  const expected = strategyCount * (strategyCount - 1) / 2;
  return {
    strategy_count: strategyCount,
    expected_pair_count: expected,
    available_pair_count: cells.length,
    coverage_pct: expected ? round((cells.length / expected) * 100, 1) : 0,
    average_correlation: values.length ? round(average(values), 4) : null,
    average_abs_correlation: absolute.length ? round(average(absolute), 4) : null,
    median_abs_correlation: absolute.length ? round(median(absolute), 4) : null,
    minimum_correlation: values.length ? Math.min(...values) : null,
    maximum_correlation: values.length ? Math.max(...values) : null
  };
}

function paginate(items, url, limit, publicationId, filterKey) {
  const cursorValue = single(url, "cursor");
  let offset = 0;
  if (cursorValue) {
    const decoded = decodeCursor(cursorValue);
    if (decoded?.publication_id !== publicationId) throw problem(409, "publication_changed", "Publication changed", "The cursor belongs to a different publication.");
    if (decoded?.filter_key !== filterKey || !Number.isInteger(decoded?.offset) || decoded.offset < 0) {
      throw problem(409, "publication_changed", "Publication changed", "The cursor does not belong to this filter and sort set.");
    }
    offset = decoded.offset;
  }
  const pageItems = items.slice(offset, offset + limit);
  const nextOffset = offset + pageItems.length;
  const hasMore = nextOffset < items.length;
  const nextCursor = hasMore ? Buffer.from(JSON.stringify({ publication_id: publicationId, filter_key: filterKey, offset: nextOffset })).toString("base64url") : null;
  return {
    items: pageItems,
    page: { limit, returned_count: pageItems.length, total_count: items.length, has_more: hasMore, next_cursor: nextCursor }
  };
}

function sendSuccess(req, res, snapshot, url, data, requestId, maxResponseBytes, now) {
  const publishedAt = snapshot.publication.published_at;
  const status = now() >= Date.parse(snapshot.publication.stale_after) ? "stale" : snapshot.publication.status_before_stale;
  const payload = {
    meta: {
      contract_version: snapshot.publication.contract_version,
      publication_id: snapshot.publication.publication_id,
      published_at: publishedAt,
      data_as_of: snapshot.publication.data_as_of,
      stale_after: snapshot.publication.stale_after,
      status,
      request_id: requestId
    },
    data
  };
  const body = JSON.stringify(payload);
  if (Buffer.byteLength(body) > maxResponseBytes) throw problem(500, "internal_error", "Internal error", "The public response exceeds its configured size limit.");
  const stableBody = JSON.stringify({ ...payload, meta: { ...payload.meta, request_id: "req_stable" } });
  const etag = `"${createHash("sha256").update(`${snapshot.publication.publication_id}\n${url.pathname}\n${normalizedQuery(url)}\n${stableBody}`).digest("base64url")}"`;
  const headers = {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "public, max-age=60, s-maxage=43200, stale-while-revalidate=86400",
    "Last-Modified": new Date(publishedAt).toUTCString(),
    "ETag": etag,
    "Vary": req.headers.origin ? "Origin, Accept-Encoding" : "Accept-Encoding",
    "X-Request-Id": requestId,
    "X-Content-Type-Options": "nosniff"
  };
  if (etagMatches(req.headers["if-none-match"], etag)) {
    res.writeHead(304, headers);
    return res.end();
  }
  res.writeHead(200, { ...headers, "Content-Length": Buffer.byteLength(body) });
  res.end(body);
}

function sendProblem(res, rawPath, requestId, error) {
  const instance = safeInstance(rawPath);
  const payload = {
    type: `${publicWebsiteOrigin}/problems/${error.code.replaceAll("_", "-")}`,
    title: error.title,
    status: error.status,
    code: error.code,
    detail: error.detail,
    instance,
    request_id: requestId,
    ...error.extensions
  };
  const body = JSON.stringify(payload);
  res.writeHead(error.status, {
    "Content-Type": "application/problem+json; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Request-Id": requestId,
    "X-Content-Type-Options": "nosniff",
    "Content-Length": Buffer.byteLength(body)
  });
  res.end(body);
}

function rejectUnknownParams(url, accepted) {
  const allowed = new Set(accepted);
  for (const key of url.searchParams.keys()) {
    if (!allowed.has(key)) throw problem(400, "invalid_request", "Invalid request", `Unknown query parameter: ${key}.`);
  }
}

function repeated(url, key, maximum, values = null) {
  const result = url.searchParams.getAll(key);
  if (result.some((item) => !item) || result.length > maximum) throw problem(400, "invalid_filter", "Invalid filter", `${key} accepts between 1 and ${maximum} non-empty values.`);
  if (new Set(result).size !== result.length) throw problem(400, "invalid_filter", "Invalid filter", `${key} values must be unique.`);
  if (values && result.some((item) => !values.includes(item))) throw problem(400, "invalid_filter", "Invalid filter", `${key} contains an unsupported value.`);
  return [...result].sort((left, right) => left.localeCompare(right));
}

function single(url, key) {
  const values = url.searchParams.getAll(key);
  if (values.length > 1 || (values.length === 1 && !values[0])) throw problem(400, "invalid_filter", "Invalid filter", `${key} accepts one non-empty value.`);
  return values[0] || null;
}

function optionalBoolean(url, key) {
  const value = single(url, key);
  if (value === null) return null;
  if (value !== "true" && value !== "false") throw problem(400, "invalid_filter", "Invalid filter", `${key} must be true or false.`);
  return value === "true";
}

function optionalEnum(url, key, values, fallback) {
  const value = single(url, key);
  if (value === null) return fallback;
  if (!values.includes(value)) throw problem(400, "invalid_filter", "Invalid filter", `${key} contains an unsupported value.`);
  return value;
}

function parseLimit(url) {
  const value = single(url, "limit");
  if (value === null) return 20;
  if (!/^\d+$/.test(value) || Number(value) < 1 || Number(value) > 50) throw problem(400, "invalid_request", "Invalid request", "limit must be an integer from 1 to 50.");
  return Number(value);
}

function validateKnownValues(values, available, key) {
  const known = new Set(available.map((item) => item.key));
  const unknown = values.find((value) => !known.has(value));
  if (unknown) throw problem(400, "invalid_filter", "Invalid filter", `${key} contains an unsupported value.`);
}

function sortRecords(items, sort) {
  return [...items].sort((left, right) => {
    let comparison;
    if (sort === "name") comparison = left.name.localeCompare(right.name, "en", { sensitivity: "base" });
    else if (sort === "updated_at") comparison = right.updated_at.localeCompare(left.updated_at);
    else comparison = left.display_order - right.display_order;
    return comparison || left.slug.localeCompare(right.slug);
  });
}

function detailSlug(path, prefix) {
  const raw = path.slice(prefix.length);
  let decoded;
  try { decoded = decodeURIComponent(raw); } catch { decoded = ""; }
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(decoded) || decoded.length < 3 || decoded.length > 80) {
    throw problem(404, "not_found", "Not found", "The requested public resource was not found.");
  }
  return decoded;
}

function stableFilterKey(value) {
  return createHash("sha256").update(JSON.stringify(value)).digest("base64url").slice(0, 24);
}

function normalizedQuery(url) {
  return [...url.searchParams.entries()].sort(([aKey, aValue], [bKey, bValue]) => aKey.localeCompare(bKey) || aValue.localeCompare(bValue)).map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(value)}`).join("&");
}

function createRateLimiter(override = {}) {
  const minuteLimit = Number(override.minute ?? 120);
  const burstLimit = Number(override.burst ?? 30);
  const clients = new Map();
  return {
    check(client) {
      const now = Date.now();
      const record = clients.get(client) || { minute: [], burst: [] };
      record.minute = record.minute.filter((time) => now - time < 60_000);
      record.burst = record.burst.filter((time) => now - time < 10_000);
      const minuteExceeded = record.minute.length >= minuteLimit;
      const burstExceeded = record.burst.length >= burstLimit;
      if (minuteExceeded || burstExceeded) {
        clients.set(client, record);
        const releaseTimes = [];
        if (minuteExceeded) releaseTimes.push(record.minute[0] + 60_000);
        if (burstExceeded) releaseTimes.push(record.burst[0] + 10_000);
        return Math.max(1, Math.ceil((Math.max(...releaseTimes) - now) / 1000));
      }
      record.minute.push(now);
      record.burst.push(now);
      clients.set(client, record);
      if (clients.size > 10_000) for (const [key, value] of clients) if (!value.minute.some((time) => now - time < 60_000)) clients.delete(key);
      return null;
    }
  };
}

function applyCors(req, res, allowedOrigins) {
  const origin = String(req.headers.origin || "");
  if (allowedOrigins.has(origin)) {
    res.setHeader("Access-Control-Allow-Origin", origin);
    res.setHeader("Vary", "Origin, Accept-Encoding");
  }
}

function handleOptions(req, res, url, requestId, allowedOrigins, basePath) {
  const origin = String(req.headers.origin || "");
  if ((url.pathname !== basePath && !url.pathname.startsWith(`${basePath}/`)) || !allowedOrigins.has(origin)) return sendProblem(res, url.pathname, requestId, problem(404, "not_found", "Not found", "The requested public resource was not found."));
  res.writeHead(204, {
    "Access-Control-Allow-Methods": "GET, OPTIONS",
    "Access-Control-Allow-Headers": "If-None-Match",
    "Access-Control-Max-Age": "86400",
    "X-Request-Id": requestId
  });
  res.end();
}

function validateCursorSyntax(url) {
  const cursorValue = single(url, "cursor");
  if (cursorValue) decodeCursor(cursorValue);
}

function decodeCursor(value) {
  let decoded;
  try {
    const raw = Buffer.from(value, "base64url").toString("utf8");
    if (!raw || Buffer.from(raw, "utf8").toString("base64url") !== value.replace(/=+$/, "")) throw new Error("Non-canonical cursor.");
    decoded = JSON.parse(raw);
  } catch {
    throw problem(400, "invalid_cursor", "Invalid cursor", "The cursor is malformed.");
  }
  if (!decoded || typeof decoded !== "object" || Array.isArray(decoded)) throw problem(400, "invalid_cursor", "Invalid cursor", "The cursor is malformed.");
  return decoded;
}

function etagMatches(rawHeader, etag) {
  if (!rawHeader) return false;
  return String(rawHeader).split(",").map((value) => value.trim()).some((value) => value === "*" || value === etag);
}

function clientAddress(req, trustProxy) {
  if (trustProxy) {
    const forwarded = String(req.headers["x-forwarded-for"] || "").split(",")[0].trim();
    if (forwarded && forwarded.length <= 64) return forwarded;
  }
  return req.socket.remoteAddress || "unknown";
}
function csvEnv(name, fallback = []) { return String(process.env[name] || "").split(",").map((item) => item.trim().toLowerCase()).filter(Boolean).concat(process.env[name] ? [] : fallback); }
function requestBasePath(path) {
  for (const basePath of [PUBLIC_BASE_PATH, LEGACY_PUBLIC_BASE_PATH]) {
    if (path === basePath || path.startsWith(`${basePath}/`)) return basePath;
  }
  return null;
}
function snapshotBasePath(snapshot) { return snapshot?.publication?.contract_version === "2.0" ? PUBLIC_BASE_PATH : LEGACY_PUBLIC_BASE_PATH; }
function average(values) { return values.reduce((sum, value) => sum + value, 0) / values.length; }
function median(sorted) { const middle = Math.floor(sorted.length / 2); return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2; }
function round(value, places) { const scale = 10 ** places; return Math.round((value + Number.EPSILON) * scale) / scale; }
function safeInstance(raw) { try { return new URL(raw, "http://localhost").pathname; } catch { return PUBLIC_BASE_PATH; } }

class PublicApiProblem extends Error {
  constructor(status, code, title, detail, extensions = {}) {
    super(detail);
    this.status = status;
    this.code = code;
    this.title = title;
    this.detail = detail;
    this.extensions = extensions;
  }
}

function problem(status, code, title, detail, extensions) { return new PublicApiProblem(status, code, title, detail, extensions); }

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const { server, config } = createWebsiteApiServer();
  server.listen(config.port, config.bindHost, () => {
    process.stdout.write(`${JSON.stringify({ ok: true, service: "metamind-website-api", bind: config.bindHost, port: config.port, publication_root: config.publicationRoot })}\n`);
  });
}
