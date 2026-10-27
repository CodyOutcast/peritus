-- Bounded authenticated status: no raw card text, private evaluations or writes.
CREATE FUNCTION research_discovery_order() RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 WITH counted AS (SELECT count(DISTINCT a.result->'data'->>'job_id') AS n FROM public.research_tool_call a
   WHERE a.action='admit_experiment' AND a.result->'data'->'new_opportunity'='true'::jsonb
     AND NOT EXISTS(SELECT FROM public.research_tool_call reused WHERE reused.action='reuse_experiment_evidence'
       AND reused.request->>'job_id'=a.result->'data'->>'job_id'))
 SELECT jsonb_build_object('new_candidate_opportunities',n,
   'preferred_purpose',CASE WHEN n%3=2 THEN 'improvement' ELSE 'exploration' END,
   'pattern',jsonb_build_array('exploration','exploration','improvement'),
   'mandatory_books_counted_as_opportunities',false) FROM counted
$$;

CREATE FUNCTION research_discovery_status(source text,auditor text) RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 WITH health AS MATERIALIZED (SELECT public.research_enable_blockers(source,auditor) AS blockers),
 roots AS MATERIALIZED (
   SELECT p.id,p.created_at,p.result->'data' AS proposal,a.result->'data' AS admission,
     j.id AS job_id,j.run_id,j.state AS job_state,j.attempt,j.error_code,
     EXISTS(SELECT FROM public.research_tool_call reused WHERE reused.action='reuse_experiment_evidence'
       AND reused.request->>'job_id'=j.id::text) AS reused
   FROM public.research_tool_call p LEFT JOIN public.research_tool_call a
     ON a.action='admit_experiment' AND a.request->>'proposal_id'=p.id::text
   LEFT JOIN public.research_run_job j ON j.id::text=a.result->'data'->>'job_id'
   WHERE p.action='propose_experiment' AND p.result->'data'->>'proposal_id'=p.id::text
     AND p.result->'data'->>'engineering_hash'=source
 ), states AS MATERIALIZED (
   SELECT *,CASE
     WHEN admission->>'state'='blocked' OR proposal->>'state'='blocked_evidence' THEN 'blocked'
     WHEN job_state='completed' THEN CASE WHEN reused OR admission->>'state'='reused_job' THEN 'evidence_reused' ELSE 'completed' END
     WHEN job_state='technical_failure' THEN CASE WHEN attempt>=2 OR error_code NOT IN ('Interrupted','WorkerFailure','ResourcePreempted')
       THEN 'review_required' ELSE 'recovery_pending' END
     WHEN job_state IN ('running','queued','cancelled') THEN job_state
     WHEN admission IS NOT NULL THEN 'original_job_unavailable'
     WHEN proposal->>'state'='waiting_data' AND (SELECT blockers FROM health)?'fourteen_audited_days_unavailable' THEN 'waiting_data'
     ELSE 'pending' END AS state,
     CASE
       WHEN proposal->'blockers'?'required_inputs_not_bound_to_reviewed_capture' THEN 'required_causal_inputs_unavailable'
       WHEN proposal->'blockers'?'repeatable_after_cost_development_missing' THEN 'repeatable_after_cost_development_missing'
       WHEN proposal->'blockers'?'explicit_incremental_prediction_required'
         OR admission->>'reason' ILIKE '%incremental prediction%' THEN 'incremental_prediction_required'
       WHEN admission->>'reason' ILIKE '%allowance exhausted%' THEN 'round_or_family_allowance_exhausted'
       WHEN admission->>'reason' ILIKE '%Unchanged failed calculation%' THEN 'original_failed_job_requires_review'
       WHEN admission->>'reason' ILIKE '%Unchanged failed development%' THEN 'original_failed_development_requires_review'
       WHEN admission->>'state'='blocked' THEN 'original_evidence_or_data_review_required'
       ELSE NULL END AS reason
   FROM roots
 ), ordering AS MATERIALIZED (SELECT public.research_discovery_order() AS value)
 SELECT jsonb_build_object('version','research_discovery_status_v1','scope','unqualified_research_status',
   'enabled',(SELECT research_running FROM public.control WHERE singleton),'readiness_blockers',(SELECT blockers FROM health),
   'guards_intact',public.research_round_guards_intact(),'maximum_pending',16,
   'pending',(SELECT count(*) FROM states WHERE state IN ('pending','waiting_data')),
   'exploration_pending',(SELECT count(*) FROM states WHERE state IN ('pending','waiting_data') AND proposal->>'purpose'='exploration'),
   'improvement_pending',(SELECT count(*) FROM states WHERE state IN ('pending','waiting_data') AND proposal->>'purpose'='improvement'),
   'blocked',(SELECT count(*) FROM states WHERE state='blocked'),
   'original_jobs',(SELECT count(*) FROM public.research_run_job WHERE state IN ('queued','running') OR
     (state='technical_failure' AND attempt<2 AND error_code IN ('Interrupted','WorkerFailure','ResourcePreempted'))),
   'new_candidate_opportunities',(SELECT value->'new_candidate_opportunities' FROM ordering),
   'preferred_purpose',(SELECT value->'preferred_purpose' FROM ordering),
   'recent',(SELECT coalesce(jsonb_agg(value ORDER BY created_at DESC,id),'[]'::jsonb) FROM (
     SELECT id,created_at,jsonb_build_object('proposal_id',id,'created_at',created_at,
       'purpose',CASE WHEN proposal->>'purpose' IN ('exploration','improvement') THEN proposal->>'purpose' ELSE 'unknown' END,
       'feature',CASE WHEN proposal->'configuration'->>'feature' IN ('momentum','residual_momentum','price_reversal','steady_return_fraction')
         THEN proposal->'configuration'->>'feature' ELSE 'unavailable' END,
       'state',state,'reason',reason,'job_id',job_id,'run_id',run_id) AS value
       FROM states ORDER BY created_at DESC,id LIMIT 8) bounded),
   'worker_waiting_reason',(SELECT CASE WHEN details->>'reason' IN ('actual_development_scope_unsettled',
       'original_development_evidence_unavailable','original_job_first','no_worthwhile_admissible_opportunity',
       'discovery_not_admitted','discovery_admission_stopped') THEN details->>'reason' ELSE NULL END
     FROM public.service_status WHERE name='research_job' AND state='waiting' AND updated_at>statement_timestamp()-interval '150 seconds'),
   'trading_authorized',false,'qualification_eligible',false)
