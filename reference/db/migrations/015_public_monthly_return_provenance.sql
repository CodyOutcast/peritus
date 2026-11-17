-- Re-attest only monthly-return series whose stored observations reproduce the
-- actual first/last observed balance calculation and whose source run retains
-- the originating parsed equity-curve artifact. Rows that cannot prove both
-- conditions deliberately retain their legacy label and are rejected by the
-- contract 2.0 publisher.

ALTER TABLE strategy_monthly_return_series
  ALTER COLUMN return_method SET DEFAULT 'first_last_observed_balance_calendar_month_v1';

UPDATE strategy_monthly_return_series AS series
SET
  return_method = 'first_last_observed_balance_calendar_month_v1',
  updated_at = now()
WHERE series.return_method = 'monthly_net_pnl_div_month_start_balance'
  AND jsonb_typeof(series.monthly_returns_json) = 'array'
  AND jsonb_array_length(series.monthly_returns_json) > 0
  AND jsonb_array_length(series.monthly_returns_json) = series.month_count
  AND series.source_run_id IS NOT NULL
  AND EXISTS (
    SELECT 1
    FROM artifact AS source_artifact
    WHERE source_artifact.run_id = series.source_run_id
      AND source_artifact.kind = 'parsed_mt5_report'
      AND lower(source_artifact.uri) LIKE '%equity_curve.json'
  )
  AND NOT EXISTS (
    SELECT 1
    FROM jsonb_array_elements(series.monthly_returns_json) AS point
    WHERE jsonb_typeof(point) <> 'object'
      OR (point->>'month') !~ '^\d{4}-\d{2}$'
      OR (point->>'start_balance') !~ '^-?\d+(\.\d+)?$'
      OR (point->>'end_balance') !~ '^-?\d+(\.\d+)?$'
      OR (point->>'net_pnl') !~ '^-?\d+(\.\d+)?$'
      OR (point->>'return') !~ '^-?\d+(\.\d+)?$'
      OR (point->>'point_count') !~ '^\d+$'
      OR (point->>'point_count')::integer < 1
      OR (point->>'start_balance')::numeric = 0
      OR abs(
        (point->>'net_pnl')::numeric
        - round((point->>'end_balance')::numeric - (point->>'start_balance')::numeric, 2)
      ) > 0.00000001
      OR abs(
        (point->>'return')::numeric
        - round(
          ((point->>'end_balance')::numeric - (point->>'start_balance')::numeric)
          / (point->>'start_balance')::numeric,
          8
        )
      ) > 0.00000001
  )
  AND (
    SELECT count(DISTINCT point->>'month')
    FROM jsonb_array_elements(series.monthly_returns_json) AS point
  ) = jsonb_array_length(series.monthly_returns_json);
