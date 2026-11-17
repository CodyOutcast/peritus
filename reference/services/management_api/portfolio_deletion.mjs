import { createHash } from "node:crypto";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { lockPortfolioRebalanceMembership } from "../portfolio_rebalance_ownership.mjs";
import { syncPortfolioComponentStrategyStatuses } from "../portfolio_component_status_sync.mjs";

const deletionEventId = id => `portfolio_deleted_${createHash("sha256").update(id).digest("hex")}`;
const problem = (statusCode, message, details = {}) => Object.assign(new Error(message), { statusCode, details });

export function activePortfolioDeletionActions(queueDir, portfolio) {
  if (!existsSync(queueDir)) return [];
  const active = new Set(["processing", "new", "queued", "in_progress", "running"]);
  const matches = [];
  for (const entry of readdirSync(queueDir, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".json")) continue;
    // Fail closed on an unreadable queue: deletion cannot safely assess work.
    const record = JSON.parse(readFileSync(join(queueDir, entry.name), "utf8"));
    if (!active.has(String(record.status || "queued").toLowerCase())) continue;
    const payload = record.payload || {};
    let generatedId;
    if (record.intent === "portfolio_ea_generation" && !payload.strategy_id) {
      const name = String(payload.portfolio_name || payload.name || "portfolio_ea");
      const slug = name.toLowerCase().replace(/[^a-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 120) || "item";
      const seed = record.id || `${name}:${JSON.stringify(payload.components || [])}`;
      generatedId = `PORTFOLIO-${slug.toUpperCase().slice(0, 42)}-${createHash("sha256").update(seed).digest("hex").slice(0, 8).toUpperCase()}`;
    }
    const ids = [record.strategy_id, payload.strategy_id, generatedId,
      ...(Array.isArray(payload.components) ? payload.components.map(row => row.strategy_id) : [])];
    if (ids.includes(portfolio.strategy_id)) matches.push({ id: record.id, status: record.status });
  }
  return matches;
}

// Call under the membership lock when persisting a generated portfolio. A stale
// creation worker must never recreate an ID that an operator has deleted.
export async function assertPortfolioNotDeleted(client, strategyId) {
  const result = await client.query("SELECT 1 FROM workflow_event WHERE event_id=$1", [deletionEventId(strategyId)]);
  if (result.rowCount) throw problem(409, "This portfolio ID has been deleted; create a new portfolio instead.");
}

