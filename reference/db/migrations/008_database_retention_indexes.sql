CREATE INDEX IF NOT EXISTS idx_run_completed_retention
  ON run(completed_at, run_id)
  WHERE completed_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_trade_run_retention
  ON trade(run_id);

CREATE INDEX IF NOT EXISTS idx_monthly_corr_computed_retention
  ON strategy_monthly_return_correlation(computed_at, strategy_a_id, strategy_b_id);
