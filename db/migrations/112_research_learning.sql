-- Derived, append-only facts from original public development evidence. No new
-- trial, private disclosure, model interpretation or execution authority.
CREATE FUNCTION research_learning_value(identity uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET TimeZone='UTC' AS $$
DECLARE r public.research_run; body jsonb; diagnostic jsonb; books jsonb; report_hash text;
 hypothesis jsonb; reasons jsonb; gate jsonb;
BEGIN
 SELECT * INTO r FROM public.research_run WHERE id=identity AND state='completed' AND finished_at IS NOT NULL
   AND kind IN ('factor_screen','portfolio_replay','replay_study');
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT sha256 INTO report_hash FROM public.research_artifact WHERE run_id=r.id AND name='report.json';
 IF report_hash IS NULL THEN RETURN NULL; END IF;
 body=CASE r.kind WHEN 'replay_study' THEN r.summary->'study'
   WHEN 'portfolio_replay' THEN r.summary->'replay' ELSE r.summary->'screen' END;
 diagnostic=CASE WHEN r.kind='replay_study' THEN body->'full_cohort_factor_diagnostic'->'summary'
   ELSE body END;
 gate=body->'numeric_gate';
 reasons=public.research_display_reasons(coalesce(body->'insufficient_reasons',gate->'insufficient_reasons'));
 IF r.kind='replay_study' THEN
   SELECT coalesce(jsonb_object_agg(role,jsonb_build_object('variant_id',v.id,'config_hash',v.config_hash,
     'metrics',public.research_display_metrics(book->'summary'))),'{}') INTO books
   FROM jsonb_each(body->'cases'->'baseline'->'books') entry(role,book)
   JOIN public.strategy_variant v ON v.id=CASE WHEN role='candidate' THEN r.variant_id ELSE
     (SELECT ref.variant_id FROM public.research_run_reference ref WHERE ref.run_id=r.id AND ref.role=entry.role) END;
 ELSIF r.kind='portfolio_replay' THEN
   books=jsonb_build_object('candidate',jsonb_build_object('variant_id',r.variant_id,'config_hash',r.config_hash,
     'metrics',public.research_display_metrics(body)));
 ELSE books='{}'; END IF;
 SELECT jsonb_build_object('note_id',n.id,'title',n.text::jsonb->'hypothesis'->>'title',
   'prediction',n.text::jsonb->'hypothesis'->>'prediction','falsifier',n.text::jsonb->'hypothesis'->>'falsifier')
 INTO hypothesis FROM public.research_run_job j JOIN public.research_tool_call a
   ON a.action='admit_experiment' AND a.result->'data'->>'job_id'=j.id::text
 JOIN public.research_note n ON n.id::text=a.result->'data'->>'hypothesis_card_id'
 WHERE j.run_id=r.id AND a.created_at<=r.finished_at AND n.kind='hypothesis_card' AND public.original_hypothesis_card(n.id)
 ORDER BY a.created_at,a.id LIMIT 1;
 RETURN jsonb_build_object('version','research_learning_digest_v1','run_id',r.id,'variant_id',r.variant_id,
   'batch_id',r.batch_id,'kind',r.kind,'outcome',r.outcome,'config_hash',r.config_hash,
   'calculation_hash',public.research_calculation_hash_v1(r.config),'source_hash',r.source_hash,
   'dataset_hash',r.dataset_hash,'report_sha256',report_hash,'hypothesis',hypothesis,
   'configuration',public.research_display_fields(r.config,ARRAY['feature','lookback_minutes','horizon_minutes','top_n','study_version']),
   'protocol',r.config->'depth_protocol','recorded_at',r.finished_at,'books',books,
   'sample',jsonb_build_object('decision_counts',coalesce(diagnostic->'decision_counts',diagnostic->'sample_funnel'->'decision_reasons'),
     'signal_currency',r.config->>'signal_currency',
     'complete_decisions',diagnostic->'complete_decisions','missing_matured_outcomes',diagnostic->'missing_matured_outcomes',
     'matching',diagnostic->'depth_matching'->'counts','funnel',diagnostic->'sample_funnel',
     'detail_state',CASE WHEN diagnostic ? 'sample_funnel' THEN 'recorded' ELSE 'not_recorded_in_original' END),
   'coverage',public.research_display_fields(r.summary->'data',ARRAY['rounds','span_hours','capture_seven_day_gate','period_start','period_end']),
   'insufficient_reasons',reasons,'numeric_outcome',gate->>'outcome',
   'disposition',CASE WHEN r.outcome='insufficient_evidence' THEN 'insufficient_evidence'
     WHEN gate->>'outcome'='rejected' THEN 'prediction_not_supported' ELSE 'exploratory_result' END,
   'next_action',CASE WHEN r.outcome='insufficient_evidence' THEN 'Identify the recorded limitation; revisit only with relevant new admissible observations or reviewed evidence addressing it.'
     ELSE 'Interpret only the frozen tested prediction; original qualification gates still apply.' END,
   'applicability','Exact calculation, protocol and original development scope; no blanket mechanism verdict.',
   'scope','original_public_development_facts','trading_authorized',false,'qualification_eligible',false);
END $$;

CREATE TABLE research_learning_digest (
 run_id uuid PRIMARY KEY REFERENCES research_run(id),
 recorded_at timestamptz NOT NULL,
 value jsonb NOT NULL CHECK(octet_length(value::text)<=32768)
);
CREATE TRIGGER research_learning_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_learning_digest
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_research_learning() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
BEGIN
 IF NEW.value IS DISTINCT FROM public.research_learning_value(NEW.run_id)
   OR NEW.value IS NULL OR NEW.recorded_at IS DISTINCT FROM (NEW.value->>'recorded_at')::timestamptz THEN
   RAISE EXCEPTION 'Learning requires exact original published development evidence'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER research_learning_guard BEFORE INSERT ON research_learning_digest
 FOR EACH ROW EXECUTE FUNCTION guard_research_learning();
CREATE FUNCTION publish_research_learning() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
DECLARE value jsonb;
BEGIN
 IF NEW.state<>'completed' OR NEW.finished_at IS NULL OR NEW.kind NOT IN ('factor_screen','portfolio_replay','replay_study') THEN RETURN NEW; END IF;
 value=public.research_learning_value(NEW.id);
 -- Incomplete historical/manual metadata is unavailable, never a fabricated
 -- learning fact. Normal publication inserts its report before completion.
 IF value IS NULL THEN RETURN NEW; END IF;
 INSERT INTO public.research_learning_digest VALUES(NEW.id,NEW.finished_at,value) ON CONFLICT DO NOTHING;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER zz_research_learning AFTER INSERT OR UPDATE ON research_run
 DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION publish_research_learning();
INSERT INTO research_learning_digest
 SELECT id,finished_at,research_learning_value(id) FROM research_run
 WHERE state='completed' AND kind IN ('factor_screen','portfolio_replay','replay_study')
   AND research_learning_value(id) IS NOT NULL;

-- Resolve exactly the visible run IDs. Polling never opens a report or scans
-- raw packets; a reference receives only its own validated book statistics.
CREATE FUNCTION research_learning_read(identities uuid[]) RETURNS jsonb
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT coalesce(jsonb_agg(value ORDER BY recorded_at DESC,run_id),'[]')
 FROM public.research_learning_digest WHERE run_id=ANY(identities[1:20])
$$;
CREATE FUNCTION research_learning_recent() RETURNS jsonb
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT coalesce(jsonb_agg(value ORDER BY recorded_at DESC,run_id),'[]') FROM
   (SELECT * FROM public.research_learning_digest ORDER BY recorded_at DESC,run_id LIMIT 6) recent
$$;
REVOKE ALL ON research_learning_digest FROM PUBLIC;
REVOKE ALL ON FUNCTION research_learning_value(uuid),guard_research_learning(),publish_research_learning(),
 research_learning_read(uuid[]),research_learning_recent() FROM PUBLIC;

CREATE FUNCTION research_strategy_jobs(identities uuid[]) RETURNS jsonb
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT coalesce(jsonb_agg(jsonb_build_object('variant_id',v.id,'job_id',j.id,'job_state',j.state,
   'error_code',j.error_code,'attempt',j.attempt)),'[]')
 FROM public.strategy_variant v JOIN LATERAL(SELECT id,state,error_code,attempt FROM public.research_run_job
   WHERE variant_id=v.id ORDER BY created_at DESC,id LIMIT 1) j ON true
 WHERE v.id=ANY(identities[1:20])
$$;
REVOKE ALL ON FUNCTION research_strategy_jobs(uuid[]) FROM PUBLIC;

-- Reused evidence is terminal, never a phantom pending experiment.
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
       'feature',CASE WHEN proposal->'configuration'->>'feature' IN ('momentum','residual_momentum','price_reversal','steady_return_fraction','depth_deficit_avoidance')
         THEN proposal->'configuration'->>'feature' ELSE 'unavailable' END,
       'state',state,'reason',reason,'job_id',job_id,'run_id',coalesce(run_id::text,proposal->'existing_evidence'->>'run_id')) AS value
       FROM states ORDER BY created_at DESC,id LIMIT 8) bounded),
   'worker_waiting_reason',(SELECT CASE WHEN details->>'reason' IN ('actual_development_scope_unsettled',
       'original_development_evidence_unavailable','original_job_first','no_worthwhile_admissible_opportunity',
       'discovery_not_admitted','discovery_admission_stopped') THEN details->>'reason' ELSE NULL END
     FROM public.service_status WHERE name='research_job' AND state='waiting' AND updated_at>statement_timestamp()-interval '150 seconds'),
   'trading_authorized',false,'qualification_eligible',false)
$$;
