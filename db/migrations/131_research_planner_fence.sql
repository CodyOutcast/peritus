-- A planning turn can overlap isolated compute. Keep the existing worker
-- lock valid for original clients and rollback; both paths require the live
-- owner PID, source approval and all existing admission and result checks.
DO $$
DECLARE old_lock text := 'l.objid=71933506'; function_name regprocedure; definition text;
BEGIN
  FOREACH function_name IN ARRAY ARRAY[
    'public.research_graph_admitted(text)'::regprocedure,
    'public.guard_research_graph_task()'::regprocedure
  ] LOOP
    definition := pg_get_functiondef(function_name);
    IF position(old_lock IN definition)=0 THEN
      RAISE EXCEPTION 'Original research ownership condition missing for %',function_name;
    END IF;
    EXECUTE replace(definition,old_lock,'l.objid IN (71933506,71933507) AND l.mode=''ExclusiveLock''');
  END LOOP;
END $$;

-- The two runtime roles already receive these blockers from the full scoped
-- discovery status. Supervisory checks need only the original blockers.
DO $$
BEGIN
  IF to_regrole('peritus_agent') IS NOT NULL THEN
    GRANT EXECUTE ON FUNCTION public.research_enable_blockers(text,text) TO peritus_agent;
  END IF;
  IF to_regrole('peritus_evaluator') IS NOT NULL THEN
    GRANT EXECUTE ON FUNCTION public.research_enable_blockers(text,text) TO peritus_evaluator;
  END IF;
END $$;
