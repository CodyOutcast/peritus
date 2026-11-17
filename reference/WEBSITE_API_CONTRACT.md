# MetaMind website API contract

Status: implementation contract for backend build  
Contract version: `2.0`  
Last updated: 2026-10-13  
Consumers: the MetaMind website at `metamind.metasignalspro.com` and approved MetaSignals Pro properties

## 1. Purpose

This document specifies the public, read-only API that supplies approved MetaMind
strategy, evidence, correlation, product, and aggregate achievement data to the
MetaMind website.

The website API is a public publishing surface. It is not an extension, proxy,
alias, or thin serializer over the existing management API.

The contract has five goals:

1. Demonstrate the scale and quality of MetaMind's work with useful, contextualized
   evidence.
2. Supply the three approved website pages: `/`, `/strategies`, and
   `/portfolio`.
3. Prevent proprietary strategy logic, operator data, source artifacts, and
   runtime information from crossing the public boundary.
4. Give the frontend stable, versioned records that can be rendered without
   guessing field meaning or evidence status.
5. Publish the complete eligible individual-strategy catalog rather than a
   hand-selected subset.

### 1.1 Non-goals

This API does not:

- expose MetaMind for sale or provide customer access to the engine;
- expose a dashboard, live agent activity, logs, queues, health, or controls;
- provide strategy source, downloads, parameters, rules, prompts, research, or
  internal reasoning;
- provide authentication, checkout, trading, account opening, deposits, or
  execution;
- replace the internal management API;
- add public strategy-detail or product-detail website routes—the detail
  endpoints support inline expansion on the existing gallery pages;
- expose raw internal lifecycle states or candidate/rejected records; eligible
  strategy inclusion is defined by the projection rule in section 4.3.

## 2. Mandatory boundary

### 2.1 The management API must not be reused

The following rule is normative:

> The website must never call, proxy, expose, or directly serialize a response
> from an existing `/api/...` management endpoint.

The new API uses the separate base path:

```text
/api/website/v2
```

Existing management endpoints remain private and authenticated. In particular,
none of these endpoints are public website endpoints:

```text
/api/status
/api/control
/api/resources
/api/agent/work-summary
/api/strategies/performance-gallery
/api/strategies/{id}/insights
/api/strategies/{id}/research-history
/api/backtests/summary
/api/backtests/strategy-pipeline
/api/backtests/history
/api/logs/*
/api/db/*
```

### 2.2 Public GET requests are side-effect-free

Every endpoint in this contract is `GET` only and must be observably
side-effect-free.

A website request must never:

- enqueue a backfill, refresh, report parse, optimization, or research job;
- update a last-viewed timestamp;
- write an audit row synchronously;
- recalculate correlations or performance;
- mutate a cache in the operational database;
- change strategy or product state;
- read a source file, operator log, or remote artifact on demand.

The current management performance-gallery endpoint can queue edge-factor
backfills from a `GET`. That behavior must not exist anywhere under
`/api/website/v2`.

Operational request logging may occur at the infrastructure layer only if it is
asynchronous and cannot affect the public response or MetaMind's research state.

### 2.3 Separate read model

The public API reads an immutable, approved publication snapshot. It does not
join operational tables during a request.

Recommended flow:

```text
Operational research data
        │
        ▼
Private publication builder
  - deterministic strategy eligibility
  - safe public-field projection
  - field allowlist
  - evidence normalization
  - disclosure validation
  - leak checks
        │
        ▼
Immutable website publication snapshot
  - one atomic publication_id
  - public records only
  - safe public identifiers only
        │
        ▼
GET-only website API
        │
        ▼
MetaMind Next.js Server Components
```

The API service or database role should be able to read only the active website
publication and, optionally, a small set of prior publications for rollback. It
should not have permission to read operational source, artifact, log, prompt,
research, operator, or control tables.

## 3. What the backend already contains

The backend already has useful source data, but it is operational data rather
than public content.

| Current source | Useful input to a private publisher | Why its response cannot be published |
| --- | --- | --- |
| `GET /api/backtests/summary` | Strategy/run totals and status distributions | Totals include private lifecycle states and operational runs; latest-run data contains internal IDs and workflow context. |
| `GET /api/strategies/performance-gallery` | Strategy identity, family, symbol/timeframe, selected metrics, equity points, monthly returns, correlations, portfolio components | Also returns rule/logic summaries, human notes, variants, condition/run IDs, artifacts/URIs, internal scores, component configuration, and can cause backfill writes. |
| `GET /api/strategies/{id}/insights` | Evidence readiness and selected performance | Includes internal outcomes, decisions, workflow history, conditions, failures, lessons, artifacts, and operator context. |
| `GET /api/strategies/{id}/research-history` | Historical evidence provenance for a publisher | Contains proprietary workflow, decisions, research, and source detail. It is never a public response. |
| `GET /api/agent/work-summary` | Candidate source for delayed aggregate achievement counters | Includes logs, recent IDs, failures, paths, provider activity/costs, health, and control state. Only separately accumulated and approved aggregates may cross the boundary. |
| `strategy`, `strategy_variant`, `strategy_condition` | Names, markets, timeframes, lifecycle and evidence selection | Contain exact logic, variants, parameters, filters, implementation state, source references, and operator notes. |
| `metric_snapshot`, `weekly_metric_snapshot` | Explicitly allowlisted performance fields | `metrics_json` and internal ranking fields are open-ended and must never be serialized wholesale. |
| Parsed equity artifacts | A normalized, downsampled public index curve | Artifact URIs, paths, balances, and account scale are private. |
| `strategy_monthly_return_series` | Monthly return percentages | Net PnL, starting balance, source run, and storage metadata are private. |
| `strategy_monthly_return_correlation` | Published-strategy correlation cells | Internal strategy IDs and non-public peers must be removed; public minimum-overlap rules are stricter. |
| `portfolio_ea_component` | Approved portfolio composition counts and distributions | Exact private membership, slot names, risk fractions, comments, variants, and settings are proprietary. |

### 3.1 Existing metric support

The current backend can directly or deterministically supply these public metric
inputs when approved:

- profit factor;
- trade count;
- maximum relative drawdown;
- win rate;
- equity observations;
- monthly return observations;
- full, recent 3-month, recent 6-month, and recent 12-month windows;
- Pearson correlations over aligned monthly returns;
- evidence period and report timestamps.

The website contract deliberately exposes a smaller, explicit metric set. It
does not expose EdgeFactor ranking or backfill state, rankings, replacement
scores, legacy proprietary metric fields, or arbitrary keys from `metrics_json`.
Contract 2.0 exposes annualized Sharpe ratio calculated from the
publication-frozen monthly-return series. Contract 1.2 added the typed
EdgeFactor object defined in section 6.12. Public total return and maximum
drawdown remain derived from the exact published curve.

### 3.2 Automatic public projection and optional overrides

The canonical strategy and portfolio records already contain the taxonomy,
market, timeframe, metrics, and monthly-return inputs needed
by the website. The private publisher therefore generates the baseline public
record automatically. It requires operator-managed data only for:

- a persistent private publication identity and an exceptional legal/safety suppression state;
- optional market/horizon, stage, display-order, or featured overrides (never strategy family or public strategy name);
- optional evidence-selection overrides and disclosure changes;
- public methodology record;
- optional product copy, image, commercial availability, and destination;
- publication and rollback history.

Strategy `rule_summary`, `logic_summary`, hypotheses, notes, and implementation
text are not selected by the publisher and have no public contract field. A
missing optional override never removes an otherwise eligible strategy.

`strategy_family = "portfolio_ea"` means an internal multi-strategy wrapper. It
does not by itself mean that a commercial Expert Advisor or Darwinex product is
approved for publication.

### 3.6 Canonical individual-strategy families

The private strategy classifier assigns every newly created or newly uploaded
individual strategy exactly one canonical family from this list:

| Stored value | Public key | Public label | Primary entry hypothesis |
| --- | --- | --- | --- |
| `momentum` | `momentum` | Momentum | A finite recent impulse or directional-oscillator imbalance must exceed a magnitude threshold and determines direction. |
| `trend following` | `trend-following` | Trend Following | A persistent directional state determines direction without requiring an unusually strong recent impulse. |
| `mean reversion` | `mean-reversion` | Mean Reversion | Trade direction opposes displacement from an explicitly defined equilibrium. |
| `breakout` | `breakout` | Breakout | A fresh outward breach of a pre-entry structural boundary determines direction. |
| `volatility` | `volatility` | Volatility | A volatility-regime condition is the non-replaceable alpha and the symmetric direction selector is secondary. |

Classification follows the executable primary entry trigger rather than the
strategy name, timeframe, holding period, exits, or risk controls. Cross-family
conditions remain filters unless they are the non-replaceable alpha. Moving
averages and central trend measures are not breakout boundaries merely because
price crosses them. A mandatory finite-lookback directional-oscillator magnitude
is momentum even when a moving-average state agrees with direction, provided no
structural boundary breach is required. A same-direction oscillator threshold
alongside a required fresh outward structural breach is confirmation and remains
breakout. For overlaps, the signed mechanism order is equilibrium opposition,
outward structural breach, finite-recent impulse, then persistent trend state,
with volatility reserved for its exclusive rule. A pullback,
retest, or bounce around a moving average remains trend following when the trade
resumes in an independently defined persistent trend state; mean reversion
requires trade direction to oppose displacement from an equilibrium. Volatility
measures used only for filters, stops, sizing, or normalization do not create a
volatility strategy. Symmetric pending stops
outside a structural range remain breakout even when a volatility gate is
mandatory; volatility is used only when no other canonical direction mechanism
supplies the executable direction. The
public publisher derives the existing `{ key, label }` taxonomy object from the
canonical stored value; this does not change any public response shape.

Older immutable publication snapshots may contain the retired labels
`opening range breakout`, `breakout scalping`, or `momentum scalping`. They
remain valid rollback targets and are not rewritten. Current publications use
the canonical family stored on each eligible strategy. `portfolio_ea` remains
an internal wrapper discriminator and is never an individual public family.

## 4. Publication model

### 4.1 Logical entities

The backend may implement these as relational tables, versioned JSON documents,
or both. Their logical behavior is normative.

| Entity | Purpose |
| --- | --- |
| `website_publication` | Immutable publication header and activation state. |
| `website_strategy` | Automatically generated safe projection of every eligible individual strategy for one publication. |
| `website_strategy_evidence` | Approved, normalized evidence selected for a public strategy. |
| `website_correlation_matrix` | Published-only correlation directory, cells, and summary. |
| `website_product` | Safe projection of an eligible portfolio wrapper plus optional commercial overrides. |
| `website_product_strategy` | Public component mapping derived from enabled components that are independently public. |
| `website_methodology` | Public definitions and evidence disclosures. |
| `website_research_footprint` | Delayed, approved, aggregate achievement metrics. |

### 4.2 Publication header

Each publication has at least:

```ts
type WebsitePublication = {
  publication_id: string;       // /^pub_[a-zA-Z0-9_-]{8,80}$/
  contract_version: "2.0";
  state: "draft" | "approved" | "active" | "superseded" | "withdrawn";
  built_at: string;             // ISO 8601 UTC
  approved_at: string | null;   // ISO 8601 UTC
  published_at: string | null;  // ISO 8601 UTC
  data_as_of: string;           // latest observation represented by snapshot
  stale_after: string;          // when UI must label snapshot stale
  content_sha256: string;       // private publication control; not returned
  approved_by: string;          // private; not returned
};
```

Only one publication is active. The active pointer is changed atomically after
all records and cross-references validate.

### 4.3 Strategy eligibility and snapshot approval

The complete publication snapshot is approved before activation, but strategy
membership is not hand-selected. The private publisher must build the strategy
collection from this deterministic rule:

```text
eligible = individual strategy
           AND current_status NOT IN (candidate, rejected)
           AND not deleted
           AND not an internal portfolio_ea/wrapper record
```

Normative behavior:

- Every eligible strategy appears exactly once in `GET /strategies` and is
  addressable through `GET /strategies/{slug}` in the same publication.
- `candidate` and `rejected` strategies never appear in public records,
  filters, distributions, featured selections, product mappings, or
  correlations.
- Evidence availability is not an inclusion filter. An eligible strategy with
  no approved evidence still appears with the contract-defined
  `not_published` or `insufficient_data` evidence and curve state.
- Product membership, featured state, performance, correlation availability,
  family, market, age, and internal ranking are not inclusion filters.
- Every strategy receives a stable seven-character uppercase code derived from
  its internal identity. Public names use `<CODE>_<INSTRUMENT>_<TIMEFRAME>` (for
  example `ABCDEFG_XAUUSD_M15`) and route slugs use `s-<lowercase-code>` (for
  example `s-abcdefg`). Canonical names and name-derived slugs never cross the
  public boundary. Market, horizon, stage, and display-order overrides remain
  available; strategy family always comes from canonical `strategy_family`.
- If a required canonical input cannot be normalized safely, the draft fails
  with a private actionable error instead of omitting the record. The previous
  active snapshot remains live.
- Raw strategy logic, `rule_summary`, `logic_summary`, hypotheses, internal
  notes, implementation text, and internal identifiers are never selected or
  serialized. There is no strategy-summary field in the public API.
- Exceptional suppression is permitted only for a documented legal, security,
  privacy, or proprietary-data incident. It requires a private reason and
  approver, must be visible in the private publication diff, and must not be
  exposed as a public status or count. It is not a routine editorial selection
  mechanism.
- A non-deleted `portfolio_ea`/wrapper whose status is neither `candidate` nor
  `rejected` is projected as a monitoring product. Enabled components are named
  only when they are independently public; component variants, weights, risk,
  slots, comments, and settings remain private.
- Canonical locked monthly-return and metric snapshots may be selected by the
  versioned private source policy and frozen into the immutable publication.
  An explicit evidence override remains available. Public GETs never select
  operational evidence dynamically.
- Changing an operational record never mutates an active snapshot. A newly
  built and approved snapshot is required to change public content.

#### Independent asset results within one idea

The internal strategy ID represents one idea and may own independently selected
asset results. The public catalog continues to expose one opaque code/slug per
eligible idea, not one record per asset. No operator-dashboard description,
source download bundle, condition ID, variant ID or result key is added to the
public response. Contract version and endpoints remain 2.0.

For automatic publication without a private evidence-selection override, the
publisher prefers a usable selected result in the order `active`, `standby`,
`under_review`, `watchlist`, then uses the existing research-stage ordering.
A private `selected_condition_id` override pins the representative condition.
Explicit whole-idea rejected/retired stops override an asset's lifecycle when
determining public eligibility and archived stage.
Its market, variant, completed runs, weekly metrics and monthly series must
refer to that same result; a newer sibling variant cannot replace its evidence.
Missing evidence remains unavailable rather than borrowing another asset's
snapshot. Compiled portfolio products keep their existing strategy-level
evidence scope. Correlations are calculated from the exact monthly-return series
frozen for each public record, not from arbitrary internal sibling correlations.

The public display name still describes the representative instrument/timeframe
using the existing opaque code and underscores. Its code/slug stays stable if
the representative condition changes in a later approved snapshot. A public
record's performance is for that displayed condition, not combined performance
across all assets of the idea. Product references continue to identify the shared
public idea; each product's track record is its own portfolio evidence.

### 4.4 Atomic build and activation

The publisher must:

1. Allocate any missing private publication identities, then project every eligible
   strategy and portfolio product/evidence value into a new draft snapshot.
2. Convert all internal IDs to public slugs or public opaque IDs.
3. Normalize evidence, units, dates, and curves.
4. Apply the allowlist and denylist in this contract.
5. Validate public links and media hosts.
6. Validate every cross-reference.
7. run recursive secret, path, URI, and forbidden-key checks;
8. produce a human-readable publication diff;
9. record operator approval privately;
10. activate the entire publication in one transaction.