export async function deletePortfolio(client, strategyId, body, { activeActions = () => [], context = {} } = {}) {
  const id = String(strategyId || "").trim();
  if (!id) throw problem(400, "portfolio_strategy_id is required.");
  if (!body || typeof body !== "object" || Array.isArray(body)) throw problem(400, "A JSON object is required.");
  const reason = typeof body.reason === "string" ? body.reason.trim() : "";
  const approvedBy = typeof body.approved_by === "string" ? body.approved_by.trim() : "";
  if (reason.length < 5) throw problem(400, "reason must contain at least 5 characters.");
  if (!approvedBy) throw problem(400, "approved_by is required.");

  await client.query("BEGIN");
  try {
    await lockPortfolioRebalanceMembership(client);
    const existing = await client.query("SELECT strategy_id,name,strategy_family,current_status,current_variant_id FROM strategy WHERE strategy_id=$1 FOR UPDATE", [id]);
    const portfolio = existing.rows[0];
    if (!portfolio) {
      const previous = await client.query("SELECT payload_json FROM workflow_event WHERE event_id=$1 AND state='operator.portfolio_deleted'", [deletionEventId(id)]);
      if (!previous.rowCount) throw problem(404, "Portfolio was not found.");
      const { requested_by, ...original } = previous.rows[0].payload_json;
      await client.query("COMMIT");
      return { ...original, deleted: false, already_deleted: true };
    }
    // Names, ID prefixes and component counts are not proof of a portfolio.
    if (String(portfolio.strategy_family).trim().toLowerCase() !== "portfolio_ea") {
      throw problem(400, "Only portfolio_ea portfolios can be deleted; individual strategies are not supported.");
    }

    const pending = await client.query(`SELECT payload_json->>'action_id' AS action_id FROM workflow_event
      WHERE strategy_id=$1 AND state IN ('portfolio_ea.rebalance','portfolio_ea.rebalanced') AND status='started'
        AND COALESCE(payload_json->>'job_status','queued') IN ('processing','new','queued','in_progress','running')`, [id]);
    const actions = await activeActions(portfolio);
    const runs = await client.query("SELECT run_id FROM run WHERE strategy_id=$1 AND status IN ('queued','running')", [id]);
    if (pending.rowCount || actions.length || runs.rowCount) {
      throw problem(409, "Portfolio has queued or running work. Retry after it finishes.", {
        action_ids: [...new Set([...pending.rows.map(row => row.action_id), ...actions.map(row => row.id)].filter(Boolean))],
        run_ids: runs.rows.map(row => row.run_id)
      });
    }
    const references = await client.query(`SELECT DISTINCT portfolio_strategy_id FROM portfolio_ea_component
      WHERE portfolio_strategy_id<>$1 AND (component_strategy_id=$1
        OR component_variant_id IN (SELECT variant_id FROM strategy_variant WHERE strategy_id=$1)
        OR component_condition_id IN (SELECT condition_id FROM strategy_condition WHERE strategy_id=$1))`, [id]);
    const descendants = await client.query(`SELECT DISTINCT strategy_id FROM strategy_variant
      WHERE strategy_id<>$1 AND parent_variant_id IN (SELECT variant_id FROM strategy_variant WHERE strategy_id=$1)`, [id]);
    if (references.rowCount || descendants.rowCount) {
      throw problem(409, "Other portfolios or strategies reference this portfolio. Remove those references first.", {
        portfolio_strategy_ids: references.rows.map(row => row.portfolio_strategy_id),
        strategy_ids: descendants.rows.map(row => row.strategy_id)
      });
    }
    const components = await client.query("SELECT DISTINCT component_strategy_id FROM portfolio_ea_component WHERE portfolio_strategy_id=$1 AND component_strategy_id<>$1", [id]);
    // This owned selection has an immediate RESTRICT reference to run. Remove
    // it before cascading the portfolio's runs; external selections still block.
    await client.query("DELETE FROM website_strategy_evidence_selection WHERE strategy_id=$1", [id]);
    await client.query("DELETE FROM strategy WHERE strategy_id=$1", [id]);
    // Never pass an empty scope: the shared synchronizer treats that as global.
    const sync = components.rowCount ? await syncPortfolioComponentStrategyStatuses(client, {
      strategyIds: components.rows.map(row => row.component_strategy_id),
      reason: `Portfolio ${id} deleted: ${reason}`, approvedBy, source: "operator_portfolio_deletion"
    }) : null;
    const result = {
      status: "deleted", portfolio_strategy_id: id, portfolio_name: portfolio.name,
      previous_status: portfolio.current_status, deleted: true, already_deleted: false,
      deleted_at: new Date().toISOString(), approved_by: approvedBy, reason,
      portfolio_status_sync: sync, workflow_event_id: deletionEventId(id)
    };
    // No strategy/variant FK: this audit record and the ID tombstone survive deletion.
    await client.query(`INSERT INTO workflow_event(event_id,state,status,payload_json)
      VALUES($1,'operator.portfolio_deleted','completed',$2::jsonb)`, [deletionEventId(id), JSON.stringify({ ...result, requested_by: context })]);
    await client.query("COMMIT");
    return result;
  } catch (error) {
    await client.query("ROLLBACK");
    if (["23503", "23001"].includes(error.code)) throw problem(409, "Other records still reference this portfolio. No changes were made.");
    throw error;
  }
}
