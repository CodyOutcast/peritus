ALTER TABLE strategy_condition
  ADD COLUMN IF NOT EXISTS final_reoptimization_search_plan_json JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE strategy_condition
  ADD COLUMN IF NOT EXISTS final_reoptimization_trait_curves_json JSONB NOT NULL DEFAULT '{}'::jsonb;