If any step fails, the active publication remains unchanged.

The scheduled publisher should build and activate a newly validated public
projection no more frequently than once every 12 hours. An explicitly approved
manual publication or rollback may occur between scheduled runs when required.
Installing the scheduled task records a stable, pre-authorized service identity
for this narrow automatic activation. It does not bypass schema, leak,
chronology, provenance, or cumulative-footprint validation; any failure leaves
the prior active publication unchanged.

### 4.5 Withdrawal and rollback

- A product is withdrawn by publishing a new snapshot without it. An eligible
  strategy may be absent only through the exceptional suppression rule in
  section 4.3.
- An entire bad publication can be rolled back by atomically reactivating the
  last approved snapshot.
- The API must continue serving the last known good snapshot during operational
  backend outages.
- Withdrawn data must disappear from all list, detail, featured, mapping, and
  correlation responses together.

## 5. Protocol conventions

### 5.1 Base URL

Production origin is deployment-specific. All paths in this document are
relative to:

```text
https://<approved-api-origin>/api/website/v2
```

The website reads the origin from a server-side environment variable. The API
origin and management API origin must be independently configurable.

### 5.2 Transport and format

- HTTPS is required outside local development.
- Responses use UTF-8 JSON.
- Success `Content-Type`: `application/json; charset=utf-8`.
- Error `Content-Type`: `application/problem+json; charset=utf-8`.
- Field names use `snake_case`.
- Dates use `YYYY-MM-DD`.
- Timestamps use ISO 8601 UTC with `Z`.
- All numbers are JSON numbers, never formatted strings.
- Unavailable numeric values are `null`, never `NaN`, `Infinity`, `"N/A"`, or
  zero by substitution.
- Text is plain text. Public text fields must not contain HTML.
- Unknown query parameters return `400`; they are not silently ignored.

### 5.3 Success envelope

Every successful response has the same top-level structure:

```ts
type SuccessEnvelope<T> = {
  meta: {
    contract_version: "2.0";
    publication_id: string;
    published_at: string;
    data_as_of: string;
    stale_after: string;
    status: "current" | "delayed" | "stale";
    request_id: string;
  };
  data: T;
};
```

Definitions:

- `published_at`: activation time for this immutable publication.
- `data_as_of`: latest observation represented anywhere in the response.
- `stale_after`: time after which the frontend must visibly label the response
  stale.
- `current`: refreshed within the expected publication cadence.
- `delayed`: intentionally delayed data that is still within its declared
  cadence.
- `stale`: past `stale_after`; the data may still render with a visible stale
  label.
- `request_id`: non-secret identifier for support and API logs.

`meta.status` describes publication freshness. It never describes whether the
agent or trading system is running.

### 5.4 Pagination

List responses use opaque cursor pagination:

```ts
type PageMeta = {
  limit: number;
  returned_count: number;
  total_count: number;
  has_more: boolean;
  next_cursor: string | null;
};
```

- Cursors are opaque and publication-specific.
- A cursor from another publication returns `409 publication_changed` rather
  than silently changing the result set.
- Default limit is `20`; maximum is `50`.
- Sorting is deterministic with `slug` as the final tie-breaker.

### 5.5 Public identifiers

Internal strategy, variant, condition, run, artifact, series, component, and
account IDs are forbidden.

Public records use slugs:

```text
^[a-z0-9]+(?:-[a-z0-9]+)*$
```

Slugs are 3–80 characters, stable after first publication, and must not encode
an internal database ID.

## 6. Shared public types

### 6.1 Taxonomy value

```ts
type TaxonomyValue = {
  key: string;   // stable machine value
  label: string; // approved public label
};
```

### 6.2 Distribution

```ts
type DistributionItem = TaxonomyValue & {
  count: number;
  share_pct: number; // 0..100, rounded to at most 1 decimal
};
```

Distribution rules:

- `count` is an integer greater than or equal to zero.
- `share_pct` uses the distribution's declared total, not the entire private
  database.
- Shares may total `99.9`–`100.1` after rounding.
- Zero-count buckets are omitted.
- A distribution over published records may be exact.
- A distribution over non-public research activity follows the aggregation
  rules in section 13.

### 6.3 Market

```ts
type PublicMarket = {
  key: string;             // normalized, e.g. "foreign-exchange"
  label: string;           // e.g. "Foreign exchange"
  instruments: string[];   // approved normalized names; no broker suffixes
};
```

Exact instruments can be omitted with an empty array if disclosing them is not
approved. Broker-specific symbol suffixes and account-specific aliases are
never returned.

### 6.4 Public stage

```ts
type PublicStage = {
  key: "validated" | "used_in_product" | "monitored" | "archived";
  label: string;
  as_of: string; // YYYY-MM-DD
};
```

Public stage is a safe public interpretation, not a serialization of
`current_status`. It must be assigned to every eligible strategy using this
precedence:

1. `used_in_product` when an approved current product mapping confirms usage;
2. `archived` when the strategy is retained as historical work and is no
   longer represented as current;
3. `validated` only when approved evidence supports that public claim; or
4. `monitored` for every other eligible strategy.

Interpretation:

| Public stage | Meaning |
| --- | --- |
| `validated` | Approved evidence is available and the strategy is suitable for public presentation. |
| `used_in_product` | An approved current product mapping confirms usage. |
| `monitored` | The eligible strategy is in the research catalog; no validation or product-use claim is made. |
| `archived` | Kept as historical public work; not represented as currently used. |

Internal `candidate` and `rejected` records are never published. Eligible
internal states such as `under_review`, `watchlist`, `standby`, `active`, and
`retired` must not be returned by name. They influence only the safe projection
rules above and never appear as public fields or filter values.

### 6.5 Evidence mode and freshness

Evidence type and freshness are separate dimensions:

```ts
type EvidenceMode = "backtest" | "simulated" | "paper" | "live";
type EvidenceFreshness = "snapshot" | "delayed" | "current" | "stale";
```

- `backtest`: historical evaluation.
- `simulated`: non-live model or environment that is not represented as a
  historical backtest.
- `paper`: forward or paper operation without real capital.
- `live`: evidence sourced from actual live product operation.
- `snapshot`: intentionally fixed evidence, such as an approved validation
  report.
- `delayed`: source is live or periodically refreshed but intentionally delayed.
- `current`: within source refresh cadence and not intentionally delayed.
- `stale`: older than the evidence's `stale_after`.

The API must never use `delayed` as an evidence mode or use color alone to
communicate these states.

### 6.6 Standard metric object

Every metric key is always present. An unavailable or unapproved metric is
`null`.

```ts
type PublicMetrics = {
  total_return_pct: number | null;
  annualized_return_pct: number | null;
  max_drawdown_pct: number | null;
  profit_factor: number | null;
  trade_count: number | null;
  sharpe_ratio: number | null;
  win_rate_pct: number | null;
  positive_months_pct: number | null;
  return_over_max_drawdown: number | null;
};
```

No arbitrary metric map is permitted.

`sharpe_ratio` is the annualized ex-post Sharpe ratio calculated from the exact
publication-frozen calendar-month net returns. It uses arithmetic mean monthly
excess return, sample standard deviation (`n - 1`), a disclosed 0% annual
risk-free rate, and `sqrt(12)` annualization. At least 12 calendar months and
non-zero volatility are required; otherwise it is `null`. Missing stored points
inside the evidence period represent no-change months and are published as 0%.
The value is dimensionless and may be negative. The frontend must render the
returned value and must not recalculate it or confuse it with `edge_factor`.

### 6.7 Period

```ts
type EvidencePeriod = {
  start: string; // YYYY-MM-DD
  end: string;   // YYYY-MM-DD
};
```

### 6.8 Evidence summary

List cards use this compact form:

```ts
type EvidenceSummary = {
  availability: "available" | "not_published" | "insufficient_data" | "stale";
  evidence_id: string | null;
  mode: EvidenceMode | null;
  freshness: EvidenceFreshness | null;
  label: string | null;
  period: EvidencePeriod | null;
  as_of: string | null;
  delay_minutes: number | null;
  metrics: PublicMetrics;
  methodology_id: string | null;
  disclosure: string | null;
};
```

### 6.9 Normalized curve

```ts
type PublicCurve = {
  availability: "available" | "not_published" | "insufficient_data";
  basis: "normalized_index";
  unit: "index_points";
  base_value: 100;
  sampling: {
    source_point_count: number;
    returned_point_count: number;
    downsampled: boolean;
    method: "none" | "lttb";
  };
  points: Array<{
    date: string;              // YYYY-MM-DD
    value: number;             // normalized index value
    drawdown_pct: number;      // non-negative drawdown magnitude
  }>;
};
```

The curve is derived from approved evidence and rebased to `100`. Absolute
balance, equity, deposit, account size, currency PnL, and source artifact
location are never returned.

### 6.10 Monthly return series

```ts
type PublicMonthlyReturns = {
  availability: "available" | "not_published" | "insufficient_data";
  unit: "percent";
  method: "monthly_net_return";
  points: Array<{
    month: string;      // YYYY-MM
    return_pct: number;
  }>;
};
```

`net_pnl`, month-start balance, trade rows, internal series ID, and internal
source run ID are forbidden.

### 6.11 Evidence record

```ts
type PublicEvidence = EvidenceSummary & {
  availability: "available" | "stale";
  evidence_id: string;
  mode: EvidenceMode;
  freshness: EvidenceFreshness;
  label: string;
  period: EvidencePeriod;
  as_of: string;
  observed_through: string;
  calculated_at: string;
  stale_after: string;
  delay_minutes: number | null;
  scope: "strategy" | "product_track_record" | "underlying_strategy";
  source: {
    provider: "metasignals_pro" | "darwinex" | "other_approved";
    label: string;
  };
  benchmark: null | {
    key: string;
    label: string;
  };
  performance_basis: {
    return_basis: "gross" | "net" | "unknown";
    fees: "included" | "excluded" | "not_applicable" | "unknown";
    costs: "included" | "excluded" | "not_applicable" | "unknown";
    reinvestment: "included" | "excluded" | "unknown";
    currency: string | null; // ISO 4217 only when relevant
    leverage_note: string | null;
  };
  metrics: PublicMetrics;
  metric_windows: Array<{
    key: "full" | "recent_12m";
    label: string;
    period: EvidencePeriod;
    metrics: PublicMetrics;
  }>;
  curve: PublicCurve;
  monthly_returns: PublicMonthlyReturns;
  methodology_id: string;
  methodology_summary: string;
  assumptions: string[];
  disclosure: string;
};
```

The backend may accept a legacy `tiro` provider key only while reading pre-2.0
rollback snapshots. It is not part of the contract 2.0 type. New publications
use the stable `metasignals_pro` provider key and MetaMind presentation labels.

An evidence record never combines backtest and live evidence. A product may
return multiple separate records when it has both an underlying-strategy
backtest and a product track record.

### 6.12 EdgeFactor

Contract 1.2 exposes the operator-dashboard EdgeFactor flow on every public
strategy card and detail. It is frozen by the private publisher from the latest
selected `weekly_metric_snapshot`; a public GET never calculates or backfills
it.

```ts
type PublicEdgeFactor = {
  recent_window_months: 3;
  long_term_window_months: 12;
  recent_profit_factor: number | null;
  long_term_profit_factor: number | null;
  value: number | null;
  status: "available" | "unavailable";
  updated_at: string | null;
};
```

`value = PF(3m) / PF(12m)`, rounded to at most six decimal places. It is
available only when both profit factors are finite and non-negative and
`PF(12m) > 0`; otherwise `value` is `null` and `status` is `unavailable`.
Partial source values may remain visible in their corresponding input field so
the frontend can explain why the ratio is unavailable. An available value
requires the weekly snapshot timestamp.

This public object intentionally matches the management performance-gallery
semantics but not its behavior: the website publisher reads the stored snapshot
offline, while the management route may schedule private evidence backfills.

### 6.13 Operator-aligned primary performance metrics

The internal operator performance gallery remains authoritative for the stored
`profit_factor` and `trade_count`. The private publisher independently
reads PostgreSQL, but uses the same source selection and the shared metric-key
normalizer; the public request process still never calls or imports a management
route.

For the primary full-window `profit_factor` and `trade_count`, source precedence is:

1. final re-optimization metrics when the selected condition is
   `stored_for_review`;
2. latest weekly full-window snapshot;
3. selected metric snapshot;
4. final re-optimization fallback;
5. forward, in-sample, then broad condition metrics.

`max_drawdown_pct` is the largest `drawdown_pct` value on the exact normalized
curve published with that evidence. Operator full-window drawdown remains a
private diagnostic and is not substituted into the public curve-aligned metric.

`win_rate_pct` uses the same stored operator `win_rate`,
`winning_trades_pct`, or `win_percentage` value, converted to percentage points
when the stored value is a fraction. Public field names and units remain stable:
`0.516173` internally becomes `51.6173` publicly.

Portfolio wrappers use their persistent product public identity when building
evidence. Therefore an eligible portfolio with stored monthly evidence and
operator metrics publishes the same metric object on `GET /products` and its
primary evidence on `GET /products/{slug}`; it is not emitted as
`not_published` merely because it has no individual-strategy public slug.
The public API never exposes refresh state, backfill actions, lifecycle data,
ranking thresholds, or `edge_decay_score`.

## 7. `GET /overview`

### 7.1 Purpose

Supplies the home page and top-level summary areas on the strategy and portfolio
pages. It contains published-record counts, distributions, evidence coverage,
approved aggregate research footprint, and featured public slugs. This is the
website's summary endpoint; a second live operational-summary endpoint must not
be added or called by the frontend.

The cinematic home-page computer and agent-terminal sequence is a presentation
layer, not another API surface. `/overview` does not return animation progress,
camera state, terminal lines, agent task state, queue state, current work, or
runtime events. Those concepts remain outside the public projection even when
the frontend uses static task-shaped language as an illustration.

### 7.2 Request

```http
GET /api/website/v2/overview
```

No query parameters are accepted in v2.

### 7.3 Response schema

```ts
type SharpeRatioDistribution = {
  label: "Annualized Sharpe ratio";
  formula: "mean_monthly_excess_return_div_sample_stddev_x_sqrt_12";
  definition: "Annualized ex-post Sharpe ratio from calendar-month net returns using a 0% annual risk-free rate and sample standard deviation.";
  return_frequency: "monthly";
  annualization_factor: 12;
  risk_free_rate_annual_pct: 0;
  minimum_month_count: 12;
  population: "published_strategies";
  total_strategy_count: number;
  computed_strategy_count: number;
  unavailable_strategy_count: number;
  buckets: Array<{
    key: "below_0" | "0_to_0_5" | "0_5_to_1" | "1_to_1_5" | "1_5_to_2" | "2_to_3" | "3_plus";
    label: string;
    lower_bound_inclusive: number | null;
    upper_bound_exclusive: number | null;
    count: number;
    share_pct: number;
  }>;
  continuous_histogram: {
    scale: { min: -1; max: 3; tick_interval: 0.5 };
    bin_width: 0.5;
    share_denominator: "computed_strategies";
    bins: Array<{
      key: string;
      label: string;
      plot_value: number;
      lower_bound_inclusive: number;
      upper_bound_exclusive: number;
      count: number;
      share_pct: number;
    }>;
    underflow: { key: "below_minus_1"; upper_bound_exclusive: -1; count: number; share_pct: number };
    overflow: { key: "3_plus"; lower_bound_inclusive: 3; count: number; share_pct: number };
  };
};

type OverviewData = {
  strategy_summary: {
    published_count: number;
    used_in_product_count: number;
    with_approved_evidence_count: number;
    with_monthly_returns_count: number;
    stages: DistributionItem[];
    families: DistributionItem[];
    markets: DistributionItem[];
    horizons: DistributionItem[];
    evidence_modes: DistributionItem[];
    sharpe_ratio_distribution: SharpeRatioDistribution;
  };
  product_summary: {
    published_count: number;
    categories: DistributionItem[];
    providers: DistributionItem[];
    construction_kinds: DistributionItem[];
    markets: DistributionItem[];
    with_track_record_count: number;
  };
  correlation_summary: {
    eligible_strategy_count: number;
    expected_pair_count: number;
    available_pair_count: number;
    coverage_pct: number;
    average_abs_correlation: number | null;
    data_through: string | null;
  };
  evidence_summary: {
    earliest_period_start: string | null;
    latest_period_end: string | null;
    latest_as_of: string | null;
    published_curve_count: number;
    published_monthly_series_count: number;
  };
  research_footprint: ResearchFootprintMetric[];
  featured: {
    strategy_slugs: string[];
    product_slugs: string[];
  };
};
```

