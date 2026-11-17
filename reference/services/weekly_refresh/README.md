# Weekly Refresh Service

Responsibilities:

- Load strategies in every lifecycle status except `candidate` and `rejected`.
- Temporarily compile `.mq5`.
- Re-run configured backtests.
- Append weekly metric snapshots.
- Store the latest XML report in one replaceable database/COS slot per strategy.
- Update refreshed strategy rankings from Tiro's own evaluation metrics.

Raw report storage:

- Store XML only.
- Do not store HTML.
- Each refreshed strategy has one `weekly_performance_xml` slot.
- Replace the slot each week with the latest XML URI and hash.
- Keep historical metrics in `weekly_metric_snapshot`; do not keep historical raw weekly XML files.

Every refreshed window stores:

- Profit factor.
- Trade count.
- Robust factor: `sqrt(trade_count) * (profit_factor - 1)`.

Recent performance comparisons use recent-window robust factor. Trait metrics remain diagnostic context.
