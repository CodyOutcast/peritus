# Correlation Engine

Responsibilities:

- Read the normalized equity-curve balance series produced from parsed MT5
  evidence.
- Build full-window monthly return series for each strategy when it is uploaded for review.
- Compare the new strategy against all existing portfolio-section strategies with monthly return series, excluding `candidate`, `rejected`, and `portfolio_ea` strategies.
- Store pairwise monthly-return correlations.
- Provide portfolio similarity evidence for human review.

Input:

- Parsed MT5 equity-curve observations with normalized UTC time and balance.
- Strategy ID, variant ID, and condition ID.

Monthly return method:

- Use the approved evidence period from the source run.
- Sort balance observations within each UTC calendar month.
- Calculate `(last observed balance - first observed balance) / first observed
  balance`, rounded to eight decimal places.
- Persist the first balance, last balance, net change, and observation count as
  private provenance with source method
  `first_last_observed_balance_calendar_month_v1`.
- During public publication, fill calendar months without observations inside
  the evidence period with `0%` before deriving Sharpe or correlations.
- Reject series that cannot reproduce their private inputs or cannot resolve to
  the originating parsed equity-curve artifact.

Correlation method:

- Use Pearson correlation on aligned monthly return series.
- Compare only overlapping months.
- Store each pair once with canonical ordering: `strategy_a_id < strategy_b_id`.
- Store `correlation`, `abs_correlation`, `common_month_count`, and overlap dates.

Update policy:

- Build the monthly return series once when a strategy is uploaded for review.
- Store correlations for the non-portfolio-EA strategy graph shown in the frontend portfolio section: every current non-`candidate`/non-`rejected` non-`portfolio_ea` strategy with enough overlapping monthly returns should have a pair row with every other eligible strategy.
- Do not recalculate the review-upload series during weekly refresh.
- Weekly refresh updates the replaceable XML report slot and metric snapshots, not the locked review correlation series.

Use:

- High absolute correlation means the strategy may duplicate existing portfolio behavior.
- Low or negative correlation can make a profitable strategy more useful for portfolio construction.
- Correlation is portfolio-fit context, not a profitability metric.
