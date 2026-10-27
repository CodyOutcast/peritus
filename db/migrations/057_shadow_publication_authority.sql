-- Preserve false authority in nested summaries/gates as well as packet-level
-- fields. A checksum cannot certify a promoted financial/execution flag.
DO $$
DECLARE definition text; original text=$old$OR NEW.report->'numeric_gate'->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb$old$;
BEGIN
  definition=pg_get_functiondef('guard_shadow_publication()'::regprocedure);
  IF position(original in definition)=0 THEN RAISE EXCEPTION 'shadow_publication_authority_source'; END IF;
  definition=replace(definition,original,$new$OR NEW.report->'numeric_gate'->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'numeric_gate'->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'summary'->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'summary'->'quote_shadow_accepted' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'summary'->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'summary'->'trading_authorized' IS DISTINCT FROM 'false'::jsonb$new$);
  EXECUTE definition;
END $$;
