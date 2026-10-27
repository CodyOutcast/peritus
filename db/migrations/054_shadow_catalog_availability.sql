-- A prospective decision cannot use a catalog record committed after its
-- original decision time, even when the underlying receipt was dated earlier.
DO $$
DECLARE definition text; original text=$old$OR original.decided_at>NEW.decision_at$old$;
BEGIN
  definition=pg_get_functiondef('guard_shadow_decision()'::regprocedure);
  IF position(original in definition)=0 THEN RAISE EXCEPTION 'shadow_catalog_availability_source'; END IF;
  definition=replace(definition,original,$new$OR EXISTS(SELECT FROM artifact a WHERE a.id=original.id AND
          (a.created_at>NEW.decision_at OR a.first_received>NEW.decision_at
            OR (ref->>'catalog_available_at')::timestamptz IS DISTINCT FROM a.created_at))
        OR original.decided_at>NEW.decision_at$new$);
  EXECUTE definition;
END $$;
