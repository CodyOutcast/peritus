CREATE INDEX IF NOT EXISTS idx_workflow_event_portfolio_rebalance_recent
ON workflow_event (created_at DESC, strategy_id, event_id DESC)
WHERE strategy_id IS NOT NULL
  AND state IN ('portfolio_ea.rebalance', 'portfolio_ea.rebalanced');

CREATE INDEX IF NOT EXISTS idx_workflow_event_portfolio_rebalance_strategy
ON workflow_event (strategy_id, created_at DESC, event_id DESC)
WHERE state IN ('portfolio_ea.rebalance', 'portfolio_ea.rebalanced');
