-- Fixed observational depth pairs, four counted books, existing shared family/cap.
-- Historical migrations, protocol branches and records remain unchanged.
CREATE OR REPLACE FUNCTION research_reviewed_signal_lineage(feature text) RETURNS text
 LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public AS $$
 SELECT CASE WHEN feature IN ('momentum','residual_momentum','price_reversal','steady_return_fraction','depth_deficit_avoidance')
   THEN 'reviewed_price_momentum_v1' ELSE NULL END
$$;
ALTER TABLE research_run_reference DROP CONSTRAINT research_run_reference_role_check;
ALTER TABLE research_run_reference ADD CONSTRAINT research_run_reference_role_check CHECK(role IN ('simple_momentum','uniform_top_n','shorter_lookback','longer_lookback','matched_depth_deficit'));
CREATE OR REPLACE FUNCTION study_reference_matches(primary_config jsonb, reference_config jsonb, reference_role text)
RETURNS boolean LANGUAGE sql IMMUTABLE AS $$
    SELECT coalesce(primary_config->>'kind'='replay_study'
        AND primary_config->>'selection_role'='candidate'
        AND reference_config->>'selection_role'=reference_role
        AND CASE
            WHEN primary_config->>'study_version'='matched_depth_replay_v1'
                AND primary_config->>'feature'='depth_deficit_avoidance'
                AND reference_role IN ('simple_momentum','uniform_top_n','matched_depth_deficit') THEN
                (primary_config-'selection_role')=(reference_config-'selection_role')
            WHEN primary_config->>'study_version' IN ('matched_replay_stress_v1','matched_replay_stability_v2')
                AND reference_role IN ('simple_momentum','uniform_top_n') THEN
                (primary_config-'selection_role')=(reference_config-'selection_role')
            WHEN primary_config->>'study_version'='matched_replay_stability_v2'
                AND reference_role IN ('shorter_lookback','longer_lookback') THEN
                (primary_config-ARRAY['selection_role','lookback_minutes'])=
                    (reference_config-ARRAY['selection_role','lookback_minutes'])
                AND (reference_config->>'lookback_minutes')::int=(primary_config->>'lookback_minutes')::int+
                    CASE WHEN reference_role='shorter_lookback' THEN -5 ELSE 5 END
                AND (reference_config->>'lookback_minutes')::int BETWEEN 1 AND 240
                AND (primary_config->>'warmup_minutes')::int >= (primary_config->>'lookback_minutes')::int+5
            ELSE false END,false)
$$;

