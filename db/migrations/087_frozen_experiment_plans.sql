-- Internal actual-input plans share the existing immutable tool ledger.
-- No model DTO or new queue/platform/table is introduced.
ALTER TABLE research_tool_call DROP CONSTRAINT research_tool_call_action_check;
ALTER TABLE research_tool_call ADD CONSTRAINT research_tool_call_action_check CHECK(action IN (
 'search_catalog','read_candidate','register_candidate','submit_run','read_job','read_run','record_note','read_notes',
 'propose_advancement','read_source','read_research_context','read_review_packet','search_web','fetch_web','retain_web_sources',
 'read_research_memory','read_memory_evidence','propose_hypothesis','prepare_deep_search','read_signal_similarity',
 'read_hypothesis_card','propose_experiment','freeze_experiment_plan'));
CREATE UNIQUE INDEX research_experiment_plan_once ON research_tool_call((request->>'run_id'))
 WHERE action='freeze_experiment_plan';

CREATE FUNCTION research_experiment_plan_valid(v jsonb) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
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
       CASE WHEN run.config->>'study_version'='matched_replay_stability_v2' THEN '5'::jsonb ELSE '3'::jsonb END)
     AND NOT EXISTS(SELECT FROM jsonb_each(v->'references') ref WHERE NOT EXISTS(
       SELECT FROM public.research_run_reference link
         JOIN public.research_round_trial rt ON rt.variant_id=link.variant_id AND rt.batch_id=run.batch_id
         JOIN public.strategy_variant variant ON variant.id=rt.variant_id
       WHERE link.run_id=run.id AND link.role=ref.key AND rt.round_id=r.id
         AND rt.variant_id::text=ref.value->>'variant_id' AND rt.calculation_hash=ref.value->>'calculation_hash'
         AND variant.config_hash=ref.value->>'config_hash' AND variant.config=ref.value->'configuration')))
$$;

CREATE FUNCTION guard_research_experiment_plan() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
BEGIN
 IF NEW.action='freeze_experiment_plan' THEN
   PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
   IF public.research_experiment_plan_valid(NEW.result->'data') IS NOT TRUE
     OR NEW.request->>'run_id' IS DISTINCT FROM NEW.result->'data'->>'run_id'
     OR NOT EXISTS(SELECT FROM public.research_run WHERE id::text=NEW.request->>'run_id' AND state='running')
     OR EXISTS(SELECT FROM public.research_artifact WHERE run_id::text=NEW.request->>'run_id' AND name='report.json') THEN
     RAISE EXCEPTION 'Experiment plan requires original counted running inputs before publication';END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER research_experiment_plan_guard BEFORE INSERT ON research_tool_call
 FOR EACH ROW EXECUTE FUNCTION guard_research_experiment_plan();

CREATE OR REPLACE FUNCTION research_round_guards_intact() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT NOT EXISTS(SELECT FROM (VALUES('research_round','research_round_guard'),('research_round','research_round_permanent'),
   ('research_round_trial','research_round_trial_guard'),('research_round_trial','research_round_trial_permanent'),
   ('strategy_trial','shared_research_trial'),('strategy_trial','strategy_trial_budget'),
   ('strategy_trial','strategy_trial_permanent'),('research_run','research_run_shared_round'),
   ('research_run_job','research_job_shared_round'),('research_disclosure','research_disclosure_guard'),
   ('research_disclosure','research_disclosure_permanent'),('research_tool_call','research_experiment_plan_guard'),
   ('research_tool_call','research_tool_call_permanent')) r(relation,name) WHERE NOT EXISTS(
     SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.relation) AND t.tgname=r.name
       AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
 AND EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.research_experiment_plan_once')
   AND indisunique AND indisvalid AND indpred IS NOT NULL)
 AND to_regprocedure('public.research_experiment_plan_valid(jsonb)') IS NOT NULL
$$;
REVOKE ALL ON FUNCTION research_experiment_plan_valid(jsonb),guard_research_experiment_plan() FROM PUBLIC;
