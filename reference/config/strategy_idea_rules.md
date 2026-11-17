# Strategy Idea Rules

Future strategy ideas should focus on simple CTA-style strategies that are easy to test, scale, review, and place into a manual portfolio.

## Canonical Strategy Families

Every individual strategy must use exactly one of these canonical lowercase family values, classified by its primary trade hypothesis and executable entry trigger:

- `momentum`: a finite recent return, candle displacement, rate of change, speed, acceleration, or finite-lookback directional-oscillator imbalance must be unusually strong and determines trade direction.
- `trend following`: a persistent directional state defined by smoothed-price alignment, slope, directional structure, or a trend regime determines trade direction without requiring an unusually strong recent impulse.
- `mean reversion`: trade direction opposes displacement from an explicit equilibrium or normal value because price is expected to return toward it.
- `breakout`: a fresh outward breach of a pre-entry structural extreme, range, support/resistance level, or channel edge determines trade direction.
- `volatility`: a change in movement magnitude or variability is the non-replaceable entry-timing alpha, while the mechanically symmetric long/short selector is secondary and replaceable.

Opening-range, Donchian, session-range, prior-high/low, support/resistance, and compression entries are `breakout` when a fresh outward breach determines direction. A trend state that selects or permits one pending-stop side remains a filter when execution still requires a later breach of the pre-entry boundary; trend alignment that immediately triggers an order without such a breach is `trend following`. A moving average, regression value, midpoint, or other central-tendency measure is not a breakout boundary merely because price crosses it. Bollinger or envelope entries are `mean reversion` when they trade back toward the center and `breakout` when they trade outward after a fresh breach. ATR, Bollinger width, or another volatility measure used only as a filter, stop, sizing input, or threshold normalizer does not make a strategy `volatility`. Symmetric pending stops outside a range remain `breakout` even when a contraction or expansion gate is mandatory, because the boundary breach selects direction. Use `volatility` only when no structural breach, equilibrium return, required directional impulse, or persistent trend state supplies executable direction and the simple symmetric selector is genuinely replaceable. Scalping and holding period are execution-horizon descriptions, not strategy families.

For hybrids, classify the non-replaceable mechanism that supplies the economic reason and trade direction. A generic eligibility gate is a filter. A same-direction oscillator threshold is momentum when its finite-lookback imbalance is required; a low-trend or ranging gate does not make that entry mean reversion. When a mandatory impulse-magnitude condition aligns with a trend-state filter, classify as `momentum`; use `trend following` when the persistent state supplies the entry without requiring an unusually strong finite-recent impulse. If several conditions are required, ask which one could not be replaced by another simple gate without changing the thesis. A `volatility` strategy must still obey the one-strategy, one-position-at-a-time composition rules; it cannot use simultaneous opposing positions, pairs, or multi-leg execution. A mirrored one-cancels-other pending-order pair remains a single `breakout` entry mechanism when its unfilled sibling is cancelled immediately after a fill.

The agent may propose varied CTA-style mechanisms when the backbone is simple, price/time based, and easy to implement in one `.mq5`, but each mechanism must still be assigned exactly one canonical family.

Aroon thresholds based on time since a high/low describe a persistent directional state, not a price-impulse magnitude. Apply the shared classifier standard to the actual calculation; an oscillator name or 0-100 scale alone does not imply `momentum`.

All entry, exit, and filter signal prices must come from completed bars (source shift 1 or later). Execution at the next new-bar tick is allowed, but current/next-bar open confirmation is not: do not require `Open[0]`, `High[0]`, `Low[0]`, or `Close[0]`, and do not substitute live bid/ask for a prohibited current-bar signal. Design any confirmation from completed bars before the specification is locked.

## Search Allocation

