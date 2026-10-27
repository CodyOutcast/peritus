-- Freeze the original counted population/decision before consuming future data.
-- No selection receipt grants qualification or capital. Historical commitments
-- without one remain readable provisional research, never financial acceptance.
CREATE TABLE research_batch_selection (
 batch_id uuid NOT NULL REFERENCES research_batch(id),
 period text NOT NULL CHECK(period IN ('development','calibration')),
 policy_hash text NOT NULL CHECK(policy_hash~'^[0-9a-f]{64}$'),
 trials jsonb NOT NULL CHECK(jsonb_typeof(trials)='array' AND jsonb_array_length(trials) BETWEEN 1 AND 10),
 decision jsonb NOT NULL CHECK(octet_length(decision::text)<=262144),
 decision_hash text NOT NULL CHECK(decision_hash~'^[0-9a-f]{64}$'),
 winner_variant_id uuid REFERENCES strategy_variant(id),
 winner_run_id uuid REFERENCES research_run(id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(batch_id,period),
 CHECK((winner_variant_id IS NULL)=(winner_run_id IS NULL))
);
CREATE TRIGGER research_batch_selection_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_batch_selection
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_research_batch_selection() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE batch research_batch; actual_trials jsonb; original research_run; failed_job research_run_job; entry jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
 SELECT * INTO STRICT batch FROM research_batch WHERE id=NEW.batch_id;
 SELECT jsonb_agg(jsonb_build_object('variant_id',v.id::text,'config_hash',v.config_hash,'kind',v.config->>'kind',
   'role',coalesce(v.config->>'selection_role','candidate'),'study_version',v.config->>'study_version') ORDER BY v.id)
   INTO actual_trials FROM strategy_trial t JOIN strategy_variant v ON v.id=t.variant_id WHERE t.batch_id=batch.id;
 IF (batch.calendar_version<>'prospective_v2' OR NEW.policy_hash<>batch.policy_hash OR NEW.trials IS DISTINCT FROM actual_trials
   OR NEW.decision->>'version' IS DISTINCT FROM 'counted_batch_selection_v1'
   OR NEW.decision->>'state' IS DISTINCT FROM 'recorded' OR NEW.decision->>'batch_id' IS DISTINCT FROM batch.id::text
   OR NEW.decision->>'period' IS DISTINCT FROM NEW.period OR NEW.decision->>'policy_hash' IS DISTINCT FROM batch.policy_hash
   OR NEW.decision->'trials' IS DISTINCT FROM actual_trials
   OR jsonb_typeof(NEW.decision->'considered') IS DISTINCT FROM 'array'
   OR NEW.decision->'evidence_windows' IS DISTINCT FROM research_evidence_windows(batch.id,NEW.period)
   OR NEW.decision->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
   OR NEW.decision->'activation' IS DISTINCT FROM 'false'::jsonb
   OR NEW.decision->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.decision->>'outcome' NOT IN ('selected','no_robust_candidate','incomparable_evidence')
   OR NEW.decision->>'winner_variant_id' IS DISTINCT FROM NEW.winner_variant_id::text
   OR NEW.decision->>'winner_run_id' IS DISTINCT FROM NEW.winner_run_id::text
   OR (NEW.winner_variant_id IS NOT NULL)<>(NEW.decision->>'outcome'='selected')
   OR EXISTS(SELECT FROM validation_commitment WHERE batch_id=batch.id AND NEW.period='development')
   OR EXISTS(SELECT FROM finalist_commitment WHERE batch_id=batch.id AND NEW.period='calibration')) IS NOT FALSE THEN
   RAISE EXCEPTION 'Batch selection requires its entire original counted population before the future freeze';
 END IF;
 IF EXISTS(SELECT FROM jsonb_array_elements(actual_trials) trial WHERE trial->>'kind'='replay_study'
     AND trial->>'study_version'='matched_replay_stability_v2' AND trial->>'role'='candidate'
     AND NOT EXISTS(SELECT FROM jsonb_array_elements(NEW.decision->'considered') item WHERE item->>'variant_id'=trial->>'variant_id'))
   OR EXISTS(SELECT FROM research_run r WHERE r.batch_id=batch.id AND r.kind='replay_study'
     AND r.config->>'study_version'='matched_replay_stability_v2' AND r.config->>'selection_role'='candidate'
     AND r.summary->'data'->'evidence_windows'=NEW.decision->'evidence_windows'
     AND NOT EXISTS(SELECT FROM jsonb_array_elements(NEW.decision->'considered') item WHERE item->>'run_id'=r.id::text)) THEN
   RAISE EXCEPTION 'Batch selection cannot omit another original counted study outcome';
 END IF;
 FOR entry IN SELECT * FROM jsonb_array_elements(NEW.decision->'considered') LOOP
   IF entry->>'run_id' IS NULL THEN
     SELECT * INTO STRICT failed_job FROM research_run_job WHERE id=(entry->>'job_id')::uuid;
     IF failed_job.batch_id<>batch.id OR failed_job.variant_id::text IS DISTINCT FROM entry->>'variant_id'
       OR failed_job.period<>NEW.period OR failed_job.run_id IS NOT NULL OR failed_job.state IS DISTINCT FROM entry->>'state'
       OR failed_job.error_code IS DISTINCT FROM entry->>'error_code'
       OR NOT (failed_job.state='cancelled' OR (failed_job.state='technical_failure' AND
         (failed_job.attempt>=2 OR failed_job.error_code NOT IN ('Interrupted','WorkerFailure','ResourcePreempted')))) THEN
       RAISE EXCEPTION 'Uncomputed failed trial requires its original terminal job';
     END IF;
     CONTINUE;
   END IF;
   SELECT * INTO STRICT original FROM research_run WHERE id=(entry->>'run_id')::uuid;
   IF (original.batch_id<>batch.id OR original.variant_id::text IS DISTINCT FROM entry->>'variant_id'
     OR original.kind<>'replay_study' OR original.config->>'study_version'<>'matched_replay_stability_v2'
     OR original.config->>'selection_role'<>'candidate'
     OR (entry->>'state'='completed' AND (original.state<>'completed' OR original.outcome IS DISTINCT FROM entry->>'outcome'
       OR original.source_hash IS DISTINCT FROM entry->>'source_hash' OR original.dataset_hash IS DISTINCT FROM entry->>'dataset_hash'
       OR NOT EXISTS(SELECT FROM research_artifact a WHERE a.run_id=original.id AND a.name='report.json' AND a.sha256=entry->>'report_hash')
       OR (SELECT count(*) FROM research_artifact a WHERE a.run_id=original.id AND a.verified_remote_at IS NOT NULL
         AND a.remote_key='peritus/research/objects/'||a.sha256)<>7))
     OR (entry->>'state'='technical_failure' AND original.state<>'technical_failure')) IS NOT FALSE THEN
     RAISE EXCEPTION 'Batch selection must bind its actual original study outcomes and archives';
   END IF;
 END LOOP;
 IF NEW.winner_variant_id IS NOT NULL AND NOT EXISTS(SELECT FROM jsonb_array_elements(NEW.decision->'considered') item
   WHERE item->>'variant_id'=NEW.winner_variant_id::text AND item->>'run_id'=NEW.winner_run_id::text
     AND item->>'state'='completed' AND item->>'outcome'='exploratory_only'
     AND item->'candidate'->>'config_hash'=NEW.decision->>'winner_config_hash'
     AND item->'candidate'->'gate'->>'outcome'='passed') THEN RAISE EXCEPTION 'Batch winner lacks its original passing study'; END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER research_batch_selection_guard BEFORE INSERT ON research_batch_selection
 FOR EACH ROW EXECUTE FUNCTION guard_research_batch_selection();

CREATE FUNCTION guard_frozen_batch_selection() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE receipt research_batch_selection; phase text;
BEGIN
 PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
 IF TG_TABLE_NAME='research_run' THEN
   IF EXISTS(SELECT FROM research_batch_selection s WHERE s.batch_id=OLD.batch_id
     AND EXISTS(SELECT FROM jsonb_array_elements(s.decision->'considered') item WHERE item->>'run_id'=OLD.id::text)) THEN
     RAISE EXCEPTION 'Selected original study outcomes cannot be rewritten or retried'; END IF;
 ELSIF TG_TABLE_NAME='strategy_trial' THEN
   IF EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=NEW.variant_id) THEN RETURN NEW; END IF;
   IF EXISTS(SELECT FROM research_batch_selection WHERE batch_id=NEW.batch_id AND period='calibration') OR
     (EXISTS(SELECT FROM research_batch_selection WHERE batch_id=NEW.batch_id AND period='development') AND
      NOT EXISTS(SELECT FROM validation_commitment WHERE batch_id=NEW.batch_id)) THEN
     RAISE EXCEPTION 'Original selection population is frozen; no hidden extra trials'; END IF;
 ELSIF TG_TABLE_NAME='research_run_job' THEN
   IF NEW.period IN ('development','calibration') AND EXISTS(SELECT FROM research_batch_selection WHERE batch_id=NEW.batch_id AND period=NEW.period) THEN
     RAISE EXCEPTION 'Selected study period cannot start another search job'; END IF;
 ELSE
   phase=CASE WHEN TG_TABLE_NAME='validation_commitment' THEN 'development' ELSE 'calibration' END;
   SELECT * INTO receipt FROM research_batch_selection WHERE batch_id=NEW.batch_id AND period=phase;
   IF FOUND AND (receipt.winner_variant_id IS DISTINCT FROM NEW.variant_id OR receipt.winner_run_id IS DISTINCT FROM NEW.source_run_id) THEN
     RAISE EXCEPTION 'Future freeze must use the exact selected batch winner'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER selected_trial_population BEFORE INSERT ON strategy_trial FOR EACH ROW EXECUTE FUNCTION guard_frozen_batch_selection();
