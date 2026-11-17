# Operator dashboard API contract

Status: internal implementation contract  
Contract version: `2.9`  
Last updated: 2026-11-07  
Backend reference: `services/management_api/server.mjs`; frontend handoff: `FRONTEND_ASSET_RESULTS_ALIGNMENT.md`  
Scope: portfolio deletion, portfolio-EA rebalance lifecycle, paged portfolio gallery, and dashboard read models

## Portfolio deletion (MQL5 EA and Darwinex)

```http
DELETE /api/portfolio-eas/{portfolio_strategy_id}
DELETE /api/ui/portfolio-eas/{portfolio_strategy_id}
Authorization: Bearer {management_token}
Content-Type: application/json

{
  "reason": "Operator removed this portfolio.",
  "approved_by": "operator_name"
}
```

Both routes are aliases and use the existing management bearer-token and IP
authorization. Send the portfolio's `strategy_id` from its table/gallery row.
`reason` must be a string of at least five non-padding characters and
`approved_by` a nonempty string. The JSON body is required.

This permanently deletes the portfolio wrapper from PostgreSQL. It supports
both MQL5 EA products (including single-component products) and Darwinex
portfolios whose `strategy_family` is `portfolio_ea`, at any lifecycle status.
Individual strategies cannot be deleted through this endpoint. A name, ID
prefix, or frontend classification alone does not grant deletion eligibility.

Success is `200 OK`, returned only after the transaction commits:

```json
{
  "ok": true,
  "status": "deleted",
  "portfolio_strategy_id": "DarwinexPortfolio1",
  "portfolio_name": "Darwinex Portfolio 1",
  "previous_status": "active",
  "deleted": true,
  "already_deleted": false,
  "deleted_at": "2026-11-07T08:00:00.000Z",
  "approved_by": "operator_name",
  "reason": "Operator removed this portfolio.",
  "portfolio_status_sync": {},
  "workflow_event_id": "portfolio_deleted_...",
  "portfolio_readiness_summary": { "invalidated": true }
}
```

`portfolio_status_sync` has the existing component sync shape (`changed_count`,
`changes`, `result_changes`, `scoped`, `strategy_ids`, `workflow_event_id`,
`reason`); it is null for an empty portfolio. Component strategies, their asset
results, source artifacts, and other portfolios survive. Eligible components
return to `standby` unless another active portfolio's current variant still
uses them; research stops and other review statuses are preserved. Membership
removal and component synchronization share one transaction and membership lock.
Any failure rolls back both.

Portfolio-owned variants, conditions, runs, metrics, reports, memberships,
correlations, and public identities are removed by the existing database
foreign-key rules. Historical workflow events, artifact metadata, and immutable
COS/local files are retained. Portfolio-owned website evidence selections are
removed before cascading their runs; another strategy's selections still block
deletion. The endpoint does not erase shared source files or
stop a downloaded EA running in an external trading terminal. A durable deletion
event retains the portfolio identity and operator decision and prevents stale
portfolio-generation workers from recreating that ID. Creating a new portfolio
uses a new ID.

After success, remove that portfolio row/card and close its insight dialog.
Refresh the paged gallery, counts, strategy pipeline, and affected individual
strategy rows to reflect membership status changes. Subsequent database reads
exclude the deleted portfolio; its public product identity is also removed.
The backend invalidates its cached portfolio readiness snapshot. If that cache
operation fails after commit, `portfolio_readiness_summary.invalidated` is false
with an `error`; the portfolio deletion still succeeded.

Retries with a valid body are idempotent: an already deleted ID returns `200`,
`deleted=false`, `already_deleted=true`, and its original deletion details.
An unknown ID returns `404`. Do not remove a row on an error response.

| Status | Meaning |
| --- | --- |
| `400` | Invalid body, missing reason/operator, or an individual strategy ID. |
| `401` / `403` | Existing management authentication / IP restriction. |
| `404` | No portfolio or recorded deletion exists for this ID. |
| `409` | Queued/running portfolio work, active rebalance, or dependent records prevent safe deletion. Nothing is deleted. |

For active work, `details.action_ids` and `details.run_ids` identify blockers.
Wait for work to reach a terminal state and retry. References from another
portfolio or a descendant strategy must be resolved first; the backend never
cascades deletion into those strategies. Transient backend failures return an
error; the frontend may retry the same request to resolve an uncertain outcome.

## 1. Rebalance invariant