`with_track_record_count` counts published track-record **series**, not
products. The current product projection intentionally contributes two series
per qualifying product. Consequently, all nine current products produce a
count of `18`; this is not a duplicate-product or reconciliation error.

`ResearchFootprintMetric` is defined in section 13. In production,
`research_footprint` must contain the four required workload metrics defined in
section 13.3; an empty array is not a complete production implementation.

### 7.4 Shape example

The following values are fictional schema examples and must not be copied into
production content:

```json
{
  "meta": {
    "contract_version": "2.0",
    "publication_id": "pub_example_20260711",
    "published_at": "2026-07-11T02:00:00Z",
    "data_as_of": "2026-07-10T23:59:59Z",
    "stale_after": "2026-07-18T02:00:00Z",
    "status": "current",
    "request_id": "req_example_overview"
  },
  "data": {
    "strategy_summary": {
      "published_count": 12,
      "used_in_product_count": 8,
      "with_approved_evidence_count": 12,
      "with_monthly_returns_count": 10,
      "stages": [
        { "key": "used_in_product", "label": "Used in product", "count": 8, "share_pct": 66.7 },
        { "key": "validated", "label": "Validated", "count": 4, "share_pct": 33.3 }
      ],
      "families": [
        { "key": "trend-following", "label": "Trend Following", "count": 7, "share_pct": 58.3 },
        { "key": "mean-reversion", "label": "Mean Reversion", "count": 5, "share_pct": 41.7 }
      ],
      "markets": [
        { "key": "foreign-exchange", "label": "Foreign exchange", "count": 9, "share_pct": 75 },
        { "key": "indices", "label": "Indices", "count": 3, "share_pct": 25 }
      ],
      "horizons": [
        { "key": "intraday", "label": "Intraday", "count": 12, "share_pct": 100 }
      ],
      "evidence_modes": [
        { "key": "backtest", "label": "Backtest", "count": 12, "share_pct": 100 }
      ],
      "sharpe_ratio_distribution": {
        "label": "Annualized Sharpe ratio",
        "formula": "mean_monthly_excess_return_div_sample_stddev_x_sqrt_12",
        "definition": "Annualized ex-post Sharpe ratio from calendar-month net returns using a 0% annual risk-free rate and sample standard deviation.",
        "return_frequency": "monthly",
        "annualization_factor": 12,
        "risk_free_rate_annual_pct": 0,
        "minimum_month_count": 12,
        "population": "published_strategies",
        "total_strategy_count": 12,
        "computed_strategy_count": 12,
        "unavailable_strategy_count": 0,
        "buckets": [
          { "key": "below_0", "label": "Below 0", "lower_bound_inclusive": null, "upper_bound_exclusive": 0, "count": 0, "share_pct": 0 },
          { "key": "0_to_0_5", "label": "0 to under 0.5", "lower_bound_inclusive": 0, "upper_bound_exclusive": 0.5, "count": 2, "share_pct": 16.7 },
          { "key": "0_5_to_1", "label": "0.5 to under 1", "lower_bound_inclusive": 0.5, "upper_bound_exclusive": 1, "count": 3, "share_pct": 25 },
          { "key": "1_to_1_5", "label": "1 to under 1.5", "lower_bound_inclusive": 1, "upper_bound_exclusive": 1.5, "count": 3, "share_pct": 25 },
          { "key": "1_5_to_2", "label": "1.5 to under 2", "lower_bound_inclusive": 1.5, "upper_bound_exclusive": 2, "count": 2, "share_pct": 16.7 },
          { "key": "2_to_3", "label": "2 to under 3", "lower_bound_inclusive": 2, "upper_bound_exclusive": 3, "count": 1, "share_pct": 8.3 },
          { "key": "3_plus", "label": "3+", "lower_bound_inclusive": 3, "upper_bound_exclusive": null, "count": 1, "share_pct": 8.3 }
        ],
        "continuous_histogram": {
          "scale": { "min": -1, "max": 3, "tick_interval": 0.5 },
          "bin_width": 0.5,
          "share_denominator": "computed_strategies",
          "bins": [
            { "key": "minus_1_to_minus_0_5", "label": "-1 to under -0.5", "plot_value": -0.75, "lower_bound_inclusive": -1, "upper_bound_exclusive": -0.5, "count": 0, "share_pct": 0 },
            { "key": "minus_0_5_to_0", "label": "-0.5 to under 0", "plot_value": -0.25, "lower_bound_inclusive": -0.5, "upper_bound_exclusive": 0, "count": 0, "share_pct": 0 },
            { "key": "0_to_0_5", "label": "0 to under 0.5", "plot_value": 0.25, "lower_bound_inclusive": 0, "upper_bound_exclusive": 0.5, "count": 2, "share_pct": 16.7 },
            { "key": "0_5_to_1", "label": "0.5 to under 1", "plot_value": 0.75, "lower_bound_inclusive": 0.5, "upper_bound_exclusive": 1, "count": 3, "share_pct": 25 },
            { "key": "1_to_1_5", "label": "1 to under 1.5", "plot_value": 1.25, "lower_bound_inclusive": 1, "upper_bound_exclusive": 1.5, "count": 3, "share_pct": 25 },
            { "key": "1_5_to_2", "label": "1.5 to under 2", "plot_value": 1.75, "lower_bound_inclusive": 1.5, "upper_bound_exclusive": 2, "count": 2, "share_pct": 16.7 },
            { "key": "2_to_2_5", "label": "2 to under 2.5", "plot_value": 2.25, "lower_bound_inclusive": 2, "upper_bound_exclusive": 2.5, "count": 1, "share_pct": 8.3 },
            { "key": "2_5_to_3", "label": "2.5 to under 3", "plot_value": 2.75, "lower_bound_inclusive": 2.5, "upper_bound_exclusive": 3, "count": 0, "share_pct": 0 }
          ],
          "underflow": { "key": "below_minus_1", "upper_bound_exclusive": -1, "count": 0, "share_pct": 0 },
          "overflow": { "key": "3_plus", "lower_bound_inclusive": 3, "count": 1, "share_pct": 8.3 }
        }
      }
    },
    "product_summary": {
      "published_count": 4,
      "categories": [
        { "key": "expert_advisor", "label": "Expert Advisor", "count": 3, "share_pct": 75 },
        { "key": "darwinex_portfolio", "label": "Darwinex portfolio", "count": 1, "share_pct": 25 }
      ],
      "providers": [
        { "key": "metasignals_pro", "label": "MetaSignals Pro", "count": 3, "share_pct": 75 },
        { "key": "darwinex", "label": "Darwinex", "count": 1, "share_pct": 25 }
      ],
      "construction_kinds": [
        { "key": "single_strategy", "label": "Single strategy", "count": 1, "share_pct": 25 },
        { "key": "multi_strategy", "label": "Multi-strategy", "count": 3, "share_pct": 75 }
      ],
      "markets": [
        { "key": "multi-market", "label": "Multi-market", "count": 4, "share_pct": 100 }
      ],
      "with_track_record_count": 8
    },
    "correlation_summary": {
      "eligible_strategy_count": 10,
      "expected_pair_count": 45,
      "available_pair_count": 42,
      "coverage_pct": 93.3,
      "average_abs_correlation": 0.24,
      "data_through": "2026-06-30"
    },
    "evidence_summary": {
      "earliest_period_start": "2020-01-01",
      "latest_period_end": "2026-06-30",
      "latest_as_of": "2026-07-10T23:59:59Z",
      "published_curve_count": 12,
      "published_monthly_series_count": 10
    },
    "research_footprint": [
      {
        "key": "strategies_evaluated",
        "label": "Strategies tested",
        "value": 483,
        "unit": "strategies",
        "precision": "exact",
        "through": "2026-07-09",
        "window": "cumulative",
        "definition": "Distinct individual strategies with at least one completed historical evaluation."
      },
      {
        "key": "completed_backtest_runs",
        "label": "Completed evaluation runs",
        "value": 1200,
        "unit": "runs",
        "precision": "nearest_100",
        "through": "2026-07-09",
        "window": "cumulative",
        "definition": "Completed historical evaluation runs recorded by MetaMind."
      },
      {
        "key": "test_months_analyzed",
        "label": "Test-months analyzed",
        "value": 84000,
        "unit": "months",
        "precision": "nearest_1000",
        "through": "2026-07-09",
        "window": "cumulative",
        "definition": "Calendar-month spans summed across completed evaluation runs."
      },
      {
        "key": "correlation_pairs_analyzed",
        "label": "Correlation pairs analyzed",
        "value": 9600,
        "unit": "pairs",
        "precision": "nearest_100",
        "through": "2026-07-09",
        "window": "cumulative",
        "definition": "Completed unordered strategy-pair correlation calculations meeting the source minimum-data rule."
      }
    ],
    "featured": {
      "strategy_slugs": ["s-abcdefg"],
      "product_slugs": ["example-expert-advisor"]
    }
  }
}
```

## 8. `GET /strategies`

### 8.1 Purpose

Returns every eligible individual-strategy gallery record defined by section
4.3. Internal `portfolio_ea` wrapper, `candidate`, and `rejected` records do not
appear in this collection. Approved evidence is optional and never determines
whether an otherwise eligible strategy appears.

### 8.2 Request

```http
GET /api/website/v2/strategies
```

Accepted query parameters:

| Parameter | Format | Default | Rules |
| --- | --- | --- | --- |
| `family` | Repeatable taxonomy key | none | OR within the field. Maximum 10 values. |
| `market` | Repeatable taxonomy key | none | OR within the field. Maximum 10 values. |
| `stage` | Repeatable public-stage key | none | One of the public stage enum. |
| `product` | One product slug | none | Returns independently public strategies mapped to the product. |
| `featured` | `true` or `false` | none | Exact boolean text only. |
| `sort` | `display_order`, `name`, `updated_at` | `display_order` | `updated_at` is descending; others ascending. |
| `limit` | Integer 1–50 | `20` | Invalid values return `400`. |
| `cursor` | Opaque string | none | Must belong to active publication and same filter/sort set. |

Filters across different fields use AND semantics.

### 8.3 Strategy card schema

```ts
type PublicStrategyCard = {
  slug: string;
  name: string;
  kind: "individual_strategy";
  family: TaxonomyValue;
  markets: PublicMarket[];
  horizon: TaxonomyValue;
  public_stage: PublicStage;
  related_products: Array<{
    slug: string;
    name: string;
    category: "expert_advisor" | "darwinex_portfolio";
  }>;
  featured: boolean;
  display_order: number;
  updated_at: string;
  edge_factor: PublicEdgeFactor;
  evidence: EvidenceSummary;
  curve: PublicCurve;
  correlation_summary: {
    available: boolean;
    peer_count: number;
    average_abs_correlation: number | null;
    max_abs_correlation: number | null;
    data_through: string | null;
  };
};
```

Strategy cards and details intentionally have no summary, rule, logic,
hypothesis, or implementation-text field. The frontend must present identity,
taxonomy, stage, evidence, and relationships without attempting to infer or
request a strategy description. `edge_factor` is an outcome-level performance
comparison, not a description of the strategy's rules.

For contract 1.5 and later, `name` always matches
`^[A-HJ-NP-Z2-9]{7}_[A-Z0-9]+_[A-Z0-9]+$` and `slug` is `s-` followed by the
lowercase seven-character code at the start of `name`. Clients must treat both
values as opaque server-owned identity and must not reconstruct either value.
Private canonical-name protocol markers, including a trailing `(Vincent)`, are
never included; for example, a private `abcdefg_XAUUSD_M5(Vincent)` record is
published in the `<OPAQUE_CODE>_XAUUSD_M5` form.

### 8.4 Response schema

```ts
type StrategyListData = {
  applied_filters: {
    families: string[];
    markets: string[];
    stages: string[];
    product: string | null;
    featured: boolean | null;
    sort: "display_order" | "name" | "updated_at";
  };
  available_filters: {
    families: DistributionItem[];
    markets: DistributionItem[];
    stages: DistributionItem[];
  };
  items: PublicStrategyCard[];
  page: PageMeta;
};
```

Available-filter counts are calculated from all published strategies in the
same publication, not from private records.

### 8.5 Shape example

```json
{
  "meta": {
    "contract_version": "2.0",
    "publication_id": "pub_example_20260711",
    "published_at": "2026-07-11T02:00:00Z",
    "data_as_of": "2026-07-10T23:59:59Z",
    "stale_after": "2026-07-18T02:00:00Z",
    "status": "current",
    "request_id": "req_example_strategies"
  },
  "data": {
    "applied_filters": {
      "families": [],
      "markets": [],
      "stages": [],
      "product": null,
      "featured": null,
      "sort": "display_order"
    },
    "available_filters": {
      "families": [
        { "key": "trend-following", "label": "Trend Following", "count": 1, "share_pct": 100 }
      ],
      "markets": [
        { "key": "foreign-exchange", "label": "Foreign exchange", "count": 1, "share_pct": 100 }
      ],
      "stages": [
        { "key": "used_in_product", "label": "Used in product", "count": 1, "share_pct": 100 }
      ]
    },
    "items": [
      {
        "slug": "s-abcdefg",
        "name": "ABCDEFG_EURUSD_M15",
        "kind": "individual_strategy",
        "family": { "key": "trend-following", "label": "Trend Following" },
        "markets": [
          {
            "key": "foreign-exchange",
            "label": "Foreign exchange",
            "instruments": ["Example instrument"]
          }
        ],
        "horizon": { "key": "intraday", "label": "Intraday" },
        "public_stage": {
          "key": "used_in_product",
          "label": "Used in product",
          "as_of": "2026-06-30"
        },
        "related_products": [
          {
            "slug": "example-expert-advisor",
            "name": "Example Expert Advisor",
            "category": "expert_advisor"
          }
        ],
        "featured": true,
        "display_order": 10,
        "updated_at": "2026-07-10T12:00:00Z",
        "edge_factor": {
          "recent_window_months": 3,
          "long_term_window_months": 12,
          "recent_profit_factor": 1.5,
          "long_term_profit_factor": 1.25,
          "value": 1.2,
          "status": "available",
          "updated_at": "2026-07-10T12:00:00Z"
        },
        "evidence": {
          "availability": "available",
          "evidence_id": "evidence_example_01",
          "mode": "backtest",
          "freshness": "snapshot",
          "label": "Historical evaluation",
          "period": { "start": "2020-01-01", "end": "2026-06-30" },
          "as_of": "2026-07-10T12:00:00Z",
          "delay_minutes": null,
          "metrics": {
            "total_return_pct": 42.5,
            "annualized_return_pct": 5.7,
            "max_drawdown_pct": 8.4,
            "profit_factor": 1.38,
            "trade_count": 482,
            "sharpe_ratio": 1.18,
            "win_rate_pct": 54.8,
            "positive_months_pct": 61.3,
            "return_over_max_drawdown": 5.06
          },
          "methodology_id": "methodology_example_backtest_v1",
          "disclosure": "Fictional shape example. Historical evaluation is not live performance."
        },
        "curve": {
          "availability": "available",
          "basis": "normalized_index",
          "unit": "index_points",
          "base_value": 100,
          "sampling": {
            "source_point_count": 900,
            "returned_point_count": 3,
            "downsampled": true,
            "method": "lttb"
          },
          "points": [
            { "date": "2020-01-01", "value": 100, "drawdown_pct": 0 },
            { "date": "2023-03-01", "value": 118.4, "drawdown_pct": 2.1 },
            { "date": "2026-06-30", "value": 142.5, "drawdown_pct": 0.8 }
          ]
        },
        "correlation_summary": {
          "available": true,
          "peer_count": 9,
          "average_abs_correlation": 0.22,
          "max_abs_correlation": 0.51,
          "data_through": "2026-06-30"
        }
      }
    ],
    "page": {
      "limit": 20,
      "returned_count": 1,
      "total_count": 1,
      "has_more": false,
      "next_cursor": null
    }
  }
}
```

