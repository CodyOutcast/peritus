-- Repair only verifiable legacy fallbacks. Historical source metadata and EA
-- artifacts remain unchanged; workflow events retain the prior descriptions.
WITH original AS MATERIALIZED (
  SELECT DISTINCT ON (strategy_id) strategy_id,variant_id,research_source_sha256,
    research_metadata_json AS metadata,parameter_manifest_json AS manifest
  FROM strategy_variant ORDER BY strategy_id,created_at,variant_id
), provenance AS (
  SELECT original.*,
    COALESCE(
      NULLIF(btrim(metadata#>>'{parameter_manifest,research_plan,thesis}'),''),
      NULLIF(btrim(metadata#>>'{parameter_manifest,research_plan,hypothesis}'),''),
      NULLIF(btrim(metadata#>>'{parameter_manifest,research_plan_provenance,thesis}'),''),
      NULLIF(btrim(metadata#>>'{parameter_manifest,research_plan_provenance,hypothesis}'),''),
      NULLIF(btrim(manifest#>>'{research_plan,thesis}'),''),
      NULLIF(btrim(manifest#>>'{research_plan,hypothesis}'),''),
      NULLIF(btrim(manifest#>>'{research_plan_provenance,thesis}'),''),
      NULLIF(btrim(manifest#>>'{research_plan_provenance,hypothesis}'),''),
      NULLIF(btrim(metadata#>>'{research_plan,thesis}'),''),
      NULLIF(btrim(metadata#>>'{research_plan,hypothesis}'),''),
      NULLIF(btrim(metadata#>>'{research_plan_provenance,thesis}'),''),
      NULLIF(btrim(metadata#>>'{research_plan_provenance,hypothesis}'),'')
    ) AS original_thesis,
    COALESCE(
      NULLIF(btrim(metadata#>>'{parameter_manifest,research_plan,hypothesis}'),''),
      NULLIF(btrim(metadata#>>'{parameter_manifest,research_plan_provenance,hypothesis}'),''),
      NULLIF(btrim(manifest#>>'{research_plan,hypothesis}'),''),
      NULLIF(btrim(manifest#>>'{research_plan_provenance,hypothesis}'),''),
      NULLIF(btrim(metadata#>>'{research_plan,hypothesis}'),''),
      NULLIF(btrim(metadata#>>'{research_plan_provenance,hypothesis}'),''),
      NULLIF(NULLIF(btrim(metadata->>'hypothesis'),''),'Manual frontend .mq5 upload.')
    ) AS explicit_legacy_hypothesis
  FROM original
), candidates AS (
  SELECT s.hypothesis AS previous_hypothesis,p.*
  FROM strategy s JOIN provenance p USING(strategy_id)
  WHERE lower(s.strategy_family)<>'portfolio_ea' AND s.strategy_id NOT LIKE 'MANUAL-%'
    AND COALESCE(p.metadata->>'origin','')<>'manual_frontend_upload'
    AND p.original_thesis IS NOT NULL AND p.original_thesis<>'Manual frontend .mq5 upload.'
    AND btrim(s.hypothesis) IS DISTINCT FROM p.original_thesis
    AND (NULLIF(btrim(s.hypothesis),'') IS NULL OR s.hypothesis='Manual frontend .mq5 upload.'
      OR (p.explicit_legacy_hypothesis IS NULL AND
        btrim(s.hypothesis) IN (NULLIF(btrim(p.metadata->>'logic_summary'),''),NULLIF(btrim(p.metadata->>'rule_summary'),''))))
), repaired AS (
  UPDATE strategy s SET hypothesis=c.original_thesis,updated_at=now()
  FROM candidates c WHERE s.strategy_id=c.strategy_id AND s.hypothesis IS NOT DISTINCT FROM c.previous_hypothesis
  RETURNING s.strategy_id,c.variant_id,c.previous_hypothesis,c.original_thesis,c.research_source_sha256
)
INSERT INTO workflow_event(event_id,strategy_id,variant_id,state,status,payload_json)
SELECT 'description_hypothesis_'||md5(strategy_id||original_thesis),strategy_id,variant_id,
  'strategy.description_repaired','completed',jsonb_build_object(
    'method','verified_legacy_summary_fallback','migration','020_strategy_description_provenance',
    'previous_hypothesis',previous_hypothesis,'hypothesis',original_thesis,'source_variant_id',variant_id,
    'research_source_sha256',research_source_sha256)
FROM repaired ON CONFLICT(event_id) DO NOTHING;

-- Only products using the new original-source single-strategy execution path
-- inherit descriptions. Existing module portfolios and custom text stay intact.
WITH single_products AS (
  SELECT s.strategy_id,s.hypothesis,s.logic_summary,s.rule_summary,s.current_variant_id,
    p.component_strategy_id,p.component_variant_id,p.component_condition_id,p.strategy_name,
    p.settings_json->>'source_sha256' AS component_source_sha256,
    source.hypothesis AS source_hypothesis,source.logic_summary AS source_logic,source.rule_summary AS source_rule,
    c.result_metadata_json AS result_metadata,v.research_metadata_json AS variant_metadata
  FROM strategy s JOIN strategy_variant product ON product.variant_id=s.current_variant_id
  JOIN portfolio_ea_component p ON p.portfolio_strategy_id=s.strategy_id AND p.portfolio_variant_id=s.current_variant_id
  JOIN strategy source ON source.strategy_id=p.component_strategy_id
  JOIN strategy_variant v ON v.variant_id=p.component_variant_id AND v.strategy_id=p.component_strategy_id
  LEFT JOIN strategy_condition c ON c.condition_id=p.component_condition_id AND c.strategy_id=p.component_strategy_id
    AND c.variant_id=p.component_variant_id
  WHERE lower(s.strategy_family)='portfolio_ea' AND s.backbone_rules_json->>'execution'='single_strategy_original'
    AND p.enabled AND (SELECT count(*) FROM portfolio_ea_component all_components WHERE all_components.portfolio_strategy_id=s.strategy_id)=1
    AND NULLIF(p.settings_json->>'source_sha256','') IS NOT NULL
    AND product.validation_json->>'original_source_sha256'=p.settings_json->>'source_sha256'
    AND ((p.component_condition_id IS NOT NULL AND c.final_mq5_sha256=p.settings_json->>'source_sha256')
      OR (p.component_condition_id IS NULL AND v.mq5_sha256=p.settings_json->>'source_sha256'))
), inherited AS (
  SELECT single_products.*,
    COALESCE(NULLIF(NULLIF(btrim(source_hypothesis),''),'Manual frontend .mq5 upload.'),
      NULLIF(btrim(variant_metadata#>>'{parameter_manifest,research_plan,thesis}'),''),
      NULLIF(btrim(variant_metadata#>>'{parameter_manifest,research_plan,hypothesis}'),''),
      NULLIF(btrim(variant_metadata#>>'{parameter_manifest,research_plan_provenance,thesis}'),''),
      NULLIF(btrim(variant_metadata#>>'{parameter_manifest,research_plan_provenance,hypothesis}'),''),
      NULLIF(NULLIF(btrim(variant_metadata->>'hypothesis'),''),'Manual frontend .mq5 upload.'),
      NULLIF(btrim(variant_metadata->>'logic_summary'),''),NULLIF(btrim(variant_metadata->>'rule_summary'),''),
      NULLIF(btrim(result_metadata#>>'{parameter_manifest,research_plan,thesis}'),''),
      NULLIF(btrim(result_metadata#>>'{parameter_manifest,research_plan,hypothesis}'),''),
      NULLIF(NULLIF(btrim(result_metadata->>'hypothesis'),''),'Manual frontend .mq5 upload.'),
      NULLIF(btrim(result_metadata->>'logic_summary'),''),NULLIF(btrim(result_metadata->>'rule_summary'),''),
      NULLIF(btrim(source_logic),''),NULLIF(btrim(source_rule),'')) AS target_hypothesis,
    COALESCE(NULLIF(btrim(result_metadata->>'logic_summary'),''),NULLIF(btrim(variant_metadata->>'logic_summary'),''),
      NULLIF(btrim(source_logic),''),NULLIF(btrim(result_metadata->>'rule_summary'),''),
      NULLIF(btrim(variant_metadata->>'rule_summary'),''),NULLIF(btrim(source_rule),'')) AS target_logic,
    COALESCE(NULLIF(btrim(result_metadata->>'rule_summary'),''),NULLIF(btrim(variant_metadata->>'rule_summary'),''),
      NULLIF(btrim(source_rule),''),NULLIF(btrim(result_metadata->>'logic_summary'),''),
      NULLIF(btrim(variant_metadata->>'logic_summary'),''),NULLIF(btrim(source_logic),'')) AS target_rule,
    'Portfolio EA that executes 1 selected strategies: '||strategy_name||'.' AS generic_summary
  FROM single_products
), candidates AS (
  SELECT inherited.*,
    CASE WHEN btrim(hypothesis) IN ('','Generated portfolio EA that executes selected active strategy modules in one Expert Advisor.',generic_summary)
      THEN COALESCE(target_hypothesis,hypothesis) ELSE hypothesis END AS new_hypothesis,
    CASE WHEN btrim(logic_summary) IN ('',generic_summary) THEN COALESCE(target_logic,logic_summary) ELSE logic_summary END AS new_logic,
    CASE WHEN btrim(rule_summary) IN ('',generic_summary) THEN COALESCE(target_rule,rule_summary) ELSE rule_summary END AS new_rule
  FROM inherited
), repaired AS (
  UPDATE strategy s SET hypothesis=c.new_hypothesis,logic_summary=c.new_logic,rule_summary=c.new_rule,updated_at=now()
  FROM candidates c WHERE s.strategy_id=c.strategy_id
    AND (s.hypothesis,s.logic_summary,s.rule_summary) IS NOT DISTINCT FROM (c.hypothesis,c.logic_summary,c.rule_summary)
    AND (s.hypothesis,s.logic_summary,s.rule_summary) IS DISTINCT FROM (c.new_hypothesis,c.new_logic,c.new_rule)
  RETURNING s.strategy_id,c.current_variant_id,c.component_strategy_id,c.component_variant_id,c.component_condition_id,
    c.component_source_sha256,c.hypothesis,c.logic_summary,c.rule_summary,c.new_hypothesis,c.new_logic,c.new_rule
)
INSERT INTO workflow_event(event_id,strategy_id,variant_id,state,status,payload_json)
SELECT 'description_single_'||md5(strategy_id||current_variant_id||component_source_sha256),strategy_id,current_variant_id,
  'strategy.description_repaired','completed',jsonb_build_object(
    'method','selected_single_strategy_descriptions','migration','020_strategy_description_provenance',
    'component_strategy_id',component_strategy_id,'component_variant_id',component_variant_id,
    'component_condition_id',component_condition_id,'component_source_sha256',component_source_sha256,
    'previous_descriptions',jsonb_build_object('hypothesis',hypothesis,'logic_summary',logic_summary,'rule_summary',rule_summary),
    'descriptions',jsonb_build_object('hypothesis',new_hypothesis,'logic_summary',new_logic,'rule_summary',new_rule))
FROM repaired ON CONFLICT(event_id) DO NOTHING;
