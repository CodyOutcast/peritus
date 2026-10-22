-- The modeled holding period begins when inventory is booked. A retained
-- earlier quote cannot shorten the frozen hold clock.
DO $$
DECLARE definition text; original text=$old$(q->>'available_at')::timestamptz$old$;
BEGIN
  definition=pg_get_functiondef('shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz)'::regprocedure);
  IF position(original in definition)=0 THEN RAISE EXCEPTION 'shadow_opening_clock_migration_source'; END IF;
  definition=replace(definition,original,'at');
  EXECUTE definition;
END $$;