A rebalance request must never change the canonical portfolio membership before
the replacement source has been rendered, compiled successfully, uploaded as an
immutable artifact, and committed to PostgreSQL.

The previous variant remains canonical on render, compile, upload, stale-input,
or database failure. A successful rebalance creates a new versioned strategy
variant; it does not overwrite the previous `.mq5` object.

### 1.1 Candidate membership semantics

The backend selects from eligible `active` and `standby` asset results.
A bound result is excluded when that exact result belongs to another **active**
`portfolio_ea` with at least ten distinct ideas. A sibling asset result under the
same idea remains eligible. Legacy unbound membership reserves the strategy ID.
Membership in the portfolio being rebalanced is allowed so that incumbents
compete with new candidates. Rejected, retired, standby, and incomplete portfolio
wrappers do not reserve their former components. Ten assets from one idea do not
constitute a full ten-idea portfolio.

Accepted rebalance selections also reserve their component identities in the
existing durable workflow record while the job is queued or running. Selection and
reservation are serialized in a short database transaction; activation checks
both active membership and pending reservations under the same lock. Failed or
cancelled jobs release reservations through their durable terminal status.
Explicit portfolio creation may share active components, but cannot claim a
pending rebalance's reserved strategies when creating a full portfolio. These
guards do not add request fields, response fields, or frontend requirements.

The backend also owns the remaining fixed selection rules: minimum edge factor,
RF shortlist ranking, excluded assets, correlation sample minimum, maximum
pairwise absolute correlation, and minimum-average-correlation combination.
The POST response and every completed dashboard projection expose the applied
policy and selection diagnostics for operator review.

### 1.2 Component lifecycle synchronization

Portfolio creation, completed rebalancing, and portfolio status decisions sync
the affected components in the same database transaction. When a portfolio
leaves `active`, its eligible components return to `standby` unless they still
belong to another active portfolio's current variant. Reactivation also syncs
membership immediately. This applies to every `portfolio_ea`, including
single-strategy products, without a Darwinex or minimum-size restriction.

Both `POST /api/strategies/{id}/status` and the `strategy.update_status` tool
perform this sync under the portfolio membership lock. Status responses and
workflow events include `portfolio_status_sync` with the strategy changes and
`result_changes`; it is null when no portfolio components apply. Ordinary sync
switches eligible `active`/`standby` strategies and selected asset results.
Explicit activation (including an `active` to `active` status decision), creation,
and completed rebalancing also restore `under_review`/`watchlist` results to
`active` in that portfolio's enabled current slots. The override requires an
exact selected condition, variant, asset, and timeframe match, and activates
the corresponding nonterminal parent strategy. Other portfolios' review
decisions, historical slots, disabled slots, retired/rejected components,
and explicit research stops retain their lifecycle. Deactivation does not
override review/watchlist decisions.
If synchronization fails, the portfolio status decision rolls back too.

There is no periodic status reconciliation. The manual
`npm run portfolio:sync-statuses` command reconciles existing memberships;
use `-- --strategy-id=...` to scope it to an affected strategy.

## 2. Start a rebalance

```http
POST /api/portfolio-eas/{portfolio_strategy_id}/rebalance
POST /api/ui/portfolio-eas/{portfolio_strategy_id}/rebalance
Authorization: Bearer {management_token}
Content-Type: application/json

{}
```

Both routes are aliases. The preferred frontend request body is `{}` because the
backend owns the selection policy. Existing clients may repeat the fixed policy
fields `target_size`, `edge_factor_min`, `shortlist_size`, `ranking_metric`,
`selection_metric`, `min_common_month_count`,
`max_pairwise_absolute_correlation`, `source`, and `excluded_assets`. A supplied
fixed field must match the backend policy; `excluded_assets` may add exclusions.

Success is `202 Accepted`. It means queued, not activated:

```json
{
  "ok": true,
  "status": "processing",
  "operation": "rebalance",
  "action_id": "portfolio_ea_rebalance_...",
  "portfolio_strategy_id": "DarwinexPortfolio1",
  "previous_variant_id": "DarwinexPortfolio1_V1",
  "target_variant_id": "DarwinexPortfolio1_V2",
  "requested_at": "2026-08-23T12:00:00.000Z",
  "selected_strategy_ids": ["..."],
  "policy": {},
  "selection": {},
  "change_set": {},
  "artifact": {
    "status": "queued",
    "canonical_state": "unchanged_until_artifact_ready"
  },
  "workflow_event_id": "event_...",
  "poll": {
    "rebalance": "GET /api/portfolio-eas/DarwinexPortfolio1/rebalance",
    "strategy_context": "GET /api/strategies/DarwinexPortfolio1/insights"
  }
}
```