## 9. `GET /strategies/{slug}`

### 9.1 Purpose

Returns expanded, approved evidence for inline disclosure on the strategy
gallery. It does not authorize a new public website route.

### 9.2 Request

```http
GET /api/website/v2/strategies/{slug}
```

No query parameters are accepted.

An unknown, withdrawn, or non-public slug returns the same `404` shape. The API
must not reveal which of those cases applies.

### 9.3 Response schema

```ts
type PublicStrategyDetail = Omit<PublicStrategyCard, "evidence" | "curve"> & {
  evidence: PublicEvidence | null;
  public_notes: string[];
  methodology: {
    id: string;
    label: string;
    summary: string;
  } | null;
  correlation_peers: Array<{
    strategy_slug: string;
    strategy_name: string;
    correlation: number;
    common_month_count: number;
    overlap_start: string;
    overlap_end: string;
    computed_at: string;
  }>;
};
```

`public_notes` are separately approved explanatory notes. They are not copied
from `human_notes`, decision reasons, research notes, or logs.

### 9.4 Shape example

```json
{
  "meta": {
    "contract_version": "2.0",
    "publication_id": "pub_example_20260711",
    "published_at": "2026-07-11T02:00:00Z",
    "data_as_of": "2026-07-10T23:59:59Z",
    "stale_after": "2026-07-18T02:00:00Z",
    "status": "current",
    "request_id": "req_example_strategy_detail"
  },
  "data": {
    "slug": "s-abcdefg",
    "name": "ABCDEFG_EURUSD_M15",
    "kind": "individual_strategy",
    "family": { "key": "trend-following", "label": "Trend Following" },
    "markets": [
      { "key": "foreign-exchange", "label": "Foreign exchange", "instruments": ["Example instrument"] }
    ],
    "horizon": { "key": "intraday", "label": "Intraday" },
    "public_stage": { "key": "used_in_product", "label": "Used in product", "as_of": "2026-06-30" },
    "related_products": [
      { "slug": "example-expert-advisor", "name": "Example Expert Advisor", "category": "expert_advisor" }
    ],
    "featured": true,
    "display_order": 10,
    "updated_at": "2026-07-10T12:00:00Z",
    "edge_factor": {
      "recent_window_months": 3,
      "long_term_window_months": 12,
      "recent_profit_factor": 1.5,
      "long_term_profit_factor": 1.25,
      "value": 1.2,
      "status": "available",
      "updated_at": "2026-07-10T12:00:00Z"
    },
    "correlation_summary": {
      "available": true,
      "peer_count": 1,
      "average_abs_correlation": 0.22,
      "max_abs_correlation": 0.22,
      "data_through": "2026-06-30"
    },
    "evidence": {
      "availability": "available",
      "evidence_id": "evidence_example_01",
      "mode": "backtest",
      "freshness": "snapshot",
      "label": "Historical evaluation",
      "period": { "start": "2020-01-01", "end": "2026-06-30" },
      "as_of": "2026-07-10T12:00:00Z",
      "observed_through": "2026-06-30T23:59:59Z",
      "calculated_at": "2026-07-10T12:00:00Z",
      "stale_after": "2026-08-10T12:00:00Z",
      "delay_minutes": null,
      "scope": "strategy",
      "source": { "provider": "metasignals_pro", "label": "MetaMind historical evaluation" },
      "benchmark": null,
      "performance_basis": {
        "return_basis": "net",
        "fees": "included",
        "costs": "unknown",
        "reinvestment": "included",
        "currency": null,
        "leverage_note": null
      },
      "metrics": {
        "total_return_pct": 42.5,
        "annualized_return_pct": 5.7,
        "max_drawdown_pct": 8.4,
        "profit_factor": 1.38,
        "trade_count": 482,
        "sharpe_ratio": 1.18,
        "win_rate_pct": 54.8,
        "positive_months_pct": 61.3,
        "return_over_max_drawdown": 5.06
      },
      "metric_windows": [
        {
          "key": "full",
          "label": "Full evaluation period",
          "period": { "start": "2020-01-01", "end": "2026-06-30" },
          "metrics": {
            "total_return_pct": 42.5,
            "annualized_return_pct": 5.7,
            "max_drawdown_pct": 8.4,
            "profit_factor": 1.38,
            "trade_count": 482,
            "sharpe_ratio": 1.18,
            "win_rate_pct": 54.8,
            "positive_months_pct": 61.3,
            "return_over_max_drawdown": 5.06
          }
        }
      ],
      "curve": {
        "availability": "available",
        "basis": "normalized_index",
        "unit": "index_points",
        "base_value": 100,
        "sampling": {
          "source_point_count": 900,
          "returned_point_count": 3,
          "downsampled": true,
          "method": "lttb"
        },
        "points": [
          { "date": "2020-01-01", "value": 100, "drawdown_pct": 0 },
          { "date": "2023-03-01", "value": 118.4, "drawdown_pct": 2.1 },
          { "date": "2026-06-30", "value": 142.5, "drawdown_pct": 0.8 }
        ]
      },
      "monthly_returns": {
        "availability": "available",
        "unit": "percent",
        "method": "monthly_net_return",
        "points": [
          { "month": "2026-05", "return_pct": 0.8 },
          { "month": "2026-06", "return_pct": -0.3 }
        ]
      },
      "methodology_id": "methodology_example_backtest_v1",
      "methodology_summary": "Public, outcome-level description of the historical evaluation basis.",
      "assumptions": ["Fictional schema example only."],
      "disclosure": "Historical evaluation is not live performance and does not predict future results."
    },
    "public_notes": ["Fictional schema example only."],
    "methodology": {
      "id": "methodology_example_backtest_v1",
      "label": "Historical evaluation",
      "summary": "Public, outcome-level description of the evidence basis."
    },
    "correlation_peers": [
      {
        "strategy_slug": "s-qrstuvw",
        "strategy_name": "QRSTUVW_XAUUSD_H1",
        "correlation": -0.22,
        "common_month_count": 48,
        "overlap_start": "2022-07-01",
        "overlap_end": "2026-06-30",
        "computed_at": "2026-07-10T12:00:00Z"
      }
    ]
  }
}
```

## 10. `GET /strategy-correlations`

### 10.1 Purpose

Returns a matrix-ready sparse set of pairwise correlations among eligible
public strategies with approved monthly-return evidence. It supports the global
strategy-gallery matrix and a public subset associated with one product. Matrix
eligibility never controls membership in the strategy gallery.

### 10.2 Request

```http
GET /api/website/v2/strategy-correlations
```

Accepted query parameters:

| Parameter | Format | Default | Rules |
| --- | --- | --- | --- |
| `strategy` | Repeatable public strategy slug | deterministic catalog subset described below | Maximum 25. At least 2 when supplied. |
| `product` | One public product slug | none | Selects its public strategy subset. |

`strategy` and `product` are mutually exclusive. The endpoint returns `400` if
both are present.

When neither parameter is supplied, return the first 25 correlation-eligible
strategies by `display_order`, then `slug`; return all when 25 or fewer qualify.
When a product has more than 25 correlation-eligible public components, apply
the same ordering and limit. In either truncated case, `disclosure` must state
that the matrix is a 25-strategy subset and give the total eligible count. A
strategy omitted from this visual subset remains present in `/strategies`.

### 10.3 Public correlation rules

1. Input series are approved monthly return percentages.
2. Method is Pearson correlation over pairwise aligned calendar months.
3. Missing months are handled according to the selected approved monthly series
   methodology; the API does not fill missing public observations at request
   time.
4. At least 12 common months are required for a public cell, even though the
   operational backend can store correlations with less overlap.
5. Values are finite numbers in `[-1, 1]` and rounded to at most four decimal
   places.
6. The diagonal is omitted; the frontend renders it as `1.0`.
7. A missing pair is absent, never represented as zero.
8. Only eligible public individual strategies appear in `strategies` or
   `cells`; strategies without sufficient approved monthly evidence remain in
   the gallery but not the matrix.
9. Current MetaMind correlation series are locked review-evidence series rather
   than a live weekly portfolio estimate. The response must state this through
   `series_policy` and dates.
10. Correlation is similarity context, not proof of profitability or future
    diversification.
11. A monthly point's `month` remains a `YYYY-MM` calendar bucket. It is not an
    observation-through date. Each cell's `overlap_end` is the earliest of the
    last shared bucket's calendar end and both evidence records' actual
    observation boundaries. Matrix `data_through` is the latest cell
    `overlap_end`. Neither field may be later than the publication `built_at`
    date. For example, a `2026-09` bucket observed only through September 20 in
    a September 24 build uses `overlap_end` and `data_through` of `2026-09-20`,
    never `2026-09-30`.

### 10.4 Response schema

```ts
type CorrelationData = {
  matrix_id: string;
  method: "pearson_monthly_return";
  basis: "aligned_monthly_returns";
  series_policy: "approved_review_snapshot";
  minimum_common_months: 12;
  data_through: string;
  computed_at: string;
  strategies: Array<{
    slug: string;
    name: string;
    family: TaxonomyValue;
    display_order: number;
  }>;
  cells: Array<{
    row_slug: string;
    column_slug: string;
    correlation: number;
    common_month_count: number;
    overlap_start: string;
    overlap_end: string;
    computed_at: string;
  }>;
  summary: {
    strategy_count: number;
    expected_pair_count: number;
    available_pair_count: number;
    coverage_pct: number;
    average_correlation: number | null;
    average_abs_correlation: number | null;
    median_abs_correlation: number | null;
    minimum_correlation: number | null;
    maximum_correlation: number | null;
  };
  disclosure: string;
};
```

Each unordered pair appears once. The canonical order is the order of slugs in
the response `strategies` array; `row_slug` precedes `column_slug`.

### 10.5 Shape example

```json
{
  "meta": {
    "contract_version": "2.0",
    "publication_id": "pub_example_20260711",
    "published_at": "2026-07-11T02:00:00Z",
    "data_as_of": "2026-07-10T23:59:59Z",
    "stale_after": "2026-07-18T02:00:00Z",
    "status": "current",
    "request_id": "req_example_correlations"
  },
  "data": {
    "matrix_id": "matrix_example_01",
    "method": "pearson_monthly_return",
    "basis": "aligned_monthly_returns",
    "series_policy": "approved_review_snapshot",
    "minimum_common_months": 12,
    "data_through": "2026-06-30",
    "computed_at": "2026-07-10T12:00:00Z",
    "strategies": [
      {
        "slug": "s-abcdefg",
        "name": "ABCDEFG_EURUSD_M15",
        "family": { "key": "trend-following", "label": "Trend Following" },
        "display_order": 10
      },
      {
        "slug": "s-qrstuvw",
        "name": "QRSTUVW_XAUUSD_H1",
        "family": { "key": "mean-reversion", "label": "Mean Reversion" },
        "display_order": 20
      }
    ],
    "cells": [
      {
        "row_slug": "s-abcdefg",
        "column_slug": "s-qrstuvw",
        "correlation": -0.22,
        "common_month_count": 48,
        "overlap_start": "2022-07-01",
        "overlap_end": "2026-06-30",
        "computed_at": "2026-07-10T12:00:00Z"
      }
    ],
    "summary": {
      "strategy_count": 2,
      "expected_pair_count": 1,
      "available_pair_count": 1,
      "coverage_pct": 100,
      "average_correlation": -0.22,
      "average_abs_correlation": 0.22,
      "median_abs_correlation": 0.22,
      "minimum_correlation": -0.22,
      "maximum_correlation": -0.22
    },
    "disclosure": "Correlation is calculated from aligned approved monthly-return snapshots and does not predict future relationships."
  }
}
```

### 10.6 Portfolios with private components

If a product contains non-public strategies:

- the global matrix excludes them;
- a product-filtered matrix includes only approved public component strategies;
- product detail may return `total_strategy_count` and
  `public_strategy_count`;
- product detail may return approved aggregate correlation statistics over the
  complete portfolio only if the publisher confirms those statistics cannot
  identify private membership;
- private or anonymously numbered component rows are never returned.

## 11. `GET /products`

### 11.1 Purpose

Returns automatically projected eligible MetaMind portfolio wrappers plus any
approved MetaSignals Pro Expert Advisor or Darwinex commercial overrides. An
internal wrapper is published initially as a MetaSignals Pro monitoring record;
commercial availability and destinations remain explicit overrides.

### 11.2 Request

```http
GET /api/website/v2/products
```

Accepted query parameters:

| Parameter | Format | Default | Rules |
| --- | --- | --- | --- |
| `category` | Repeatable `expert_advisor` or `darwinex_portfolio` | none | OR within category. |
| `provider` | Repeatable `metasignals_pro` or `darwinex` | none | OR within provider. |
| `availability` | Repeatable availability key | none | See product availability enum. |
| `construction` | Repeatable construction key | none | `single_strategy`, `multi_strategy`, or `portfolio_system`. |
| `market` | Repeatable taxonomy key | none | Maximum 10 values. |
| `featured` | `true` or `false` | none | Exact boolean text. |
| `sort` | `display_order`, `name`, `updated_at` | `display_order` | Stable sort. |
| `limit` | Integer 1–50 | `20` | Invalid values return `400`. |
| `cursor` | Opaque string | none | Publication and filter specific. |

### 11.3 Product types

```ts
type ProductCategory = "expert_advisor" | "darwinex_portfolio";

type ProductAvailability = {
  key: "available" | "monitoring" | "closed" | "coming_soon";
  label: string;
  as_of: string;
};

type ProductConstruction = {
  kind: "single_strategy" | "multi_strategy" | "portfolio_system";
  label: string;
  total_strategy_count: number;
  public_strategy_count: number;
  public_strategies: Array<{
    slug: string;
    name: string;
    family: TaxonomyValue;
  }>;
  family_distribution: DistributionItem[];
  market_distribution: DistributionItem[];
};
```

Construction semantics:

- `single_strategy`: one underlying strategy.
- `multi_strategy`: more than one strategy, without a published MetaMind portfolio
  wrapper claim.
- `portfolio_system`: maps to an eligible internal `portfolio_ea` or equivalent
  MetaMind-built multi-strategy system.

Construction is a product attribute, not a third product category. The
portfolio page continues to group records into `Expert Advisors` and
`Darwinex portfolios`.

