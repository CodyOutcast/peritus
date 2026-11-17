-- The original hypothesis already survives subsequent research variants.
-- Fill legacy blanks from the earliest research source, without model calls.
UPDATE strategy s SET hypothesis=COALESCE(
  NULLIF(btrim(original.research_metadata_json #>> '{parameter_manifest,research_plan,hypothesis}'),''),
  NULLIF(btrim(original.research_metadata_json #>> '{parameter_manifest,research_plan_provenance,hypothesis}'),''),
  NULLIF(btrim(original.parameter_manifest_json #>> '{research_plan,hypothesis}'),''),
  NULLIF(btrim(original.parameter_manifest_json #>> '{research_plan_provenance,hypothesis}'),''),
  NULLIF(btrim(original.research_metadata_json->>'hypothesis'),''),
  NULLIF(btrim(original.research_metadata_json->>'logic_summary'),''),
  NULLIF(btrim(original.research_metadata_json->>'rule_summary'),''),
  NULLIF(btrim(s.logic_summary),''),NULLIF(btrim(s.rule_summary),''),''
)
FROM (
  SELECT DISTINCT ON(strategy_id) strategy_id,research_metadata_json,parameter_manifest_json
  FROM strategy_variant ORDER BY strategy_id,created_at,variant_id
) original
WHERE original.strategy_id=s.strategy_id AND lower(s.strategy_family)<>'portfolio_ea'
  AND (NULLIF(btrim(s.hypothesis),'') IS NULL OR s.hypothesis='Manual frontend .mq5 upload.');