The POST response uses the envelope status `processing`; clients must treat that
as an active queued build, not as completion. The first status poll normally
normalizes it to `queued` or `in_progress`.

Only one active rebalance is allowed per portfolio. A second request while an
action is `new`, `queued`, `in_progress`, or `running` returns `409 Conflict`.
Validation or insufficient eligible/correlation evidence returns `400` without
queueing or changing the portfolio.

## 3. Poll rebalance status

```http
GET /api/portfolio-eas/{portfolio_strategy_id}/rebalance
GET /api/ui/portfolio-eas/{portfolio_strategy_id}/rebalance
Authorization: Bearer {management_token}
```

Both routes are aliases. Browser clients use the `/api/ui/...` route through the
dashboard session proxy; the proxy supplies the backend bearer token.

Success is `200 OK`:

```json
{
  "ok": true,
  "portfolio_strategy_id": "DarwinexPortfolio1",
  "active": null,
  "latest": {
    "action_id": "portfolio_ea_rebalance_...",
    "operation": "rebalance",
    "status": "queued",
    "result_status": null,
    "previous_variant_id": "DarwinexPortfolio1_V1",
    "target_variant_id": "DarwinexPortfolio1_V2",
    "requested_at": "2026-08-23T12:00:00.000Z",
    "started_at": null,
    "completed_at": null,
    "canonical_state": "unchanged_until_artifact_ready",
    "change_set": {},
    "selection": {},
    "artifact": { "status": "queued" }
  },
  "recent": []
}
```

`active` is the current nonterminal action or `null`. `latest` is the newest
action, including a terminal one. `recent` contains at most ten newest actions.
Terminal `status` values are `completed`, `failed`, and the rare pre-commit
`cancelled`. Treat `cancelled` like `failed`. A completed artifact can
include `artifact_id`, `mq5_cos_uri`, `mq5_sha256`, and `compile_diagnostics`.
Failures include `error`; the canonical portfolio remains the previous variant.

## 4. Exact change-set schema

The same `change_set` object is returned by the POST, status, strategy pipeline,
performance card, and research timeline surfaces.

```json
{
  "schema_version": 1,
  "changed": true,
  "before_count": 10,
  "after_count": 10,
  "added_count": 2,
  "removed_count": 2,
  "retained_count": 8,
  "moved_count": 8,
  "before_component_keys": ["strategy_id::variant_id"],
  "after_component_keys": ["strategy_id::variant_id"],
  "added": [{ "strategy_id": "...", "variant_id": "...", "strategy_name": "...", "display_order": 9, "slot_name": "S09" }],
  "removed": [{ "strategy_id": "...", "variant_id": "...", "strategy_name": "...", "display_order": 1, "slot_name": "S01" }],
  "retained": [{ "strategy_id": "...", "variant_id": "...", "previous_display_order": 3, "display_order": 1 }],
  "moved": [{ "strategy_id": "...", "variant_id": "...", "from_display_order": 3, "to_display_order": 1 }],
  "slot_changes": [{ "display_order": 1, "slot_name": "S01", "change_type": "replaced", "before": {}, "after": {} }]
}
```

Component snapshots can also contain `symbol`, `timeframe`,
`risk_stop_fraction`, `strategy_comment`, and `enabled`. Consumers identify
a component by `strategy_id`, `variant_id` and, for bound asset results,
`condition_id`, not by name or slot. The example above shows legacy unbound
components. Bound component snapshots also retain their condition selectors.
Preserve backend `before_component_keys` and `after_component_keys` verbatim;
do not reconstruct bound identities from strategy and variant alone.

## 5. Dashboard read models

The exact change set is deliberately projected into each dashboard surface:

- `GET /api/backtests/strategy-pipeline`: each portfolio row has
  `latest_rebalance` with `status`, `recorded_at`, `action_id`, variant IDs,
  `canonical_state`, `change_set`, and `artifact`.
- `GET /api/strategies/performance-gallery`: each portfolio card has
  `portfolio.latest_rebalance` with the same lifecycle and change-set context.
  It also has `portfolio.portfolio_variant_id`, `portfolio.component_count`,
  and `portfolio.components` in canonical slot order. Full evidence responses
  also have `portfolio.components_ranked_by_edge` in current EdgeFactor order.