Accepted-stage test yield guides exploitation choices, so asset and strategy-family combinations with stronger evidence receive the exploitation slots. Duplicate outcomes remain observable research telemetry and do not reduce a cell's empirical yield score. To avoid repeatedly spending the exploit lane on an already occupied catalog region, the yield leader temporarily rotates to the least-recently used asset among cells within 15% of its score only when that leader has at least 12 selections in the recent allocation window and at least 60% were duplicate blocks (the window scales with the configured exploitation share: 30 allocations at 60%, 90 at 20%, and 180 at 10%; retain at least that much allocation history). The guard has no persistent cooldown state and expires as the rolling window moves.

The current production research allocation is 20% yield exploitation, 70% evenly spaced coverage, and 10% mechanism discovery. This operator-selected setting broadens research beyond the productive USDJPY catalog while retaining all eight assets. It uses the existing controls: `TIRO_AUTONOMOUS_SEARCH_EXPLORATION_PCT=70` and `TIRO_AUTONOMOUS_MECHANISM_DISCOVERY_PCT=10`; exploitation receives the remaining percentage. Unconfigured deployments retain the 60/30/10 code defaults. Follow the configured fixed schedule without adding asset caps, exclusions, or new cooldowns. Mechanism-first discovery chooses compatible test conditions after invention, so discovery does not promise a fixed per-asset share; coverage retains its evidence floors and rotation.

Coverage keeps its deterministic canonical-family and timeframe rotation, but its asset choice closes the largest rolling total or primary valid-broad-test deficit first. The default floors are 10 valid broad tests and 10 valid primary-asset broad tests per configured asset within the normal 14-day search-yield window. Transfers count toward the total floor but cannot satisfy the primary floor. Generation, duplicate, validation, compile, source, zero-trade, and metricless failures count toward neither floor. Deficit ties prefer the asset with the oldest relevant primary or total valid broad test and then the scheduled asset rotation; once every configured asset meets both floors, uniform asset rotation resumes. A failed attempt creates no special retry queue: its missing evidence naturally leaves the deficit open for a later ordinary coverage slot. Mechanism-first discovery reserves its scheduled slot without selecting a yield-ranked cell. It invents the economic hypothesis first, then selects compatible conditions and classifies the executable family. Among equally suitable declared initial conditions, the least recently researched condition is primary. Legacy discovery-cell selection remains available only when the mechanism-first feature is disabled.

For legacy candidates without a research plan, declared transferability scope applies to both initial scouts and later broad expansion: condition-specific work stays on its original asset/timeframe, asset-specific work stays on its original asset, and timeframe-specific work stays on its original timeframe. New planned candidates use their explicit applicability and independent initial representatives. A wider declaration requires a recorded economic mechanism, session, and scale-compatibility rationale before testing; passing metrics alone do not widen it. Cross-asset tests record that rationale. Index long-only strategies remain within the approved US equity-index universe.

Coverage and mechanism discovery change only which idea is attempted. They do not relax de-duplication, broad, optimization, forward, final, or cross-condition thresholds, and they do not change the candidate's declared transferability scope.

Mechanism-first discovery chooses the economically appropriate exit without rotating exit or filter suggestions. Prefer no entry filter; add only independently motivated filters within the existing limits. Material lifecycle novelty, explicit exit consistency, and filter-efficiency evidence remain required. Legacy exit/filter suggestions are advisory when the mechanism-first feature is disabled.

Recent feedback retains each measured initial or expansion condition with its asset, timeframe, run, metrics and observed failure reason. A rejection applies to that tested implementation and condition; do not infer a blanket family or backbone ban across markets. Technical and metricless failures are not empirical rejection evidence. Learn from successful and unsuccessful conditions together. Do not repeat unchanged failed tests, and reuse an unchanged core only through its existing owner and permitted research plan.

The scheduled allocation is stable over time:

