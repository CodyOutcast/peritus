-- One serial discovery queue in the existing permanent ledger/job architecture.
ALTER TABLE research_tool_call DROP CONSTRAINT research_tool_call_action_check;
ALTER TABLE research_tool_call ADD CONSTRAINT research_tool_call_action_check CHECK(action IN (
 'search_catalog','read_candidate','register_candidate','submit_run','read_job','read_run','record_note','read_notes',
 'propose_advancement','read_source','read_research_context','read_review_packet','search_web','fetch_web','retain_web_sources',
 'read_research_memory','read_memory_evidence','propose_hypothesis','prepare_deep_search','read_signal_similarity',
 'read_hypothesis_card','propose_experiment','freeze_experiment_plan','admit_experiment','bind_experiment_plan','reuse_experiment_evidence'));
CREATE UNIQUE INDEX research_experiment_admission_once ON research_tool_call((request->>'proposal_id')) WHERE action='admit_experiment';
CREATE UNIQUE INDEX research_grounded_plan_once ON research_tool_call((request->>'job_id')) WHERE action='bind_experiment_plan';
CREATE UNIQUE INDEX research_evidence_reuse_once ON research_tool_call((request->>'job_id')) WHERE action='reuse_experiment_evidence';

CREATE FUNCTION research_experiment_admission_valid(v jsonb) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 SELECT EXISTS(SELECT FROM public.research_tool_call p JOIN public.research_note n ON n.id::text=p.result->'data'->>'hypothesis_card_id'
   WHERE p.action='propose_experiment' AND p.id::text=p.result->'data'->>'proposal_id' AND p.id::text=v->>'proposal_id'
     AND p.result_hash=v->>'proposal_result_hash' AND v->>'version'='grounded_experiment_admission_v1'
     AND p.result->'data'->>'engineering_hash'=v->>'engineering_hash' AND p.result->'data'->>'policy_hash'=v->>'policy_hash'
     AND p.result->'data'->>'calculation_hash'=v->>'calculation_hash' AND p.result->'data'->>'purpose'=v->>'purpose'
     AND p.result->'data'->>'hypothesis_card_id'=v->>'hypothesis_card_id'
     AND p.result->'data'->>'hypothesis_card_hash'=v->>'hypothesis_card_hash'
     AND encode(sha256(convert_to(n.text,'UTF8')),'hex')=v->>'hypothesis_card_hash'
     AND public.original_hypothesis_card(n.id)
     AND v->'trading_authorized'='false'::jsonb AND v->'qualification_eligible'='false'::jsonb
     AND ((v->>'state'='blocked' AND v->'new_opportunity'='false'::jsonb AND length(v->>'reason')>0 AND NOT v?'job_id')
       OR (v->>'state' IN ('queued','reused_job') AND v->'new_opportunity'=to_jsonb(v->>'state'='queued')
         AND v->'grounded_hypothesis'=n.text::jsonb AND EXISTS(SELECT FROM public.research_run_job j
           JOIN public.strategy_variant variant ON variant.id=j.variant_id JOIN public.research_round_trial t
             ON t.variant_id=j.variant_id AND t.batch_id=j.batch_id
           WHERE j.id::text=v->>'job_id' AND j.variant_id::text=v->>'variant_id' AND j.batch_id::text=v->>'batch_id'
             AND j.period='development' AND j.source_hash=v->>'source_hash'
             AND variant.config=v->'configuration' AND j.config_hash=v->>'config_hash'
             AND t.round_id::text=v->>'round_id' AND t.family_key=v->>'family_key'
             AND t.calculation_hash=v->>'calculation_hash'
             AND (v->>'state'='reused_job' OR (j.engineering_hash=v->>'engineering_hash' AND j.created_at>=p.created_at))))))
$$;

CREATE FUNCTION guard_grounded_experiment() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
DECLARE c public.control; v jsonb; a public.research_tool_call; plan public.research_tool_call; j public.research_run_job;
BEGIN
 v=NEW.result->'data';
 IF NEW.action='admit_experiment' THEN
   PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
   IF NEW.request->>'proposal_id' IS DISTINCT FROM v->>'proposal_id'
     OR public.research_experiment_admission_valid(v) IS NOT TRUE THEN RAISE EXCEPTION 'Original grounded admission identity mismatch';END IF;
   IF v->>'state' IN ('queued','reused_job') THEN
     SELECT * INTO STRICT c FROM public.control WHERE singleton FOR SHARE;
     IF NOT c.research_running OR public.research_enable_blockers(v->>'engineering_hash',v->>'auditor_hash')<>'[]'::jsonb THEN
       RAISE EXCEPTION 'Grounded admission source/data/control stopped';END IF;
   END IF;
 ELSIF NEW.action='bind_experiment_plan' THEN
   SELECT * INTO STRICT a FROM public.research_tool_call WHERE id::text=v->>'admission_id' AND action='admit_experiment';
   SELECT * INTO STRICT plan FROM public.research_tool_call WHERE id::text=v->>'plan_id' AND action='freeze_experiment_plan';
   SELECT * INTO STRICT j FROM public.research_run_job WHERE id::text=NEW.request->>'job_id';
   IF j.state<>'running' OR j.run_id::text IS DISTINCT FROM v->>'run_id' OR j.id::text IS DISTINCT FROM v->>'job_id'
     OR a.result_hash IS DISTINCT FROM v->>'admission_result_hash' OR plan.result_hash IS DISTINCT FROM v->>'plan_result_hash'
     OR a.result->'data'->>'job_id' IS DISTINCT FROM j.id::text OR a.result->'data'->>'state' NOT IN ('queued','reused_job')
     OR plan.request->>'run_id' IS DISTINCT FROM j.run_id::text
     OR public.research_experiment_admission_valid(a.result->'data') IS NOT TRUE
     OR public.research_experiment_plan_valid(plan.result->'data') IS NOT TRUE THEN
     RAISE EXCEPTION 'Grounded plan requires its original admission, actual plan and running job';END IF;
 ELSIF NEW.action='reuse_experiment_evidence' THEN
   SELECT * INTO STRICT j FROM public.research_run_job WHERE id::text=NEW.request->>'job_id';
   IF j.run_id::text IS DISTINCT FROM v->>'run_id' OR j.id::text IS DISTINCT FROM v->>'job_id'
     OR v->'new_compute' IS DISTINCT FROM 'false'::jsonb
     OR NOT EXISTS(SELECT FROM public.research_run r JOIN public.research_artifact art ON art.run_id=r.id AND art.name='report.json'
       WHERE r.id=j.run_id AND r.state='completed' AND r.kind IN ('portfolio_replay','replay_study')
         AND r.source_hash=v->>'source_hash' AND r.dataset_hash=v->>'dataset_hash' AND art.sha256=v->>'original_report_sha256') THEN
     RAISE EXCEPTION 'Evidence reuse requires its original completed public report';END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER research_grounded_experiment_guard BEFORE INSERT ON research_tool_call
 FOR EACH ROW EXECUTE FUNCTION guard_grounded_experiment();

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
$$;
REVOKE ALL ON FUNCTION research_experiment_admission_valid(jsonb),guard_grounded_experiment() FROM PUBLIC;
