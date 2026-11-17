-- The first-nonempty alias correction changes canonical lifecycle-core hashes.
-- Keep the applied 012 migration immutable and advance the policy revision so
-- every older materialization fails closed until the JavaScript backfill runs.

DROP INDEX IF EXISTS idx_strategy_alpha_core_materialization_gap;
DROP INDEX IF EXISTS idx_strategy_variant_alpha_core_materialization_gap;

CREATE INDEX idx_strategy_alpha_core_materialization_gap
  ON strategy (strategy_id)
  WHERE lower(COALESCE(strategy_family, '')) <> 'portfolio_ea'
    AND (
      alpha_core_policy_version <> 'v3_exit_lifecycle_r1'
      OR alpha_core_hash = ''
      OR alpha_core_components_json = '{}'::jsonb
    );

CREATE INDEX idx_strategy_variant_alpha_core_materialization_gap
  ON strategy_variant (strategy_id, variant_id)
  WHERE alpha_core_policy_version <> 'v3_exit_lifecycle_r1'
     OR alpha_core_hash = ''
     OR alpha_core_components_json = '{}'::jsonb;
