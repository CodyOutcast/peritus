-- Calibration also requires the complete private evaluation verdict, not only
-- a passing SQN subscore with missing native/reference/stress evidence.
CREATE OR REPLACE FUNCTION research_evidence_windows(identity uuid,period text) RETURNS jsonb
LANGUAGE plpgsql STABLE SET timezone='UTC' AS $$
DECLARE batch research_batch; validation validation_commitment; actual_end timestamptz;
BEGIN
  SELECT * INTO STRICT batch FROM research_batch WHERE id=identity;
  IF period NOT IN ('development','calibration') THEN RAISE EXCEPTION 'Unknown research evidence period'; END IF;
  IF period='development' THEN
    RETURN jsonb_build_array(jsonb_build_object('begins_at',batch.starts_at,'ends_at',batch.development_end));
  END IF;
  IF batch.calendar_version='fixed_v1' THEN
    RETURN jsonb_build_array(jsonb_build_object('begins_at',batch.starts_at,'ends_at',batch.validation_end));
  END IF;
  SELECT * INTO STRICT validation FROM validation_commitment WHERE batch_id=identity;
  IF NOT EXISTS(SELECT FROM evaluation_release p WHERE p.batch_id=identity AND p.stage='validation'
      AND p.variant_id=validation.variant_id AND p.config_hash=validation.config_hash
      AND p.outcome='exploratory_only'
      AND p.summary->'numeric_gate'->>'outcome'='passed'
      AND p.summary->'numeric_gate'->>'policy_hash'=batch.policy_hash
      AND p.summary->'numeric_gate'->>'config_hash'=validation.config_hash
      AND (p.summary->'numeric_gate'->>'evidence_begins_at')::timestamptz=validation.begins_at
      AND (p.summary->'numeric_gate'->>'evidence_ends_at')::timestamptz=validation.ends_at
      AND p.summary->'coverage'->'complete'='true'::jsonb) THEN
    RAISE EXCEPTION 'Calibration requires released passing actual validation evidence';
  END IF;
  RETURN jsonb_build_array(jsonb_build_object('begins_at',batch.starts_at,'ends_at',batch.development_end),
    jsonb_build_object('begins_at',validation.begins_at,'ends_at',validation.ends_at));
END $$;
