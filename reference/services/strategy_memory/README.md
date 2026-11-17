# Strategy Memory Service

Responsibilities:

- Write exact records to TencentDB for PostgreSQL.
- Embed strategy summaries and lessons through Cloudflare Workers AI.
- Store semantic memory in Cloudflare Vectorize.
- Resolve every semantic search result back to PostgreSQL IDs.
- Store alpha signatures for tested strategies.
- Search alpha signatures before source generation.
- Reject highly similar parameter-only variants as duplicate alpha ideas.

Alpha signature fields:

- Strategy family.
- Backbone mechanism.
- Entry trigger.
- Exit trigger.
- Time dependency.
- Lookback dependency.
- Filter structure.
- Risk/stop logic.
- Intended market behavior.

Similarity rule:

- Asset, timeframe, lookback length, entry time, exit time, stop-loss fraction, and filter-threshold changes do not create a new alpha by themselves.
- A new idea is accepted only when the backbone mechanism changes materially.

Candidate duplicate gate:

- A fresh candidate enters memory search as a source-free, frozen idea and alpha specification. `.mq5` authoring begins only after the gate returns a clear non-duplicate verdict.
- PostgreSQL is the canonical structured comparison: the search scans every non-empty strategy and strategy-variant alpha signature, plus recent lesson context. Vectorize supplies an independent semantic lesson search.
- The structured signature is rebuilt from authoritative idea metadata and compares canonicalized backbone rules as well as family, entry, exits, and filters, so renamed or parameter-only versions do not evade the fallback check.
- Callers may exclude the candidate's strategy and variant IDs so existing work is not reported as its own duplicate.
- A Vectorize failure can fall back to a successful PostgreSQL result. If PostgreSQL is unavailable and semantic search has not found a positive duplicate, the result is inconclusive rather than silently accepted.
- An unavailable or inconclusive gate is retried exactly once inline. A second failure is terminal for that candidate: it is marked as an error, discarded before source generation, and not placed on a retry queue. The loop continues with later work, and the incident appears in the daily operator work summary.
- The gate applies prospectively. Historical strategies and variants remain unchanged; there is no backfill or relabeling, although their existing signatures continue to serve as comparison evidence.
