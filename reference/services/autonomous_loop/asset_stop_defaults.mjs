const STOP_LOSS_PERCENT = Object.freeze({
  BTCUSD: 5,
  US500: 2, US30: 2, USTEC: 2,
  EURUSD: 1, GBPUSD: 1, USDJPY: 1, XAUUSD: 1
});

// Called only when authoring a new hypothesis's initial source. Persist the
// values, rather than consulting today's defaults when continuing old work.
export function withNewAssetStopDefaults(candidate) {
  const manifest = candidate.parameter_manifest || {};
  if (manifest.asset_stop_defaults) return candidate;
  const override = manifest.stop_loss_override;
  if (override !== undefined && (!override || typeof override.percent !== "number"
    || !Number.isFinite(override.percent) || override.percent <= 0
    || typeof override.reason !== "string" || !override.reason.trim())) {
    throw new Error("An explicit stop-loss override requires a positive percent and its reason.");
  }
  const assets = new Set([
    String(candidate.intended_asset || candidate.symbol || "").toUpperCase(),
    ...(manifest.research_plan?.applicability?.assets || []).map(asset => String(asset).toUpperCase())
  ].filter(Boolean));
  const byAsset = Object.fromEntries([...assets].map(asset => [asset, override?.percent ?? STOP_LOSS_PERCENT[asset] ?? 1]));
  return { ...candidate, parameter_manifest: { ...manifest,
    asset_stop_defaults: { version: 1, policy: "asset_sl_20261017", percent_by_asset: byAsset }
  } };
}

export function researchStopLossPercent(candidate, asset) {
  const snapshot = candidate.parameter_manifest?.asset_stop_defaults;
  if (!snapshot) return null; // Legacy and previously frozen research keep their original inputs.
  const value = snapshot.percent_by_asset?.[String(asset || "").toUpperCase()];
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) {
    throw new Error(`The frozen stop-loss defaults do not cover research asset: ${asset}`);
  }
  return value;
}
