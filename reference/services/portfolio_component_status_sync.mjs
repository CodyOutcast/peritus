import { createHash } from "node:crypto";

export const portfolioComponentStatusSyncReason = "Portfolio membership status sync.";

function sha256Text(value) {
  return createHash("sha256").update(String(value)).digest("hex");
}

function safeId(value, fallback = "item") {
  return String(value || fallback)
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 120) || fallback;
}

function idFromParts(prefix, parts) {
  return `${safeId(prefix)}_${sha256Text(parts.map((part) => String(part ?? "")).join("|")).slice(0, 24)}`;
}

function cleanStrategyIds(strategyIds) {
  if (!Array.isArray(strategyIds)) return [];
  return [...new Set(strategyIds.map((id) => String(id || "").trim()).filter(Boolean))];
}

function jsonb(value, fallback = {}) {
  return JSON.stringify(value ?? fallback);
}

export async function syncPortfolioComponentStatusesForPortfolio(client, portfolioStrategyId, options = {}) {
  const components = await client.query(`
    SELECT DISTINCT component.component_strategy_id
    FROM portfolio_ea_component component
    JOIN strategy portfolio ON portfolio.strategy_id = component.portfolio_strategy_id
    WHERE component.portfolio_strategy_id = $1
      AND lower(btrim(COALESCE(portfolio.strategy_family, ''))) = 'portfolio_ea'
    ORDER BY component.component_strategy_id
  `, [portfolioStrategyId]);
  // An empty scope means all strategies to the shared sync function.
  // Empty portfolios and individual strategies must never trigger a global sync.
  if (!components.rowCount) return null;
  return syncPortfolioComponentStrategyStatuses(client, {
    ...options,
    strategyIds: components.rows.map((row) => row.component_strategy_id)
  });
}