- Do not introduce family saturation, global idea exhaustion, or a persistent novelty cooldown.
- Do not reduce fresh-idea frequency, change allocation lanes, or alter the fixed schedule because recent ideas were duplicates. The bounded rolling saturation guard may rotate only the cell used by an already scheduled exploit slot; it never changes the cell's empirical yield score or declares the idea space exhausted.
- If a bounded fresh-idea attempt finds no admissible lifecycle core, record that outcome and finish the allocation normally. The next scheduled allocation runs the same workflow.
- Novelty and duplicate rates never control lane scheduling or empirical yield scoring. Duplicate saturation may control only the bounded exploit-cell rotation described above.
- Backend-health cooldown and autonomous probing remain allowed when the duplicate-search infrastructure itself is unavailable; this is operational recovery, not an idea-saturation response.

Continuously refresh the opportunity frontier through the normal knowledge-refresh schedule, local research cache, source-backed external research, research backlog, candidate uncertainty, rejected-strategy lessons, and mechanism discovery. Every proposed opportunity still needs a coherent economic mechanism; never manufacture novelty by mechanically combining unrelated rules.

## Mechanism-First Discovery

`TIRO_AUTONOMOUS_MECHANISM_FIRST_DISCOVERY_ENABLED` defaults to `true`. Only the existing mechanism-discovery allocations gain an extra compact invention step; the fixed 20/70/10 production allocation, productive-work priorities, evaluation gates and operator-submitted idea workflow remain intact. Set it to `false` and restart the worker for the legacy cell-first discovery path.

Discovery alternates open invention and research-seeded invention using a durable ordinal. Its initial prompt contains supported data/markets, execution constraints, optional independent source observations, and a short unranked history of recently explored questions/mechanisms. It never receives an allocator cell, performance leaderboard, past strategy recipes, outcome statistics, or rotating exit/filter quotas. Return zero to three concise causal hypotheses; an empty attempt is recorded normally. Original ideas do not need supporting papers.

After the drafts are preserved, retrieve relevant memory and formalize one into the normal strategy specification. Select by causal coherence, material difference and a discriminating test, never predicted profitability or familiarity. Scarce evidence warrants investigation; measured rejections concern their recorded implementation and conditions. Copy the chosen causal thesis and lifecycle-core fields unchanged. Materially different revisions require a separately identified hypothesis, not a silent rewrite. Declare applicability, independent initial representatives, defaults, and follow-ups before metrics. Assign the family after the mechanism and use the least recently researched equally suitable declared primary condition. The definitive lifecycle duplicate gate still runs before source generation.

Persist full discovery provenance in the normal strategy/variant research records, with model operation IDs, chosen and unselected drafts, sources, test placement, timing, and outcomes. Unselected sketches and open questions remain untested material; technical interruptions never become empirical failures. Interrupted allocations remain accounted for across restarts. Review is marked due after 50 settled discovery allocations; examine mechanism breadth, duplicate losses, measured stage progression, latency and billed operations, then eventual portfolio correlation. This review does not automatically change allocation percentages or thresholds.

Targeted knowledge refreshes alternate with open research questions using the existing provider budgets, deep-search route, cache and cadence. Build questions from hypotheses, reported source observations and measured condition differences. Track normalized and semantically related question identities, prior findings and remaining gaps; a revisit needs an explicit new gap. Track canonical source URLs, consumption and reported observation changes; cache age, a new provider request ID, or changed summary wording alone does not establish intellectual novelty. A reused source may still answer a different question.

Research prompts ask for observations, competing explanations, contradictions, applicability and evidence additions; facts reported by a provider remain separate from model conjectures and Tiro's measured test results. Source/topic selection uses recency of research usage rather than backtest yield. Question indexing is bounded (24 semantic checks and 12 admissions per UTC day, at most 64 pending frontier questions), and pending targeted research is protected from frontier queue churn. These capacity limits never reduce strategy-generation frequency or create an alpha ban. Reuse the existing worker, catalog, research cache and agenda; do not add a separate agent service or an unbounded regeneration loop.

## Research Inputs For Inspiration

Tiro may create original strategy ideas. Memory and UniFuncs research are information inputs that help Tiro think, avoid repeated work, challenge assumptions, and refine hypotheses.

Internal inspiration inputs:

