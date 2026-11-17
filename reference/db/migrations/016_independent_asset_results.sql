-- A strategy remains one hypothesis; existing conditions own independently usable results.
ALTER TABLE strategy ADD COLUMN IF NOT EXISTS research_stopped BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE strategy_variant ADD COLUMN IF NOT EXISTS research_source_cos_uri TEXT;
ALTER TABLE strategy_variant ADD COLUMN IF NOT EXISTS research_source_sha256 TEXT;
ALTER TABLE strategy_variant ADD COLUMN IF NOT EXISTS research_metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE strategy_condition ADD COLUMN IF NOT EXISTS result_status TEXT;
ALTER TABLE strategy_condition ADD COLUMN IF NOT EXISTS result_selected BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE strategy_condition ADD COLUMN IF NOT EXISTS result_source_verification_json JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE strategy_condition ADD COLUMN IF NOT EXISTS result_metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE strategy_condition ADD COLUMN IF NOT EXISTS research_source_sha256 TEXT;
ALTER TABLE strategy_condition ADD COLUMN IF NOT EXISTS research_blocked_reason TEXT;
ALTER TABLE strategy_condition ADD COLUMN IF NOT EXISTS last_reviewed_at TIMESTAMPTZ;
ALTER TABLE strategy_condition ADD COLUMN IF NOT EXISTS last_weekly_refresh_at TIMESTAMPTZ;
ALTER TABLE weekly_metric_snapshot ADD COLUMN IF NOT EXISTS condition_id TEXT REFERENCES strategy_condition(condition_id);
ALTER TABLE portfolio_ea_component ADD COLUMN IF NOT EXISTS component_condition_id TEXT REFERENCES strategy_condition(condition_id);
CREATE INDEX IF NOT EXISTS idx_weekly_snapshot_result_latest ON weekly_metric_snapshot(strategy_id,condition_id,created_at DESC);

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'strategy_condition_result_status_check' AND conrelid='strategy_condition'::regclass) THEN
    ALTER TABLE strategy_condition ADD CONSTRAINT strategy_condition_result_status_check
      CHECK (result_status IS NULL OR result_status IN ('under_review','active','standby','watchlist','retired','rejected'));
  END IF;
END $$;

-- Preserve explicit whole-idea operator stops, including historical rejection cascades.
UPDATE strategy s SET research_stopped = true
WHERE s.current_status = 'retired' OR s.strategy_id IN (
  SELECT reviewed.strategy_id FROM workflow_event e JOIN strategy reviewed ON reviewed.strategy_id=e.strategy_id
    WHERE e.state = 'operator.strategy_status_decision'
      AND e.payload_json->>'new_status' IN ('rejected','retired')
      AND e.created_at >= COALESCE(reviewed.last_reviewed_at, reviewed.created_at)
);

-- Compiled portfolio wrappers keep their existing single lifecycle and evidence stream.
UPDATE strategy_condition c SET result_selected=false,result_status=NULL,result_metadata_json='{}'::jsonb,result_source_verification_json='{}'::jsonb FROM strategy s
WHERE s.strategy_id=c.strategy_id AND lower(s.strategy_family)='portfolio_ea';

-- Bind existing components only where asset, timeframe, variant, and final source agree.
UPDATE portfolio_ea_component p SET component_condition_id = c.condition_id
FROM strategy_condition c
WHERE p.component_condition_id IS NULL AND c.strategy_id = p.component_strategy_id
  AND c.variant_id = p.component_variant_id AND c.asset = p.symbol AND c.timeframe = p.timeframe
  AND c.status = 'stored_for_review' AND NULLIF(c.final_mq5_sha256, '') IS NOT NULL
  AND (NULLIF(p.settings_json->>'source_sha256', '') IS NULL OR p.settings_json->>'source_sha256' = c.final_mq5_sha256);

UPDATE strategy_condition c SET
  result_status = CASE WHEN s.current_status IN ('active','standby','watchlist','retired','rejected')
    THEN s.current_status ELSE 'under_review' END,
  result_source_verification_json = CASE WHEN v.source_verification_json->>'approved'='true'
    AND v.source_verified_sha256=c.final_mq5_sha256 THEN v.source_verification_json
    ELSE v.validation_json->'source_readiness_attestation' END,
  result_metadata_json = jsonb_build_object('validation',v.validation_json,'source_verified_at',v.source_verified_at),
  last_reviewed_at = s.last_reviewed_at
