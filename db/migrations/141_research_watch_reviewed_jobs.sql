-- Keep the watchdog observing the original queued job across reviewed source
-- recovery. Admission still verifies the exact approved recovery entry.
DO $$
DECLARE definition text;
BEGIN
  definition:=pg_get_functiondef('public.research_watch_snapshot(text,text)'::regprocedure);
  IF strpos(definition,'WHERE j.engineering_hash=source AND')=0 THEN
    RAISE EXCEPTION 'Original research watch work selection is unavailable';
  END IF;
  EXECUTE replace(definition,'WHERE j.engineering_hash=source AND','WHERE j.engineering_hash IS NOT NULL AND');
END;
$$;