CREATE TRIGGER selected_job_population BEFORE INSERT OR UPDATE ON research_run_job FOR EACH ROW EXECUTE FUNCTION guard_frozen_batch_selection();
CREATE TRIGGER selected_run_outcome BEFORE UPDATE ON research_run FOR EACH ROW EXECUTE FUNCTION guard_frozen_batch_selection();
CREATE TRIGGER aa_selected_validation_winner BEFORE INSERT ON validation_commitment FOR EACH ROW EXECUTE FUNCTION guard_frozen_batch_selection();
CREATE TRIGGER aa_selected_finalist_winner BEFORE INSERT ON finalist_commitment FOR EACH ROW EXECUTE FUNCTION guard_frozen_batch_selection();

CREATE FUNCTION guard_qualification_batch_selection() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE phase text; receipt research_batch_selection; c record; item jsonb; selected boolean;
BEGIN
 FOREACH phase IN ARRAY ARRAY['development','calibration'] LOOP
   item=NEW.evidence->phase->'selection';
   IF phase='development' THEN SELECT * INTO STRICT c FROM validation_commitment WHERE batch_id=NEW.batch_id;
   ELSE SELECT * INTO STRICT c FROM finalist_commitment WHERE id=NEW.finalist_id;END IF;
   SELECT * INTO receipt FROM research_batch_selection WHERE batch_id=NEW.batch_id AND period=phase;
   selected=FOUND AND receipt.created_at<=c.committed_at AND receipt.winner_variant_id=c.variant_id AND receipt.winner_run_id=c.source_run_id;
   IF item IS NOT NULL AND item<>'null'::jsonb THEN
     IF NOT FOUND OR receipt.created_at>c.committed_at OR item IS DISTINCT FROM jsonb_build_object(
       'decision_hash',receipt.decision_hash,'period',phase,'winner_variant_id',receipt.winner_variant_id::text,
       'winner_run_id',receipt.winner_run_id::text,'selected',coalesce(selected,false)) THEN
       RAISE EXCEPTION 'Qualification selection differs from its original pre-freeze batch receipt';END IF;
   END IF;
   IF NEW.report->'qualification_eligible'='true'::jsonb AND (selected IS NOT TRUE OR item IS NULL OR item='null'::jsonb) THEN
     RAISE EXCEPTION 'Positive qualification requires both original pre-freeze batch winners';
   END IF;
 END LOOP;
 RETURN NEW;
END $$;
CREATE TRIGGER qualification_batch_selection BEFORE INSERT ON strategy_qualification FOR EACH ROW EXECUTE FUNCTION guard_qualification_batch_selection();
REVOKE ALL ON FUNCTION guard_research_batch_selection(),guard_frozen_batch_selection() FROM PUBLIC;
REVOKE ALL ON FUNCTION guard_qualification_batch_selection() FROM PUBLIC;