FROM strategy s, strategy_variant v
WHERE c.strategy_id = s.strategy_id AND c.variant_id = v.variant_id AND lower(s.strategy_family)<>'portfolio_ea'
  AND c.status = 'stored_for_review' AND c.result_status IS NULL
  AND NULLIF(c.final_mq5_cos_uri, '') IS NOT NULL AND (
    (c.final_mq5_sha256 = v.source_verified_sha256 AND v.source_verification_json->>'approved' = 'true')
    OR (c.final_mq5_sha256=v.mq5_sha256
      AND v.validation_json->'source_readiness_attestation'->>'approved'='true'
      AND v.validation_json->'source_readiness_attestation'->>'source_sha256'=c.final_mq5_sha256
      AND v.validation_json->'source_readiness_attestation'->>'method'='operator_attestation'));

WITH ranked AS (
  SELECT c.condition_id, row_number() OVER (PARTITION BY c.strategy_id,c.asset ORDER BY
    EXISTS (SELECT 1 FROM portfolio_ea_component p JOIN strategy s ON s.strategy_id=p.portfolio_strategy_id
      WHERE p.component_condition_id=c.condition_id AND s.current_status='active'
        AND p.portfolio_variant_id=s.current_variant_id) DESC,
    c.updated_at DESC,c.condition_id) AS rank
  FROM strategy_condition c WHERE c.result_status IS NOT NULL AND c.status='stored_for_review'
    AND NOT EXISTS (SELECT 1 FROM strategy_condition selected WHERE selected.strategy_id=c.strategy_id
      AND selected.asset=c.asset AND selected.result_selected)
)
UPDATE strategy_condition c SET result_selected = true FROM ranked r
WHERE c.condition_id=r.condition_id AND r.rank=1;

CREATE UNIQUE INDEX IF NOT EXISTS uq_strategy_selected_asset_result
  ON strategy_condition(strategy_id,asset) WHERE result_selected;
CREATE INDEX IF NOT EXISTS idx_strategy_result_status ON strategy_condition(result_status) WHERE result_selected;

UPDATE weekly_metric_snapshot w SET condition_id=NULL FROM strategy s
WHERE s.strategy_id=w.strategy_id AND lower(s.strategy_family)='portfolio_ea';
UPDATE strategy_monthly_return_series m SET condition_id=NULL FROM strategy s
WHERE s.strategy_id=m.strategy_id AND lower(s.strategy_family)='portfolio_ea';

-- Recover scope from the originating run, never from a strategy's latest condition.
UPDATE weekly_metric_snapshot w SET condition_id=c.condition_id
FROM run r, strategy_condition c, strategy s
WHERE s.strategy_id=c.strategy_id AND lower(s.strategy_family)<>'portfolio_ea' AND w.condition_id IS NULL AND r.run_id=w.refresh_id AND c.strategy_id=w.strategy_id
  AND c.variant_id=w.variant_id AND c.asset=r.symbol AND c.timeframe=r.timeframe;
UPDATE strategy_monthly_return_series m SET condition_id=c.condition_id
FROM run r, strategy_condition c, strategy s
WHERE s.strategy_id=c.strategy_id AND lower(s.strategy_family)<>'portfolio_ea' AND m.condition_id IS NULL AND r.run_id=m.source_run_id AND c.strategy_id=m.strategy_id
  AND c.variant_id=m.variant_id AND c.asset=r.symbol AND c.timeframe=r.timeframe;

ALTER TABLE strategy_report_slot DROP CONSTRAINT IF EXISTS strategy_report_slot_strategy_id_slot_type_key;
ALTER TABLE strategy_monthly_return_series DROP CONSTRAINT IF EXISTS strategy_monthly_return_series_strategy_id_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_report_slot_result ON strategy_report_slot(strategy_id,COALESCE(condition_id,''),slot_type);
CREATE UNIQUE INDEX IF NOT EXISTS uq_monthly_series_result ON strategy_monthly_return_series(strategy_id,COALESCE(condition_id,''));
ALTER TABLE strategy_monthly_return_correlation DROP CONSTRAINT IF EXISTS strategy_monthly_return_correlation_strategy_a_id_check;
ALTER TABLE strategy_monthly_return_correlation DROP CONSTRAINT IF EXISTS strategy_monthly_return_correlation_check;
ALTER TABLE strategy_monthly_return_correlation DROP CONSTRAINT IF EXISTS strategy_monthly_return_correlation_strategy_a_id_strategy_b_id_key;
UPDATE strategy_monthly_return_correlation SET
  series_a_id=series_b_id,series_b_id=series_a_id,strategy_a_id=strategy_b_id,strategy_b_id=strategy_a_id
