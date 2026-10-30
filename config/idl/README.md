# Reviewed Pump IDL subsets

`jupiter_router.json` separately pins Jupiter's current RFQ SDK aggregator IDL:
exact-input direct/shared v1/v2 layouts and the explicit wire indices of the
six PumpSwap Buy/Sell variants. The older Jupiter CPI repository does not define
the v2 routes used by `/build`. `pump_swap_instructions.json` pins current buy,
exact-quote buy and sell argument/account metadata. These files serve
`execution/instructions.py`, not the native capture decoder. The analyzer binds
v2 fixed accounts and decoded setup/compute/cleanup data; it does not approve
remaining CPI accounts, on-chain owners, effects or signing. See
the source identities retained in each IDL JSON and the runtime review in
`../research/simulation_review.json` for supported analysis and limits.

`pump_fees.json` adds the bounded `FeeConfig`/`FeeTier`/`Fees` layouts for the research protocol quote review. `data/execution.py` separately reads global/pool state using the existing AMM subset. Pinned SDK/document hashes and supported quote semantics are in `../execution_review.json`. This does not extend the registry decoder's verification authority or authorize transaction execution.

These files contain reviewed definitions used by native audits or unsigned instruction analysis. Each carries the official source URL, original full-file SHA-256 and retrieval date. Changes require reviewing the upstream definition and replaying the applicable fixtures. Decoder versions hash the actual reviewed subset contents; source hashes identify the upstream inputs. Native source-compatibility checks compare the three schemas actually consumed by the native decoder (`pump`, `pump_amm`, `pump_fees`); unrelated execution IDLs do not invalidate an existing native commitment.

`migrate` / `migrate_v2`, authenticated PumpSwap `CreatePoolEvent`, derived authority/pool PDAs and successful transaction status establish canonical graduation. Current event layouts are decoded strictly; unknown/truncated layouts remain unverified. Pool account tails use the official append-only compatibility defaults. This registry decoder does not implement execution quoting or approve supported fee/token semantics for live trading.

Official source: [pump-public-docs](https://github.com/pump-fun/pump-public-docs). The fixture at `tests/fixtures/migration.json` is a public Solana transaction receipt without API headers, URLs, keys or wallet signing material.

Read-only receipts support legacy, v0 and v1 JSON with numeric `maxSupportedTransactionVersion=1`. V1 accounts are inline; loaded address-table data on v1 is rejected. Full `transactionConfig` bytes/fields remain in raw receipts for later reviewed fee/execution support. Authenticated Anchor self-CPI creation events supplement program logs when logs truncate; the program ID, event-authority PDA, event instruction tag and reviewed event discriminator must match. Unknown transaction versions remain unsupported.
