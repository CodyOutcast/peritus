-- A complete experiment has one counted root trial (its original edge screen
-- for a follow-up) and at most ten distinct members, including references.
CREATE TABLE research_program_experiment_trial (
 program_id uuid NOT NULL REFERENCES research_program(id),
 root_variant_id uuid NOT NULL REFERENCES strategy_variant(id),
 batch_id uuid NOT NULL,
 variant_id uuid NOT NULL,
 PRIMARY KEY(program_id,root_variant_id,variant_id),
 FOREIGN KEY(batch_id,variant_id) REFERENCES strategy_trial(batch_id,variant_id)
);
CREATE TRIGGER research_program_experiment_trial_permanent BEFORE UPDATE OR DELETE OR TRUNCATE
 ON research_program_experiment_trial FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION reserve_program_experiment_trials(program uuid, root uuid, batches uuid[], variants uuid[])
 RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE used integer; maximum integer;
BEGIN
 PERFORM pg_advisory_xact_lock(71933508);
 SELECT (p.policy->>'maximum_configurations_per_experiment')::integer INTO STRICT maximum
 FROM public.research_effective_program(program) p WHERE p.id=program;
 IF maximum IS DISTINCT FROM 10 OR coalesce(cardinality(batches),0)=0
   OR cardinality(batches) IS DISTINCT FROM cardinality(variants) OR NOT (root=ANY(variants))
   OR EXISTS(SELECT FROM unnest(batches,variants) m(batch_id,variant_id) WHERE NOT EXISTS(
     SELECT FROM public.research_batch b JOIN public.research_round_trial t ON t.batch_id=b.id
     WHERE b.id=m.batch_id AND b.program_id=program AND t.variant_id=m.variant_id))
 THEN RAISE EXCEPTION 'Experiment requires original counted trials in the same program'; END IF;
 SELECT count(*) INTO used FROM (
   SELECT variant_id FROM public.research_program_experiment_trial
   WHERE program_id=program AND root_variant_id=root
   UNION SELECT unnest(variants)) counted;
 IF used>maximum THEN RAISE EXCEPTION 'Complete experiment configuration allowance exhausted (% of %)',used,maximum; END IF;
 INSERT INTO public.research_program_experiment_trial(program_id,root_variant_id,batch_id,variant_id)
 SELECT program,root,m.batch_id,m.variant_id FROM unnest(batches,variants) m(batch_id,variant_id)
 ON CONFLICT DO NOTHING;
 RETURN used;
END $$;
REVOKE ALL ON research_program_experiment_trial FROM PUBLIC;
REVOKE ALL ON FUNCTION reserve_program_experiment_trials(uuid,uuid,uuid[],uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION reserve_program_experiment_trials(uuid,uuid,uuid[],uuid[]) TO peritus_evaluator;

CREATE FUNCTION guard_program_experiment_job() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
DECLARE program uuid; config jsonb;
BEGIN
 SELECT program_id INTO program FROM public.research_batch WHERE id=NEW.batch_id;
 IF program IS NULL OR NEW.period<>'development' THEN RETURN NEW; END IF;
 SELECT v.config INTO config FROM public.strategy_variant v WHERE v.id=NEW.variant_id;
 IF NOT EXISTS(
   SELECT FROM public.research_program_experiment_trial m
   JOIN public.strategy_variant root ON root.id=m.root_variant_id
   WHERE m.program_id=program AND m.batch_id=NEW.batch_id AND m.variant_id=NEW.variant_id
     AND (CASE WHEN config->>'kind'='factor_screen' AND config->>'cost_model'='independent_native_round_trips_v1'
          THEN m.root_variant_id=NEW.variant_id
          WHEN config->>'kind'='replay_study' AND config->>'study_version'='matched_depth_replay_v1'
            AND config->>'feature'='depth_deficit_avoidance' THEN m.root_variant_id=NEW.variant_id
          WHEN config->>'kind'='replay_study' THEN root.config->>'kind'='factor_screen'
            AND root.config->>'cost_model'='independent_native_round_trips_v1'
          ELSE false END)
 ) THEN RAISE EXCEPTION 'Program development job requires a counted experiment and the reviewed edge-screen path'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER research_program_experiment_job_guard BEFORE INSERT ON research_run_job
 FOR EACH ROW EXECUTE FUNCTION guard_program_experiment_job();
REVOKE ALL ON FUNCTION guard_program_experiment_job() FROM PUBLIC;
