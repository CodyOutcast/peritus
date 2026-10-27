# Supplied historical snapshots

`accept-export` accepts one explicit native-snapshot packet. It makes no provider
request or purchase. A sample, query/coverage agreement, license and scoped quote
must be reviewed before acquiring an export. A real provider and an accepted
24-day dataset remain external work; the local fixtures are labeled tests.

The supported format is `supplied_native_snapshots_v1`, defined and enforced in
`src/peritus/research/historical.py`. This deliberately reuses the native
account, token/control, normalization, admission and fee-state decoders. A vendor
must supply compatible account evidence and normalized snapshots. Candles,
present-day token lists and unsupported layouts are refused; there is no adapter
that invents missing reserves, controls, fees or arrival times.

## Packet contract

Use a gzip-compressed USTAR archive, at most 8 GiB compressed, with no links,
directories, PAX/GNU metadata or executable source. Member order is exact:

1. `export.json`, at most 128 MiB, UTF-8 strict JSON.
2. `graduations.jsonl.gz`, at most 128 MiB compressed and expanded. Each bounded
   line contains `mint`, `signature`, `transaction` in the existing raw migration
   receipt format. The native decoder checks successful canonical creation,
   program/PDA/account identity, slot and chain time. Missing receipts remain
   explicit; they cannot establish accepted graduation coverage.
3. For each chronological catalog record, its raw member followed by its derived
   members, in the order listed in `export.json`. Each is at most 8 MiB. Names
   are `rounds/00000/snapshot_round.jsonl.gz` and
   `rounds/00000/KIND.parquet`, then `00001`, etc. No unlisted member is accepted.

