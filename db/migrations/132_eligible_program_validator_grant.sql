-- The research_program CHECK calls this date-only validator as the inserting
-- role. The evaluator must be able to apply the same check as the owner.
GRANT EXECUTE ON FUNCTION public.research_eligible_windows_valid(jsonb,timestamptz,timestamptz,integer)
 TO peritus_evaluator;
