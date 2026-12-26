-- Keep the existing planner lock, source-bound frontier, observation clock,
-- limits and grants. No change to task identity or model retry eligibility.
DO $$
DECLARE
  definition text:=pg_get_functiondef('public.research_context_status(text,text,integer)'::regprocedure);
  anchor constant text:=$old$'scoped_context_rejected','scoped_context_identity_changed')$old$;
BEGIN
  IF strpos(definition,anchor)=0 THEN RAISE EXCEPTION 'Unexpected planner observation contract'; END IF;
  EXECUTE replace(definition,anchor,$new$'scoped_context_rejected','scoped_context_identity_changed',
     'model_operation_terminal','scoped_context_exceeds_decision_bound')$new$);
END $$;
