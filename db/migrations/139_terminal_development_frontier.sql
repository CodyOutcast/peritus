-- A finished technical failure changes which original development work can
-- be scheduled. Intermediate retries must not reopen a paid planning turn.
CREATE OR REPLACE FUNCTION research_graph_revision() RETURNS text LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 WITH next_scope AS MATERIALIZED (SELECT public.research_next_development_scope() AS value), facts AS (
   SELECT 'variant' kind,v.id::text id,v.created_at::text stamp FROM public.strategy_variant v
   UNION ALL SELECT 'batch',b.id::text,b.created_at::text FROM public.research_batch b
   UNION ALL SELECT 'run',r.id::text,r.finished_at::text FROM public.research_run r
     WHERE r.state='completed' AND r.kind IN ('factor_screen','portfolio_replay','replay_study')
   UNION ALL SELECT 'terminal_job',j.id::text,j.error_code FROM public.research_run_job j
     WHERE j.period='development' AND j.engineering_hash IS NOT NULL AND j.state='technical_failure'
       AND (j.attempt>=2 OR j.error_code NOT IN ('Interrupted','WorkerFailure','ResourcePreempted'))
   UNION ALL SELECT 'validation',c.id::text,c.committed_at::text FROM public.validation_commitment c
   UNION ALL SELECT 'finalist',c.id::text,c.committed_at::text FROM public.finalist_commitment c
   UNION ALL SELECT 'grounded_card',n.id::text,c.result_hash FROM public.research_note n
     JOIN public.research_tool_call c ON c.id=n.tool_call_id
     WHERE n.kind='hypothesis_card' AND public.research_hypothesis_pending(n.id)
   UNION ALL SELECT 'audited_development',value->>'begins_at',value->>'ends_at' FROM next_scope WHERE value IS NOT NULL
 )
 SELECT encode(sha256(convert_to(coalesce(string_agg(kind||':'||id||':'||stamp,E'\n' ORDER BY kind,id),''),'UTF8')),'hex') FROM facts
$$;