The total expanded archive is bounded at 64 GiB, but only one round is extracted
at a time. The compact result is bounded at 32 GiB expanded and 8 GiB compressed.
The fixed subprocess has no network, keys, database, shell tools or other data
mounts; CPU is limited to 600 seconds and address space to 768 MiB. Its allocator
uses the pinned Polars `_RJEM_MALLOC_CONF` override for one arena without
background threads/retained virtual mappings, following
the [jemalloc runtime options](https://jemalloc.net/jemalloc.3.html). Host service
memory, disk admission and collection priority apply independently. Failure to
fit these limits is a technical refusal, never a successful abbreviated audit.

`export.json` has exactly these fields:

| Field | Meaning |
| --- | --- |
| `version` | `supplied_native_snapshots_v1` |
| `provenance` | Fields below; no credentials or authenticated URLs |
| `begins_at`, `ends_at` | Actual aware UTC half-open interval, minute boundaries, already elapsed, at most 25 days |
| `warmup_minutes` | 0–1440; 24 observed days must remain after this declared warmup for complete retrospective acceptance |
| `sampling_seconds` | 60 |
| `membership` | `point_in_time_including_rejected_dead_unsellable` |
| `availability` | `mode` (`recorded` or `declared_historical_lag`), nonempty `assumption`, integer `lag_seconds` (0–86400) |
| `coverage_gaps` | Bounded list of `source`, `started_at`, `ended_at`, `reason`; explicit missingness inside the interval |
| `records` | Up to 36,000 ordered native catalog records, described below |
| `graduation_rows` | Exact line count in the next member, 0–10,000 |

Provenance has exactly `source`, `query`, `license`, `license_sha256`, `exclusions`,
`cost`, `acquired_at`, `chain_source`, `chain_evidence_review_sha256`.
`license_sha256` hashes the exact UTF-8 license text. `cost` records `currency`
(`USD` or `CNY`) and a nonnegative decimal-string `amount`, including a free
sample's zero cost. `exclusions` lists every known omission. Acquisition follows
the supplied interval. The independently reviewed chain source differs from the
vendor; its review hash must be supplied deliberately at invocation. Hashes bind
retained bytes and the operator's review, not cryptographic proof that a vendor's
RPC responses came from a particular endpoint. Original response authenticity,
license suitability and full-chain discovery completeness need external review.

Each catalog record has exactly `id`, `due_at`, `decided_at`, `policy_version`,
`selected_pools_sha256`, `raw`, `derived`. UUIDs identify original artifacts;
policy/membership hashes use the native catalog's existing canonical contract.
Each source has `id`, `kind`, `relative_path`, `sha256`, `byte_size`, `row_count`.
The raw kind is `snapshot_round`; it contains one ordinary raw snapshot receipt.
Derived kinds are `pool_snapshots`, `capture_admission`, `quote_marks`, plus both
`pool_scout` and `pool_activity` for the v2 capture policy. Parquet parent IDs,
financial fields, controls, marks, memberships and clocks must replay from raw
evidence. Zero-row derived files preserve empty/dead periods. Raw candidate
membership includes rejected names; later registry state is never consulted.

Recorded availability preserves original closed-round clocks. Assumed historical
lag must match every catalog availability clock exactly and is always labeled
insufficient for complete retrospective acceptance. Acquisition time cannot be
substituted for an earlier decision time. Missing rounds, gaps, changed pool
identities, unknown selected controls and missing graduation evidence do not
become fabricated zeros or successful history.

## Manual operation after approved rollout

Apply the reviewed additive migrations and permission recipe first; do not run
these commands against the existing deployment as an implicit upgrade. Prepare
the packet in a private evaluator-readable directory. After deliberate research
enablement and passing evaluator/data preflight, run a bounded manual task using
the key-free evaluator environment, for example:

```bash
sudo systemd-run --unit=peritus-export-review --wait --collect \
  --property=User=peritus_evaluator --property=Group=peritus_data \
  --property=EnvironmentFile=/etc/peritus/evaluate.env \
  --property=WorkingDirectory=/opt/peritus/app \
  --property=PrivateNetwork=yes --property=NoNewPrivileges=yes \
  --property=UMask=0077 --property=MemoryMax=768M --property=CPUQuota=100% \
  --property=Nice=10 --property=IOSchedulingClass=idle \
  --property=TasksMax=32 --property=TimeoutStartSec=900 \
  /opt/peritus/app/.venv/bin/peritus accept-export /private/export.tar.gz \
  --sha256 ACTUAL_EXPORT_SHA256 --license-sha256 REVIEWED_LICENSE_SHA256 \
  --chain-review-sha256 RETAINED_INDEPENDENT_CHAIN_REVIEW_SHA256
```

Keep the reviewed packet outside any active future validation/shadow reservation.
The existing disclosure guard consumes the entire interval before the audit;
failed audits cannot make exposed dates untouched again. A paused import cannot
start. Running work yields to loss of its singleton, research pause, unhealthy
collection, memory or protected disk headroom. No service or timer is added.

The once-only private publication is keyed by the export checksum, with six
files under `evaluation/history/SHA256`: `export.tar.gz`, `request.json`,
`source.tar.gz`, `manifest.json`, `acceptance.json`, `rounds.jsonl.gz`.
`historical_export` preserves its original source, provenance, report and file
identities. Duplicate invocations reuse the original verdict, including after a
code change or a lost reply. Inspect retained `.staging-*`/`.uncommitted-*`
directories before manually removing failed scratch; never remove committed
unarchived bytes. No automatic retry acquires different vendor data.

The existing encrypted private object transport stages and verifies these exact
files, within its existing shared allowance. Collector SQL permissions cover delivery
metadata. It reads published staged bytes for transport and cannot query or
mutate the evaluator report rows. Delivery retries do not rerun
the audit. Verified old stage/bulk copies can be pruned by ordinary maintenance;
small permanent receipts remain. Missing verified bytes require explicit root
hydration, using the existing backup environment:

```bash
sudo /opt/peritus/app/.venv/bin/peritus hydrate-export ACTUAL_EXPORT_SHA256 \
  --name rounds.jsonl.gz
```

After all six originals have verified archives, the existing manual `screen`,
`replay`, `study` and `stability` commands accept `--export-sha256 SHA256`. They
use the full original packet's actual dates, replacing `--hours`, register the
ordinary fixed candidate/reference trials and use the same isolated engines and
publisher. The original audit source must remain compatible with the reviewed
native auditor/runtime. Hydrate missing required inputs rather than recomputing
acceptance under new code. Use the existing bounded evaluator service procedure;
its writable paths must include the private export cache when hydrating it.

Every result remains `supplied_exposed_development`; native collection and
qualification flags remain false. These diagnostics do not supply the native
14-day startup gate, future seven-day validation or the final future shadow.
An accepted data packet is neither a profitable strategy nor accepted executable
returns. Missing economic/operational evidence still blocks promotion. Future
data and provider purchasing decisions cannot prolong the local engineering goal.
