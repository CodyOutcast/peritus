// Pending selections in durable workflow events are reservations. Terminal jobs
// release them automatically; a worker restart does not change their ownership.
export const pendingPortfolioRebalanceReservationsSql = `
  SELECT event.strategy_id AS portfolio_strategy_id,
         event.payload_json->>'action_id' AS action_id,
         selected.value->>'strategy_id' AS strategy_id, selected.value->>'condition_id' AS condition_id
  FROM workflow_event event
  JOIN strategy portfolio ON portfolio.strategy_id = event.strategy_id
  CROSS JOIN LATERAL jsonb_array_elements(
    CASE WHEN jsonb_typeof(event.payload_json->'selection'->'selected_results')='array'
      THEN event.payload_json->'selection'->'selected_results'
      WHEN jsonb_typeof(event.payload_json->'selection'->'selected_strategy_ids')='array'
      THEN (SELECT jsonb_agg(jsonb_build_object('strategy_id',v))
        FROM jsonb_array_elements_text(event.payload_json->'selection'->'selected_strategy_ids') ids(v))
      ELSE '[]'::jsonb END
  ) selected(value)
  WHERE event.strategy_id <> $1
    AND event.state IN ('portfolio_ea.rebalance', 'portfolio_ea.rebalanced')
    AND event.status = 'started'
    AND COALESCE(event.payload_json->>'job_status', 'queued')
      IN ('processing', 'new', 'queued', 'in_progress', 'running')
    AND portfolio.current_status = 'active'
    AND lower(btrim(COALESCE(portfolio.strategy_family, ''))) = 'portfolio_ea'
`;

export async function lockPortfolioRebalanceMembership(client) {
  // Always acquire this before portfolio/event row locks, in both admission and
  // activation. Compilation and uploads happen outside this transaction lock.
  await client.query("SELECT pg_advisory_xact_lock(hashtextextended($1::text, 0))", [
    "tiro:portfolio_rebalance_membership"
  ]);
}

export async function assertPortfolioRebalanceOwnership(client, {
  portfolioStrategyId, strategyIds, conditionIds = [], targetSize = 10, includeActive = true
}) {
  const result = await client.query(`
    WITH pending AS (${pendingPortfolioRebalanceReservationsSql}),
    full_portfolios AS (
      SELECT component.portfolio_strategy_id
      FROM portfolio_ea_component component
      JOIN strategy portfolio ON portfolio.strategy_id = component.portfolio_strategy_id
      WHERE component.portfolio_strategy_id <> $1
        AND portfolio.current_status = 'active'
        AND lower(btrim(COALESCE(portfolio.strategy_family, ''))) = 'portfolio_ea'
      GROUP BY component.portfolio_strategy_id
      HAVING COUNT(DISTINCT component.component_strategy_id) >= $3::int
    )
    SELECT portfolio_strategy_id, strategy_id, action_id, 'pending' AS ownership
    FROM pending WHERE strategy_id = ANY($2::text[])
      AND (condition_id IS NULL OR cardinality($5::text[])=0 OR condition_id=ANY($5::text[]))
    UNION ALL
    SELECT component.portfolio_strategy_id, component.component_strategy_id,
           NULL AS action_id, 'active' AS ownership
    FROM portfolio_ea_component component
    JOIN full_portfolios USING (portfolio_strategy_id)
    WHERE $4::boolean AND component.component_strategy_id = ANY($2::text[])
      AND (component.component_condition_id IS NULL OR cardinality($5::text[])=0 OR component.component_condition_id=ANY($5::text[]))
      AND component.portfolio_variant_id=(SELECT current_variant_id FROM strategy WHERE strategy_id=component.portfolio_strategy_id)
  `, [portfolioStrategyId, strategyIds, targetSize, includeActive,conditionIds]);
  if (result.rowCount) {
    const error = new Error("Portfolio rebalance selection conflicts with another active portfolio or pending rebalance.");
    error.statusCode = 409;
    error.details = { portfolio_strategy_id: portfolioStrategyId, conflicts: result.rows };
    throw error;
  }
}
