-- The stored feature result and its receipt must name the same causal decision.
DO $$
DECLARE definition text; original text=$old$OR proof->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb$old$;
BEGIN
  definition=pg_get_functiondef('guard_shadow_decision()'::regprocedure);
  IF position(original in definition)=0 THEN RAISE EXCEPTION 'shadow_decision_clock_migration_source'; END IF;
  definition=replace(definition,original,$new$OR (proof->'decision'->>'decision_at')::timestamptz IS DISTINCT FROM NEW.decision_at
      OR proof->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb$new$);
  EXECUTE definition;
END $$;