- Tiro's prior tested strategies.
- Tiro's broad-characterization observations.
- Tiro's optimization trait curves.
- Tiro's forward-test failures and successes.
- Tiro's weekly refresh decay observations.
- Human notes and rejected-idea lessons.

External inspiration inputs through UniFuncs:

- Algo-trading forums such as MQL5 and Myfxbook.
- Academic repositories such as SSRN and arXiv.
- Social media articles and discussions such as Substack, Medium, and X/Twitter.
- Personal trading blogs and independent research websites.
- Quant-company alpha, factor, market-structure, and execution reports.

Research rules:

- Use `research.local_lookup` before provider calls. Autonomous UniFuncs provider calls use asynchronous `deep_search` with flagship model `s3-pro` and `max_depth = 5`; do not use shallow `web_search` for strategy ideation because it tends to return thin URL lists. Automatic `deep_research` stays disabled unless `TIRO_AUTONOMOUS_DEEP_RESEARCH_ENABLED=true` after that provider route passes operational validation. Cache reuse is depth-matched, so ask for a paid depth only when that provider path is actually intended.
- Store source URLs, UniFuncs request IDs, and concise source notes.
- Convert useful observations into simple MT5-testable CTA hypotheses.
- Original Tiro-created ideas are allowed when they obey all strategy constraints.
- Use memory and external research as inspiration, not as a required source of the idea.
- Treat Tiro backtests, parsed reports, and weekly refresh metrics as proof.
- Reject ideas that cannot be implemented from broker-provided price/time data.

## Lifecycle Core, Similarity, And Learning

Before proposing a new strategy, search the canonical alpha catalog and supporting memory for economically similar lifecycle cores.

The canonical lifecycle core contains:

- `reference_structure`: the market anchor or structure being observed.
- `non_replaceable_setup`: the prerequisite state that cannot be replaced without changing the thesis.
- `entry_trigger`: the parameter-independent event that opens the trade.
- `directional_behavior`: trend, contrarian, long-only, short-only, or bidirectional behavior and how direction is chosen.
- `entry_time_structure`: a material temporal relationship such as session-open reaction or state-then-trigger ordering, without numeric clock values.
- `primary_exit`: the economically central exit mode and trigger that realizes or invalidates the thesis.

The lifecycle core excludes strategy and backbone names, asset, timeframe, numeric lookbacks and thresholds, exact entry or exit clock values, optional filter thresholds, stop-loss and sizing parameters, and operational safety flattening.

A primary exit is material only when its economic behavior is central to the strategy. Changing a time-bound realization into price-behavior invalidation can create a different lifecycle core. Changing an exit from 15:30 to 15:45, altering a holding-period number, changing a protective stop, or adding a server-time safety flatten does not.

Parameter-only and contextual changes include:

- Lookback length changes.
- Numeric entry-time, exit-time, or session-window changes.
- Numeric holding-period changes within the same primary-exit mode.
- Stop-loss, risk, and sizing changes.
- Timeframe or asset changes.
- Optional filter or filter-threshold changes.

For example, placing symmetric stops at the last 100 candles' high/low and closing at one clock time is the same lifecycle core as using the last 50 candles and another clock time when both retain the same time-gated range-breakout entry and time-bound exit. Treat those differences as optimization, condition testing, or a bounded variant under the existing strategy.

Similarity has different meanings by live lifecycle cohort:

- `portfolio_reference`: strategies in `under_review`, `standby`, `active`, `watchlist`, or `retired`, plus a condition already at `stored_for_review`. Exact or strongly equivalent lifecycle cores block a new strategy ID and route to the canonical owner. A rejected or candidate member can never weaken this protection.
- `candidate`: research still in progress. An exact core routes to the existing candidate rather than starting parallel work. A similar but materially different lifecycle may proceed only after adjudication establishes a real core difference and an explicit learning delta tied to the candidate's unresolved evidence.
- `rejected`: negative research evidence, not a permanent exclusion zone. An exact core must not be rerun as a fresh strategy ID. A similar lifecycle may proceed when it explicitly addresses the observed failure or uncertainty with a material core change; non-core refinements remain variants of the existing strategy.

