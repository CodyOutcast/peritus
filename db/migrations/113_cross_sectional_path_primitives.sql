-- Reviewed finite price/risk/depth calculations; unchanged conservative shared lineage and ten-configuration cap.
CREATE OR REPLACE FUNCTION research_reviewed_signal_lineage(feature text) RETURNS text
 LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public AS $$
 SELECT CASE WHEN feature IN ('momentum','residual_momentum','price_reversal','steady_return_fraction','depth_deficit_avoidance','low_volatility','downside_resilience','trend_acceleration','price_path_efficiency','range_position','physical_depth_growth')
   THEN 'reviewed_price_momentum_v1' ELSE NULL END
$$;

CREATE OR REPLACE FUNCTION research_discovery_status(source text,auditor text) RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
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
     WHEN proposal->>'state'='evidence_reused' THEN 'evidence_reused'
     WHEN admission->>'state'='blocked' OR proposal->>'state'='blocked_evidence' THEN 'blocked'
     WHEN job_state='completed' THEN CASE WHEN reused OR admission->>'state'='reused_job' THEN 'evidence_reused' ELSE 'completed' END
     WHEN job_state='technical_failure' THEN CASE WHEN attempt>=2 OR error_code NOT IN ('Interrupted','WorkerFailure','ResourcePreempted')
       THEN 'review_required' ELSE 'recovery_pending' END
     WHEN job_state IN ('running','queued','cancelled') THEN job_state
     WHEN admission IS NOT NULL THEN 'original_job_unavailable'
     WHEN proposal->>'state'='waiting_data' AND (SELECT blockers FROM health)?'fourteen_audited_days_unavailable' THEN 'waiting_data'
     ELSE 'pending' END AS state,
     CASE
       WHEN proposal->'blockers'?'complete_comparison_set_exceeds_remaining_capacity' THEN 'complete_comparison_set_exceeds_remaining_capacity'
       WHEN proposal->'blockers'?'original_technical_attempts_exhausted' THEN 'original_failed_job_requires_review'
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
       'feature',CASE WHEN public.research_reviewed_signal_lineage(proposal->'configuration'->>'feature') IS NOT NULL
         THEN proposal->'configuration'->>'feature' ELSE 'unavailable' END,
       'state',state,'reason',reason,'job_id',job_id,'run_id',coalesce(run_id::text,proposal->'existing_evidence'->>'run_id')) AS value
       FROM states ORDER BY created_at DESC,id LIMIT 8) bounded),
   'worker_waiting_reason',(SELECT CASE WHEN details->>'reason' IN ('actual_development_scope_unsettled',
       'original_development_evidence_unavailable','original_job_first','no_worthwhile_admissible_opportunity',
       'discovery_not_admitted','discovery_admission_stopped') THEN details->>'reason' ELSE NULL END
     FROM public.service_status WHERE name='research_job' AND state='waiting' AND updated_at>statement_timestamp()-interval '150 seconds'),
   'trading_authorized',false,'qualification_eligible',false)
$$;
