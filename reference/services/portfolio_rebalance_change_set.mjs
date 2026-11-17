function cleanText(value) {
  return String(value ?? "").trim();
}

function positiveOrder(value, fallback) {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : fallback;
}

function componentIdentity(component = {}) {
  const strategyId = cleanText(component.strategy_id || component.component_strategy_id);
  const variantId = cleanText(component.variant_id || component.component_variant_id);
  const conditionId=cleanText(component.condition_id || component.component_condition_id);
  return `${strategyId}::${variantId}${conditionId ? `::${conditionId}` : ""}`;
}

function portfolioComponentSnapshot(component = {}, fallbackOrder = 1) {
  const displayOrder = positiveOrder(component.display_order, fallbackOrder);
  const strategyId = cleanText(component.strategy_id || component.component_strategy_id);
  const variantId = cleanText(component.variant_id || component.component_variant_id) || null;
  return {
    strategy_id: strategyId,
    variant_id: variantId,
    ...(cleanText(component.condition_id || component.component_condition_id) ? {condition_id:cleanText(component.condition_id || component.component_condition_id)} : {}),
    strategy_name: cleanText(component.strategy_name || component.component_strategy_name || strategyId),
    display_order: displayOrder,
    slot_name: cleanText(component.slot_name) || `S${String(displayOrder).padStart(2, "0")}`,
    symbol: cleanText(component.symbol) || null,
    timeframe: cleanText(component.timeframe) || null,
    risk_stop_fraction: finiteNumberOrNull(component.risk_stop_fraction),
    strategy_comment: cleanText(component.strategy_comment) || null,
    enabled: component.enabled === undefined ? true : Boolean(component.enabled)
  };
}

export function portfolioComponentKeys(components = []) {
  return (components || []).map((component) => componentIdentity(component));
}

export function buildPortfolioRebalanceChangeSet(beforeComponents = [], afterComponents = []) {
  const before = beforeComponents.map((component, index) => portfolioComponentSnapshot(component, index + 1));
  const after = afterComponents.map((component, index) => portfolioComponentSnapshot(component, index + 1));
  const beforeByIdentity = new Map(before.map((component) => [componentIdentity(component), component]));
  const afterByIdentity = new Map(after.map((component) => [componentIdentity(component), component]));
  const removed = before.filter((component) => !afterByIdentity.has(componentIdentity(component)));
  const added = after.filter((component) => !beforeByIdentity.has(componentIdentity(component)));
  const retained = after
    .filter((component) => beforeByIdentity.has(componentIdentity(component)))
    .map((component) => ({
      ...component,
      previous_display_order: beforeByIdentity.get(componentIdentity(component)).display_order,
      previous_slot_name: beforeByIdentity.get(componentIdentity(component)).slot_name
    }));
  const moved = retained
    .filter((component) => component.previous_display_order !== component.display_order)
    .map((component) => ({
      strategy_id: component.strategy_id,
      variant_id: component.variant_id,
      ...(component.condition_id ? {condition_id:component.condition_id} : {}),
      strategy_name: component.strategy_name,
      from_display_order: component.previous_display_order,
      from_slot_name: component.previous_slot_name,
      to_display_order: component.display_order,
      to_slot_name: component.slot_name
    }));
  const slotCount = Math.max(before.length, after.length);
  const slotChanges = [];
  for (let index = 0; index < slotCount; index += 1) {
    const previous = before[index] || null;
    const next = after[index] || null;
    if (previous && next && componentIdentity(previous) === componentIdentity(next)) continue;
    slotChanges.push({
      display_order: index + 1,
      slot_name: next?.slot_name || previous?.slot_name || `S${String(index + 1).padStart(2, "0")}`,
      change_type: previous && next ? "replaced" : next ? "added" : "removed",
      before: previous,
      after: next
    });
  }
  return {
    schema_version: 1,
    changed: added.length > 0 || removed.length > 0 || moved.length > 0,
    before_count: before.length,
    after_count: after.length,
    added_count: added.length,
    removed_count: removed.length,
    retained_count: retained.length,
    moved_count: moved.length,
    before_component_keys: portfolioComponentKeys(before),
    after_component_keys: portfolioComponentKeys(after),
    added,
    removed,
    retained,
    moved,
    slot_changes: slotChanges
  };
}

function finiteNumberOrNull(value) {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}