- `GET /api/strategies/{id}/research-history`: rebalance entries in `timeline`
  have the title `Portfolio rebalance {status}` and carry the exact evidence in
  `timeline[].context` (`action_id`, variant IDs, timestamps,
  `canonical_state`, `change_set`, `selection`, and `artifact`).
- `GET /api/strategies/{id}/insights`: exposes the same timeline under
  `history.timeline` and the performance-card projection under `performance`.

Queued events use database workflow status `started` plus payload
`job_status: "queued"`; the dashboard projections normalize this to `queued`.

### 5.1 Portfolio component table fields

Every item in `portfolio.components` and `portfolio.components_ranked_by_edge`
identifies the canonical portfolio/component variants and exposes both `asset`
and its compatibility alias `symbol`, plus `timeframe`, slot, risk, status, and
strategy name. The component arrays are scoped to the portfolio's current
canonical variant, so a completed rebalance cannot be mixed with old membership.

`edge_factor` and `edge_factor_value` represent the latest weekly evidence.
The immutable values used to make the rebalance decision are separately exposed
as `selection_rank`, `edge_factor_at_rebalance`, `robust_factor_at_rebalance`,
and `selection_snapshot` (including `action_id` and `selected_at`). Frontends
must use the `*_at_rebalance` fields when explaining why membership changed and
the live fields when showing current performance.

### 5.2 Research table summary and source downloads

`(Vincent)` is an internal author marker, not a variant or uniqueness token.
Internal idea names and operator card titles must preserve it literally, even
when the original name placed it after the asset/timeframe. For example,
`slipStreak_USDJPY_H1(Vincent)` generalizes to `slipStreak(Vincent)`; an existing
duplicate-name suffix may yield `slipStreak(Vincent)__E51E608E_USDJPY_H1` on an
asset card. Hash suffixes must never replace or truncate the author marker.
The public website's separate opaque identity contract remains unchanged.

`GET /api/backtests/strategy-pipeline` retains one row per `strategy_id`.
`strategy_name`/`idea_name` identify the shared idea. `summary` uses its preserved
original hypothesis/research-plan description, rather than the newest asset's
variant wording. Legacy ideas without an original hypothesis are backfilled
from the earliest stored research description, with existing logic as fallback.
The existing `logic_summary` and `rule_summary` fields remain research metadata.
Individual asset cards prefer their own final metadata or original variant
description for those fields. Representative variant,
condition, market and metric fields describe that row's selected research
evidence; they are not combined performance across all assets. Unfiltered
`/research-history` retains the idea's combined variants, conditions and artifacts.

The table's `artifact` field is one downloadable reference: the exact `.mq5`
when one asset result is eligible, a ZIP when several are eligible, or an
empty/null value when none are eligible or a bundle is not ready. The backend owns
source selection and availability. The frontend displays Download when a file
reference exists and `-` otherwise; it does not hide this column based on status.
An empty table field does not imply that research history contains no artifacts.
It must not be filled with an arbitrary report or historical artifact as a fallback.
Existing `artifact_kind` and `artifact_scope` identify the exposed download.

The backend supplies an idea-level ZIP through the same `artifact` field when
multiple selected, verified results have status `under_review`, `active`,
`standby` or `watchlist`. Each asset contributes its selected timeframe's final
source. Explicit idea stops, retired/rejected results, drafts, failed tests and
reports are excluded. ZIPs include a manifest identifying each condition,
variant, asset, timeframe, filename and approved source hash. For example:

```json
{
  "strategy_id": "IDEA-1",
  "artifact": "cos://example-bucket/sources/IDEA-1.zip",
  "artifact_kind": "source_bundle",
  "artifact_scope": "strategy_source"
}
```

The archive is verified and stored before its URI is exposed. It is cached by
idea name and the selected sources' identities/hashes, including across API
restarts; ordinary reads do not rebuild it. Preparation is serialized and waits
at most 1.5 seconds per table request before continuing in the background.
`artifact_count` gives the eligible source count; `artifact_status` is `ready`,
`preparing` or `unavailable`. A subsequent table refresh exposes a finished
bundle. If any source is unavailable or fails its hash check, no partial archive
is offered. The field contains a URL/URI, not ZIP bytes or an artifact
array. HTTP(S) and COS references use the existing dashboard download route;
COS downloads require dashboard storage configuration. Use a URI whose path
ends in `.zip`, since the existing table button derives its filename from the URI.
No new browser endpoint, batch-download control or frontend archive assembly is
required.

