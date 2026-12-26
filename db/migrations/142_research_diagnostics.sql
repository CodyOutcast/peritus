-- Keep the repeating dashboard read on the eviction receipts and timestamp index.
-- Live upgrades can build these indexes concurrently before applying this migration.
DO $$
BEGIN
 IF to_regclass('public.research_cache_reclamation_receipt') IS NULL THEN
   CREATE INDEX research_cache_reclamation_receipt ON activity_log(created_at DESC)
     WHERE service='cache_hydration' AND message='Verified market copies outside protected research windows evicted.';
 END IF;
 IF to_regclass('public.research_cache_prune_time') IS NULL THEN
   CREATE INDEX research_cache_prune_time ON artifact(local_pruned_at) INCLUDE(first_received,last_received)
     WHERE local_pruned_at IS NOT NULL;
 END IF;
 IF (SELECT count(*) FROM pg_index WHERE indisvalid AND indexrelid IN
   ('public.research_cache_reclamation_receipt'::regclass,'public.research_cache_prune_time'::regclass))<>2
 THEN RAISE EXCEPTION 'Research cache diagnostics indexes must be valid'; END IF;
END $$;

-- Authenticated operations metadata only. Keep model and sealed result payloads private.
CREATE FUNCTION research_work_diagnostics(source text, program uuid, round_start timestamptz, round_end timestamptz)
 RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET timezone='UTC' AS $$
 WITH current_program AS MATERIALIZED (
   SELECT (public.research_effective_program(program)).* WHERE program IS NOT NULL
 ), worker AS (
   SELECT state,updated_at,details FROM public.service_status WHERE name='research_job'
 ), jobs AS MATERIALIZED (
   SELECT j.id,j.state,j.attempt,j.error_code,j.created_at,j.finished_at,j.run_id,j.begins_at,j.ends_at,
     b.program_id,j.period,v.config->>'feature' AS feature,v.config->>'kind' AS kind
   FROM public.research_batch b JOIN public.research_run_job j ON j.batch_id=b.id
   JOIN public.strategy_variant v ON v.id=j.variant_id
   WHERE (program IS NOT NULL AND b.program_id=program)
      OR (program IS NULL AND b.program_id IS NULL AND b.starts_at=round_start AND b.development_end=round_end)
 ), held AS (
   SELECT p.id AS proposal_id,p.created_at,p.result#>>'{data,purpose}' AS purpose,
     p.result#>>'{data,configuration,feature}' AS feature,p.result#>'{data,blockers}' AS blockers,
     left(a.result#>>'{data,reason}',400) AS admission_reason,a.created_at AS decided_at,
     j.id AS job_id,j.run_id,j.attempt,j.error_code,j.finished_at,
     CASE WHEN j.state='technical_failure' AND (j.attempt>=2 OR j.error_code NOT IN ('Interrupted','WorkerFailure','ResourcePreempted'))
          THEN 'review_required' ELSE 'blocked' END AS state
   FROM public.research_tool_call p
   LEFT JOIN public.research_tool_call a ON a.action='admit_experiment' AND a.request->>'proposal_id'=p.id::text
   LEFT JOIN public.research_run_job j ON j.id::text=a.result#>>'{data,job_id}'
   WHERE p.action='propose_experiment' AND p.result#>>'{data,proposal_id}'=p.id::text
     AND (p.result#>>'{data,engineering_hash}'=source OR EXISTS(SELECT FROM jobs WHERE id=j.id)
       OR (j.id IS NULL AND p.created_at>=(SELECT created_at FROM current_program)))
     AND (a.result#>>'{data,state}'='blocked' OR p.result#>>'{data,state}'='blocked_evidence'
       OR (j.state='technical_failure' AND (j.attempt>=2 OR j.error_code NOT IN ('Interrupted','WorkerFailure','ResourcePreempted'))))
 ), receipt_day AS (
   SELECT ((SELECT created_at FROM public.activity_log WHERE service='cache_hydration'
     AND message='Verified market copies outside protected research windows evicted.'
     ORDER BY created_at DESC LIMIT 1) AT TIME ZONE 'Asia/Shanghai')::date AS day
 ), reclamation AS (
   SELECT min(created_at) AS first_at,max(created_at) AS last_at,
     sum((details->>'files')::bigint) AS files,sum((details->>'bytes')::bigint) AS bytes
   FROM public.activity_log,receipt_day
   WHERE service='cache_hydration' AND message='Verified market copies outside protected research windows evicted.'
     AND created_at>=day::timestamp AT TIME ZONE 'Asia/Shanghai'
     AND created_at<(day+1)::timestamp AT TIME ZONE 'Asia/Shanghai'
 ), protected AS (
   SELECT w.begins_at,w.ends_at FROM current_program p
   CROSS JOIN LATERAL jsonb_to_recordset(public.research_program_validation_windows(p.id))
     AS w(begins_at timestamptz,ends_at timestamptz)
   WHERE p.policy->>'version'='historical_oos_program_v2'
   UNION ALL
   SELECT p.validation_begins_at,
     CASE WHEN p.policy->>'version'='historical_oos_program_v2' THEN 'infinity'::timestamptz ELSE p.validation_ends_at END
   FROM current_program p WHERE p.policy->>'version'='historical_oos_program_v1'
     OR public.research_program_validation_windows(p.id) IS NULL
 )
 SELECT jsonb_build_object(
   'planner',(SELECT jsonb_build_object('id',id,'state',state,'reason',result->>'reason',
       'created_at',created_at,'finished_at',finished_at) FROM public.research_graph_task
     WHERE finished_at IS NOT NULL ORDER BY finished_at DESC,id LIMIT 1),
   'previous_program',(SELECT jsonb_build_object('id',p.id,'version',p.policy->>'version',
       'nominal_test_start',coalesce(b.development_end,p.validation_begins_at)::date,
       'nominal_test_last_day',coalesce(b.validation_end,p.validation_ends_at)::date-1,
       'retired_at',e.ended_at,'reason',e.reason)
     FROM public.research_program p JOIN public.research_program_end e ON e.program_id=p.id
     LEFT JOIN LATERAL (SELECT development_end,validation_end FROM public.research_batch
       WHERE program_id=p.id ORDER BY created_at,id LIMIT 1) b ON true
     WHERE p.created_at<(SELECT created_at FROM current_program) ORDER BY p.created_at DESC,p.id LIMIT 1),
   'held',(SELECT coalesce(jsonb_agg(to_jsonb(h) ORDER BY h.created_at DESC,h.proposal_id),'[]') FROM held h),
   'failure_count',(SELECT count(*) FROM jobs WHERE state='technical_failure'),
   'failures',(SELECT coalesce(jsonb_agg(to_jsonb(j)||jsonb_build_object('detail',d.details->>'error_type','failure_phase',d.details->>'phase')
       ORDER BY j.finished_at DESC,j.id),'[]') FROM
     (SELECT * FROM jobs WHERE state='technical_failure' ORDER BY finished_at DESC,id LIMIT 50) j
     LEFT JOIN LATERAL (SELECT l.details FROM public.activity_log l WHERE l.service='research_job'
       AND l.details->>'job_id'=j.id::text AND l.details->>'attempt'=j.attempt::text AND l.details?'error_type'
       ORDER BY l.id DESC LIMIT 1) d ON true),
   'worker',(SELECT jsonb_build_object('state',w.state,'observed_at',w.updated_at,'reason',w.details->>'reason',
       'stage',w.details->>'stage','job_id',w.details->>'job_id','attempt',j.attempt)
     FROM worker w LEFT JOIN public.research_run_job j ON j.id::text=w.details->>'job_id'),
   'cache',(SELECT jsonb_build_object('day',r.day,'files',c.files,'bytes',c.bytes,'last_at',c.last_at,
       'protected_program_id',program,
       'protected_files_pruned',CASE WHEN EXISTS(SELECT FROM protected) AND c.first_at IS NOT NULL THEN (
         SELECT count(*) FROM public.artifact a WHERE a.local_pruned_at>=r.day::timestamp AT TIME ZONE 'Asia/Shanghai'
           AND a.local_pruned_at<(r.day+1)::timestamp AT TIME ZONE 'Asia/Shanghai'
           AND EXISTS(SELECT FROM protected w WHERE a.first_received<w.ends_at AND a.last_received>=w.begins_at)) END)
     FROM reclamation c CROSS JOIN receipt_day r))
$$;
REVOKE ALL ON FUNCTION research_work_diagnostics(text,uuid,timestamptz,timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION research_work_diagnostics(text,uuid,timestamptz,timestamptz) TO peritus_lab;
