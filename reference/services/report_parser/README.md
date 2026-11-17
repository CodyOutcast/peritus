# Report Parser Service

Responsibilities:

- Parse MT5 XML reports.
- Do not parse or store MT5 HTML reports.
- Extract core metrics.
- Extract profit factor.
- Extract total trade count.
- Compute robust factor with `sqrt(trade_count) * (profit_factor - 1)`.
- Extract trade logs.
- Build equity curves.
- Compute derived traits.
- Parse sequential optimization sweep results into parameter trait curves.
- Extract the Deals trade-history table from XML reports.
- Build monthly return series from closed trade profit, commission, swap, and balance fields.
- Reject malformed reports with structured errors.

XML Deals parsing:

- Parse MT5 XML as the only report format.
- Locate the row where a cell equals `Deals`.
- Treat the rows below that marker as the trade-history section.
- Extract at least `Time`, `Profit`, `Balance`, `Commission`, and `Swap`.
- Keep rows where `Profit != 0`.
- Convert `Time` to datetime.
- Compute net deal PnL as `Profit + Commission + Swap`.
- Aggregate net deal PnL by month.
- Compute monthly return as monthly net PnL divided by month-start balance.
- Fill missing months from `2020.01.01` to the report end month with `0`.

Implementation note:

- Use Python table parsing for this engine.
- Fixed `skiprows` is allowed for ad hoc inspection, but production parsing should find the `Deals` marker row instead of hardcoding a row number.

Trait metrics:

- Win percentage.
- Buy/sell trade count comparison.
- Average and median hold time.
- Drawdown behavior.
- Profit concentration.
- Time-of-day and day-of-week distribution.
- Parameter sweep values, PF, trade count, robust factor, trade filtering, and selection notes.

Trait metrics are for diagnosis and strategy improvement. They do not determine profitability ranking.
