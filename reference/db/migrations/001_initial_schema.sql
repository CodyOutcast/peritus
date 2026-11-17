-- Tiro initial schema.
-- Exact records live in TencentDB for PostgreSQL.
-- Semantic memory lives in Cloudflare Vectorize and references these IDs.

CREATE TABLE IF NOT EXISTS strategy (
  strategy_id TEXT PRIMARY KEY,
  current_variant_id TEXT,
  name TEXT NOT NULL,
  strategy_family TEXT NOT NULL DEFAULT '',
  hypothesis TEXT NOT NULL DEFAULT '',
  logic_summary TEXT NOT NULL DEFAULT '',
  rule_summary TEXT NOT NULL DEFAULT '',
  backbone_name TEXT NOT NULL DEFAULT '',
  backbone_narrative TEXT NOT NULL DEFAULT '',
  backbone_rules_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  backbone_tunables_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  alpha_signature_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  similarity_evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  filters_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  filter_rationale TEXT NOT NULL DEFAULT '',
  symbols JSONB NOT NULL DEFAULT '[]'::jsonb,
  timeframes JSONB NOT NULL DEFAULT '[]'::jsonb,
  current_status TEXT NOT NULL DEFAULT 'candidate'
    CHECK (current_status IN ('candidate', 'under_review', 'standby', 'active', 'watchlist', 'retired', 'rejected')),
  human_notes TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_reviewed_at TIMESTAMPTZ,
  last_weekly_refresh_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS strategy_variant (
  variant_id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  parent_variant_id TEXT REFERENCES strategy_variant(variant_id),
  variant_name TEXT NOT NULL DEFAULT '',
  strategy_name TEXT NOT NULL DEFAULT '',
  strategy_family TEXT NOT NULL DEFAULT '',
  intended_asset TEXT NOT NULL DEFAULT '',
  intended_timeframe TEXT NOT NULL DEFAULT '',
  mq5_cos_uri TEXT NOT NULL,
  mq5_sha256 TEXT NOT NULL,
  parameter_manifest_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  backbone_filter_manifest_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  broker_profile_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  data_policy_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  time_source TEXT NOT NULL DEFAULT 'TimeTradeServer',
  validation_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  source_verification_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  source_verified_sha256 TEXT NOT NULL DEFAULT '',
  source_verified_at TIMESTAMPTZ,
  change_rationale TEXT NOT NULL DEFAULT '',
  alpha_signature_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  duplicate_alpha_check_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  compile_status TEXT NOT NULL DEFAULT 'unknown',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS strategy_status_history (
  status_event_id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  old_status TEXT,
  new_status TEXT NOT NULL
    CHECK (new_status IN ('candidate', 'under_review', 'standby', 'active', 'watchlist', 'retired', 'rejected')),
  reason TEXT NOT NULL,
  approved_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS workflow_event (
  event_id TEXT PRIMARY KEY,
  strategy_id TEXT REFERENCES strategy(strategy_id) ON DELETE SET NULL,
  variant_id TEXT REFERENCES strategy_variant(variant_id) ON DELETE SET NULL,
  state TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('started', 'completed', 'failed', 'skipped')),
  payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS artifact (
  artifact_id TEXT PRIMARY KEY,
  strategy_id TEXT REFERENCES strategy(strategy_id) ON DELETE SET NULL,
  variant_id TEXT REFERENCES strategy_variant(variant_id) ON DELETE SET NULL,
  run_id TEXT,
  kind TEXT NOT NULL,
  uri TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  temporary BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS run (
  run_id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  variant_id TEXT NOT NULL REFERENCES strategy_variant(variant_id) ON DELETE CASCADE,
  run_type TEXT NOT NULL CHECK (run_type IN ('broad_characterization', 'optimization', 'forward_test', 'final_reoptimization', 'weekly_refresh', 'manual_fixture')),
  symbol TEXT NOT NULL,
  timeframe TEXT NOT NULL,
  from_date DATE NOT NULL,
  to_date DATE NOT NULL,
  model TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed')),
  failure_category TEXT,
  manifest_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS metric_snapshot (
  metric_snapshot_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES run(run_id) ON DELETE CASCADE,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  variant_id TEXT NOT NULL REFERENCES strategy_variant(variant_id) ON DELETE CASCADE,
  window_label TEXT NOT NULL,
  profit_factor NUMERIC,
  trade_count INTEGER,
  robust_factor NUMERIC,
  metrics_json JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS strategy_condition (
  condition_id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  variant_id TEXT REFERENCES strategy_variant(variant_id) ON DELETE SET NULL,
  asset TEXT NOT NULL,
  timeframe TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'broad_candidate'
    CHECK (status IN ('broad_candidate', 'broad_approved', 'optimized_passed', 'forward_passed', 'stored_for_review', 'rejected')),
  default_parameters_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  optimized_parameters_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  final_parameters_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  parameter_search_plan_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  parameter_trait_curves_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  filters_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  broad_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  broad_profit_factor NUMERIC,
  broad_trade_count INTEGER,
  broad_robust_factor NUMERIC,
  broad_traits_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  in_sample_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  in_sample_profit_factor NUMERIC,
  in_sample_trade_count INTEGER,
  in_sample_robust_factor NUMERIC,
  in_sample_traits_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  forward_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  forward_profit_factor NUMERIC,
  forward_trade_count INTEGER,
  forward_robust_factor NUMERIC,
    forward_traits_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    final_reoptimization_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    final_reoptimization_search_plan_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    final_reoptimization_trait_curves_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    final_mq5_cos_uri TEXT,
  final_mq5_sha256 TEXT,
  final_file_name TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(strategy_id, asset, timeframe)
);

CREATE TABLE IF NOT EXISTS weekly_metric_snapshot (
  weekly_snapshot_id TEXT PRIMARY KEY,
  refresh_id TEXT NOT NULL,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  variant_id TEXT NOT NULL REFERENCES strategy_variant(variant_id) ON DELETE CASCADE,
  lifecycle_status TEXT NOT NULL,
  full_window_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  full_window_profit_factor NUMERIC,
  full_window_trade_count INTEGER,
  full_window_robust_factor NUMERIC,
  recent_3m_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  recent_3m_profit_factor NUMERIC,
  recent_3m_trade_count INTEGER,
  recent_3m_robust_factor NUMERIC,
  recent_6m_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  recent_6m_profit_factor NUMERIC,
  recent_6m_trade_count INTEGER,
  recent_6m_robust_factor NUMERIC,
  recent_12m_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  recent_12m_profit_factor NUMERIC,
  recent_12m_trade_count INTEGER,
  recent_12m_robust_factor NUMERIC,
  week_over_week_delta_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  original_vs_current_delta_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  edge_decay_score NUMERIC,
  drawdown_deterioration_score NUMERIC,
  trade_frequency_change_pct NUMERIC,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS strategy_report_slot (
  report_slot_id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  variant_id TEXT REFERENCES strategy_variant(variant_id) ON DELETE SET NULL,
  condition_id TEXT REFERENCES strategy_condition(condition_id) ON DELETE SET NULL,
  slot_type TEXT NOT NULL CHECK (slot_type IN ('weekly_performance_xml')),
  run_id TEXT REFERENCES run(run_id) ON DELETE SET NULL,
  lifecycle_status TEXT NOT NULL DEFAULT '',
  xml_cos_uri TEXT NOT NULL DEFAULT '',
  xml_sha256 TEXT NOT NULL DEFAULT '',
  report_from_date DATE,
  report_to_date DATE,
  model TEXT NOT NULL DEFAULT 'ohlc',
  replaced_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(strategy_id, slot_type)
);

CREATE TABLE IF NOT EXISTS strategy_monthly_return_series (
  series_id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  variant_id TEXT REFERENCES strategy_variant(variant_id) ON DELETE SET NULL,
  condition_id TEXT REFERENCES strategy_condition(condition_id) ON DELETE SET NULL,
  source_report_slot_id TEXT REFERENCES strategy_report_slot(report_slot_id) ON DELETE SET NULL,
  source_run_id TEXT REFERENCES run(run_id) ON DELETE SET NULL,
  from_date DATE NOT NULL DEFAULT DATE '2020-01-01',
  to_date DATE NOT NULL,
  return_method TEXT NOT NULL DEFAULT 'monthly_net_pnl_div_month_start_balance',
  monthly_returns_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  month_count INTEGER NOT NULL DEFAULT 0,
  locked_after_review_upload BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(strategy_id)
);

CREATE TABLE IF NOT EXISTS strategy_monthly_return_correlation (
  correlation_id TEXT PRIMARY KEY,
  strategy_a_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  strategy_b_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  series_a_id TEXT NOT NULL REFERENCES strategy_monthly_return_series(series_id) ON DELETE CASCADE,
  series_b_id TEXT NOT NULL REFERENCES strategy_monthly_return_series(series_id) ON DELETE CASCADE,
  method TEXT NOT NULL DEFAULT 'pearson_monthly_return',
  common_month_count INTEGER NOT NULL DEFAULT 0,
  correlation NUMERIC,
  abs_correlation NUMERIC,
  overlap_start_month DATE,
  overlap_end_month DATE,
  computed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (strategy_a_id < strategy_b_id),
  UNIQUE(strategy_a_id, strategy_b_id)
);

CREATE TABLE IF NOT EXISTS trade (
  trade_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES run(run_id) ON DELETE CASCADE,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  symbol TEXT NOT NULL,
  direction TEXT NOT NULL,
  open_time TIMESTAMPTZ,
  close_time TIMESTAMPTZ,
  volume NUMERIC,
  pnl NUMERIC,
  raw_json JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS trait_sheet (
  trait_sheet_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES run(run_id) ON DELETE CASCADE,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  traits_json JSONB NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  vectorize_id TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS optimization_result (
  optimization_result_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES run(run_id) ON DELETE CASCADE,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  variant_id TEXT NOT NULL REFERENCES strategy_variant(variant_id) ON DELETE CASCADE,
  params_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  search_group TEXT NOT NULL DEFAULT '',
  parameter_name TEXT NOT NULL DEFAULT '',
  search_values_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  trait_curve_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  profit_factor NUMERIC,
  trade_count INTEGER,
  robust_factor NUMERIC,
  metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  rank INTEGER,
  stability_score NUMERIC,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS filter_evaluation (
  filter_evaluation_id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  variant_id TEXT NOT NULL REFERENCES strategy_variant(variant_id) ON DELETE CASCADE,
  filter_name TEXT NOT NULL,
  threshold_tested TEXT NOT NULL DEFAULT '',
  backbone_only_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  backbone_plus_filter_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  trades_before INTEGER,
  trades_after INTEGER,
  trades_removed_pct NUMERIC,
  profit_factor_improvement NUMERIC,
  drawdown_improvement NUMERIC,
  threshold_stability_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  accepted BOOLEAN NOT NULL DEFAULT false,
  rationale TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS forward_test_result (
  forward_test_result_id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  variant_id TEXT NOT NULL REFERENCES strategy_variant(variant_id) ON DELETE CASCADE,
  condition_id TEXT REFERENCES strategy_condition(condition_id) ON DELETE SET NULL,
  forward_window_label TEXT NOT NULL DEFAULT '2025.01.01-weekly_current_date',
  in_sample_reference_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  forward_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  forward_profit_factor NUMERIC,
  forward_trade_count INTEGER,
  forward_robust_factor NUMERIC,
  verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'fail', 'review')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS strategy_ranking (
  ranking_id TEXT PRIMARY KEY,
  refresh_id TEXT NOT NULL,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  lifecycle_status TEXT NOT NULL,
  rank INTEGER NOT NULL,
  robust_factor NUMERIC,
  full_window_robust_factor NUMERIC,
  recent_window_robust_factor NUMERIC,
  standalone_quality_score NUMERIC,
  recent_performance_score NUMERIC,
  edge_decay_score NUMERIC,
  drawdown_deterioration_score NUMERIC,
  trade_frequency_stability_score NUMERIC,
  replacement_suitability_score NUMERIC,
  score_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS active_under_review_comparison (
  comparison_id TEXT PRIMARY KEY,
  refresh_id TEXT NOT NULL,
  active_strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  under_review_strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  similarity_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  comparison_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  replacement_suitability_score NUMERIC,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS substitution_recommendation (
  recommendation_id TEXT PRIMARY KEY,
  refresh_id TEXT NOT NULL,
  recommendation_type TEXT NOT NULL CHECK (recommendation_type IN ('keep_active', 'monitor_active', 'sub_out_candidate', 'sub_in_candidate', 'retire_candidate')),
  active_strategy_id TEXT REFERENCES strategy(strategy_id) ON DELETE SET NULL,
  under_review_strategy_id TEXT REFERENCES strategy(strategy_id) ON DELETE SET NULL,
  reason TEXT NOT NULL,
  evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS decision (
  decision_id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  variant_id TEXT REFERENCES strategy_variant(variant_id) ON DELETE SET NULL,
  decision_type TEXT NOT NULL,
  verdict TEXT NOT NULL,
  reasons_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS lesson (
  lesson_id TEXT PRIMARY KEY,
  strategy_id TEXT REFERENCES strategy(strategy_id) ON DELETE SET NULL,
  variant_id TEXT REFERENCES strategy_variant(variant_id) ON DELETE SET NULL,
  text TEXT NOT NULL,
  tags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  alpha_signature_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  similar_strategy_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  duplicate_alpha_verdict TEXT NOT NULL DEFAULT '',
  confidence TEXT NOT NULL DEFAULT 'observed_once',
  vectorize_id TEXT,
  evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS research_source (
  source_id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  request_id TEXT NOT NULL,
  query TEXT NOT NULL,
  source_category TEXT NOT NULL DEFAULT '',
  url TEXT,
  title TEXT,
  metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS research_note (
  note_id TEXT PRIMARY KEY,
  source_id TEXT REFERENCES research_source(source_id) ON DELETE SET NULL,
  summary TEXT NOT NULL,
  source_category TEXT NOT NULL DEFAULT '',
  extracted_ideas_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  reliability_notes TEXT NOT NULL DEFAULT '',
  vectorize_id TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS risk_profile (
  risk_profile_id TEXT PRIMARY KEY,
  config_json JSONB NOT NULL,
  active BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_strategy_status ON strategy(current_status);
CREATE INDEX IF NOT EXISTS idx_run_strategy ON run(strategy_id, variant_id);
CREATE INDEX IF NOT EXISTS idx_metric_snapshot_robust ON metric_snapshot(strategy_id, window_label, robust_factor);
CREATE INDEX IF NOT EXISTS idx_strategy_condition_status ON strategy_condition(strategy_id, status, asset, timeframe);
CREATE INDEX IF NOT EXISTS idx_strategy_condition_robust ON strategy_condition(strategy_id, in_sample_robust_factor, forward_robust_factor);
CREATE INDEX IF NOT EXISTS idx_weekly_snapshot_refresh ON weekly_metric_snapshot(refresh_id);
CREATE INDEX IF NOT EXISTS idx_weekly_snapshot_robust ON weekly_metric_snapshot(refresh_id, lifecycle_status, full_window_robust_factor, recent_12m_robust_factor);
CREATE INDEX IF NOT EXISTS idx_report_slot_strategy ON strategy_report_slot(strategy_id, slot_type, replaced_at);
CREATE INDEX IF NOT EXISTS idx_monthly_return_series_strategy ON strategy_monthly_return_series(strategy_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_monthly_corr_a ON strategy_monthly_return_correlation(strategy_a_id, abs_correlation);
CREATE INDEX IF NOT EXISTS idx_monthly_corr_b ON strategy_monthly_return_correlation(strategy_b_id, abs_correlation);
CREATE INDEX IF NOT EXISTS idx_monthly_corr_abs ON strategy_monthly_return_correlation(abs_correlation DESC);
CREATE INDEX IF NOT EXISTS idx_ranking_refresh_status ON strategy_ranking(refresh_id, lifecycle_status);
CREATE INDEX IF NOT EXISTS idx_ranking_robust ON strategy_ranking(refresh_id, lifecycle_status, robust_factor);
CREATE INDEX IF NOT EXISTS idx_recommendation_refresh ON substitution_recommendation(refresh_id);
