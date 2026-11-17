-- Materialize the JavaScript-canonical V3 alpha core on the existing catalog
-- records. The repair script performs the canonical backfill after this
-- additive schema migration; SQL deliberately does not reimplement the core.

ALTER TABLE strategy
  ADD COLUMN IF NOT EXISTS alpha_core_policy_version TEXT NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS alpha_core_hash TEXT NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS alpha_core_components_json JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE strategy_variant
  ADD COLUMN IF NOT EXISTS alpha_core_policy_version TEXT NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS alpha_core_hash TEXT NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS alpha_core_components_json JSONB NOT NULL DEFAULT '{}'::jsonb;

CREATE INDEX IF NOT EXISTS idx_strategy_alpha_core_lookup
  ON strategy (alpha_core_policy_version, alpha_core_hash)
  INCLUDE (strategy_id, current_variant_id, current_status)
  WHERE alpha_core_hash <> ''
    AND lower(COALESCE(strategy_family, '')) <> 'portfolio_ea';

CREATE INDEX IF NOT EXISTS idx_strategy_variant_alpha_core_lookup
  ON strategy_variant (alpha_core_policy_version, alpha_core_hash)
  INCLUDE (strategy_id, variant_id)
  WHERE alpha_core_hash <> '';

-- These partial indexes make the fail-closed coverage guard cheap once the
-- explicit JavaScript backfill has completed (the normal result is no rows).
CREATE INDEX IF NOT EXISTS idx_strategy_alpha_core_materialization_gap
  ON strategy (strategy_id)
  WHERE lower(COALESCE(strategy_family, '')) <> 'portfolio_ea'
    AND (
      alpha_core_policy_version <> 'v3_exit_lifecycle'
      OR alpha_core_hash = ''
      OR alpha_core_components_json = '{}'::jsonb
    );

CREATE INDEX IF NOT EXISTS idx_strategy_variant_alpha_core_materialization_gap
  ON strategy_variant (strategy_id, variant_id)
  WHERE alpha_core_policy_version <> 'v3_exit_lifecycle'
     OR alpha_core_hash = ''
     OR alpha_core_components_json = '{}'::jsonb;