The ZIP is a table-level download. Individual asset cards continue to expose the
exact `.mq5` through `source_artifact.uri`, with `source_sha256` for approvals.
A ZIP must not replace that source or its hash, or change portfolio-wrapper
rebalance artifact semantics.

The browser downloads through `GET /api/ui/artifact-download?uri=...`. Operators
can download available table/history artifacts without a frontend status gate.
Viewers cannot download from the table/history. Their existing exception is an
individual, non-portfolio, non-Darwinex asset card in `watchlist`: the request
forwards `strategy_id` and `condition_id`, and the dashboard server re-reads
backend insights and checks the current status, matching condition and exact
`source_artifact.uri`. The browser's disabled button is not the authorization
boundary. File access still depends on storage availability and credentials.

## 6. Activation sequence

```text
select + queue
  -> render target variant
  -> compile with MT5 (mandatory)
  -> upload immutable .mq5
  -> verify queued baseline is still current
  -> one database transaction switches variant, membership, condition and statuses
  -> emit completed event with artifact hash and exact change set
```

If the queued before/after component keys no longer match the live baseline at
activation time, the action fails as stale. It must be retried from a fresh
operator click; the worker must not merge or silently overwrite newer changes.

## 7. Paged portfolio gallery

The browser loads every matching result in the background without a scroll
trigger or button. It loads `portfolio_ea` pages first, so MQL5 EA and full
Darwinex portfolio cards become available, then loads `individual` pages 16 at
a time. The three gallery sections show shimmer cards while their stage is
pending. Loaded cards retain sampled equity curves. Opening an individual card
uses the insights route with its condition ID for full evidence. Automatic
portfolio generation waits for the complete gallery and then requests insights
for only its top 20 eligible asset results.

The Refresh button restarts the full staged feed. After the gallery has loaded,
a successful status change updates the affected card and overview counts in
place. A change to `candidate` or `rejected` removes that card and adjusts the
loaded totals locally. Neither action restarts the feed. During an unfinished
feed, a change to an excluded status restarts pagination because it changes the
membership and offsets.

Operators can select `under_review` and use **Download all** beside the search
field to request a ZIP of the current reviewed results' `.mq5` source files.
`POST /api/ui/strategies/under-review-source-bundle` requires an operator
session and CSRF token; viewer sessions are denied. The dashboard reads both
gallery scopes directly from the management API, follows every page, uses each
result's current `source_artifact.uri`, and verifies available source SHA-256
values before returning the ZIP. It returns an error instead of a partial ZIP
when a source is missing or changes during preparation.
ZIP filenames use the display name without appending condition or variant IDs.
Separate hexadecimal hash segments of 8–64 characters are shortened to their
first two characters; valid YYYYMMDD dates are preserved. Names use ASCII letters,
digits, underscores, spaces, parentheses and hyphens, and avoid Windows device
names. The dashboard applies its own conservative 60-character filename limit,
including `.mq5`, retaining the asset/timeframe suffix when present. Colliding
names receive a short suffix derived from the exact result identity, with a
numeric fallback for suffix collisions; assignment is independent of gallery order.

```http
GET /api/ui/strategies/performance-gallery?view=asset_results&scope=portfolio_ea&limit=16&offset=0&statuses=active,standby,under_review,watchlist,retired&include_equity=true&max_points_per_strategy=32&include_monthly_returns=false&correlation_limit=0&auto_queue_edge_backfill=false
GET /api/ui/strategies/performance-gallery?view=asset_results&scope=individual&limit=16&offset=0&statuses=active,standby,under_review,watchlist,retired&include_equity=true&max_points_per_strategy=32&include_monthly_returns=false&correlation_limit=0&auto_queue_edge_backfill=false
```

The UI route accepts only `portfolio_ea` and `individual` for `scope`, clamps
scoped `limit` to 1–32 and `offset` to a nonnegative integer, and forwards each
page to the native management gallery with `view=asset_results`. It preserves
native `total`, `gallery_total`, `status_counts`, and result ordering. It does
not query strategy-only SQL or compose pages through per-strategy insights.
An omitted scope retains the unscoped proxy with a 1–500 limit and also requests
`view=asset_results`.