For an automatically projected portfolio wrapper, `public_strategies` contains
its enabled components that independently satisfy section 4.3. Component order,
variant, slot, risk, weight, settings, and comments are never returned. A
candidate, rejected, deleted, suppressed, or otherwise non-public component is
omitted without an anonymous placeholder.

### 11.4 Public destination and media

```ts
type PublicDestination = {
  href: string;
  label: string;
  provider: "metasignals_pro" | "darwinex";
  external: true;
};

type PublicMedia = null | {
  url: string;
  alt: string;
  width: number;
  height: number;
  dominant_color: "blue" | "orange" | "neutral";
};
```

`destination` is nullable while availability is `monitoring`, `closed`, or
`coming_soon`. A product with availability `available` must have a validated
HTTPS destination on an approved host.

Destination URLs are public marketing/shop/provider pages only. They are not
download URLs. The publisher must require HTTPS and an approved host.

Production destination-host allowlist:

```text
metasignalspro.com
www.metasignalspro.com
metamind.metasignalspro.com
darwinex.com
www.darwinex.com
```

Wildcard destination hosts are prohibited. The current publication contains
monitoring products only, so every destination is null.

Media must use an approved MetaSignals Pro/MetaMind public asset host. Remote media
from arbitrary product, broker, or storage domains is rejected. The production
media-host allowlist is currently empty and media publication is disabled.

The production browser-origin allowlist is exactly
`https://metamind.metasignalspro.com`, `https://metasignalspro.com`, and
`https://www.metasignalspro.com`. Backend operations owns the API, destination,
and media allowlists. The MetaSignals Pro product owner must approve any future
commercial product copy, media, or destination before backend operations adds
the exact host and activates a replacement publication.

### 11.5 Product card schema

```ts
type PublicProductCard = {
  slug: string;
  name: string;
  category: ProductCategory;
  category_label: string;
  provider: TaxonomyValue;
  public_summary: string;
  markets: PublicMarket[];
  availability: ProductAvailability;
  destination: PublicDestination | null;
  media: PublicMedia;
  construction: ProductConstruction;
  featured: boolean;
  display_order: number;
  updated_at: string;
  evidence: EvidenceSummary;
  curve: PublicCurve;
};
```

### 11.6 Response schema

```ts
type ProductListData = {
  applied_filters: {
    categories: string[];
    providers: string[];
    availability: string[];
    construction: string[];
    markets: string[];
    featured: boolean | null;
    sort: "display_order" | "name" | "updated_at";
  };
  groups: Array<{
    key: ProductCategory;
    label: string;
    count: number;
  }>;
  items: PublicProductCard[];
  page: PageMeta;
};
```

### 11.7 Shape example

```json
{
  "meta": {
    "contract_version": "2.0",
    "publication_id": "pub_example_20260711",
    "published_at": "2026-07-11T02:00:00Z",
    "data_as_of": "2026-07-10T23:59:59Z",
    "stale_after": "2026-07-18T02:00:00Z",
    "status": "current",
    "request_id": "req_example_products"
  },
  "data": {
    "applied_filters": {
      "categories": [],
      "providers": [],
      "availability": [],
      "construction": [],
      "markets": [],
      "featured": null,
      "sort": "display_order"
    },
    "groups": [
      { "key": "expert_advisor", "label": "Expert Advisors", "count": 1 },
      { "key": "darwinex_portfolio", "label": "Darwinex portfolios", "count": 0 }
    ],
    "items": [
      {
        "slug": "example-expert-advisor",
        "name": "Example Expert Advisor",
        "category": "expert_advisor",
        "category_label": "Expert Advisor",
        "provider": { "key": "metasignals_pro", "label": "MetaSignals Pro" },
        "public_summary": "Fictional product-copy example for the response shape.",
        "markets": [
          { "key": "multi-market", "label": "Multi-market", "instruments": [] }
        ],
        "availability": {
          "key": "available",
          "label": "Available",
          "as_of": "2026-07-10"
        },
        "destination": {
          "href": "https://www.metasignalspro.com/example-product-page",
          "label": "View on MetaSignals Pro",
          "provider": "metasignals_pro",
          "external": true
        },
        "media": null,
        "construction": {
          "kind": "portfolio_system",
          "label": "Portfolio system",
          "total_strategy_count": 10,
          "public_strategy_count": 1,
          "public_strategies": [
            {
              "slug": "s-abcdefg",
              "name": "ABCDEFG_EURUSD_M15",
              "family": { "key": "trend-following", "label": "Trend Following" }
            }
          ],
          "family_distribution": [
            { "key": "trend-following", "label": "Trend Following", "count": 6, "share_pct": 60 },
            { "key": "mean-reversion", "label": "Mean Reversion", "count": 4, "share_pct": 40 }
          ],
          "market_distribution": [
            { "key": "foreign-exchange", "label": "Foreign exchange", "count": 10, "share_pct": 100 }
          ]
        },
        "featured": true,
        "display_order": 10,
        "updated_at": "2026-07-10T12:00:00Z",
        "evidence": {
          "availability": "not_published",
          "evidence_id": null,
          "mode": null,
          "freshness": null,
          "label": null,
          "period": null,
          "as_of": null,
          "delay_minutes": null,
          "metrics": {
            "total_return_pct": null,
            "annualized_return_pct": null,
            "max_drawdown_pct": null,
            "profit_factor": null,
            "trade_count": null,
            "sharpe_ratio": null,
            "win_rate_pct": null,
            "positive_months_pct": null,
            "return_over_max_drawdown": null
          },
          "methodology_id": null,
          "disclosure": null
        },
        "curve": {
          "availability": "not_published",
          "basis": "normalized_index",
          "unit": "index_points",
          "base_value": 100,
          "sampling": {
            "source_point_count": 0,
            "returned_point_count": 0,
            "downsampled": false,
            "method": "none"
          },
          "points": []
        }
      }
    ],
    "page": {
      "limit": 20,
      "returned_count": 1,
      "total_count": 1,
      "has_more": false,
      "next_cursor": null
    }
  }
}
```

## 12. `GET /products/{slug}`

### 12.1 Purpose

Returns approved product evidence and composition for inline expansion on the
portfolio page. It must not reveal purchase data, customer data, account data,
private components, or implementation details.

### 12.2 Request

```http
GET /api/website/v2/products/{slug}
```

No query parameters are accepted.

### 12.3 Response schema

```ts
type PublicProductDetail = Omit<PublicProductCard, "evidence" | "curve"> & {
  evidence: PublicEvidence[];
  primary_evidence_id: string | null;
  public_notes: string[];
  correlation: null | {
    scope: "public_components" | "aggregate_complete_portfolio";
    total_strategy_count: number;
    public_strategy_count: number;
    expected_pair_count: number;
    available_pair_count: number;
    coverage_pct: number;
    average_correlation: number | null;
    average_abs_correlation: number | null;
    maximum_abs_correlation: number | null;
    data_through: string;
    matrix_endpoint: string | null;
    disclosure: string;
  };
};
```

Rules:

- `primary_evidence_id` references one item in `evidence` or is `null`.
- A live/delayed Darwinex track record is a separate evidence record with
  `scope = "product_track_record"`.
- An underlying MetaMind historical evaluation uses
  `scope = "underlying_strategy"`.
- The frontend must not merge metrics across evidence records.
- `matrix_endpoint`, when present, is a relative path of the form
  `/api/website/v2/strategy-correlations?product=<slug>`.
- Composition never returns weights, risk percentages, settings, component
  variants, slot names, magic numbers, account IDs, or broker information.

### 12.4 Shape example

```json
{
  "meta": {
    "contract_version": "2.0",
    "publication_id": "pub_example_20260711",
    "published_at": "2026-07-11T02:00:00Z",
    "data_as_of": "2026-07-10T23:59:59Z",
    "stale_after": "2026-07-18T02:00:00Z",
    "status": "current",
    "request_id": "req_example_product_detail"
  },
  "data": {
    "slug": "example-darwinex-portfolio",
    "name": "Example Darwinex portfolio",
    "category": "darwinex_portfolio",
    "category_label": "Darwinex portfolio",
    "provider": { "key": "darwinex", "label": "Darwinex" },
    "public_summary": "Fictional product-copy example for the response shape.",
    "markets": [
      { "key": "multi-market", "label": "Multi-market", "instruments": [] }
    ],
    "availability": { "key": "monitoring", "label": "Monitoring", "as_of": "2026-07-10" },
    "destination": {
      "href": "https://www.darwinex.com/example-public-page",
      "label": "View on Darwinex",
      "provider": "darwinex",
      "external": true
    },
    "media": null,
    "construction": {
      "kind": "multi_strategy",
      "label": "Multi-strategy",
      "total_strategy_count": 8,
      "public_strategy_count": 2,
      "public_strategies": [
        {
          "slug": "s-abcdefg",
          "name": "ABCDEFG_EURUSD_M15",
          "family": { "key": "trend-following", "label": "Trend Following" }
        },
        {
          "slug": "s-qrstuvw",
          "name": "QRSTUVW_XAUUSD_H1",
          "family": { "key": "mean-reversion", "label": "Mean Reversion" }
        }
      ],
      "family_distribution": [
        { "key": "trend-following", "label": "Trend Following", "count": 4, "share_pct": 50 },
        { "key": "mean-reversion", "label": "Mean Reversion", "count": 4, "share_pct": 50 }
      ],
      "market_distribution": [
        { "key": "multi-market", "label": "Multi-market", "count": 8, "share_pct": 100 }
      ]
    },
    "featured": true,
    "display_order": 20,
    "updated_at": "2026-07-10T12:00:00Z",
    "evidence": [],
    "primary_evidence_id": null,
    "public_notes": ["Fictional schema example only."],
    "correlation": {
      "scope": "public_components",
      "total_strategy_count": 8,
      "public_strategy_count": 2,
      "expected_pair_count": 1,
      "available_pair_count": 1,
      "coverage_pct": 100,
      "average_correlation": -0.22,
      "average_abs_correlation": 0.22,
      "maximum_abs_correlation": 0.22,
      "data_through": "2026-06-30",
      "matrix_endpoint": "/api/website/v2/strategy-correlations?product=example-darwinex-portfolio",
      "disclosure": "The matrix includes public component strategies only."
    }
  }
}
```

## 13. Aggregate research footprint

### 13.1 Purpose

Research-footprint metrics demonstrate MetaMind's scale without exposing current
work, pipeline success rate, private strategies, operational health, or exact
workflow history. They are returned by `GET /overview`, which the existing home
page already consumes. Do not create a duplicate endpoint or make the website
call `/api/agent/work-summary`.

### 13.2 Schema

```ts
type ResearchFootprintMetric = {
  key:
    | "strategies_evaluated"
    | "completed_backtest_runs"
    | "reports_parsed"
    | "review_ready_strategies"
    | "correlation_pairs_analyzed"
    | "portfolio_systems_built"
    | "instruments_covered"
    | "test_months_analyzed";
  label: string;
  value: number;
  unit:
    | "strategies"
    | "runs"
    | "reports"
    | "pairs"
    | "systems"
    | "instruments"
    | "months";
  precision: "exact" | "nearest_10" | "nearest_100" | "nearest_1000";
  through: string; // YYYY-MM-DD
  window: "cumulative";
  definition: string;
};
```

Metric definitions are normative:

| Key | Required label | Reproducible cumulative definition |
| --- | --- | --- |
| `strategies_evaluated` | `Strategies tested` | Exact count of distinct individual strategies that have at least one successfully completed historical evaluation through the cutoff. Failed, cancelled, queued, in-progress, manual-fixture, and portfolio-wrapper records do not count. |
| `completed_backtest_runs` | `Completed evaluation runs` | Count distinct successfully completed historical evaluation runs through the cutoff. Failed, cancelled, queued, and in-progress runs do not count. |
| `test_months_analyzed` | `Test-months analyzed` | Sum the inclusive calendar-month span of every completed evaluation run. Repeated months across different runs intentionally count because this metric represents evaluation workload. |
| `correlation_pairs_analyzed` | `Correlation pairs analyzed` | Count completed unordered strategy-pair correlation calculations that met the source calculation's minimum-data rule. Recalculations count only when stored as a distinct completed calculation; a symmetric pair is never double-counted. |
| `reports_parsed` | `Evaluation reports processed` | Count distinct evaluation reports successfully parsed and accepted through the cutoff. Failed or duplicate parse attempts do not count. |
| `review_ready_strategies` | `Strategies prepared for review` | Count distinct strategies that have ever reached the backend's review-ready milestone through the cutoff. Do not return the current review-ready cohort or a conversion rate. |
| `portfolio_systems_built` | `Portfolio systems built` | Count distinct successfully completed portfolio-system build records through the cutoff; previews, failed builds, and duplicate retries do not count. |
| `instruments_covered` | `Instruments covered` | Count distinct normalized instruments represented across completed evaluations through the cutoff. Broker suffix variants of the same instrument count once. |

If the backend's stored model cannot reproduce one optional definition exactly,
omit that optional metric and document the source gap privately. Do not silently
substitute a similar counter under the same key.

### 13.3 Publication rules

Independent asset/timeframe results do not multiply `strategies_evaluated`:
the source counts distinct individual idea IDs with completed evaluations.
Each completed non-fixture evaluation run contributes separately to
`completed_backtest_runs` and its calendar span to `test_months_analyzed`.
`correlation_pairs_analyzed` counts stored unordered source-series calculations;
different asset-result series may belong to the same idea. These workload
counters do not change the public catalog's one-record-per-idea identity or
combine its performance. Existing cutoff, rounding and provenance rules remain
unchanged.

- A production overview must return these four metrics, in this display order:
  `strategies_evaluated`, `completed_backtest_runs`, `test_months_analyzed`, and
  `correlation_pairs_analyzed`. The current website displays the first four
  footprint records as its research-scale summary.
- `reports_parsed`, `review_ready_strategies`, `portfolio_systems_built`, and
  `instruments_covered` are optional additions after their source calculations
  are verified. Optional metrics follow the four required metrics in that exact
  order.
- These metrics are built in the private publisher, not from live API calls.
- They update no more often than once per day.
- They are delayed at least 24 hours from operational activity.
- `strategies_evaluated` is the sole owner-approved exact private-cohort
  exception in contract 1.1 and later. Its public value must equal the private manifest's
  reproducible raw query result at the same cutoff.
- Other counts involving non-public strategies or runs use at least
  `nearest_10`.
- Counts of 1–9 from other private cohorts are withheld, not rounded to 10;
  this does not apply to the explicit exact `strategies_evaluated` exception.
- `nearest_10`, `nearest_100`, and `nearest_1000` mean the nearest non-negative
  multiple of that increment; exact halfway values round upward. Apply rounding
  once after calculating the raw cumulative count.
- Other exact values are allowed only when every counted item is already public
  or the metric is a non-sensitive taxonomy count such as approved public
  instruments.
- Values are monotonically non-decreasing for cumulative metrics unless the
  definition explicitly changes in a new methodology version.
- Each key appears at most once. Values are finite, non-negative integers after
  applying the declared rounding precision.
- `through` is the UTC cutoff date used by all source queries, not the snapshot
  activation date. All required metrics in one publication should use the same
  `through` date unless a source is older; an older source must retain its true
  cutoff.
- The private publication manifest records the source query/version, raw value,
  rounded public value, cutoff, and calculation timestamp for reproducibility;
  none of those private provenance fields are returned by the API.
- For `strategies_evaluated`, `raw_value`, `public_value`, and the API `value`
  must be identical; there is no public rounding step.
- The definition and precision are returned so the frontend does not imply more
  accuracy than exists.
- Required metrics block activation if their source calculation cannot be
  reproduced. Optional metrics are omitted in that case.