CREATE OR REPLACE FUNCTION guard_study_completion() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE required_roles text[];
BEGIN
    IF NEW.kind<>'replay_study' OR NEW.state<>'completed' THEN RETURN NEW; END IF;
    CASE NEW.config->>'study_version'
        WHEN 'matched_replay_stress_v1' THEN required_roles=ARRAY['simple_momentum','uniform_top_n'];
        WHEN 'matched_replay_stability_v2' THEN required_roles=ARRAY['longer_lookback','shorter_lookback','simple_momentum','uniform_top_n'];
        WHEN 'matched_depth_replay_v1' THEN required_roles=ARRAY['matched_depth_deficit','simple_momentum','uniform_top_n'];
        ELSE RAISE EXCEPTION 'Unreviewed completed study protocol';
    END CASE;
    IF (SELECT array_agg(role ORDER BY role) FROM research_run_reference WHERE run_id=NEW.id)
        IS DISTINCT FROM required_roles THEN
        RAISE EXCEPTION 'A completed study requires all registered references';
    END IF;
    IF NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=NEW.variant_id)
        OR EXISTS(SELECT FROM research_run_reference ref
            JOIN strategy_variant v ON v.id=ref.variant_id
            JOIN strategy_variant primary_v ON primary_v.id=NEW.variant_id
            WHERE ref.run_id=NEW.id AND (v.idea_id<>primary_v.idea_id
                OR NOT study_reference_matches(NEW.config,v.config,ref.role)
                OR NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=v.id))) THEN
        RAISE EXCEPTION 'Completed study configuration or trials do not match references';
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION research_experiment_plan_valid(v jsonb) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 SELECT EXISTS(SELECT FROM public.research_run run
   JOIN public.research_round_trial t ON t.batch_id=run.batch_id AND t.variant_id=run.variant_id
   JOIN public.research_round r ON r.id=t.round_id JOIN public.research_batch b ON b.id=t.batch_id
   WHERE run.id::text=v->>'run_id' AND run.kind IN ('factor_screen','portfolio_replay','replay_study')
     AND v->>'version'='frozen_experiment_plan_v1'
     AND run.variant_id::text=v->>'variant_id' AND run.batch_id::text=v->>'batch_id'
     AND run.config=v->'configuration' AND run.config_hash=v->>'config_hash'
     AND run.source_hash=v->>'source_hash' AND run.dataset_hash=v->>'dataset_hash'
     AND t.round_id::text=v->>'round_id' AND r.manifest_hash=v->>'round_manifest_hash'
     AND r.policy_hash=v->>'policy_hash' AND b.policy=v->'policy'
     AND to_jsonb(r.maximum_trials)=v->'maximum_trials' AND to_jsonb(t.family_allowance)=v->'family_allowance'
     AND t.family_key=v->>'family_key' AND t.calculation_hash=v->>'calculation_hash'
     AND v->'inputs'->'source.tar.gz'->>'sha256'=run.source_hash
     AND v->'actual_data_scope'->>'scope' IN ('development_observed_cohort','supplied_exposed_development')
     AND v->>'mechanism'=run.config->>'mechanism' AND v->>'falsifier'=run.config->>'falsifier'
     AND v->>'planning_scope'='before_next_compute_with_original_inputs'
     AND v->'historical_predeclaration_claimed'='false'::jsonb
     AND v->'trading_authorized'='false'::jsonb AND v->'qualification_eligible'='false'::jsonb
     AND jsonb_typeof(v->'protocol')='object' AND jsonb_typeof(v->'references')='object'
     AND to_jsonb(1+(SELECT count(*) FROM jsonb_object_keys(v->'references')))=v->'counted_configurations'
     AND (SELECT count(*) FROM jsonb_object_keys(v->'references'))=
       (SELECT count(*) FROM public.research_run_reference WHERE run_id=run.id)
     AND (run.kind<>'replay_study' OR v->'counted_configurations'=
       CASE WHEN run.config->>'study_version'='matched_replay_stability_v2' THEN '5'::jsonb WHEN run.config->>'study_version'='matched_depth_replay_v1' THEN '4'::jsonb ELSE '3'::jsonb END)
     AND NOT EXISTS(SELECT FROM jsonb_each(v->'references') ref WHERE NOT EXISTS(
       SELECT FROM public.research_run_reference link
         JOIN public.research_round_trial rt ON rt.variant_id=link.variant_id AND rt.batch_id=run.batch_id
         JOIN public.strategy_variant variant ON variant.id=rt.variant_id
       WHERE link.run_id=run.id AND link.role=ref.key AND rt.round_id=r.id
         AND rt.variant_id::text=ref.value->>'variant_id' AND rt.calculation_hash=ref.value->>'calculation_hash'
         AND variant.config_hash=ref.value->>'config_hash' AND variant.config=ref.value->'configuration')))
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
       'feature',CASE WHEN proposal->'configuration'->>'feature' IN ('momentum','residual_momentum','price_reversal','steady_return_fraction','depth_deficit_avoidance')
         THEN proposal->'configuration'->>'feature' ELSE 'unavailable' END,
       'state',state,'reason',reason,'job_id',job_id,'run_id',run_id) AS value
       FROM states ORDER BY created_at DESC,id LIMIT 8) bounded),
   'worker_waiting_reason',(SELECT CASE WHEN details->>'reason' IN ('actual_development_scope_unsettled',
       'original_development_evidence_unavailable','original_job_first','no_worthwhile_admissible_opportunity',
       'discovery_not_admitted','discovery_admission_stopped') THEN details->>'reason' ELSE NULL END
     FROM public.service_status WHERE name='research_job' AND state='waiting' AND updated_at>statement_timestamp()-interval '150 seconds'),
   'trading_authorized',false,'qualification_eligible',false)
$$;