export async function syncPortfolioComponentStrategyStatuses(client, options = {}) {
  const strategyIds = cleanStrategyIds(options.strategyIds);
  const scoped = strategyIds.length > 0;
  // Only an explicit activation may supersede a watchlist/review decision.
  // Ordinary reconciliation and deactivation must preserve those decisions.
  const activatePortfolioStrategyId = String(options.activatePortfolioStrategyId || "").trim() || null;
  const reason = String(options.reason || portfolioComponentStatusSyncReason).trim().slice(0, 500) || portfolioComponentStatusSyncReason;
  const approvedBy = String(options.approvedBy || "portfolio_membership_sync").trim().slice(0, 100) || "portfolio_membership_sync";
  const source = String(options.source || "portfolio_component_status_sync").trim().slice(0, 100) || "portfolio_component_status_sync";
  const requestedAt = new Date().toISOString();

  const resultChanges=await client.query(`WITH eligible AS (
    SELECT c.condition_id,c.strategy_id,c.result_status AS old_status,
      CASE WHEN EXISTS (SELECT 1 FROM portfolio_ea_component p JOIN strategy portfolio ON portfolio.strategy_id=p.portfolio_strategy_id
        WHERE p.component_condition_id=c.condition_id AND portfolio.current_status='active'
          AND portfolio.current_variant_id=p.portfolio_variant_id AND lower(portfolio.strategy_family)='portfolio_ea')
      THEN 'active' ELSE 'standby' END AS new_status
    FROM strategy_condition c JOIN strategy s USING(strategy_id)
    WHERE c.result_selected AND NOT s.research_stopped
      AND (c.result_status IN ('active','standby') OR (
        c.result_status IN ('under_review','watchlist') AND s.current_status NOT IN ('retired','rejected') AND EXISTS (
          SELECT 1 FROM portfolio_ea_component p JOIN strategy portfolio ON portfolio.strategy_id=p.portfolio_strategy_id
          WHERE portfolio.strategy_id=$3 AND portfolio.current_status='active'
            AND lower(portfolio.strategy_family)='portfolio_ea' AND p.enabled
            AND p.portfolio_variant_id=portfolio.current_variant_id
            AND p.component_strategy_id=c.strategy_id AND p.component_condition_id=c.condition_id
            AND p.component_variant_id=c.variant_id AND p.symbol=c.asset AND p.timeframe=c.timeframe
        )
      ))
      AND ($2::boolean=false OR c.strategy_id=ANY($1::text[])) FOR UPDATE OF c
  ) UPDATE strategy_condition c SET result_status=e.new_status,updated_at=now() FROM eligible e
    WHERE c.condition_id=e.condition_id AND e.old_status<>e.new_status
    RETURNING c.condition_id,c.strategy_id,e.old_status,e.new_status,c.updated_at`,[strategyIds,scoped,activatePortfolioStrategyId]);
  for (const row of resultChanges.rows) await client.query(`INSERT INTO workflow_event
    (event_id,strategy_id,state,status,payload_json) VALUES($1,$2,'portfolio.asset_result_status_sync','completed',$3::jsonb)`,
    [idFromParts("event",[row.condition_id,requestedAt]),row.strategy_id,jsonb(row)]);

  const changedResult = await client.query(
    `
      WITH eligible AS (
        SELECT
          s.strategy_id,
          s.current_status AS old_status,
          CASE
            WHEN EXISTS (
              SELECT 1
              FROM portfolio_ea_component pec
              JOIN strategy portfolio
                ON portfolio.strategy_id = pec.portfolio_strategy_id
              WHERE pec.component_strategy_id = s.strategy_id
                AND portfolio.current_status = 'active'
                AND portfolio.current_variant_id = pec.portfolio_variant_id
                AND (NOT EXISTS(SELECT 1 FROM strategy_condition selected WHERE selected.strategy_id=s.strategy_id AND selected.result_selected)
                  OR EXISTS(SELECT 1 FROM strategy_condition selected WHERE selected.condition_id=pec.component_condition_id
                    AND selected.result_selected AND selected.result_status IN ('active','standby')))
                AND lower(btrim(COALESCE(portfolio.strategy_family, ''))) = 'portfolio_ea'
            )
            THEN 'active'
            ELSE 'standby'
          END AS new_status,
          (
            SELECT count(*)::int
            FROM portfolio_ea_component pec
            JOIN strategy portfolio
              ON portfolio.strategy_id = pec.portfolio_strategy_id
            WHERE pec.component_strategy_id = s.strategy_id
              AND portfolio.current_status = 'active'
              AND portfolio.current_variant_id = pec.portfolio_variant_id
                AND (NOT EXISTS(SELECT 1 FROM strategy_condition selected WHERE selected.strategy_id=s.strategy_id AND selected.result_selected)
                  OR EXISTS(SELECT 1 FROM strategy_condition selected WHERE selected.condition_id=pec.component_condition_id
                    AND selected.result_selected AND selected.result_status IN ('active','standby')))
              AND lower(btrim(COALESCE(portfolio.strategy_family, ''))) = 'portfolio_ea'
          ) AS portfolio_membership_count
        FROM strategy s
        WHERE NOT s.research_stopped
          AND (s.current_status IN ('active', 'standby') OR (
            s.current_status IN ('candidate','under_review','watchlist') AND EXISTS (
              SELECT 1 FROM portfolio_ea_component p JOIN strategy portfolio ON portfolio.strategy_id=p.portfolio_strategy_id
              WHERE portfolio.strategy_id=$3 AND portfolio.current_status='active'
                AND lower(portfolio.strategy_family)='portfolio_ea' AND p.enabled
                AND p.portfolio_variant_id=portfolio.current_variant_id AND p.component_strategy_id=s.strategy_id
                AND (NOT EXISTS(SELECT 1 FROM strategy_condition selected WHERE selected.strategy_id=s.strategy_id AND selected.result_selected)
                  OR EXISTS(SELECT 1 FROM strategy_condition selected WHERE selected.condition_id=p.component_condition_id
                    AND selected.strategy_id=s.strategy_id AND selected.result_selected AND selected.result_status='active'
                    AND selected.variant_id=p.component_variant_id AND selected.asset=p.symbol AND selected.timeframe=p.timeframe))
            )
          ))
          AND lower(btrim(COALESCE(s.strategy_family, ''))) <> 'portfolio_ea'
          AND ($2::boolean = false OR s.strategy_id = ANY($1::text[]))
        FOR UPDATE OF s
      ),
      changed AS (
        UPDATE strategy s
        SET current_status = e.new_status,
            updated_at = now()
        FROM eligible e
        WHERE s.strategy_id = e.strategy_id
          AND e.new_status <> e.old_status
        RETURNING
          s.strategy_id,
          e.old_status,
          e.new_status,
          e.portfolio_membership_count,
          s.updated_at
      )
      SELECT strategy_id, old_status, new_status, portfolio_membership_count, updated_at
      FROM changed
      ORDER BY strategy_id
    `,
    [strategyIds, scoped, activatePortfolioStrategyId]
  );

  const changes = [];
  for (const [index, row] of changedResult.rows.entries()) {
    const statusEventId = idFromParts("status", [
      "portfolio_membership_sync",
      row.strategy_id,
      row.old_status,
      row.new_status,
      reason,
      requestedAt,
      index
    ]);
    await client.query(
      `
        INSERT INTO strategy_status_history (status_event_id, strategy_id, old_status, new_status, reason, approved_by)
        VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT (status_event_id) DO NOTHING
      `,
      [statusEventId, row.strategy_id, row.old_status, row.new_status, reason, approvedBy]
    );
    changes.push({
      status_event_id: statusEventId,
      strategy_id: row.strategy_id,
      old_status: row.old_status,
      new_status: row.new_status,
      portfolio_membership_count: Number(row.portfolio_membership_count || 0),
      updated_at: row.updated_at instanceof Date ? row.updated_at.toISOString() : row.updated_at || null
    });
  }

  const workflowEventId = idFromParts("event", [
    "portfolio_component_status_sync",
    source,
    scoped ? strategyIds.join(",") : "all",
    requestedAt,
    changes.length
  ]);
  await client.query(
    `
      INSERT INTO workflow_event (event_id, state, status, payload_json)
      VALUES ($1, 'portfolio_component_status_sync', $2, $3::jsonb)
      ON CONFLICT (event_id) DO NOTHING
    `,
    [
      workflowEventId,
      changes.length || resultChanges.rowCount ? "completed" : "skipped",
      jsonb({
        source,
        reason,
        approved_by: approvedBy,
        scoped,
        activate_portfolio_strategy_id: activatePortfolioStrategyId,
        strategy_ids: scoped ? strategyIds : null,
        changed_count: changes.length,
        changes,
        result_changed_count: resultChanges.rowCount,
        result_changes: resultChanges.rows,
        requested_at: requestedAt
      })
    ]
  );

  return {
    changed_count: changes.length,
    changes,
    result_changes:resultChanges.rows,
    scoped,
    strategy_ids: scoped ? strategyIds : null,
    workflow_event_id: workflowEventId,
    reason
  };
}