$$;
-- Extend the existing metadata guard without changing past migrations/receipts.
CREATE OR REPLACE FUNCTION research_round_guards_intact() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT NOT EXISTS(SELECT FROM (VALUES('research_round','research_round_guard'),('research_round','research_round_permanent'),
   ('research_round_trial','research_round_trial_guard'),('research_round_trial','research_round_trial_permanent'),
   ('strategy_trial','shared_research_trial'),('strategy_trial','strategy_trial_budget'),
   ('strategy_trial','strategy_trial_permanent'),('research_run','research_run_shared_round'),
   ('research_run_job','research_job_shared_round'),('research_disclosure','research_disclosure_guard'),
   ('research_disclosure','research_disclosure_permanent'),('research_tool_call','research_experiment_plan_guard'),
   ('research_tool_call','research_grounded_experiment_guard'),('research_tool_call','research_tool_call_permanent')) r(relation,name)
   WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.relation) AND t.tgname=r.name
     AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
 AND NOT EXISTS(SELECT FROM (VALUES('research_experiment_plan_once'),('research_experiment_admission_once'),
   ('research_grounded_plan_once'),('research_evidence_reuse_once')) required(name)
   WHERE NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.'||required.name)
     AND indisunique AND indisvalid AND indpred IS NOT NULL))
 AND to_regprocedure('public.research_experiment_plan_valid(jsonb)') IS NOT NULL
 AND to_regprocedure('public.research_experiment_admission_valid(jsonb)') IS NOT NULL
 AND to_regprocedure('public.research_discovery_order()') IS NOT NULL
 AND to_regprocedure('public.research_discovery_status(text,text)') IS NOT NULL
 AND to_regprocedure('public.research_next_development_scope()') IS NOT NULL
$$;
REVOKE ALL ON FUNCTION research_discovery_order(),research_discovery_status(text,text) FROM PUBLIC;

