# MetaMind website API

This service implements the public, read-only contract in
`WEBSITE_API_CONTRACT.md`. It is a separate process from the private management
API and has no database, queue, log, artifact, or management-route imports.

## Runtime

- Current base path: `/api/website/v2` (`/v1` remains readable only while a 1.x snapshot is active)
- Default bind: `127.0.0.1:18889`
- Runtime projection cache: `website_publications/`
- No active valid projection: RFC-style `503 snapshot_unavailable`
- Production exposure: place an HTTPS reverse proxy in front of this process.
- Success cache policy: `public, max-age=60, s-maxage=43200, stale-while-revalidate=86400`
- Authentication: intentionally disabled for this public-data API; network access is private and source-restricted.

Configuration:

```text
TIRO_WEBSITE_BIND=127.0.0.1
TIRO_WEBSITE_PORT=18889
TIRO_WEBSITE_PUBLICATION_ROOT=C:\path\to\website_publications
TIRO_WEBSITE_ALLOWED_ORIGINS=https://metamind.metasignalspro.com
TIRO_WEBSITE_DESTINATION_HOSTS=www.metasignalspro.com,www.darwinex.com
TIRO_WEBSITE_MEDIA_HOSTS=assets.metasignalspro.com
TIRO_WEBSITE_TRUST_PROXY=false
```

Host allowlists are exact. Media is rejected unless a media host allowlist is
configured. The API process receives only its dedicated service environment;
its code has no database client, management credential, queue, log, or artifact
reader and opens only the public projection cache.

The `TIRO_*` environment names and existing Windows task names are retained as
internal compatibility identifiers. They are not serialized as public MetaMind
branding, and renaming them is not required for the website cutover.

Website Bearer-token generation, validation, storage, rotation, and handoff are
deliberately absent. This does not alter management API authentication: the
website service has no management routes, stays on loopback, and is exposed only
through the frontend-source-restricted Nginx virtual host.

All seven routes are served from the latest validated runtime projection:

```text
GET /api/website/v2/overview
GET /api/website/v2/strategies
GET /api/website/v2/strategies/{slug}
GET /api/website/v2/strategy-correlations
GET /api/website/v2/products
GET /api/website/v2/products/{slug}
GET /api/website/v2/methodology
```

## Private publication builder

The frontend fetches these endpoints at runtime. A hidden scheduled task owned
by the backend service account builds, validates, and atomically activates a
same-major changed projection every 12 hours from PostgreSQL's canonical strategy,
portfolio, metric, and monthly-return records, matching the frontend
revalidation cadence:

```powershell
npm run website:projection:refresh
npm run website:projection:install-task
Get-ScheduledTask -TaskName TiroWebsitePublicProjectionRefresh
```

The private builder uses every non-deleted individual strategy whose lifecycle
is neither `candidate` nor `rejected`, excluding portfolio wrappers from the
strategy list. Strategy routes and display names use stable opaque seven-character
codes (for example `ABCDEFG_XAUUSD_M15` with route slug `s-abcdefg`); taxonomy,
market, horizon, stage, and evidence are generated deterministically, with the
existing metadata table used only for non-name presentation overrides. Eligible portfolio
wrappers become monitoring products. Missing evidence remains an unavailable
public state. Rule summaries, logic summaries, hypotheses, notes, and
implementation text are not selected and have no public strategy field. The
builder never calls a management route or copies operational rows wholesale.

Each build calculates the four required delayed research-footprint metrics from
versioned source queries, records private raw-to-public provenance, publishes
the exact strategies-tested count, builds the aggregate Sharpe-ratio histogram
from complete publication-frozen monthly returns, builds all derived data offline,
and runs the complete public schema and leak validators. Contract 2.0 publishes
annualized `sharpe_ratio` using a 0% risk-free rate, sample standard deviation,
and square-root-of-12 annualization while keeping Robust Factor private. Contract
1.2 also projects the stored weekly PF(3m)/PF(12m) EdgeFactor
object for every public strategy; public GETs never schedule the management
dashboard's private backfill flow.
The v4 monthly methodology converts canonical stored fractional returns to
public percentage points exactly once before compounding the normalized curve.
Total return, annualized return, maximum drawdown, and return-over-drawdown are
then derived from that exact published curve.
Installing the scheduled task pre-authorizes the stable
`tiro-website-scheduled-publisher` service identity for automatic activation.
Contract-major changes are instead held as validated drafts until an explicit
`--allow-contract-upgrade` cutover, so a scheduled refresh cannot get ahead of
the frontend. Activation remains atomic, and a failed build or activation leaves
the last known good publication live. The installer enforces a minimum 12-hour automatic
refresh interval; draft-only builds, explicitly approved manual publication,
and rollback remain available between scheduled runs.

