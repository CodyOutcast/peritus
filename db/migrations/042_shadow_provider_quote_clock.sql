-- Retained provider quotes age from request start. HTTP latency cannot refresh
-- the conservative ten-second lifetime. No provider or transaction I/O.
DO $$
DECLARE definition text; original text=$old$IF request.id IS NULL OR request.evidence->>'order_hash'<>o.request_hash$old$;
BEGIN
  definition=pg_get_functiondef('shadow_v2_quote(jsonb,jsonb,timestamptz,text)'::regprocedure);
  IF position(original in definition)=0 THEN RAISE EXCEPTION 'shadow_quote_clock_migration_source'; END IF;
  definition=replace(definition,original,$new$IF request.id IS NULL OR request.id IS DISTINCT FROM (q->>'id')::uuid
        OR (request.evidence->>'request_started_at')::timestamptz IS NULL
        OR (request.evidence->>'request_started_at')::timestamptz<o.not_before
        OR (q->>'valid_until')::timestamptz>(request.evidence->>'request_started_at')::timestamptz+interval '10 seconds'
        OR request.evidence->>'order_hash'<>o.request_hash$new$);
  EXECUTE definition;
END $$;