-- The same engineering guard governs authenticated enablement and paid task
-- admission. Preserve the original source/date/health checks and ACLs.
CREATE OR REPLACE FUNCTION research_enable_blockers(source text,auditor text) RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
DECLARE h jsonb; reasons jsonb='[]';dates jsonb; start_date date; valid_dates boolean=false;
BEGIN
 h=public.research_graph_health();dates=h->'data'->'development_dates';
 IF coalesce(source,'')!~'^[0-9a-f]{64}$' OR h->>'engineering_hash' IS DISTINCT FROM source THEN
  reasons=reasons||'"engineering_source_not_approved"'::jsonb;
 END IF;
 IF h->>'collector_state' IS DISTINCT FROM 'observing' OR coalesce((h->>'collector_at')::timestamptz
    BETWEEN statement_timestamp()-interval '150 seconds' AND statement_timestamp(),false) IS NOT TRUE THEN
  reasons=reasons||'"collector_not_healthy"'::jsonb;
 END IF;
 IF h->>'monitor_state' IS DISTINCT FROM 'healthy' OR coalesce((h->>'monitor_at')::timestamptz
    BETWEEN statement_timestamp()-interval '150 seconds' AND statement_timestamp(),false) IS NOT TRUE THEN
  reasons=reasons||'"monitor_not_healthy"'::jsonb;
 END IF;
 IF jsonb_typeof(dates)='array' AND jsonb_array_length(dates)=14 THEN
  BEGIN
   start_date=(dates->>0)::date;
   SELECT bool_and(jsonb_typeof(value)='string' AND value#>>'{}'=to_char(start_date+(ordinality::int-1),'YYYY-MM-DD')
      AND (value#>>'{}')::date<(statement_timestamp() AT TIME ZONE 'UTC')::date) INTO valid_dates
    FROM jsonb_array_elements(dates) WITH ORDINALITY;
   valid_dates=valid_dates AND h->'data'->>'development_begins_at' IS NOT NULL
     AND h->'data'->>'development_ends_at' IS NOT NULL
     AND (h->'data'->>'development_begins_at')::timestamptz=start_date::timestamp AT TIME ZONE 'UTC'
     AND (h->'data'->>'development_ends_at')::timestamptz=(start_date+14)::timestamp AT TIME ZONE 'UTC';
  EXCEPTION WHEN OTHERS THEN valid_dates=false;END;
 END IF;
 IF (h->>'integrity_state' IS DISTINCT FROM 'ready' OR coalesce((h->>'integrity_at')::timestamptz
     BETWEEN statement_timestamp()-interval '300 seconds' AND statement_timestamp(),false) IS NOT TRUE
   OR h->'data'->'development_data_ready' IS DISTINCT FROM 'true'::jsonb OR valid_dates IS NOT TRUE
   OR coalesce(auditor,'')!~'^[0-9a-f]{64}$' OR h->'data'->>'auditor_hash' IS DISTINCT FROM auditor) THEN
  reasons=reasons||'"fourteen_audited_days_unavailable"'::jsonb;
 END IF;
 IF NOT public.research_round_guards_intact() THEN reasons=reasons||'"research_discovery_guards_unavailable"'::jsonb;END IF;
 RETURN reasons;
END $$;

CREATE FUNCTION research_next_development_scope() RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
DECLARE h jsonb; begins timestamptz; ends timestamptz;
BEGIN
 h=public.research_graph_health();
 IF h->'research_running' IS DISTINCT FROM 'true'::jsonb
   OR public.research_enable_blockers(h->>'engineering_hash',h->'data'->>'auditor_hash')<>'[]'::jsonb
   OR NOT EXISTS(SELECT FROM public.research_control_event a WHERE a.action='approve_source'
     AND a.source_hash=h->>'engineering_hash' AND a.auditor_hash=h->'data'->>'auditor_hash') THEN RETURN NULL;END IF;
 begins=(h->'data'->>'development_begins_at')::timestamptz;ends=(h->'data'->>'development_ends_at')::timestamptz;
 IF ends>statement_timestamp()-interval '2 minutes'
   OR EXISTS(SELECT FROM public.research_round WHERE starts_at>begins-interval '7 days')
   OR NOT public.research_round_scope_clear(begins,ends) THEN RETURN NULL;END IF;
 RETURN jsonb_build_object('begins_at',begins,'ends_at',ends);
END $$;
REVOKE ALL ON FUNCTION research_next_development_scope() FROM PUBLIC;

-- Replace the active fixed-first-family revision. Grounded untested cards and
-- genuinely new approved/audited weekly scope are useful work; ordinary notes,
-- wall clocks, renamed families and consumed blocked proposals are not.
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
     WHERE n.kind='hypothesis_card' AND public.original_hypothesis_card(n.id)
       AND NOT EXISTS(SELECT FROM public.research_tool_call p WHERE p.action='propose_experiment'
         AND p.request->>'hypothesis_card_id'=n.id::text)
   UNION ALL SELECT 'audited_development',value->>'begins_at',value->>'ends_at' FROM next_scope WHERE value IS NOT NULL
 )
 SELECT encode(sha256(convert_to(coalesce(string_agg(kind||':'||id||':'||stamp,E'\n' ORDER BY kind,id),''),'UTF8')),'hex') FROM facts
$$;
