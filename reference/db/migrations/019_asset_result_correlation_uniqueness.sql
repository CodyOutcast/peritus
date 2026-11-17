-- PostgreSQL shortened the original automatically named strategy-pair constraint.
-- Asset results require distinct correlations for each monthly series pair.
ALTER TABLE strategy_monthly_return_correlation
  DROP CONSTRAINT IF EXISTS strategy_monthly_return_correla_strategy_a_id_strategy_b_id_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_monthly_correlation_series
  ON strategy_monthly_return_correlation(series_a_id, series_b_id);
