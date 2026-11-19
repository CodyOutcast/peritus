-- A task's own untested cards cannot grant it another paid invention cycle.
-- The original terminal task and card receipts supply the durable disposition;
-- no historical note, result, trial, provider attempt or allowance is rewritten.
CREATE FUNCTION research_hypothesis_pending(identity uuid) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT EXISTS(SELECT FROM public.research_note n
   JOIN public.research_tool_call c ON c.id=n.tool_call_id
   WHERE n.id=identity AND n.kind='hypothesis_card'
     AND public.original_hypothesis_card(n.id)
     AND NOT EXISTS(SELECT FROM public.research_tool_call p WHERE p.action='propose_experiment'
       AND p.request->>'hypothesis_card_id'=n.id::text)
     AND NOT EXISTS(SELECT FROM public.research_graph_task t
       WHERE t.id=c.graph_task_id AND t.state IN ('completed','failed')))
$$;
REVOKE ALL ON FUNCTION research_hypothesis_pending(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION research_graph_revision() RETURNS text LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 WITH next_scope AS MATERIALIZED (SELECT public.research_next_development_scope() AS value), facts AS (
   SELECT 'variant' kind,v.id::text id,v.created_at::text stamp FROM public.strategy_variant v
   UNION ALL SELECT 'batch',b.id::text,b.created_at::text FROM public.research_batch b
   UNION ALL SELECT 'run',r.id::text,r.finished_at::text FROM public.research_run r
     WHERE r.state='completed' AND r.kind IN ('factor_screen','portfolio_replay','replay_study')
   UNION ALL SELECT 'validation',c.id::text,c.committed_at::text FROM public.validation_commitment c
   UNION ALL SELECT 'finalist',c.id::text,c.committed_at::text FROM public.finalist_commitment c
   UNION ALL SELECT 'grounded_card',n.id::text,c.result_hash FROM public.research_note n
     JOIN public.research_tool_call c ON c.id=n.tool_call_id
     WHERE n.kind='hypothesis_card' AND public.research_hypothesis_pending(n.id)
   UNION ALL SELECT 'audited_development',value->>'begins_at',value->>'ends_at' FROM next_scope WHERE value IS NOT NULL
 )
 SELECT encode(sha256(convert_to(coalesce(string_agg(kind||':'||id||':'||stamp,E'\n' ORDER BY kind,id),''),'UTF8')),'hex') FROM facts
$$;