WHERE series_a_id>series_b_id;
CREATE UNIQUE INDEX IF NOT EXISTS uq_monthly_correlation_series ON strategy_monthly_return_correlation(series_a_id,series_b_id);
DROP INDEX IF EXISTS uq_portfolio_ea_component_unique_slot;
CREATE UNIQUE INDEX IF NOT EXISTS uq_portfolio_ea_component_unique_slot
  ON portfolio_ea_component(portfolio_strategy_id,component_strategy_id,COALESCE(component_condition_id,component_variant_id,''));

-- Existing public identities retain one explicitly selected result.
ALTER TABLE IF EXISTS website_strategy_evidence_selection ADD COLUMN IF NOT EXISTS
  selected_condition_id TEXT REFERENCES strategy_condition(condition_id);
DO $$ BEGIN
  IF to_regclass('website_strategy_evidence_selection') IS NOT NULL THEN
    UPDATE website_strategy_evidence_selection selection SET selected_condition_id=(
      SELECT c.condition_id FROM strategy_condition c WHERE c.strategy_id=selection.strategy_id
        ORDER BY c.result_selected DESC,CASE c.status WHEN 'stored_for_review' THEN 5 WHEN 'forward_passed' THEN 4
          WHEN 'optimized_passed' THEN 3 WHEN 'broad_approved' THEN 2 WHEN 'broad_candidate' THEN 1 ELSE 0 END DESC,
          c.updated_at DESC,c.condition_id LIMIT 1
    ) WHERE selection.selected_condition_id IS NULL;
  END IF;
END $$;

-- Generalize only names whose known current-variant suffix identifies the old condition.
-- Source headers and all historical evidence retain their original names.
DO $$ DECLARE r RECORD; proposed TEXT; BEGIN
  FOR r IN SELECT s.strategy_id,s.name,s.backbone_name,v.variant_name,v.intended_asset,v.intended_timeframe
    FROM strategy s JOIN strategy_variant v ON v.variant_id=s.current_variant_id
    WHERE lower(s.strategy_family)<>'portfolio_ea' AND v.intended_asset<>'' AND v.intended_timeframe<>''
    ORDER BY s.created_at,s.strategy_id
  LOOP
    IF right(r.name,length('_'||r.intended_asset||'_'||r.intended_timeframe))='_'||r.intended_asset||'_'||r.intended_timeframe THEN
      proposed=left(r.name,length(r.name)-length('_'||r.intended_asset||'_'||r.intended_timeframe));
      IF proposed=r.backbone_name||'('||r.variant_name||')' THEN proposed=r.backbone_name; END IF;
      IF proposed<>'' THEN
        IF EXISTS(SELECT 1 FROM strategy WHERE strategy_id<>r.strategy_id AND lower(name)=lower(proposed)) THEN
          proposed=proposed||'_'||substr(md5(r.strategy_id),1,12);
        END IF;
        UPDATE strategy SET name=proposed WHERE strategy_id=r.strategy_id;
      END IF;
    END IF;
  END LOOP;
END $$;

-- Same projection shape as strategy, with lifecycle/variant resolved for the exact result.
DO $$ DECLARE columns_sql TEXT; BEGIN
  SELECT string_agg(format('s.%I',attname),',' ORDER BY attnum) INTO columns_sql
  FROM pg_attribute WHERE attrelid='strategy'::regclass AND attnum>0 AND NOT attisdropped
    AND attname NOT IN ('current_status','current_variant_id');
  EXECUTE format('CREATE OR REPLACE VIEW strategy_asset_result AS SELECT %s,
    COALESCE(c.result_status,s.current_status) AS current_status,
    COALESCE(c.variant_id,s.current_variant_id) AS current_variant_id,
    c.condition_id AS result_condition_id, s.current_status AS parent_status,
    c.final_mq5_sha256 AS result_source_sha256
    FROM strategy s LEFT JOIN strategy_condition c ON c.strategy_id=s.strategy_id AND c.result_selected
      AND lower(s.strategy_family)<>''portfolio_ea'' 
    WHERE lower(s.strategy_family)=''portfolio_ea'' OR c.condition_id IS NOT NULL',columns_sql);
END $$;