Presentation formatting remains a frontend responsibility. The backend returns
typed numbers, dates, taxonomy keys, evidence context, and normalized series;
the frontend chooses cards, labels, charts, and responsive presentation.

Build a draft without activation, perform an explicitly approved manual
activation, or roll back an earlier active publication with:

```powershell
npm run website:projection:refresh
npm run website:projection:refresh -- --activate --approved-by <identity>
npm run website:projection:refresh -- --activate --allow-contract-upgrade --approved-by <identity>
npm run website:projection:manage -- --source C:\staging\emergency-projection.json
npm run website:projection:manage -- --rollback pub_example_20260711
```

Validation recalculates curve drawdown and public derivable metrics, checks
evidence chronology and projection-wide cross-references, enforces exact
destination/media hosts, and recursively rejects forbidden keys, paths, private
hosts, storage URIs, signed URLs, internal identifiers, and secret-like values.
A transient refresh failure continues serving the process's last validated
projection.

## Windows service

Install or update the isolated API watchdog and automatic projection task:

```powershell
npm run website:api:install-task
npm run website:projection:install-task
Get-ScheduledTask -TaskName TiroWebsiteApi
Get-ScheduledTask -TaskName TiroWebsitePublicProjectionRefresh
```

The installer creates only this runtime control file:

```text
local_work/control/website_api.env
```

The projection refresher generates real sanitized records automatically; test
fixtures are never activated. Put an HTTPS reverse proxy or private load
balancer in front of `127.0.0.1:18889`; do not expose the management API on that
virtual host.

## DNS HTTPS on the backend CVM

The selected production origin is `https://api.quesx.com`. Public DNS identifies
the backend public address for certificate issuance, while the frontend CVM
overrides that hostname to `172.26.0.5` so application traffic remains private.
The backend uses a normal publicly trusted certificate obtained with automated
ACME DNS-01 validation; there is no private CA or IP-address certificate.

```powershell
npm run website:dns-https:install-acme-client
npm run website:dns-https:install-firewall
```

After the owner creates the DNS-only `api.quesx.com -> 43.173.72.35` record and
provides a restricted Cloudflare DNS token file, zone ID, and certificate
operations email:

```powershell
npm run website:dns-https:request-certificate -- -CertificateOperationsEmail ops@example.com -CloudflareApiTokenFile C:\secure-transfer\cloudflare-token.txt -CloudflareZoneId 0123456789abcdef0123456789abcdef
npm run website:dns-https:test-renewal
npm run website:dns-https:install-proxy
npm run website:dns-https:status
```

The DNS updater is restricted to `_acme-challenge.api.quesx.com`; the Cloudflare
credential is read from an ACL-protected file and is never put on the ACME
client command line. Nginx binds only `172.26.0.5:443`, enforces the
`api.quesx.com` Host identity, permits only the frontend CVM, exposes only
`/api/website/v1/*` and `/api/website/v2/*`, strips Authorization before proxying, and proxies to
`127.0.0.1:18889`.

Website API authentication intentionally disabled; access restricted by private
network, Tencent security group, and Nginx IP allowlist.
Run `npm run website:dns-https:status`; do not hand the origin to frontend until
it returns `ok: true`.

## Verification

```powershell
npm run smoke:website-api
npm run smoke:website-projection
npm run smoke:website-publication-source
npm run smoke:website-dns-https
npm run smoke:scheduled-task-wrapper
```