### 13.4 Forbidden aggregates

Do not publish:

- current or recent candidate, failure, rejection, or pass rates;
- current queue depth or work-in-progress count;
- compile, validation, optimization, or model failure counts;
- provider usage, provider identity, prompts, token counts, or spend;
- hourly/daily agent activity timelines;
- latest strategy IDs or names;
- current resource, heartbeat, host, process, database, or control status;
- operator intervention counts or reasons;
- aggregates that can be subtracted across frequent snapshots to infer private
  individual events.

## 14. `GET /methodology`

### 14.1 Purpose

Supplies consistent public definitions for evidence modes, metrics, correlation,
and approved methodology records. The website can render these inline or in
accessible disclosure panels without adding a legal or methodology route.

### 14.2 Request

```http
GET /api/website/v2/methodology
```

No query parameters are accepted.

### 14.3 Response schema

```ts
type MethodologyData = {
  metric_definitions: Array<{
    key: keyof PublicMetrics;
    label: string;
    unit: "percent" | "count" | "ratio";
    direction: "higher_is_not_always_better" | "lower_is_not_always_better" | "context_only";
    definition: string;
  }>;
  evidence_mode_definitions: Array<{
    key: EvidenceMode;
    label: string;
    definition: string;
  }>;
  correlation_definition: {
    method: "pearson_monthly_return";
    label: string;
    definition: string;
    minimum_common_months: 12;
    interpretation: string;
    limitation: string;
  };
  methodologies: Array<{
    id: string;
    label: string;
    evidence_mode: EvidenceMode;
    summary: string;
    return_basis: "gross" | "net" | "unknown";
    fees: "included" | "excluded" | "not_applicable" | "unknown";
    costs: "included" | "excluded" | "not_applicable" | "unknown";
    reinvestment: "included" | "excluded" | "unknown";
    data_frequency: "trade" | "daily" | "monthly" | "provider_defined";
    curve_basis: "normalized_index";
    assumptions: string[];
    limitations: string[];
    disclosure: string;
    effective_from: string;
  }>;
};
```

### 14.4 Shape example

```json
{
  "meta": {
    "contract_version": "2.0",
    "publication_id": "pub_example_20260711",
    "published_at": "2026-07-11T02:00:00Z",
    "data_as_of": "2026-07-10T23:59:59Z",
    "stale_after": "2026-07-18T02:00:00Z",
    "status": "current",
    "request_id": "req_example_methodology"
  },
  "data": {
    "metric_definitions": [
      {
        "key": "profit_factor",
        "label": "Profit factor",
        "unit": "ratio",
        "direction": "higher_is_not_always_better",
        "definition": "Gross profit divided by the absolute value of gross loss for the stated evidence period."
      },
      {
        "key": "max_drawdown_pct",
        "label": "Maximum drawdown",
        "unit": "percent",
        "direction": "lower_is_not_always_better",
        "definition": "Largest peak-to-trough drawdown on the published normalized curve, shown as a positive percentage magnitude."
      },
      {
        "key": "sharpe_ratio",
        "label": "Annualized Sharpe ratio",
        "unit": "ratio",
        "direction": "higher_is_not_always_better",
        "definition": "Annualized mean monthly excess return divided by sample standard deviation, using a 0% annual risk-free rate."
      }
    ],
    "evidence_mode_definitions": [
      {
        "key": "backtest",
        "label": "Backtest",
        "definition": "Historical evaluation; not live performance."
      },
      {
        "key": "live",
        "label": "Live",
        "definition": "Evidence sourced from actual product operation, subject to its stated delay and source."
      }
    ],
    "correlation_definition": {
      "method": "pearson_monthly_return",
      "label": "Monthly-return correlation",
      "definition": "Pearson correlation over aligned approved calendar-month return observations.",
      "minimum_common_months": 12,
      "interpretation": "Values closer to 1 have moved more similarly in the observed sample; values closer to -1 have moved more oppositely.",
      "limitation": "Observed correlation can change and does not guarantee future diversification."
    },
    "methodologies": [
      {
        "id": "methodology_example_backtest_v1",
        "label": "Historical evaluation",
        "evidence_mode": "backtest",
        "summary": "Fictional public methodology shape example.",
        "return_basis": "net",
        "fees": "included",
        "costs": "unknown",
        "reinvestment": "included",
        "data_frequency": "trade",
        "curve_basis": "normalized_index",
        "assumptions": ["Fictional schema example only."],
        "limitations": ["Historical evaluation does not predict future results."],
        "disclosure": "Historical evaluation is not live performance.",
        "effective_from": "2026-07-01"
      }
    ]
  }
}
```

## 15. Metric derivation and unit rules

### 15.1 General rules

- All public metrics are selected or derived during publication, never during a
  website request.
- The publisher uses one immutable evidence source per evidence record.
- A metric is returned only if its source covers the declared period and its
  methodology is approved.
- Values are stored at sufficient precision and rounded only in the public
  projection.
- Percentages are returned as percentage points. `12.5` means `12.5%`, not
  `0.125`.
- Ratios are dimensionless.
- Counts are non-negative integers.
- The API never adds a `%`, currency symbol, thousands separator, or localized
  string.
- The frontend formats values according to the declared unit.

### 15.2 Formulas

Where derived by the publisher:

```text
total_return_pct
  = 100 × (final_normalized_index / initial_normalized_index - 1)

annualized_return_pct
  = 100 × ((final_normalized_index / initial_normalized_index)
      ^ (365.2425 / elapsed_calendar_days) - 1)

curve_drawdown_pct_at_t
  = 100 × (running_peak_t - index_t) / running_peak_t

max_drawdown_pct
  = max(curve_drawdown_pct_at_t) over the published normalized curve

profit_factor
  = gross_profit / abs(gross_loss)

sharpe_ratio
  = mean(monthly_return_pct - monthly_risk_free_pct)
      / sample_stddev(monthly_return_pct - monthly_risk_free_pct) × sqrt(12)

win_rate_pct
  = 100 × profitable_closed_trades / eligible_closed_trades

positive_months_pct
  = 100 × months_with_return_above_zero / eligible_months

return_over_max_drawdown
  = total_return_pct / max_drawdown_pct

edge_factor
  = recent_3m_profit_factor / recent_12m_profit_factor
```

Additional rules:

- `annualized_return_pct` is `null` for periods shorter than 365 calendar days,
  non-positive starting/ending index values, or an unapproved reinvestment
  basis.
- `profit_factor` is `null` when gross loss is missing or zero. It is never
  represented as infinity.
- `win_rate_pct` is `null` when eligible trade count is zero.
- `positive_months_pct` is `null` with fewer than 12 eligible monthly
  observations.
- `return_over_max_drawdown` is `null` when maximum drawdown is zero or missing.
- Public maximum drawdown is the largest non-negative `drawdown_pct` magnitude
  on the exact normalized curve returned with the evidence.
- `sharpe_ratio` is `null` with fewer than 12 calendar months or zero monthly
  excess-return standard deviation. The annual risk-free rate is fixed at 0%
  for contract 2.0 and is declared in the overview distribution metadata.
- Missing months inside the evidence period are explicit 0% no-change returns;
  the publisher never calculates Sharpe from active-trade months alone.
- Current backend `win_rate` values expressed as fractions must be multiplied by
  100 before publication.
- EdgeFactor is `null` unless both inputs are finite and non-negative and the
  12-month denominator is greater than zero. The result is rounded once to at
  most six decimal places.

### 15.3 Curve normalization and sampling

- Choose one approved source value per observation: the publisher must document
  whether the evidence uses balance, equity, or provider index internally.
- Rebase the first valid public observation to exactly `100`.
- Strip intraday timestamps to approved daily observations unless a methodology
  explicitly requires another public frequency.
- Sort ascending and deduplicate dates before sampling.
- Keep first and last points.
- Use Largest-Triangle-Three-Buckets (`lttb`) when downsampling.
- Strategy/product list curves contain at most 500 points.
- Strategy/product detail curves contain at most 2,000 points.
- Never return a local path, storage URI, signed URL, source hash, or artifact
  identifier with a curve.

### 15.4 Metric-window rules

- The primary metrics describe `period`. Curve-derived total return, annualized
  return, and maximum drawdown match the primary curve; profit factor, trade
  count, and win rate match the approved operator source. Contract 2.0 derives
  Sharpe ratio only from the publication-frozen monthly return series; no
  legacy proprietary score is serialized.
- Evidence `metric_windows` allows `full` and `recent_12m` records.
- Contract 1.2 separately exposes only 3-month and 12-month profit factor inside
  `PublicEdgeFactor`. It does not expose a complete 3-month metric window.
- Other operational 3-month fields and all 6-month windows remain private unless
  this contract is versioned again.
- A window is omitted if it is not approved; the API does not backfill it on
  request.
- Windows from different evidence modes are never placed in one evidence record.

### 15.5 Metrics not individually exposed in contract 2.0

These existing or potential values are intentionally excluded from strategy,
product, evidence, and methodology records:

- edge-decay score and any EdgeFactor-derived ranking, threshold, or backfill
  state; only the section 6.12 `PublicEdgeFactor` object is allowed;
- internal ranking and rank;
- standalone quality, recent performance, replacement suitability, stability,
  or deterioration scores;
- total net profit, expected payoff, gross profit, and gross loss in account
  currency;
- account balance, equity, deposit, leverage, and position sizing;
- Sortino, alpha, beta, or other proprietary composite scores.
  Sharpe ratio is the sole exception and is exposed only through the exact
  contract 2.0 method and context defined in sections 6 and 14.

### 15.6 Canonical monthly-return methodology

Contract 2.0 resolves the former conflict by selecting one public method:

1. Within each represented UTC calendar month, sort the normalized balance
   observations by time.
2. Calculate `(last observed balance - first observed balance) / first observed
   balance` and store the result as a fractional return rounded to eight decimal
   places.
3. Record the first balance, last balance, net change, and observation count as
   private provenance; expose only month and percentage return publicly.
4. Complete every missing calendar month inside the evidence period with a 0%
   no-change return before deriving the public normalized curve, Sharpe ratio,
   or correlations.
5. Use source method `first_last_observed_balance_calendar_month_v1` and public
   methodology `methodology_public_monthly_snapshot_v4` only after every stored
   point reproduces its private first/last-balance inputs and the originating
   run retains a parsed equity-curve artifact.
6. Reject legacy-labeled, malformed, duplicate-month, zero-denominator, or
   untraceable series rather than inferring compatibility from an old label.

The 2026-09-24 provenance migration re-attested qualifying historical rows
against those rules. Rows without the required artifact or reproducible private
inputs retain their legacy method and cannot supply contract 2.0 evidence.

## 16. Product evidence rules

- Product evidence is optional. An eligible portfolio wrapper can be published
  as `monitoring` without a destination; commercial `available` state still
  requires approved copy and destination.
- A product curve must not silently reuse an underlying strategy curve. Its
  evidence `scope` and label must say whether it is a product track record or
  underlying strategy evaluation.
- Darwinex data must identify Darwinex as the source, use `mode = "live"` when
  appropriate, and declare `delay_minutes` and `observed_through`.
- If a provider reports its own normalized index, methodology must state that
  basis; the publisher may rebase it to 100 for visual consistency.
- Provider metrics are not merged with MetaMind backtest metrics.
- A product's commercial availability and evidence freshness are separate.
  `availability = "available"` does not mean its evidence is current.
- A shop/provider destination may be returned; a file, EA binary, source bundle,
  report artifact, signed storage URL, or direct download may not.

## 17. Field allowlist and denylist

### 17.1 Allowed

Only fields defined in this contract may be returned. Common allowed source
concepts are:

| Public concept | Rule |
| --- | --- |
| Public slug/name | Strategy slug is `s-<opaque-code>` and strategy name is `<OPAQUE_CODE>_<INSTRUMENT>_<TIMEFRAME>`; neither is derived from the canonical name. Product identity rules are unchanged. |
| Product summary/notes | Generic product copy may be generated or overridden. Strategies have no summary field. |
| Family, market, horizon | Deterministically normalized from canonical family, symbol, and timeframe with optional overrides. |
| Public stage | Assigned by section 6.4 precedence; never return the direct lifecycle status. |
| Product mapping | Enabled wrapper components are named only when independently public. |
| Shop/Darwinex destination | HTTPS marketing destination on approved host. |
| Product media | Public asset with approved alt text and host. |
| Evidence mode, period, basis, disclosure | Required with any public performance evidence. |
| Standard public metrics | Only keys in `PublicMetrics`, with units and methodology. |
| Normalized curve | Rebased/downsampled values only. |
| Monthly return percentage | Month and percentage only. |
| Correlation | Published strategies only, with method, overlap, sample size, and dates. |
| Research footprint | Delayed, reproducible aggregate under section 13; `strategies_evaluated` is exact and the other private workload metrics remain rounded. |
| Sharpe-ratio distribution | Aggregate-only summary and fixed `-1` to `3` histogram from verified publication-frozen monthly returns, including explicit underflow, overflow, and unavailable counts. |
| EdgeFactor | Per-strategy `PF(3m) / PF(12m)` object from the frozen weekly snapshot, with inputs, availability, and timestamp as defined in section 6.12. |

### 17.2 Conditional

| Source concept | Public condition |
| --- | --- |
| Exact instrument | Canonical symbol is normalized and broker-specific suffixes are removed. |
| Exact timeframe | Converted to an approved horizon label unless exact timeframe is intentionally public. |
| Component strategy membership | Every named enabled component is independently public; all implementation configuration is stripped. |
| Complete-portfolio aggregate correlation | Publisher confirms it cannot expose or fingerprint private membership. |
| Recent 12-month metrics | Same approved evidence methodology, complete period, and explicit window label. |
| EdgeFactor inputs | Both PF values come from the same selected weekly snapshot; an available ratio requires a positive 12-month denominator and timestamp. |
| Live provider evidence | Source, delay, observed-through time, methodology, and disclosure are present. |
| Product image | Public rights/approval, dimensions, alt text, and approved host are present. |

### 17.3 Always denied

The serializer and leak tests must reject these concepts regardless of whether a
source response currently contains them:

| Denied category | Examples |
| --- | --- |
| Strategy implementation | `hypothesis`, `rule_summary`, `logic_summary`, entry/exit rules, backbone, tunables, filters, parameters, alpha signature, source code. |
| Internal identifiers | Strategy database ID, variant ID/name, condition ID, run ID, artifact ID, series ID, component ID, decision ID, refresh ID. |
| Internal lifecycle/workflow | Raw lifecycle status, condition status, handling state, failure state, retry state, workflow events, status history, decisions, rejection reasons. |
| Operator data | `human_notes`, approval identity, operator name, operator actions, inbox, corrections, intervention reasons. |
| Source and artifact data | MQ5 URI/hash/file name, manifest, report/equity URI, local path, COS/S3/storage key, signed URL, source verification payload. |
| Raw performance/account data | Trades, tickets, positions, balance, equity, initial deposit, account currency PnL, net PnL, month-start balance, volumes. |
| Portfolio implementation | Component variant, slot name, display slot, risk fraction/percent, weight, settings, magic number, strategy comment, broker/account data. |
| Proprietary scoring | Legacy composite score fields, `edge_decay_score`, EdgeFactor ranking/threshold/backfill state, ranks, quality/replacement/stability/deterioration scores. Only the typed public `sharpe_ratio`, `sharpe_ratio_distribution`, and `edge_factor` fields are allowed. |
| Research/intelligence | Research queries/sources/notes, lessons, similarity evidence, prompts, hidden reasoning, model responses, provider metadata. |
| Runtime/operations | Logs, tool calls/payloads, queue, heartbeat, process/resource/DB status, host/IP/path, costs, token use, health, control mode. |
| Secrets and personal data | Tokens, keys, credentials, DSNs, emails, customer/account data, headers, cookies, request auth. |
| Downloads | Source, report, executable, EA, bundle, raw dataset, or direct file download URLs. |