`portfolio_ea` matches `strategy_family=portfolio_ea` or a `PORTFOLIO-`
strategy ID; `individual` is the disjoint complement within allowed statuses.
Rows have a stable backend order before `offset` and `limit`, so an unchanged
dataset has no repeated `result_key` values across pages. Sibling asset results
may share a strategy ID. `total` counts matching rows before
pagination. A page is empty only when `offset >= total`. The two scoped totals
sum to the full gallery total. The dashboard advances to `individual` only
after every portfolio EA page has arrived, and stops after the final individual
page. Every scoped response also carries `gallery_total` and `status_counts`
for the whole allowed gallery, so the overview count is complete as soon as the
first page arrives while cards continue loading. `status_counts` retains native
`active`, `standby`, `under_review`, `watchlist` and `retired` buckets. The display
sums `under_review` and `watchlist` as review; it does not expect a backend `review`
bucket or derive complete counts from partially loaded cards. Status decisions
update the selected result's bucket and use `idea_status` for research-table counts.

```json
{
  "ok": true,
  "view": "asset_results",
  "scope": "portfolio_ea",
  "total": 1284,
  "gallery_total": 6000,
  "status_counts": { "active": 2200, "standby": 1700, "under_review": 1800, "watchlist": 200, "retired": 100 },
  "limit": 16,
  "offset": 0,
  "rows": [
    {
      "strategy_id": "SAMPLE-1",
      "result_key": "SAMPLE-1",
      "strategy_name": "Sample",
      "status": "active",
      "strategy_family": "portfolio_ea",
      "is_portfolio_ea": true,
      "variant_id": "SAMPLE-1_V3",
      "robust_factor": 1.2,
      "profit_factor": 1.5,
      "equity_curve": { "points": [] }
    }
  ]
}
```

Keep existing card summary metrics, EdgeFactor, market identifiers, and rebalance
projection on each row. Portfolio wrappers must still include
`portfolio.component_count` and compact canonical `portfolio.components` with
strategy, variant and condition IDs; automatic generation uses those result
identities to exclude members of active full portfolios. `include_equity=true`
returns at most 32 sampled points per returned result so cards retain their charts.
The backend must skip monthly return and correlation calculations when
`include_monthly_returns=false` and `correlation_limit=0`. Stored portfolio
correlation summaries remain available with `top: []`; this empty list means
pair details were omitted. No correlation is recalculated or queued by this read.
Other compact monthly-return and correlation fields may retain empty
compatibility objects; these must not trigger pairwise calculations.
`auto_queue_edge_backfill=false` means card reads must not queue work or wait
for an EdgeFactor backfill.
Each scoped page uses one native gallery request. The browser keeps already
loaded cards visible and stops the background feed on a page error. Compact
portfolio membership includes exact component strategy, variant and condition
IDs; opening the card requests full component details. Card reads do not queue
EdgeFactor backfills by default.

For a card click, `GET /api/strategies/{id}/insights` remains the full evidence
route, with `condition_id` for individual asset results. Missing selected-result
metrics remain unavailable; they must not be filled from sibling or historical
runs in combined research history. The dashboard requests `correlation_limit=500`.
Portfolio matrices consume only stored pairs in `performance.correlation.top`, mapping
component and peer result keys (or strategy plus condition selectors) to current
`portfolio.components` in canonical slot/display order. Each finite signed
`correlation` in `[-1, 1]` is mirrored into both cells; `common_month_count` is
retained for tooltips and diagonal cells are `1`. Missing values display `-` without a heat color, while
real zero displays `0.00`. Empty or partial lists never fall back to child peer
or monthly evidence. Partial matrices show the loaded pair count against the
expected count.

For portfolio wrappers, gallery `row.correlation` and insights
`performance.correlation` describe correlations between current component
strategies, rather than portfolio-to-peer edges. `correlation.count` counts usable
distinct unordered internal result pairs, and `available=true` requires all
`n * (n - 1) / 2` pairs for the distinct current component result identities.
The backend validates membership, variants,
monthly-series freshness and its configured common-month minimum (currently 12).
The summary maximum and average use absolute correlations; matrix cells retain
the signed value. Detailed `top` entries retain the existing peer fields and add
`component_strategy_id` and `component_strategy_name` for the other endpoint.
`insight.correlation_status` uses this availability in both compact and detailed
requests. `count` can exceed the bounded `top` length, so neither the summary nor
a nonempty pair list proves the rendered matrix is complete.
Individual-strategy peer entries retain their existing meaning.

