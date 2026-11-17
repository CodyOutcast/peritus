import { loadOperationalPublicationSource } from "../services/website_api/publication_source.mjs";
import { buildRuntimePublication, isEligibleStrategy } from "../services/website_api/runtime_projection.mjs";

const source = await loadOperationalPublicationSource();
const eligible = source.strategies.filter(isEligibleStrategy);
const suppressions = eligible.filter((row) => row.exceptional_suppression?.active);
const { projection, privateManifest } = buildRuntimePublication(source);

process.stdout.write(`${JSON.stringify({
  ok: true,
  contract_version: projection.publication.contract_version,
  source_version: source.source_version,
  captured_at: source.captured_at,
  eligible_strategy_count: eligible.length,
  exceptional_suppression_count: suppressions.length,
  public_draft_strategy_count: projection.strategies.length,
  public_product_count: projection.products.length,
  persistent_public_slug_count: eligible.filter((row) => row.public_slug).length,
  automatically_projected_strategy_count: eligible.filter((row) => !row.exceptional_suppression?.active && !row.public_metadata).length,
  public_evidence_count: projection.strategies.filter((entry) => entry.detail.evidence).length,
  public_edge_factor_available_count: projection.strategies.filter((entry) => entry.card.edge_factor?.status === "available").length,
  public_edge_factor_unavailable_count: projection.strategies.filter((entry) => entry.card.edge_factor?.status === "unavailable").length,
  sharpe_ratio_distribution: projection.overview.strategy_summary.sharpe_ratio_distribution,
  eligibility_reconciled: privateManifest.eligibility.public_count + privateManifest.eligibility.exceptional_suppression_count === privateManifest.eligibility.eligible_count,
  research_footprint: source.research_footprint,
  research_footprint_provenance: source.footprint_provenance.map((item) => ({
    key: item.key,
    source_version: item.source_version,
    query_sha256: item.query_sha256,
    raw_value: item.raw_value,
    public_value: item.public_value,
    precision: item.precision,
    exclusive_cutoff: item.exclusive_cutoff,
    through: item.through,
    calculated_at: item.calculated_at
  }))
}, null, 2)}\n`);
