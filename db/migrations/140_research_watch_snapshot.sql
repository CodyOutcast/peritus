-- Read-only operations metadata. The check role never reads raw checkpoints or model output.
CREATE FUNCTION research_watch_snapshot(source text,auditor text) RETURNS jsonb
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 WITH work AS MATERIALIZED (
   SELECT j.id,j.state,j.attempt FROM public.research_run_job j
   WHERE j.engineering_hash=source AND (j.state='running' OR (j.ready_at<=statement_timestamp()
     AND (j.state='queued' OR (j.state='technical_failure' AND j.attempt<2
       AND j.error_code IN ('Interrupted','WorkerFailure','ResourcePreempted')))))
   ORDER BY (j.state='running') DESC,(j.run_id IS NOT NULL) DESC,(j.period='revalidation') DESC,j.created_at,j.id LIMIT 1
 ), planner AS MATERIALIZED (
   SELECT t.id,cp.checkpoint_id, GREATEST(model.retry_at, model.wait_until, web.retry_at) AS retry_at
   FROM public.research_graph_task t
   LEFT JOIN LATERAL (SELECT c.checkpoint_id FROM public.checkpoints c WHERE c.thread_id=t.id AND c.checkpoint_ns=''
     ORDER BY c.checkpoint_id DESC LIMIT 1) cp ON true
   LEFT JOIN LATERAL (SELECT CASE WHEN m.state IN ('running','interrupted') THEN m.retry_at END AS retry_at,
     CASE WHEN m.state IN ('running','interrupted') THEN (SELECT max(w.wait_until) FROM public.model_budget_wait w
       WHERE w.operation_id=m.id) END AS wait_until
     FROM public.model_operation m WHERE m.graph_task_id=t.id ORDER BY m.graph_decision DESC LIMIT 1) model ON true
   LEFT JOIN LATERAL (SELECT CASE WHEN w.state IN ('running','interrupted') THEN w.retry_at END AS retry_at
     FROM public.research_web_operation w WHERE w.graph_task_id=t.id ORDER BY w.decision DESC LIMIT 1) web ON true
   WHERE t.state='active'
 ), pending AS (
   SELECT p.id FROM public.research_tool_call p
   WHERE p.action='propose_experiment' AND p.result->'data'->>'proposal_id'=p.id::text
     AND p.result->'data'->>'engineering_hash'=source AND p.result->'data'->>'state'='proposed_untested'
     AND NOT EXISTS(SELECT FROM public.research_tool_call a WHERE a.action='admit_experiment'
        AND a.request->>'proposal_id'=p.id::text)
   ORDER BY p.created_at,p.id LIMIT 1
 )
 SELECT jsonb_build_object('enabled',c.research_running,'blockers',public.research_enable_blockers(source,auditor),
   'planner',(SELECT to_jsonb(p) FROM planner p),'proposal',(SELECT id FROM pending),
   'job',(SELECT jsonb_build_object('id',j.id,'state',j.state,'attempt',j.attempt,
      'worker_state',s.state,'stage',s.details->>'stage','reason',s.details->>'reason','updated_at',s.updated_at,
      'cache_at',(SELECT l.created_at FROM public.activity_log l WHERE l.service='cache_hydration'
         AND l.created_at>=statement_timestamp()-interval '45 minutes'
         AND (l.details->>'job_id'=j.id::text OR l.details->'job_id'='null'::jsonb)
         ORDER BY l.created_at DESC LIMIT 1))
     FROM work j LEFT JOIN public.service_status s ON s.name='research_job' AND s.details->>'job_id'=j.id::text))
 FROM public.control c WHERE c.singleton
$$;
REVOKE ALL ON FUNCTION public.research_watch_snapshot(text,text) FROM PUBLIC;
DO $$ BEGIN
 IF EXISTS(SELECT FROM pg_roles WHERE rolname='peritus_check') THEN
   GRANT EXECUTE ON FUNCTION public.research_watch_snapshot(text,text) TO peritus_check;
 END IF;
END $$;
