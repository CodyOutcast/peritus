-- Extend the existing lock-protected observation only. No task or retry grants.
DO $$
DECLARE
 definition text:=pg_get_functiondef('public.research_context_status(text,text,integer)'::regprocedure);
 anchor constant text:=$old$'model_operation_terminal','scoped_context_exceeds_decision_bound')$old$;
BEGIN
 IF strpos(definition,anchor)=0 THEN RAISE EXCEPTION 'Unexpected planner observation contract'; END IF;
 EXECUTE replace(definition,anchor,$new$'model_operation_terminal','scoped_context_exceeds_decision_bound',
     'decision_allowance_exhausted','unchanged_reused_calculation','unchanged_experiment_evidence_rejection',
     'existing_evidence_reused','technical_deferrals_exhausted','retained_draft_unavailable',
     'unchanged_tool_policy_rejection','original_technical_attempts_exhausted','duplicate_screen_exhaustion')$new$);
END $$;
