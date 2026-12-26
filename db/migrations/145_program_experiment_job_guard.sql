-- Distinguish the candidate from the joined root configuration.
-- Preserve the existing trigger, permissions and counted membership checks.
CREATE OR REPLACE FUNCTION guard_program_experiment_job() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
DECLARE program uuid; candidate_config jsonb;
BEGIN
 SELECT b.program_id INTO program FROM public.research_batch b WHERE b.id=NEW.batch_id;
 IF program IS NULL OR NEW.period<>'development' THEN RETURN NEW; END IF;
 SELECT v.config INTO candidate_config FROM public.strategy_variant v WHERE v.id=NEW.variant_id;
 IF NOT EXISTS(
   SELECT FROM public.research_program_experiment_trial m
   JOIN public.strategy_variant root ON root.id=m.root_variant_id
   WHERE m.program_id=program AND m.batch_id=NEW.batch_id AND m.variant_id=NEW.variant_id
     AND (CASE WHEN candidate_config->>'kind'='factor_screen' AND candidate_config->>'cost_model'='independent_native_round_trips_v1'
          THEN m.root_variant_id=NEW.variant_id
          WHEN candidate_config->>'kind'='replay_study' AND candidate_config->>'study_version'='matched_depth_replay_v1'
            AND candidate_config->>'feature'='depth_deficit_avoidance' THEN m.root_variant_id=NEW.variant_id
          WHEN candidate_config->>'kind'='replay_study' THEN root.config->>'kind'='factor_screen'
            AND root.config->>'cost_model'='independent_native_round_trips_v1'
          ELSE false END)
 ) THEN RAISE EXCEPTION 'Program development job requires a counted experiment and the reviewed edge-screen path'; END IF;
 RETURN NEW;
END $$;
