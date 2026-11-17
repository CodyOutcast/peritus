CREATE INDEX IF NOT EXISTS idx_strategy_updated_pipeline
ON strategy (updated_at DESC NULLS LAST, strategy_id);

CREATE INDEX IF NOT EXISTS idx_strategy_variant_created_pipeline
ON strategy_variant (created_at DESC NULLS LAST, strategy_id, variant_id);

CREATE INDEX IF NOT EXISTS idx_strategy_variant_strategy_latest
ON strategy_variant (strategy_id, created_at DESC, variant_id);

CREATE INDEX IF NOT EXISTS idx_strategy_condition_updated_pipeline
ON strategy_condition (updated_at DESC NULLS LAST, strategy_id);

CREATE INDEX IF NOT EXISTS idx_strategy_condition_strategy_latest
ON strategy_condition (strategy_id, updated_at DESC, variant_id);

CREATE INDEX IF NOT EXISTS idx_run_touched_pipeline
ON run ((COALESCE(completed_at, created_at)) DESC NULLS LAST, strategy_id, run_id);

CREATE INDEX IF NOT EXISTS idx_run_strategy_latest
ON run (strategy_id, variant_id, (COALESCE(completed_at, created_at)) DESC);

CREATE INDEX IF NOT EXISTS idx_metric_snapshot_strategy_latest
ON metric_snapshot (strategy_id, variant_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_metric_snapshot_run_latest
ON metric_snapshot (run_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_artifact_strategy_mq5_latest
ON artifact (strategy_id, variant_id, created_at DESC)
WHERE kind = 'mq5_source';

CREATE INDEX IF NOT EXISTS idx_artifact_run_latest
ON artifact (run_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_optimization_result_run_best
ON optimization_result (run_id, rank ASC NULLS LAST, created_at DESC);
