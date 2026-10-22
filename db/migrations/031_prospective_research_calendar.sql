-- Preserve immutable fixed calendars/results. New SOL batches choose actual
-- future validation dates at source freeze, not at first capture/startup.
ALTER TABLE research_batch ADD COLUMN calendar_version text NOT NULL DEFAULT 'fixed_v1'
  CHECK(calendar_version IN ('fixed_v1','prospective_v2'));
ALTER TABLE validation_commitment ADD COLUMN numeric_gate jsonb;
ALTER TABLE finalist_commitment ADD COLUMN numeric_gate jsonb;

CREATE OR REPLACE FUNCTION guard_batch_calendar() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE latest timestamptz;
BEGIN
  PERFORM pg_advisory_xact_lock(71933508);
  IF EXISTS(SELECT FROM research_batch WHERE idea_id=NEW.idea_id AND starts_at=NEW.starts_at) THEN RETURN NEW; END IF;
  SELECT max(starts_at) INTO latest FROM research_batch WHERE idea_id=NEW.idea_id;
  IF latest IS NOT NULL AND NEW.starts_at<latest+interval '7 days' THEN RAISE EXCEPTION 'Batch step cannot reset a search budget'; END IF;
  IF NEW.calendar_version='fixed_v1' AND EXISTS(SELECT FROM research_batch WHERE idea_id=NEW.idea_id
      AND calendar_version='fixed_v1' AND validation_end<NEW.holdout_end AND holdout_end>NEW.validation_end) THEN
    RAISE EXCEPTION 'Reserved holdout periods cannot overlap';
  END IF;
  IF NEW.calendar_version='prospective_v2' AND NEW.policy->>'version' IS DISTINCT FROM 'sol-sqn-v2' THEN
    RAISE EXCEPTION 'Prospective calendar requires the current SOL policy';
  END IF;
  IF coalesce((NEW.policy->>'maximum_trials')::int,0) NOT BETWEEN 1 AND 10 THEN RAISE EXCEPTION 'Invalid research batch trial allowance'; END IF;
  RETURN NEW;
END $$;

CREATE FUNCTION research_evidence_windows(identity uuid,period text) RETURNS jsonb
LANGUAGE plpgsql STABLE SET timezone='UTC' AS $$
DECLARE batch research_batch; validation validation_commitment; actual_end timestamptz;
BEGIN
  SELECT * INTO STRICT batch FROM research_batch WHERE id=identity;
  IF period NOT IN ('development','calibration') THEN RAISE EXCEPTION 'Unknown research evidence period'; END IF;
  IF period='development' THEN
    RETURN jsonb_build_array(jsonb_build_object('begins_at',batch.starts_at,'ends_at',batch.development_end));
  END IF;
  IF batch.calendar_version='fixed_v1' THEN
    RETURN jsonb_build_array(jsonb_build_object('begins_at',batch.starts_at,'ends_at',batch.validation_end));
  END IF;
  SELECT * INTO STRICT validation FROM validation_commitment WHERE batch_id=identity;
  IF NOT EXISTS(SELECT FROM evaluation_release p WHERE p.batch_id=identity AND p.stage='validation'
      AND p.variant_id=validation.variant_id AND p.config_hash=validation.config_hash
      AND p.summary->'numeric_gate'->>'outcome'='passed'
      AND p.summary->'numeric_gate'->>'policy_hash'=batch.policy_hash
      AND p.summary->'numeric_gate'->>'config_hash'=validation.config_hash
      AND (p.summary->'numeric_gate'->>'evidence_begins_at')::timestamptz=validation.begins_at
      AND (p.summary->'numeric_gate'->>'evidence_ends_at')::timestamptz=validation.ends_at
      AND p.summary->'coverage'->'complete'='true'::jsonb) THEN
    RAISE EXCEPTION 'Calibration requires released passing actual validation evidence';
  END IF;
  RETURN jsonb_build_array(jsonb_build_object('begins_at',batch.starts_at,'ends_at',batch.development_end),
    jsonb_build_object('begins_at',validation.begins_at,'ends_at',validation.ends_at));
