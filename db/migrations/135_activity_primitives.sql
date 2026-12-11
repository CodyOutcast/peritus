-- Reviewed vendor rolling observations retain the existing conservative family,
-- not a fresh allowance. No old calculations or receipts change.
CREATE OR REPLACE FUNCTION research_reviewed_signal_lineage(feature text) RETURNS text
 LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public AS $$
 SELECT CASE WHEN feature IN ('momentum','residual_momentum','price_reversal','steady_return_fraction','depth_deficit_avoidance','low_volatility','downside_resilience','trend_acceleration','price_path_efficiency','range_position','physical_depth_growth','rank_blend','observed_activity_imbalance','observed_activity_intensity') THEN 'reviewed_price_momentum_v1' ELSE NULL END
$$;
