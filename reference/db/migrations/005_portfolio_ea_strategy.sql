-- Durable portfolio EA strategy support.

CREATE TABLE IF NOT EXISTS portfolio_ea_component (
  portfolio_component_id TEXT PRIMARY KEY,
  portfolio_strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  portfolio_variant_id TEXT NOT NULL REFERENCES strategy_variant(variant_id) ON DELETE CASCADE,
  component_strategy_id TEXT NOT NULL REFERENCES strategy(strategy_id) ON DELETE CASCADE,
  component_variant_id TEXT REFERENCES strategy_variant(variant_id) ON DELETE SET NULL,
  display_order INTEGER NOT NULL,
  slot_name TEXT NOT NULL,
  strategy_name TEXT NOT NULL DEFAULT '',
  symbol TEXT NOT NULL DEFAULT '',
  timeframe TEXT NOT NULL DEFAULT '',
  risk_stop_fraction NUMERIC NOT NULL DEFAULT 0.01,
  strategy_comment TEXT NOT NULL DEFAULT '',
  enabled BOOLEAN NOT NULL DEFAULT true,
  settings_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_portfolio_ea_component_portfolio
  ON portfolio_ea_component(portfolio_strategy_id, display_order);

CREATE INDEX IF NOT EXISTS idx_portfolio_ea_component_component
  ON portfolio_ea_component(component_strategy_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_portfolio_ea_component_unique_slot
  ON portfolio_ea_component(portfolio_strategy_id, component_strategy_id, COALESCE(component_variant_id, ''));
