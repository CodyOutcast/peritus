INSERT INTO risk_profile (risk_profile_id, config_json, active)
VALUES (
  'RISK-001',
  '{
    "primary_profitability_metric": "robust_factor",
    "robust_factor_formula": "sqrt(trade_count) * (profit_factor - 1)",
    "profitability_inputs": ["profit_factor", "trade_count"],
    "trait_metrics_are_diagnostic_only": true,
    "broad_characterization_min_profit_factor": 1.1,
    "broad_characterization_min_trade_count": 400,
    "in_sample_min_profit_factor": 1.3,
    "in_sample_min_trade_count": 400,
    "forward_min_profit_factor": 1.3,
    "max_conditions_per_asset_for_forward_test": 1,
    "max_relative_drawdown_pct": 40,
    "max_repair_attempts": 3,
    "monitoring_scores_scale": "0_to_100",
    "edge_decay_score_formula": "max(0, min(100, 100 * (original_robust_factor - recent_robust_factor) / max(abs(original_robust_factor), 1)))",
    "drawdown_deterioration_score_formula": "max(0, min(100, 100 * (recent_relative_drawdown_pct - original_relative_drawdown_pct) / max(original_relative_drawdown_pct, 1)))",
    "trade_frequency_change_pct_formula": "100 * (recent_trades_per_month - original_trades_per_month) / max(original_trades_per_month, 1)",
    "edge_decay_alert_threshold": 30,
    "drawdown_deterioration_alert_threshold": 25,
    "trade_frequency_drop_alert_pct": 40
  }'::jsonb,
  true
)
ON CONFLICT (risk_profile_id)
DO UPDATE SET
  config_json = EXCLUDED.config_json,
  active = EXCLUDED.active;