Candidate evidence is not automatically negative. Weight it by its best condition stage: `broad_candidate`, `broad_approved`, `optimized_passed`, `forward_passed`, or `stored_for_review`. For a rejection, use the stage, tested conditions, metrics, and recorded reason to learn what actually failed rather than generalizing that the whole direction is invalid.

A research-side similarity pass requires a structured learning delta containing:

- Parent strategy or canonical-core identity.
- Parent lifecycle cohort and best evidence stage.
- Observed failure or unresolved uncertainty.
- Material lifecycle-core component being changed.
- Economic reason the change addresses that evidence.
- Expected effect of the change.

Names, parameters, assets, timeframes, optional filters, risk settings, and safety exits cannot satisfy a learning delta. Lesson and research-note similarity may guide adjudication, but only a live strategy/catalog record may create a hard duplicate block.

Once admitted, the learning delta remains immutable lineage across same-core refinements. Empirical terminal outcomes must preserve the parent evidence, attempted change, expected effect, tested condition, terminal stage, and observed metrics. Do not repeat a rejected delta unchanged. Treat `stored_for_review` as positive review-stage evidence rather than production proof, and do not generalize one condition's result across markets or timeframes without evidence. Operational source, validation, compilation, or provider failures are not alpha outcomes.

Generation redundancy and portfolio redundancy remain separate controls. Lifecycle-core similarity prevents the same economic strategy from being regenerated. After sufficient comparable return evidence exists, realized return correlation against the portfolio-reference cohort determines whether a materially distinct strategy is still too correlated for portfolio inclusion.

Automatic portfolio rebalancing requires every selected pair to have at least 12 common monthly returns, rejects any pair with absolute correlation above 0.80, and minimizes average absolute pairwise correlation. Negative correlation is not treated as free diversification when its magnitude is extreme. These defaults may be tightened operationally, but incomplete or shorter samples never qualify automatically.

## Transferability Scope

For new ideas, author a bounded `parameter_manifest.research_plan` before observing backtests. Preserve the original thesis and declare applicable markets, compatible timeframes, session constraints and economic/timeframe-compatibility rationales. A session-specific or market-group-specific idea is not necessarily restricted to one exact asset/timeframe. Choose a small set of independent representative initial conditions within the configured cap, and optional evidence-driven follow-ups within the expansion cap. Every explicitly permitted operator market needs an initial representative test when it fits the cap.

Each planned condition includes a reason and optional defaults for existing named thesis inputs. Preserve clock-relative horizons and sessions when changing timeframe; bar-relative rules may intentionally retain bar counts only with an explicit rationale. Never change risk/execution settings, fixed inputs or filter enablement through research-plan overrides. All conditions must fit the economic mechanism and operator exclusions. Original operator constraints survive into the stored plan; model-generated interpretations do not replace the original thesis.

Explicit plan applicability governs all tests. The legacy scope categories below continue to govern candidates without a research plan and provide compatibility descriptions for existing records. Do not infer universal applicability merely to obtain more tests.

Every new candidate must classify its intended broad-characterization scope before source generation:

- `condition_specific`: the thesis is intended for the exact starting asset/timeframe.
- `asset_specific`: the thesis is tied to one asset but may work on nearby timeframes.
- `timeframe_specific`: the thesis is tied to one timeframe/session horizon but may work across representative assets.
- `universal_candidate`: the thesis uses generic price/time mechanics and could theoretically transfer across liquid approved conditions.

Default to `condition_specific` unless the thesis clearly earns a broader scope.

The candidate metadata must include `transferability_scope` and a concise `transferability_rationale`.

Broader scope is a testing policy, not a promotion shortcut. Every asset/timeframe result remains a separate condition with its own evidence.

## Scale-Aware Signal And Filter Design

When a strategy may be tested beyond one exact asset/timeframe, design the backbone, filters, and tunable thresholds with condition portability in mind.

