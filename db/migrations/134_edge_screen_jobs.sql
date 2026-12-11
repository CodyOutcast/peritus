-- Counted SOL opportunity screens may use the existing development-only serial worker.
-- No change to old attempts, qualification, revalidation or private evaluation.
DO $$
DECLARE d text; old_clause text := 'OR variant.config->>''cost_model'' IS DISTINCT FROM ''native_sol_rank_budget_v2''';
BEGIN
 d=pg_get_functiondef('public.guard_research_run_job()'::regprocedure);
 IF position(old_clause in d)=0 THEN RAISE EXCEPTION 'Expected original job guard not found'; END IF;
 d=replace(d,old_clause,$new$
        OR (variant.config->>'cost_model' IS DISTINCT FROM 'native_sol_rank_budget_v2'
            AND ((variant.config->>'kind'='factor_screen' AND NEW.period='development'
              AND variant.config->>'cost_model'='independent_native_round_trips_v1'
              AND variant.config->'edge_costs'->>'version'='independent_native_round_trips_v1'
              AND variant.config->'opportunity_policy'->>'version'='executable_opportunity_v1') IS NOT TRUE))
        OR (variant.config->>'kind'='factor_screen' AND (NEW.period<>'development'
            OR variant.config->>'cost_model' IS DISTINCT FROM 'independent_native_round_trips_v1'))
$new$);
 EXECUTE d;
END $$;

CREATE OR REPLACE FUNCTION research_learning_value(identity uuid) RETURNS jsonb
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
   'configuration',public.research_display_fields(r.config,ARRAY['feature','lookback_minutes','horizon_minutes','top_n','study_version']) ||
     CASE WHEN r.config->>'feature'='rank_blend' THEN jsonb_build_object('components',r.config->'components') ELSE '{}'::jsonb END,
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
   'scope','original_public_development_facts','trading_authorized',false,'qualification_eligible',false) ||
   CASE WHEN r.kind='factor_screen' AND body ? 'edge_diagnostic' THEN jsonb_build_object(
      'edge_diagnostic', (SELECT jsonb_build_object('version',body->'edge_diagnostic'->'version',
        'original_coverage_complete',body->'edge_diagnostic'->'original_coverage_complete',
        'screen_supports_portfolio_study',body->'edge_diagnostic'->'screen_supports_portfolio_study',
        'formed_decisions',body->'edge_diagnostic'->'formed_decisions',
        'abstained_decisions',body->'edge_diagnostic'->'abstained_decisions','roles',
        jsonb_object_agg(role,metrics-'daily')) FROM jsonb_each(body->'edge_diagnostic'->'roles') e(role,metrics)),
      'opportunity_policy',r.config->'opportunity_policy') ELSE '{}'::jsonb END;
END $$;