For automatic generation, the dashboard requests only the top 20
eligible asset-result insights with `include_equity=false`,
`include_monthly_returns=true`, and bounded correlation evidence. Those insight
responses must retain `performance.monthly_returns` and
`performance.correlation` so the existing pairwise selector sees complete
evidence. The dashboard must fail selection when any required evidence is
missing rather than choosing from an incomplete subset. Missing, nonnumeric or
out-of-range peer correlations are not usable evidence; a real numeric zero is.
Preparation verifies condition and variant identity, commits fetched evidence
only if the shortlist is still current, and preserves sampled card equity curves.
Prepared evidence is reused only for the same ordered shortlist, including each
result's status, variant and source hash. Selection rechecks preparation before
submission and retains ten distinct ideas.

## 8. Independent asset result alignment

### 8.1 Shared table evidence and status

`GET /api/backtests/strategy-pipeline` retains one row per idea. For individual
ideas it first prefers a usable selected result in the existing lifecycle order
`active`, `standby`, `under_review`, `watchlist`; otherwise it uses the existing
research-stage ordering. `market`, `condition_id`, `condition_variant_id`,
`variant_id`, `variant`/`variant_name`, `backtest` and metrics refer to that
representative condition. Latest runs and fallback metric snapshots must match
its variant, asset and timeframe. Missing evidence remains unavailable and must
not be filled from another condition. If no condition exists, runs are restricted
to the current variant's declared market when supplied, and fallback metrics come
from the chosen run. Compiled portfolio wrappers retain their existing evidence
scope. Additive `latest_run_id`, `latest_run_symbol`, and `latest_run_timeframe`
fields identify the run described in `backtest`.

`status` remains the canonical aggregate idea lifecycle, independent of the
representative condition's `condition_status`. The aggregate gives usable results
priority in the order above; explicit whole-idea stops remain authoritative.
Active does not imply that all assets are active or that all research is complete.
The frontend should remove the table's Variant column and retain variants in
evidence/timeline details. Keep the Status column and explain its idea-level
meaning with a tooltip. Names, stable original summaries and source download
bundles retain the behavior in section 5.2.

### 8.2 Scoped descriptions and correlation labels

When `/api/strategies/{id}/insights` receives `condition_id`, its `strategy.summary`,
`strategy.logic_summary` and `strategy.rule_summary` match `performance`'s asset
descriptions, including null when absent. `idea` and the combined research history
retain their shared context. Unscoped insights retain their existing meaning.

Correlation `top` entries now add `peer_display_name`, `peer_symbol` and
`peer_timeframe`. Internal portfolio pairs also add `component_display_name`,
`component_symbol` and `component_timeframe`. Names use the same underscore
convention as asset cards, for example `ABC_USDJPY_H1`. Existing
`peer_strategy_name` and `component_strategy_name` remain general idea names.
Detailed portfolio component objects add `display_name` for matrix axes/component labels.
Prefer these display fields when rendering, but continue matching exclusively by
result keys or exact strategy/condition selectors. Correlation calculations,
signed values, sample limits and freshness checks are unchanged.

### 8.3 Existing result identity and decisions

The research table keeps one row per strategy ID. The portfolio gallery requests
`view=asset_results` and keys individual cards, status overrides, correlations and
components by `strategy_id::condition_id`. Cards expose `display_name`, `condition_id`,
`variant_id` and `source_sha256`. Compiled portfolio wrappers retain their existing
strategy-level identity.

Individual status decisions require condition ID, variant ID, previous status and
expected source SHA-256 from fresh scoped evidence. Responses include the result
lifecycle and aggregate `idea_status`; only the selected card changes. A `409` requires
a fresh operator review; the dashboard refreshes the affected detail when it is still
the current selection and does not automatically retry the write. Card insight and
viewer source-download requests forward condition ID. Portfolio-generation components
retain condition ID. Native gallery counts/pagination replace the former strategy-ID SQL
and per-strategy insight fanout.

Legacy unbound reservations and memberships retain strategy-only identity. New
reservations and active memberships bind exact results, while automatic portfolios keep
ten distinct ideas. Unscoped individual writes with multiple selected asset results fail
with a conflict. See [frontend alignment](FRONTEND_ASSET_RESULTS_ALIGNMENT.md)
for the full contract and verification details.