Start a new hypothesis with no entry filter. Add one only when it has an independent economic or execution role. Use two only when both roles are distinct and necessary; never add filters merely to make a familiar backbone look new.

Prefer threshold units whose meaning survives asset and timeframe changes:

- Ratios, such as fast ATR divided by slow ATR, current range divided by recent average range, or candle body divided by range.
- Percent-of-price measurements for distance, spread, stop, or range concepts.
- ATR-normalized measurements, such as breakout distance divided by ATR, when the thesis is about movement relative to local volatility.
- Session, bar-count, or `PERIOD_CURRENT` concepts when the thesis depends on horizon rather than an absolute price unit.

Avoid using raw price-unit, point, pip, or absolute ATR-value thresholds as default signal or filter definitions because their meaning changes heavily across symbols, quote precision, price level, and timeframe.

Condition-specific absolute units are allowed only when the thesis genuinely depends on that market's microstructure or a broker execution constraint. In that case, keep the transferability scope conservative and explain the condition-specific unit choice in `transferability_rationale`, the filter rationale, or the parameter manifest.

## Strategy Families To Avoid

Reject these families:

- Grid strategies.
- Martingale strategies.
- Anti-martingale position ladders.
- Pair trading.
- Stat-arbitrage spreads.
- Cointegration strategies.
- Portfolio optimizer strategies that require several symbols as jointly traded legs.
- Strategies that need complex cross-asset execution logic.

Do not use strategy ideas that are difficult to manually add, remove, rank, and maintain inside a portfolio.

## Directional Bias Policy

Default strategy ideas must be long/short symmetric.

Allowed exception:

- `US500`, `US30`, and `USTEC` ideas may be long-only when the thesis explicitly relies on broad US equity-index long-side behavior.
- Because this introduces directional bias, the idea must be simpler than a symmetric strategy: one clear long trigger, one clear exit, no short-entry branch, no take profit, and no more than 1 filter.
- Prefer 0 filters for the first broad-characterization version.
- Do not propose short-only ideas.
- Do not propose long-only ideas for non-index assets unless a future human instruction explicitly approves a new exception.

## Multi-Timeframe Logic

Use `PERIOD_CURRENT` only.

When a strategy needs higher-timeframe context, approximate it with longer periods on `PERIOD_CURRENT`.

An exact prior completed server-day high-low range is a calendar session, not a longer lookback or the previous `PERIOD_CURRENT` bar. Specify it as a server-day session range computed from completed `PERIOD_CURRENT` bars with `ReadLatestCompletedServerSessionRange`. Do not list `PERIOD_D1` in the parameter manifest. If a fixed bar lookback is intended instead, describe it as a lookback rather than a prior day.

Examples:

- On M5, use a longer lookback to approximate M15 or H1 context.
- On M15, use a longer moving-average or range lookback to approximate H1 context.

Do not hardcode `PERIOD_H1`, `PERIOD_H4`, or other alternate timeframe calls inside the EA.

## Multi-Symbol Factors

Multi-symbol factors are allowed only when they are simple, broker-provided, and used as context.

Allowed:

- Use BTCUSD direction or volatility as a simple context factor for another strategy.
- Use XAUUSD direction or volatility as a simple context factor for another strategy.
- Use a one-symbol context filter with clear intuition.
- Use only symbols from the approved broad-characterization universe.

Rejected:

- Pair trading one symbol against another.
- Long one symbol and short another as a linked spread.
- Cointegration, beta-neutral, or spread reversion logic.
- Multi-symbol logic that requires portfolio-level execution.

The traded strategy must still place trades only for its intended symbol unless a human explicitly approves a future exception.

## Portfolio Fit

Every idea must be:

- One strategy in one `.mq5`.
- Long/short symmetric by default, with only the documented `US500`/`US30`/`USTEC` long-only exception.
- Price/time based.
- Backtestable from MT5 broker data.
- Rankable by profit factor, trade count, and robust factor.
- Simple enough to manually sub in or sub out of a portfolio.