### 17.4 Recursive forbidden-key guard

Publication validation must recursively reject object keys matching these
case-insensitive patterns, unless an exact public schema key is explicitly
excepted:

```text
password|passwd|secret|token|api[_-]?key|authorization|cookie|dsn
prompt|reasoning|chain[_-]?of[_-]?thought|tool[_-]?payload|log
human[_-]?notes|operator|approved[_-]?by
variant[_-]?id|condition[_-]?id|run[_-]?id|artifact[_-]?id|series[_-]?id
mq5|source[_-]?(uri|path|hash)|manifest[_-]?uri|equity[_-]?curve[_-]?uri
risk[_-]?(percent|fraction)|magic[_-]?number|slot[_-]?name
edge[_-]?(?:factor|decay)|replacement[_-]?suitability
```

The guard supplements, but does not replace, explicit schema serialization.
Only `edge_factor` is excepted from its matching pattern in contract 2.0.
Every field on the private legacy-score blocklist is a hard validation failure
for a new 2.0 publication. The offline rollback reader retains explicit legacy
support for immutable 1.x snapshots only.

## 18. Validation rules

The publisher must reject a draft publication when any of these fail.

### 18.1 Record validation

- Slugs match the public slug pattern and are unique per entity type.
- Names are 1–120 characters.
- Strategy objects contain no summary or implementation-text field. Product
  summaries, when present, are 20–500 characters.
- Public notes and assumptions are individually at most 300 characters.
- No public text contains HTML, control characters, or secret-like assignments.
- `display_order` is an integer from 0 to 100000.
- Dates and timestamps are valid and chronologically consistent.
- `data_as_of <= published_at < stale_after` at activation.
- Every public product and strategy cross-reference resolves within the same
  publication.
- Every evidence `methodology_id` resolves in the same publication.
- Featured slugs resolve and are public.
- Product category, provider, and destination provider agree.
- Products marked `available` have a destination; every present destination
  uses HTTPS and an exact approved host.
- Media dimensions are positive integers and media host is approved.
- Contract 2.0 requires the seven ordered Sharpe-ratio buckets and the
  `continuous_histogram` with fixed -1 to 3 scale, 0.5-width
  lower-inclusive/upper-exclusive bins, and explicit below--1 and 3-plus counts.
  Bucket and chart counts reconcile to `computed_strategy_count`; all shares use
  computed strategies as the denominator.
- The Sharpe distribution declares monthly frequency, 12-period annualization,
  a 0% annual risk-free rate, and a 12-month minimum.
- Contract 1.2 and later require `edge_factor` on every strategy card and detail, and the
  two representations must match exactly within one publication.
- Available EdgeFactor equals `recent_profit_factor / long_term_profit_factor`
  rounded to at most six decimals, has a positive denominator, and includes its
  weekly snapshot timestamp.
- Missing inputs or a non-positive 12-month denominator require
  `status = "unavailable"` and `value = null`; unavailable is never serialized
  as zero.

### 18.2 Evidence validation

- Evidence mode and freshness are valid separate enums.
- `period.start <= period.end <= observed_through <= calculated_at` after
  date/timestamp normalization.
- At least one disclosure is present for any available evidence.
- `delay_minutes` is a non-negative integer for delayed evidence and `null` for
  snapshots unless the source requires it.
- Every numeric value is finite.
- Percent metrics use percentage points.
- `max_drawdown_pct >= 0`.
- `0 <= win_rate_pct <= 100` when present.
- `0 <= positive_months_pct <= 100` when present.
- `profit_factor >= 0` when present.
- `trade_count` is a non-negative integer.
- Contract 2.0 metric objects always contain `sharpe_ratio`. Each non-null
  Sharpe value reproduces the published complete calendar-month series using
  the section 15.2 formula within rounding tolerance; unavailable inputs yield
  an explicit `null`.
- Curve points are ascending, unique by date, and within the evidence period.
- A curve with `availability = "available"` has at least two points and begins
  at `base_value = 100` after rounding tolerance.
- Drawdown values are recalculated and checked against the normalized curve.
- Monthly return months are ascending, unique, and within the evidence period.
- Curve-derived total return, annualized return, and positive-month metrics
  match the published curve/monthly series within documented rounding
  tolerance. Operator-selected metrics match the frozen primary source.
- Source point counts and returned point counts agree with sampling metadata.

### 18.3 Correlation validation

- Every matrix strategy exists in the public strategy snapshot.
- No `portfolio_ea`/portfolio wrapper appears as a matrix strategy.
- No pair is duplicated or self-referential.
- `-1 <= correlation <= 1`.
- `common_month_count >= 12`.
- Overlap dates match the approved input series.
- Available pair count equals `cells.length`.
- Expected pair count is `n × (n - 1) / 2`.
- Coverage percentage and summary statistics are recalculated during validation.
- Missing pairs are absent, not zero-filled.

### 18.4 Distribution validation

- Counts are non-negative integers.
- Distribution counts equal their declared public total where buckets are
  exhaustive.
- Share percentages are recalculated from counts.
- Private aggregates meet minimum cohort, delay, and rounding rules.

## 19. Caching, consistency, and availability

### 19.1 Required response headers

Successful responses include:

```http
Cache-Control: public, max-age=60, s-maxage=43200, stale-while-revalidate=86400
ETag: "<strong-etag-for-publication-path-query>"
Last-Modified: <publication activation HTTP date>
Vary: Accept-Encoding
X-Request-Id: <same request_id as envelope>
```

The ETag covers the publication ID, path, normalized query, and response body.

### 19.2 Conditional requests

- `If-None-Match` with the current ETag returns `304` and no body.
- A `304` includes `ETag`, `Cache-Control`, `Last-Modified`, and `X-Request-Id`.
- Conditional requests do not touch operational data.

### 19.3 Snapshot consistency

- All endpoints resolve one active `publication_id` at request start.
- No response contains records from two publication IDs.
- List cursors embed or reference their publication ID.
- Overview totals, list records, detail records, mappings, methodology, and
  matrices must agree within a publication.
- The API may continue serving a stale last-known-good publication during a
  publisher or operational backend outage.

### 19.4 Frontend caching expectation

The MetaMind Next.js server should fetch these endpoints server-side and may
revalidate approximately every 12 hours. Revalidation is demand-driven, so the
first request after expiry may initiate regeneration. It should use the last
successfully validated response during a transient API failure. It must not turn
a stale or missing response into invented metrics.

### 19.5 Availability behavior

- `200`: a current, delayed, or stale approved snapshot exists.
- `304`: the client's representation is current.
- `503`: no valid approved snapshot is available at all.
- Operational research-system downtime does not produce `503` while a valid public
  snapshot remains available.

## 20. Error contract

Errors use RFC 9457-style Problem Details and do not use the success envelope.

```ts
type WebsiteApiProblem = {
  type: string;       // stable documentation URI or `about:blank`
  title: string;
  status: number;
  code:
    | "invalid_request"
    | "invalid_filter"
    | "invalid_cursor"
    | "publication_changed"
    | "not_found"
    | "rate_limited"
    | "snapshot_unavailable"
    | "internal_error";
  detail: string;     // public-safe; no internal exception text
  instance: string;   // request path, without secrets
  request_id: string;
  retry_after_seconds?: number;
};
```

Example:

```json
{
  "type": "https://metamind.metasignalspro.com/problems/invalid-filter",
  "title": "Invalid filter",
  "status": 400,
  "code": "invalid_filter",
  "detail": "stage must be one of: validated, used_in_product, monitored, archived.",
  "instance": "/api/website/v2/strategies",
  "request_id": "req_example_error"
}
```

Status rules:

| Status | Use |
| --- | --- |
| `400` | Invalid or unknown query parameter/value. |
| `404` | Unknown, withdrawn, or non-public slug. |
| `409` | Cursor belongs to another publication or filter set. |
| `429` | Rate limit exceeded; include `Retry-After`. |
| `500` | Unexpected public API failure; generic detail only. |
| `503` | No valid approved publication exists; include bounded retry guidance. |

Error bodies and logs must never contain SQL, stack traces, filesystem paths,
storage URIs, tokens, management hosts, internal IDs, or source data.

## 21. Security and abuse controls

### 21.1 Authentication and network boundary

Website publication data is public and v2 endpoints may be unauthenticated.
Public status does not
remove the need for a separate read model.

A deployment may additionally require a distinct, read-only website-service
bearer token for server-to-server access. If used, that credential authorizes
only `/api/website/v2` and is never sent to the browser. It must be unrelated to
and unable to authorize the management API.

- The public API must not accept a management token.
- The website must not embed a management token in server or client code.
- The public API service must not share management-API authorization middleware
  in a way that permits route confusion.
- Route matching must ensure `/api/website/v2` cannot fall through to `/api/db`,
  `/api/logs`, or another management handler.
- Production management routes should remain network-restricted as well as
  authenticated.

### 21.2 CORS

Allow browser origins only when direct browser access is intended:

```text
https://metamind.metasignalspro.com
https://metasignalspro.com
https://www.metasignalspro.com
```

Local development origins may be configured outside production. CORS is not an
access-control boundary because the data is public.

### 21.3 Rate and size limits

Recommended defaults per client IP or edge identity:

- 120 requests per minute sustained;
- burst of 30 requests per 10 seconds;
- maximum response body 2 MiB;
- maximum 25 strategies in a correlation matrix;
- maximum 50 list records;
- maximum 500 list-curve points per record;
- maximum 2,000 detail-curve points per record.

Return `429` rather than degrading to a management or dynamically computed
response.

### 21.4 Content safety

- Serialize from typed public records, not `{ ...row }` spreads.
- Reject unknown fields at the publication boundary.
- Escape all public text at render time even though HTML is rejected.
- Do not follow or fetch public destination/media URLs during an API request.
- The publisher validates URLs with a parsed URL object, exact protocol, exact
  hostname allowlist, and no embedded credentials.
- Secrets scanning and forbidden-key scanning run on the complete serialized
  snapshot before approval.

## 22. Versioning and compatibility

- The path major version is `v2`.
- `meta.contract_version` is `2.0` for the public Sharpe-ratio revision.
- Pre-launch revision note: strategy `public_summary` was removed and monitoring
  product `destination` became nullable before the public frontend integration
  was released. Frontend implementations must use the schemas in sections 8,
  9, 11, and 12 rather than the superseded draft shape. This one-time revision
  does not establish a post-launch compatibility exception.
- Contract 1.1 makes `strategies_evaluated` exact and requires
  `strategy_summary.robust_factor_distribution`. Contract 1.0 snapshots remain
  readable only as rollback targets.
- Contract 1.2 requires the section 6.12 `edge_factor` object on every strategy
  card and detail. Contract 1.1 snapshots remain readable as rollback targets.
- Contract 1.3 adds `PublicMetrics.robust_factor`, corrects the RF formula and
  aggregate buckets, makes operator source precedence authoritative, and fixes
  portfolio-wrapper evidence identity. Contract 1.0-1.2 snapshots remain
  readable as rollback targets.
- Contract 1.4 adds the required chart-ready `continuous_histogram` under the RF
  distribution without removing the contract 1.3 buckets. Contract 1.0-1.3
  snapshots remain readable as rollback targets.
- Contract 1.5 replaces canonical strategy names and name-derived strategy slugs
  with stable opaque codes while retaining the public instrument and timeframe
  in the display name. Contract 1.0-1.4 snapshots remain readable as rollback
  targets.
- Contract 2.0 retires the prior public composite metric fields, adds
  `sharpe_ratio` and `sharpe_ratio_distribution`, completes missing calendar
  months with 0% returns, and uses methodology
  `methodology_public_monthly_snapshot_v4`. Every newly built publication uses
  2.0 and is served at `/api/website/v2`.
- Additive optional fields may increment the minor version.
- Existing enum additions are additive only when clients are required to treat
  unknown values as a visible generic label. Otherwise, add a new major version.
- Removing or renaming fields, changing units, changing metric meaning, changing
  correlation method, or changing nullability requires `v2`.
- Methodology meaning changes require a new `methodology_id`, even when the API
  contract version does not change.
- Before 2.0 activation, the active 1.x snapshot remains available at v1 and v2
  returns 404. Activate 2.0 only after the frontend is deployed against v2; the
  cutover is atomic, after which v1 returns 404 rather than serving mixed metric
  semantics. The scheduled publisher holds a contract-major change as a
  `contract_upgrade_pending` draft; the deliberate cutover command must include
  `--activate --allow-contract-upgrade --approved-by <identity>`. Immutable 1.x
  snapshots remain available for operator rollback.

## 23. Backend acceptance tests

The website API is not ready until all tests below pass against a production-like
snapshot.

### 23.1 Boundary and side-effect tests

- [ ] Public routes are implemented separately from management route handlers.
- [ ] The public service/database role cannot select operational private tables.
- [ ] Repeating every GET leaves operational DB row counts, timestamps, queues,
      files, and job state unchanged.
- [ ] `GET /strategies` never triggers the management performance-gallery
      auto-backfill behavior.
- [ ] Missing/stale EdgeFactor remains publication-frozen and never schedules a
      weekly-evidence refresh from a public GET.
- [ ] Public requests succeed while the operational database is unavailable, as
      long as an approved snapshot exists.
- [ ] No public route accepts management POST/PATCH/DELETE semantics.

### 23.2 Schema tests

- [ ] Every success response validates against the exact endpoint schema.
- [ ] Every error validates against `WebsiteApiProblem`.
- [ ] Unknown query parameters and values return `400`.
- [ ] All unavailable numeric values are `null`, never strings or fake zeros.
- [ ] All dates/timestamps and units follow this contract.
- [ ] Curve and monthly-return ordering, bounds, and sample metadata validate.
- [ ] Strategy and product cross-references resolve inside one publication.

### 23.3 Leak-prevention tests

- [ ] Recursive forbidden-key scanning passes for every response and error.
- [ ] Seeded canary secrets in management/source/operator records never appear in
      public snapshots or API responses.
- [ ] Seeded filesystem paths, COS/storage URIs, signed URLs, source hashes, MQ5
      names, and internal IDs never appear.
- [ ] Logic, rule, hypothesis, parameter, filter, human-note, decision, lesson,
      prompt, research, and log canaries never appear.
- [ ] Raw trade, balance, equity, account, component risk, and portfolio setting
      canaries never appear.
- [ ] Candidate/rejected, deleted, wrapper, and documented exceptionally
      suppressed records return `404` and never affect public distributions
      except approved rounded research-footprint metrics.
- [ ] Internal lifecycle values and exceptional suppression reasons never
      appear in public responses.

### 23.4 Publication tests

- [ ] A draft cannot become active without approval and all validations.
- [ ] Activation is atomic across overview, strategies, products, methodology,
      mappings, and correlation.
- [ ] A failed build leaves the current active publication unchanged.
- [ ] Rollback restores one complete prior publication.
- [ ] A fixture containing every supported lifecycle state proves that every
      eligible individual strategy is published exactly once and only
      candidate/rejected/deleted/wrapper records are excluded.
- [ ] The union of all unfiltered `/strategies` pages equals the private
      eligibility set after documented exceptional suppressions; the test must
      include more than 50 eligible records.
- [ ] `overview.strategy_summary.published_count`, unfiltered
      `/strategies.data.page.total_count`, and the paginated item count agree.
- [ ] Sharpe-ratio `total_strategy_count` equals those same complete catalog
      counts, including strategies whose formula inputs are unavailable.