END $$;
REVOKE ALL ON FUNCTION research_evidence_windows(uuid,text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION guard_finalist_commitment() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE batch research_batch; variant strategy_variant; source research_run;
  expected_begin timestamptz; expected_end timestamptz; validation validation_commitment;
  metrics jsonb; expected_windows jsonb;
BEGIN
  IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Disclosure guards require read committed isolation'; END IF;
  PERFORM pg_advisory_xact_lock(71933509);
  SELECT * INTO STRICT batch FROM research_batch WHERE id=NEW.batch_id;
  SELECT * INTO STRICT variant FROM strategy_variant WHERE id=NEW.variant_id;
  SELECT * INTO STRICT source FROM research_run WHERE id=NEW.source_run_id;
  IF variant.idea_id<>batch.idea_id OR variant.legacy OR variant.config_hash<>NEW.config_hash
      OR batch.policy_hash<>NEW.policy_hash
      OR coalesce(variant.config->>'kind','') NOT IN ('portfolio_replay','replay_study')
      OR (variant.config->>'kind'='replay_study' AND coalesce(variant.config->>'selection_role','') NOT IN ('candidate','shorter_lookback','longer_lookback'))
      OR NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=NEW.variant_id)
      OR source.batch_id IS DISTINCT FROM NEW.batch_id OR source.state<>'completed' OR source.source_hash<>NEW.source_hash
      OR (source.variant_id IS DISTINCT FROM NEW.variant_id AND NOT EXISTS(SELECT FROM research_run_reference ref WHERE ref.run_id=source.id AND ref.variant_id=NEW.variant_id))
      OR (SELECT count(*) FROM research_artifact WHERE run_id=source.id)<>7
      OR NOT EXISTS(SELECT FROM research_artifact WHERE run_id=source.id AND name='source.tar.gz' AND sha256=NEW.source_hash AND relative_path=NEW.relative_path) THEN
    RAISE EXCEPTION 'Finalist requires a counted, computed candidate in the same batch';
  END IF;
  IF batch.calendar_version='prospective_v2' THEN
    IF TG_TABLE_NAME='validation_commitment' THEN
      expected_windows=research_evidence_windows(batch.id,'development');
      IF NEW.begins_at<batch.development_end OR NEW.ends_at<>NEW.begins_at+interval '7 days' THEN
        RAISE EXCEPTION 'Validation needs seven actual future days after development';
      END IF;
    ELSE
      SELECT * INTO STRICT validation FROM validation_commitment WHERE batch_id=batch.id;
      expected_windows=research_evidence_windows(batch.id,'calibration');
      IF clock_timestamp()<validation.ends_at OR NEW.begins_at<validation.ends_at
          OR NEW.ends_at<>NEW.begins_at+interval '3 days' THEN RAISE EXCEPTION 'Shadow must follow actual validation and calibration'; END IF;
    END IF;
    IF NEW.begins_at<>(date_trunc('day',NEW.begins_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
        OR source.summary->'data'->'evidence_windows' IS DISTINCT FROM expected_windows THEN
      RAISE EXCEPTION 'Commitment requires exact observed development/calibration intervals and full UTC days';
    END IF;
    metrics=CASE WHEN source.kind='portfolio_replay' THEN source.summary->'replay'
      ELSE source.summary->'study'->'cases'->'baseline'->'books'->coalesce(variant.config->>'selection_role','candidate')->'summary' END;
    IF NEW.numeric_gate->>'outcome' IS DISTINCT FROM 'passed'
        OR NEW.numeric_gate->'numeric_pass' IS DISTINCT FROM 'true'::jsonb
        OR NEW.numeric_gate->>'stage' IS DISTINCT FROM 'development'
        OR NEW.numeric_gate->>'policy_hash' IS DISTINCT FROM batch.policy_hash
        OR NEW.numeric_gate->>'config_hash' IS DISTINCT FROM NEW.config_hash
        OR NEW.numeric_gate->'sqn' IS DISTINCT FROM metrics->'trade_statistics'->'sqn'
        OR NEW.numeric_gate->'observed_trades' IS DISTINCT FROM metrics->'trade_statistics'->'n'
        OR NEW.numeric_gate->'observed_mints' IS DISTINCT FROM metrics->'trade_statistics'->'mints'
        OR source.summary->'data'->'native_sol_seven_day_gate' IS DISTINCT FROM 'true'::jsonb
        OR (source.summary->'data'->>'missing_rounds')::bigint IS DISTINCT FROM 0
        OR (source.summary->'data'->>'unverified_remote_artifacts')::bigint IS DISTINCT FROM 0 THEN
      RAISE EXCEPTION 'Commitment requires source-bound passing numeric/data evidence';
    END IF;
    expected_begin=NEW.begins_at; expected_end=NEW.ends_at;
  ELSIF TG_TABLE_NAME='validation_commitment' THEN
    expected_begin=batch.development_end; expected_end=batch.validation_end;
  ELSIF batch.policy->>'version'='sol-sqn-v2' AND variant.config->>'cost_model'='native_sol_rank_budget_v2' THEN
    IF clock_timestamp()<batch.validation_end OR NEW.begins_at<batch.validation_end
        OR NEW.begins_at<>(date_trunc('day',NEW.begins_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
        OR NEW.ends_at<>NEW.begins_at+interval '3 days' THEN
      RAISE EXCEPTION 'Combined shadow requires post-validation calibration and three full future UTC days';
    END IF;
    expected_begin=NEW.begins_at; expected_end=NEW.ends_at;
  ELSE expected_begin=batch.validation_end; expected_end=batch.holdout_end;
  END IF;
  IF NEW.begins_at<>expected_begin OR NEW.ends_at<>expected_end OR clock_timestamp()>=NEW.begins_at THEN
    RAISE EXCEPTION 'Finalist must commit before its exact future holdout window (validation uses its own seven-day window)';
  END IF;
  IF EXISTS(SELECT FROM research_disclosure WHERE begins_at<NEW.ends_at AND ends_at>NEW.begins_at) THEN
    RAISE EXCEPTION 'Previously disclosed or consumed dates cannot become untouched evidence';
  END IF;
  NEW.committed_at=clock_timestamp();
  IF NEW.committed_at>=NEW.begins_at THEN RAISE EXCEPTION 'Freeze must precede actual evidence'; END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION guard_research_run_job() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE variant public.strategy_variant; batch public.research_batch; run public.research_run; evidence jsonb; expected_end timestamptz;
BEGIN
    SELECT * INTO STRICT variant FROM public.strategy_variant WHERE id=NEW.variant_id;
    SELECT * INTO STRICT batch FROM public.research_batch WHERE id=NEW.batch_id;
    evidence=research_evidence_windows(batch.id,NEW.period);
    expected_end=(evidence->-1->>'ends_at')::timestamptz;
    IF variant.legacy OR variant.idea_id<>batch.idea_id OR variant.config_hash<>NEW.config_hash
        OR variant.config->>'cost_model' IS DISTINCT FROM 'native_sol_rank_budget_v2'
        OR variant.config->>'account_currency' IS DISTINCT FROM 'SOL'
        OR (variant.config->>'kind'='replay_study' AND variant.config->>'selection_role' IS DISTINCT FROM 'candidate')
        OR NOT EXISTS(SELECT FROM public.strategy_trial WHERE batch_id=batch.id AND variant_id=variant.id)
        OR NEW.begins_at<>batch.starts_at
        OR NEW.ends_at<>expected_end
        OR NEW.ready_at<>NEW.ends_at+interval '2 minutes'
        OR NEW.source_path<>'research/requests/'||NEW.source_hash||'/source.tar.gz' THEN
        RAISE EXCEPTION 'Research job requires one counted SOL configuration and exact anchored source/period';
    END IF;
    IF TG_OP='UPDATE' THEN
        IF (to_jsonb(NEW)-ARRAY['state','attempt','run_id','error_code','finished_at']) IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['state','attempt','run_id','error_code','finished_at'])
            OR OLD.state IN ('completed','cancelled') OR (OLD.run_id IS NOT NULL AND NEW.run_id IS DISTINCT FROM OLD.run_id)
            OR (OLD.run_id IS NULL AND NEW.run_id IS NOT NULL AND NEW.state<>'running')
            OR (NEW.state='running' AND NOT (
                (OLD.state IN ('queued','technical_failure') AND NEW.attempt=OLD.attempt+1 AND NEW.attempt<=2 AND NEW.ready_at<=clock_timestamp())
                OR (OLD.state='running' AND OLD.run_id IS NULL AND NEW.run_id IS NOT NULL AND NEW.attempt=OLD.attempt)))
            OR (NEW.state<>'running' AND NEW.attempt<>OLD.attempt)
            OR (OLD.state='running' AND NEW.state NOT IN ('running','technical_failure','completed','cancelled'))
            OR (OLD.state IN ('queued','technical_failure') AND NEW.state NOT IN ('running','cancelled')) THEN
            RAISE EXCEPTION 'Research job identity, bounded attempts and assigned result are immutable';
        END IF;
    ELSIF NEW.state<>'queued' OR NEW.attempt<>0 OR NEW.run_id IS NOT NULL OR NEW.finished_at IS NOT NULL OR NEW.error_code IS NOT NULL THEN
        RAISE EXCEPTION 'Research job begins queued before execution';
    END IF;
    IF NEW.run_id IS NOT NULL THEN
        SELECT * INTO STRICT run FROM public.research_run WHERE id=NEW.run_id;
        IF run.variant_id IS DISTINCT FROM variant.id OR run.batch_id IS DISTINCT FROM batch.id
            OR run.source_hash<>NEW.source_hash OR run.config_hash<>NEW.config_hash
            OR (NEW.state='completed' AND run.state<>'completed') THEN RAISE EXCEPTION 'Research job cannot change its assigned computation'; END IF;
    END IF;
    NEW.finished_at=CASE WHEN NEW.state IN ('queued','running') THEN NULL ELSE clock_timestamp() END;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION guard_research_job_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE job public.research_run_job; assignment public.research_job_assignment; run public.research_run;
    file_name text; metadata jsonb; expected text[];
BEGIN
    IF TG_TABLE_NAME='research_run_job' THEN
        IF EXISTS(SELECT FROM public.research_job_result WHERE job_id=OLD.id)
            AND (NEW.state NOT IN ('running','completed') OR NEW.attempt<>OLD.attempt) THEN
            RAISE EXCEPTION 'Sealed research output awaits publication without another attempt';
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO STRICT job FROM public.research_run_job WHERE id=NEW.job_id;
    IF job.state<>'running' THEN RAISE EXCEPTION 'Job evidence requires the running original assignment'; END IF;
    IF TG_TABLE_NAME='research_job_assignment' THEN
        IF TG_OP='UPDATE' AND ((to_jsonb(NEW)-ARRAY['dataset_hash','inputs']) IS DISTINCT FROM
            (to_jsonb(OLD)-ARRAY['dataset_hash','inputs']) OR OLD.inputs IS NOT NULL OR NEW.inputs IS NULL) THEN
            RAISE EXCEPTION 'Original job catalog and audited inputs are immutable';
        END IF;
        IF NEW.catalog->>'version' IS DISTINCT FROM (SELECT CASE WHEN calendar_version='prospective_v2' THEN 'queued_development_catalog_v2' ELSE 'queued_development_catalog_v1' END FROM research_batch WHERE id=job.batch_id)
            OR NEW.catalog->>'job_id' IS DISTINCT FROM job.id::text
            OR NEW.catalog->>'source_hash' IS DISTINCT FROM job.source_hash
            OR NEW.catalog->>'config_hash' IS DISTINCT FROM job.config_hash
            OR NEW.catalog->>'period' IS DISTINCT FROM job.period
            OR (NEW.catalog->>'begins_at')::timestamptz IS DISTINCT FROM job.begins_at
            OR (NEW.catalog->>'ends_at')::timestamptz IS DISTINCT FROM job.ends_at
            OR jsonb_typeof(NEW.catalog->'records') IS DISTINCT FROM 'array'
            OR jsonb_typeof(NEW.catalog->'gaps') IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'Job catalog must bind its original source and anchored period';
        END IF;
        IF NEW.catalog->>'version'='queued_development_catalog_v2' AND (
            NEW.catalog->'evidence_windows' IS DISTINCT FROM research_evidence_windows(job.batch_id,job.period)
            OR EXISTS(SELECT FROM jsonb_array_elements(NEW.catalog->'records') r WHERE NOT EXISTS(
                SELECT FROM jsonb_array_elements(NEW.catalog->'evidence_windows') w WHERE
                (r->>'due_at')::timestamptz>=(w->>'begins_at')::timestamptz
                AND (r->>'due_at')::timestamptz<(w->>'ends_at')::timestamptz
                AND (r->>'decided_at')::timestamptz<(w->>'ends_at')::timestamptz))) THEN
          RAISE EXCEPTION 'Calibration catalog cannot contain intervening or uncommitted dates';
        END IF;
        IF NEW.inputs IS NULL THEN RETURN NEW; END IF;
        metadata=NEW.inputs;expected=ARRAY['manifest.json','rounds.jsonl.gz','source.tar.gz','spec.json'];
        IF metadata->'source.tar.gz'->>'sha256' IS DISTINCT FROM job.source_hash THEN
            RAISE EXCEPTION 'Job input source cannot change'; END IF;
    ELSE
        SELECT * INTO STRICT assignment FROM public.research_job_assignment WHERE job_id=NEW.job_id;
        SELECT * INTO STRICT run FROM public.research_run WHERE id=NEW.run_id;
        IF assignment.dataset_hash IS NULL OR NEW.run_id IS DISTINCT FROM job.run_id OR NEW.ordinal<>job.attempt
            OR run.config_hash<>job.config_hash OR run.source_hash<>job.source_hash
            OR run.variant_id IS DISTINCT FROM job.variant_id OR run.batch_id IS DISTINCT FROM job.batch_id
            OR run.dataset_hash<>assignment.dataset_hash
            OR NEW.report->>'source_hash' IS DISTINCT FROM job.source_hash
            OR NEW.report->>'config_hash' IS DISTINCT FROM job.config_hash
            OR NEW.report->>'dataset_hash' IS DISTINCT FROM assignment.dataset_hash
            OR NEW.report->>'kind' IS DISTINCT FROM run.kind
            OR coalesce(NEW.report->>'outcome','') NOT IN ('insufficient_evidence','exploratory_only')
            OR NEW.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'execution_pnl' IS DISTINCT FROM 'null'::jsonb THEN
            RAISE EXCEPTION 'Sealed output requires its exact research-only job/run/inputs';
        END IF;
        metadata=NEW.outputs;expected=ARRAY['acceptance.json','decisions.jsonl.gz','report.json'];
    END IF;
    IF jsonb_typeof(metadata) IS DISTINCT FROM 'object' OR (SELECT array_agg(key ORDER BY key) FROM jsonb_object_keys(metadata) key) IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'Job artifact set is incomplete'; END IF;
    FOR file_name IN SELECT jsonb_object_keys(metadata) LOOP
        IF jsonb_typeof(metadata->file_name) IS DISTINCT FROM 'object'
            OR metadata->file_name->>'sha256' IS NULL OR metadata->file_name->>'sha256'!~'^[0-9a-f]{64}$'
            OR jsonb_typeof(metadata->file_name->'byte_size') IS DISTINCT FROM 'number'
            OR metadata->file_name->>'byte_size'!~'^[0-9]{1,10}$'
            OR (metadata->file_name->>'byte_size')::bigint>(CASE WHEN file_name='rounds.jsonl.gz' THEN 8589934592 ELSE 67108864 END) THEN
            RAISE EXCEPTION 'Job artifact checksum/size rejected'; END IF;
    END LOOP;
    RETURN NEW;
END $$;

CREATE FUNCTION guard_prospective_evaluation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE batch research_batch; c record; validation validation_commitment;
BEGIN
  IF TG_OP<>'INSERT' THEN RETURN NEW; END IF;
  IF NEW.validation_id IS NOT NULL THEN SELECT * INTO STRICT c FROM validation_commitment WHERE id=NEW.validation_id;
  ELSE SELECT * INTO STRICT c FROM finalist_commitment WHERE id=NEW.finalist_id; END IF;
  SELECT * INTO STRICT batch FROM research_batch WHERE id=c.batch_id;
  IF batch.calendar_version='prospective_v2' THEN
    SELECT * INTO STRICT validation FROM validation_commitment WHERE batch_id=batch.id;
    IF NEW.spec->>'version' IS DISTINCT FROM 'chronological_execution_v2'
        OR (NEW.spec->>'validation_begins_at')::timestamptz IS DISTINCT FROM validation.begins_at
        OR (NEW.spec->>'validation_frozen_at')::timestamptz IS DISTINCT FROM validation.committed_at
        OR (NEW.validation_id IS NOT NULL AND (NEW.spec->>'validation_begins_at')::timestamptz<>c.begins_at)
        OR (NEW.finalist_id IS NOT NULL AND ((NEW.spec->>'forward_shadow_start')::timestamptz IS DISTINCT FROM c.begins_at
          OR (NEW.spec->>'finalist_frozen_at')::timestamptz IS DISTINCT FROM c.committed_at)) THEN
      RAISE EXCEPTION 'Evaluation requires the actual prospective calendar and freezes';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER evaluation_actual_calendar BEFORE INSERT ON evaluation_run FOR EACH ROW EXECUTE FUNCTION guard_prospective_evaluation();
REVOKE ALL ON FUNCTION guard_prospective_evaluation() FROM PUBLIC;
