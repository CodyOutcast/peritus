// Close queued work when the operator rejects its parent strategy; keep all performance evidence.
export async function rejectOperatorStrategyConditions(client, strategyId) {
  const result = await client.query(`
    WITH conditions_to_reject AS (
      SELECT condition_id, status AS old_status
      FROM strategy_condition
      WHERE strategy_id = $1
        AND NOT result_selected
        AND status IN ('broad_candidate', 'broad_approved', 'optimized_passed', 'forward_passed', 'stored_for_review')
      FOR UPDATE
    )
    UPDATE strategy_condition sc
    SET status = 'rejected', updated_at = now()
    FROM conditions_to_reject previous
    WHERE sc.condition_id = previous.condition_id
    RETURNING sc.condition_id, sc.variant_id, sc.asset, sc.timeframe, previous.old_status
  `, [strategyId]);
  return result.rows;
}