- [ ] Missing evidence produces an unavailable evidence state without removing
      the eligible strategy.
- [ ] Missing optional override metadata does not shrink the catalog; missing
      internal identity, private publication identity, family, symbol, or timeframe fails the
      draft with private actionable detail.
- [ ] Strategy codes and slugs remain stable across canonical-name and name-override
      changes, are unique, and never serialize an internal ID or canonical name.
- [ ] Strategy list/detail objects contain no `public_summary`, `rule_summary`,
      `logic_summary`, hypothesis, notes, or implementation-text field.
- [ ] Every contract 1.2-or-later strategy card/detail pair contains the same typed
      EdgeFactor state from one frozen weekly snapshot.
- [ ] Exceptional suppression requires a private reason and approver and is
      visible in the private publication diff.
- [ ] Withdrawing a product or exceptionally suppressing a strategy removes all
      affected list, detail, featured, mapping, and matrix references in the
      same activation.
- [ ] Cursors from a superseded publication return `409 publication_changed`.

### 23.5 Evidence and metric tests

- [ ] Percent fraction inputs, including current backend win rate, normalize to
      percentage points.
- [ ] Curve-derived metrics recalculate from the published normalized
      curve/monthly series, while operator-selected metrics reproduce the
      operator performance-gallery source within rounding tolerance.
- [ ] Profit factor never returns infinity.
- [ ] Annualized return is null for periods under one year.
- [ ] Evidence always includes mode, freshness, period, source, basis,
      methodology, as-of, and disclosure.
- [ ] Backtest and live evidence remain separate records.
- [ ] Absolute balances, equity, deposits, and PnL do not appear.
- [ ] List/detail curve point limits and LTTB metadata are enforced.
- [ ] Production `/overview` returns the four required research-footprint keys
      once each and in the order specified by section 13.3.
- [ ] Every research-footprint raw count is reproducible from its recorded
      private source query/version and cutoff.
- [ ] `strategies_evaluated` uses `precision = "exact"` and equals its raw
      reproducible source count at the same cutoff.
- [ ] Other required private-cohort values are delayed, rounded, and labeled with the
      matching `precision`; values from 1–9 block activation rather than being
      rounded up.
- [ ] Sharpe values reproduce the complete published monthly-return series with
      arithmetic mean, sample standard deviation, 0% risk-free rate, and
      `sqrt(12)` annualization.
- [ ] Sharpe-ratio computed plus unavailable equals total; bucket counts sum
      to computed; shares use computed as the denominator.
- [ ] Empty and partial evidence fixtures produce zero-count buckets and
      explicit unavailable counts without treating unavailable inputs as zero.
- [ ] Every contract 2.0 strategy and portfolio evidence metric object contains
      `sharpe_ratio`; unavailable evidence contains an
      explicit `null`.
- [ ] Available EdgeFactor reproduces `PF(3m) / PF(12m)` to six decimals from
      the selected stored weekly snapshot and exposes neither refresh actions
      nor ranking thresholds.
- [ ] Null/missing inputs and non-positive PF(12m) produce unavailable status
      with a null value, including partial-input fixtures.
- [ ] `edge_decay_score` and other internal scoring fields remain rejected by
      recursive leak validation.
- [ ] Failed, cancelled, queued, in-progress, and duplicate work is excluded as
      specified by the metric definitions.

### 23.6 Correlation tests

- [ ] Only public individual strategies appear.
- [ ] With more than 25 correlation-eligible strategies, the unfiltered matrix
      returns the deterministic first 25, discloses truncation and total
      eligibility, and does not change `/strategies` membership.
- [ ] Every returned pair has at least 12 common months.
- [ ] Every value is in `[-1, 1]` and every overlap/sample count is present.
- [ ] `overlap_end` and matrix `data_through` reproduce actual evidence
      observation boundaries and are never later than publication `built_at`.
- [ ] A partial current-month fixture keeps its `YYYY-MM` monthly bucket while
      `overlap_end` and `data_through` stop on the last observed date.
- [ ] Missing pairs are absent rather than zero.
- [ ] Diagonal cells are absent.
- [ ] Pair counts, coverage, average, absolute average, median, min, and max
      recalculate exactly within rounding tolerance.
- [ ] Product-filtered matrices never reveal private component identity.

### 23.7 HTTP/cache/error tests

- [ ] ETag changes when representation changes and remains stable otherwise.
- [ ] `If-None-Match` returns a bodyless `304` with required headers.
- [ ] Cache-Control and Last-Modified are present.
- [ ] Stale last-known-good snapshots return `200` with `meta.status = "stale"`.
- [ ] `503` occurs only when no valid snapshot exists.
- [ ] Errors contain no internal exception, SQL, path, host, or identifier.
- [ ] Rate limiting returns `429` with `Retry-After`.
- [ ] Response payloads stay below size limits.

### 23.8 Link and catalog tests

- [ ] Every present product destination is HTTPS and on an exact approved host;
      `available` products cannot have a null destination.
- [ ] No destination is a direct file/download URL.
- [ ] Media hosts, dimensions, and alt text validate.
- [ ] Eligible `portfolio_ea` wrappers project as monitoring Expert Advisor
      products; optional commercial overrides may change availability,
      destination, media, or an explicitly supported category.
- [ ] Automatic product composition names only enabled components that are
      independently public and never exposes component configuration.
- [ ] `portfolio_system` remains a construction kind, not a third product group.

## 24. Frontend consumption requirements

These requirements keep the existing website ready for the contract without
expanding page scope.

### Home `/`

- Fetch `/overview`, then fetch only the featured strategy/product records
  needed for the page.
- Fetch `/methodology` only when it is needed to label evidence attached to
  those featured records.
- Assemble `/overview`, featured strategies, featured products, and methodology
  from one `publication_id`. If publication activation occurs during assembly,
  retry the complete group without the data cache; never render a mixed-version
  home page.
- Use research-footprint values only with their returned precision and through
  date.
- Render `strategies_evaluated` as an exact integer when contract 1.1 or later returns
  `precision = "exact"`; do not retain the approximation symbol from contract
  1.0 behavior.
- Render `strategy_summary.sharpe_ratio_distribution`. For contract 2.0, plot
  `continuous_histogram.bins` in returned order using `plot_value` on the x-axis
  and either `count` or `share_pct` consistently on the y-axis; set the x-domain
  from `scale.min` through `scale.max`. Surface underflow/overflow separately
  when non-zero. Do not fold them into endpoint bins, smooth a synthetic density,
  or derive the histogram from `/strategies` records. The original `buckets`
  remain available for older presentations and rollback compatibility.
- Do not show live agent status or recent activity.
- If overview is unavailable, show stable explanatory content rather than fake
  counters.

#### Cinematic hero and illustrative terminal

- The vintage-computer scene, screen zoom, task rows, terminal cursor, and
  progress treatment are frontend-authored illustration. They are not fields
  in this API and must not cause a new endpoint to be added.
- Task-shaped labels such as build, evidence review, or human review are
  approved high-level lifecycle copy only. Any displayed `queued`, `running`,
  `complete`, percentage, progress bar, or terminal prompt is static or driven
  solely by local scroll position; it never represents current backend work.
- The terminal must be visibly labeled `Illustrative` and `public-safe` in
  words. `meta.status` may appear separately only as publication freshness and
  must not be presented as agent, task, service, execution, or system status.
- The animation must not call, poll, stream, proxy, or derive content from
  `/api/agent/work-summary`, management endpoints, logs, queues, WebSockets,
  server-sent events, or any other operational source.
- Illustrative terminal copy must not contain invented trades, performance,
  strategy rules, parameters, private research, prompts, reasoning, tools,
  customer data, or raw logs. It may summarize the public lifecycle boundary:
  research only, no brokerage/execution connection, and human approval required.
- API unavailability changes the separate freshness/fallback treatment, not the
  fictional progress of the illustration. The terminal remains stable and does
  not synthesize replacement records or metrics.

### Strategies `/strategies`

- Render the summary/distribution layer from `/overview` and public filters from
  `/strategies`.
- Follow cursor pagination until `has_more` is false; the default page size is
  not a gallery-size limit.
- Add filters only when the gallery size makes them useful; the API supports
  them from launch.
- Show only public standard metrics and the normalized curve.
- Render `evidence.metrics.sharpe_ratio` as “Annualized Sharpe ratio” when
  present. Do not calculate Sharpe or primary maximum drawdown in the frontend.
- Render `edge_factor.value` only when `status = "available"`; label it as
  `PF(3m) / PF(12m)` and retain the snapshot timestamp in the expanded context.
- When EdgeFactor is unavailable, show a neutral unavailable state rather than
  zero, infinity, or a client-calculated fallback.
- Do not render, infer, or request strategy descriptions, rule summaries, logic
  summaries, hypotheses, or implementation copy; those fields do not exist.
- Use an inline native disclosure/expansion to load `/strategies/{slug}`; do not
  create a new route solely because the endpoint exists.
- Do not render the unfiltered all-strategy correlation matrix; it becomes
  unreadable as the catalog grows.
- Always show evidence mode, period, as-of date, and disclosure near metrics.

### Portfolio `/portfolio`

- Build visible groups from product `category`: Expert Advisors and Darwinex
  portfolios.
- Treat `destination = null` as expected for monitoring products and hide the
  commercial call-to-action until a destination is supplied.
- Show `construction.kind` within a product, including the distinction between
  single-strategy, multi-strategy, and portfolio-system construction.
- Do not create a third top-level “portfolio EA” category from internal backend
  family.
- Use `/products/{slug}` for inline evidence/composition expansion.
- Product cards use `card.evidence.metrics`; expanded products select the
  evidence record referenced by `primary_evidence_id`. Do not merge records.
- Apply the same PF, trades, RF, maximum-drawdown, and win-rate presentation and
  null handling to available portfolio evidence as to strategy evidence.
- At the bottom of each expanded product, render the product-filtered matrix
  from `/strategy-correlations?product=<slug>`. On narrow screens, use a ranked
  pair list rather than shrinking the matrix.
- Keep a product track record visibly separate from underlying-strategy
  backtests.
- Product CTAs use only a returned destination and are hidden when
  `destination` is `null`.

### Failure and placeholder behavior

- Fetch from Server Components or other server-only data access by default.
- Validate responses before rendering.
- If the API is not configured during preparation, render the contract's
  taxonomy, evidence-channel, and construction schema without strategy/product
  records or performance values. Endpoint tests may still use clearly marked
  fictional fixtures outside the public page UI.
- Never silently relabel an illustrative curve as backtest, simulated, paper,
  delayed, or live evidence.
- Hide an optional metric/section when it is null or unavailable; never invent a
  zero.
- Preserve `noindex` until real records, disclosures, links, and launch approval
  are complete.

## 25. Rollout plan

### Phase 0 — decisions and inventory

- Confirm the public API origin.
- Approve exact destination and media host allowlists.
- Approve public family, market, horizon, stage, product availability, and
  construction taxonomies.
- Approve metric/disclosure language and evidence selection policy.
- Inventory every eligible individual strategy and portfolio wrapper; verify
  canonical name, family, symbol, timeframe, and stable slug coverage.

### Phase 1 — publication storage

- Add immutable publication storage and one active-publication pointer.
- Add persistent public identity records and optional operator-controlled
  overrides without duplicating required canonical presentation fields.
- Give the public API a least-privilege read role.
- Implement typed serializers and JSON schemas.

### Phase 2 — private publisher

- Implement deterministic strategy/product eligibility, persistent slug
  allocation, automatic taxonomy projection, and fail closed only when a
  required canonical input cannot be normalized safely.
- Map approved operational evidence into the public metric and curve schemas.
- Calculate and persist the four required delayed research-footprint metrics.
- Publish the owner-approved exact strategies-tested count and calculate the
  aggregate Sharpe-ratio histogram from approved frozen monthly returns.
- Build monthly returns and correlations offline.
- Implement taxonomy normalization, link validation, leak scanning, and
  publication diffs.
- Implement approval, activation, withdrawal, and rollback.

### Phase 3 — API endpoints

- Implement `/overview`, `/strategies`, `/strategies/{slug}`,
  `/strategy-correlations`, `/products`, `/products/{slug}`, and `/methodology`.
- Add headers, conditional requests, rate limits, sanitized errors, and payload
  limits.
- Prove all GETs are side-effect-free.

### Phase 4 — first approved snapshot

- Verify automatic strategy projections contain no summary/logic fields and
  validate automatically projected wrapper products.
- Validate deterministic evidence selection and any explicit overrides.
- Add complete evidence context and disclosures.
- Add product catalog, media, and destinations.
- Review a serialized snapshot manually before activation.

### Phase 5 — frontend integration

- Add contract types and server-only fetching.
- Replace the non-performance publication-schema view only after validated API
  records exist.
- Add aggregate/distribution and correlation presentation to the existing page
  layouts.
- Render the contract 2.0 Sharpe-ratio histogram and remove the
  strategies-tested approximation only when the API declares exact precision.
- Add EdgeFactor to strategy cards/details for contract 1.2 using the typed
  availability behavior in sections 6.12 and 24.
- Retain curve-aligned drawdown plus operator-aligned PF/trade-count/win-rate;
  use the backend-calculated Sharpe ratio and never derive primary metrics in
  the frontend.
- Render the contract 2.0 Sharpe continuous graph from the backend-provided
  fixed -1 to 3 histogram and its explicit underflow/overflow states.
- Test empty, partial, stale, delayed, and full evidence states.

### Phase 6 — launch and operation

- Run every acceptance test in section 23.
- Complete responsive, accessibility, disclosure, and link QA.
- Keep the last known good publication available at the edge.
- Monitor error rate, response size, cache hit rate, and publication age without
  exposing operational telemetry publicly.
- Remove `noindex` only after content, performance evidence, disclosures, and
  launch approval are complete.

## 26. Implementation readiness checklist

The backend implementation and canonical monthly-return methodology are
approved for production. The completed readiness record is:

- [x] Stable opaque public strategy code/slug and persistent product identity.
- [x] Automatic opaque strategy name, family, market, horizon, stage, and ordering.
- [x] No strategy summary, rule, logic, or implementation text in the contract.
- [x] Versioned deterministic evidence selection frozen per publication.
- [x] Active performance disclosure text and methodology descriptions are
      frozen in the approved publication; the MetaSignals Pro publication
      owner owns future wording changes.
- [x] Enabled public portfolio-component mappings generated automatically.
- [x] All active products are monitoring-only and publish no images or
      destinations. The MetaSignals Pro product owner owns future commercial
      approval and backend operations owns enforcement.
- [x] Four required aggregate research-footprint metrics selected; optional
      metrics require reproducible backend sources.
- [x] Exact strategies-tested provenance and Sharpe-ratio distribution defined
      and validated from frozen monthly returns in contract 2.0.
- [x] Chart-ready Sharpe histogram defined and validated on the -1 to 3 display
      scale with explicit underflow and overflow.
- [x] Operator-compatible, publication-frozen public EdgeFactor defined and
      validated for every contract 1.2 strategy.
- [x] Operator-compatible primary performance metrics and portfolio evidence
      identity defined and validated for contract 1.3.
- [x] Exact production API and destination allowlists are recorded in section
      11.4; the media allowlist is empty. Backend operations owns these lists.
- [x] Publication `pub_runtime_20260924074900_d43fb4994988` was approved by
      `user-approved-backend-alignment-round-2`. MetaMind backend operations is
      the rollback owner; retained rollback target
      `pub_runtime_20260923023922_44d596e50905` is internal-only.

The approved monthly-return methodology is
`methodology_public_monthly_snapshot_v4` as defined in section 15.6. Fictional
test fixtures must never be activated as public production data.
