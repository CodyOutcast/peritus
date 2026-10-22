-- Private assignments/attempts and prospective seven-day validation. Results
-- remain simulated evidence; no qualification or financial authority is added.
CREATE TABLE validation_commitment (LIKE finalist_commitment INCLUDING ALL);
ALTER TABLE validation_commitment ADD FOREIGN KEY(batch_id) REFERENCES research_batch(id),
    ADD FOREIGN KEY(variant_id) REFERENCES strategy_variant(id),
    ADD FOREIGN KEY(source_run_id) REFERENCES research_run(id);
CREATE TRIGGER validation_commitment_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON validation_commitment
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE OR REPLACE FUNCTION guard_finalist_commitment() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE batch research_batch; variant strategy_variant; expected_begin timestamptz; expected_end timestamptz;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'Disclosure guards require read committed isolation';
    END IF;
    PERFORM pg_advisory_xact_lock(71933509);
    SELECT * INTO STRICT batch FROM research_batch WHERE id=NEW.batch_id;
    SELECT * INTO STRICT variant FROM strategy_variant WHERE id=NEW.variant_id;
    IF variant.idea_id<>batch.idea_id OR variant.legacy OR variant.config_hash<>NEW.config_hash
        OR batch.policy_hash<>NEW.policy_hash
        OR coalesce(variant.config->>'kind','') NOT IN ('portfolio_replay','replay_study')
        OR (variant.config->>'kind'='replay_study' AND
            coalesce(variant.config->>'selection_role','') NOT IN ('candidate','shorter_lookback','longer_lookback'))
        OR NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=NEW.variant_id)
        OR NOT EXISTS(SELECT FROM research_run run WHERE run.id=NEW.source_run_id
            AND run.batch_id=NEW.batch_id AND run.state='completed' AND run.source_hash=NEW.source_hash
            AND (run.variant_id=NEW.variant_id OR EXISTS(SELECT FROM research_run_reference ref
                WHERE ref.run_id=run.id AND ref.variant_id=NEW.variant_id)))
        OR (SELECT count(*) FROM research_artifact WHERE run_id=NEW.source_run_id)<>7
        OR NOT EXISTS(SELECT FROM research_artifact WHERE run_id=NEW.source_run_id AND name='source.tar.gz'
            AND sha256=NEW.source_hash AND relative_path=NEW.relative_path) THEN
        RAISE EXCEPTION 'Finalist requires a counted, computed candidate in the same batch';
    END IF;
    IF TG_TABLE_NAME='validation_commitment' THEN
        expected_begin=batch.development_end; expected_end=batch.validation_end;
    ELSE
        expected_begin=batch.validation_end; expected_end=batch.holdout_end;
    END IF;
    IF NEW.begins_at<>expected_begin OR NEW.ends_at<>expected_end
        OR clock_timestamp()>=NEW.begins_at THEN
        RAISE EXCEPTION 'Finalist must commit before its exact future holdout window (validation uses its own seven-day window)';
    END IF;
    IF EXISTS(SELECT FROM research_disclosure WHERE begins_at<NEW.ends_at AND ends_at>NEW.begins_at) THEN
        RAISE EXCEPTION 'Previously disclosed or consumed dates cannot become untouched evidence';
    END IF;
    NEW.committed_at=clock_timestamp();
    IF NEW.committed_at>=NEW.begins_at THEN
        RAISE EXCEPTION 'Finalist must commit before its exact future holdout window (validation uses its own seven-day window)';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER validation_commitment_guard BEFORE INSERT ON validation_commitment
    FOR EACH ROW EXECUTE FUNCTION guard_finalist_commitment();

ALTER TABLE research_disclosure DROP CONSTRAINT research_disclosure_kind_check;
ALTER TABLE research_disclosure DROP CONSTRAINT research_disclosure_check1;
ALTER TABLE research_disclosure ADD COLUMN validation_id uuid UNIQUE REFERENCES validation_commitment(id);
ALTER TABLE research_disclosure ADD CONSTRAINT disclosure_kind CHECK(kind IN (
    'development_catalog','abandoned_finalist','abandoned_validation','released_evaluation'));
ALTER TABLE research_disclosure ADD CONSTRAINT disclosure_target CHECK(
    (kind='development_catalog' AND commitment_id IS NULL AND validation_id IS NULL) OR
    (kind='abandoned_finalist' AND commitment_id IS NOT NULL AND validation_id IS NULL) OR
    (kind='abandoned_validation' AND commitment_id IS NULL AND validation_id IS NOT NULL) OR
    (kind='released_evaluation' AND num_nonnulls(commitment_id,validation_id)=1));

CREATE TABLE evaluation_run (
    id uuid PRIMARY KEY,
    finalist_id uuid UNIQUE REFERENCES finalist_commitment(id),
    validation_id uuid UNIQUE REFERENCES validation_commitment(id),
    spec jsonb NOT NULL, spec_hash text NOT NULL CHECK(length(spec_hash)=64),
    source_hash text NOT NULL CHECK(length(source_hash)=64),
    catalog_sha256 text NOT NULL CHECK(length(catalog_sha256)=64),
    catalog_byte_size bigint NOT NULL CHECK(catalog_byte_size>=0),
    catalog jsonb NOT NULL CHECK(jsonb_typeof(catalog)='object' AND octet_length(catalog::text)<=67108864),
    relative_path text NOT NULL UNIQUE CHECK(relative_path='evaluation/runs/'||id::text),
    dataset_hash text CHECK(length(dataset_hash)=64), inputs jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK(num_nonnulls(finalist_id,validation_id)=1),
    CHECK((dataset_hash IS NULL)=(inputs IS NULL))
);
CREATE TABLE evaluation_attempt (
    id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES evaluation_run(id),
    ordinal integer NOT NULL CHECK(ordinal>0),
    state text NOT NULL CHECK(state IN ('running','technical_failure','completed')),
    error_type text CHECK(error_type~'^[A-Za-z][A-Za-z0-9_]{0,119}$'),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(), finished_at timestamptz,
    result jsonb, outputs jsonb,
    UNIQUE(run_id,ordinal)
);
CREATE UNIQUE INDEX evaluation_once ON evaluation_attempt(run_id) WHERE state='completed';
CREATE TABLE evaluation_release (
    run_id uuid PRIMARY KEY REFERENCES evaluation_run(id),
    attempt_id uuid NOT NULL UNIQUE REFERENCES evaluation_attempt(id),
    batch_id uuid NOT NULL REFERENCES research_batch(id),
    variant_id uuid NOT NULL REFERENCES strategy_variant(id),
    stage text NOT NULL CHECK(stage IN ('validation','holdout')),
    source_hash text NOT NULL CHECK(length(source_hash)=64),
    config_hash text NOT NULL CHECK(length(config_hash)=64),
    outcome text NOT NULL CHECK(outcome IN ('insufficient_evidence','exploratory_only')),
    summary jsonb NOT NULL,
    published_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE evaluation_artifact (LIKE research_artifact INCLUDING ALL);
ALTER TABLE evaluation_artifact ADD FOREIGN KEY(run_id) REFERENCES evaluation_run(id);
ALTER TABLE evaluation_artifact DROP CONSTRAINT research_artifact_name_check;
ALTER TABLE evaluation_artifact ADD CONSTRAINT evaluation_artifact_name_check CHECK(name IN (
    'catalog.json','manifest.json','spec.json','source.tar.gz','rounds.jsonl.gz',
    'acceptance.json','report.json','decisions.jsonl.gz'));
CREATE TRIGGER evaluation_artifact_identity BEFORE UPDATE ON evaluation_artifact
    FOR EACH ROW EXECUTE FUNCTION guard_artifact_identity();
CREATE TRIGGER evaluation_artifact_permanent BEFORE DELETE OR TRUNCATE ON evaluation_artifact
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER evaluation_run_permanent BEFORE DELETE OR TRUNCATE ON evaluation_run
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER evaluation_attempt_permanent BEFORE DELETE OR TRUNCATE ON evaluation_attempt
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER evaluation_release_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON evaluation_release
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION evaluation_files_valid(files jsonb,names text[]) RETURNS boolean LANGUAGE sql IMMUTABLE AS $$
    SELECT coalesce(jsonb_typeof(files)='object' AND (SELECT array_agg(key ORDER BY key) FROM jsonb_object_keys(files) key)=names
        AND NOT EXISTS(SELECT FROM jsonb_each(files) entry WHERE
            coalesce(entry.value->>'sha256','')!~'^[0-9a-f]{64}$'
            OR jsonb_typeof(entry.value->'byte_size') IS DISTINCT FROM 'number'
            OR (entry.value->>'byte_size')::numeric<0
            OR trunc((entry.value->>'byte_size')::numeric)<>(entry.value->>'byte_size')::numeric),false)
$$;

CREATE FUNCTION guard_evaluation_run() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE c record; original research_run; stage text;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Evaluation guards require read committed isolation'; END IF;
    PERFORM pg_advisory_xact_lock(71933509);
    IF TG_OP='UPDATE' THEN
        IF OLD.dataset_hash IS NOT NULL OR NEW.dataset_hash IS NULL OR
            (to_jsonb(NEW)-ARRAY['dataset_hash','inputs']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['dataset_hash','inputs']) OR
            NOT evaluation_files_valid(NEW.inputs,ARRAY['catalog.json','manifest.json','rounds.jsonl.gz','source.tar.gz','spec.json'])
            OR NEW.inputs->'catalog.json'->>'sha256' IS DISTINCT FROM OLD.catalog_sha256
            OR NEW.inputs->'source.tar.gz'->>'sha256' IS DISTINCT FROM OLD.source_hash THEN
            RAISE EXCEPTION 'Evaluation assignment is immutable after its first freeze';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.finalist_id IS NOT NULL THEN
        SELECT * INTO STRICT c FROM finalist_commitment WHERE id=NEW.finalist_id; stage='holdout';
    ELSE
        SELECT * INTO STRICT c FROM validation_commitment WHERE id=NEW.validation_id; stage='validation';
    END IF;
    SELECT * INTO STRICT original FROM research_run WHERE id=c.source_run_id;
    IF NEW.dataset_hash IS NOT NULL OR NEW.inputs IS NOT NULL OR clock_timestamp()<c.ends_at-interval '1 minute'
        OR NEW.source_hash<>c.source_hash OR NEW.spec->>'source_hash' IS DISTINCT FROM c.source_hash
        OR NEW.spec->>'commitment_id' IS DISTINCT FROM c.id::text OR NEW.spec->>'batch_id' IS DISTINCT FROM c.batch_id::text
        OR NEW.spec->>'source_run_id' IS DISTINCT FROM c.source_run_id::text OR NEW.spec->>'stage' IS DISTINCT FROM stage
        OR NEW.spec->'source_spec' IS DISTINCT FROM original.config
        OR NEW.spec->'policy' IS DISTINCT FROM (SELECT policy FROM research_batch WHERE id=c.batch_id)
        OR NEW.spec->>'batch_start' IS DISTINCT FROM (SELECT (starts_at AT TIME ZONE 'UTC')::date::text FROM research_batch WHERE id=c.batch_id)
        OR NEW.spec->>'candidate_role' IS DISTINCT FROM coalesce((SELECT config->>'selection_role' FROM strategy_variant WHERE id=c.variant_id),'candidate')
        OR EXISTS(SELECT FROM research_disclosure WHERE commitment_id=c.id OR validation_id=c.id) THEN
        RAISE EXCEPTION 'Evaluation requires the exact closed, unconsumed commitment';
    END IF;
    NEW.created_at=clock_timestamp(); RETURN NEW;
END $$;
CREATE TRIGGER evaluation_run_guard BEFORE INSERT OR UPDATE ON evaluation_run
    FOR EACH ROW EXECUTE FUNCTION guard_evaluation_run();

CREATE FUNCTION guard_evaluation_attempt() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE selected evaluation_run;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Evaluation guards require read committed isolation'; END IF;
    PERFORM pg_advisory_xact_lock(71933509);
    SELECT * INTO STRICT selected FROM evaluation_run WHERE id=NEW.run_id FOR UPDATE;
    IF TG_OP='INSERT' THEN
        IF NEW.ordinal<>(SELECT coalesce(max(ordinal),0)+1 FROM evaluation_attempt WHERE run_id=NEW.run_id)
            OR NEW.state<>'running' OR NEW.error_type IS NOT NULL OR NEW.result IS NOT NULL OR NEW.outputs IS NOT NULL
            OR NEW.finished_at IS NOT NULL OR EXISTS(SELECT FROM evaluation_attempt WHERE run_id=NEW.run_id AND state IN ('running','completed'))
            OR EXISTS(SELECT FROM evaluation_release WHERE run_id=NEW.run_id)
            OR EXISTS(SELECT FROM research_disclosure WHERE commitment_id=selected.finalist_id OR validation_id=selected.validation_id) THEN
            RAISE EXCEPTION 'An evaluation may retry only a recorded technical failure';
        END IF;
        NEW.started_at=clock_timestamp(); RETURN NEW;
    END IF;
    IF OLD.state<>'running' OR NEW.state NOT IN ('technical_failure','completed')
        OR (to_jsonb(NEW)-ARRAY['state','error_type','finished_at','result','outputs']) IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['state','error_type','finished_at','result','outputs']) THEN
        RAISE EXCEPTION 'Terminal evaluation attempts are immutable';
    END IF;
    IF NEW.state='completed' AND (selected.dataset_hash IS NULL OR NEW.error_type IS NOT NULL
        OR NEW.result->>'config_hash' IS DISTINCT FROM selected.spec_hash
        OR NEW.result->>'dataset_hash' IS DISTINCT FROM selected.dataset_hash
        OR NEW.result->>'source_hash' IS DISTINCT FROM selected.source_hash
        OR NEW.result->'spec' IS DISTINCT FROM selected.spec
        OR coalesce(NEW.result->>'outcome','') NOT IN ('insufficient_evidence','exploratory_only')
        OR NEW.result->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
        OR NEW.result->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
        OR NEW.result->'execution_pnl' IS DISTINCT FROM 'null'::jsonb
        OR NOT evaluation_files_valid(NEW.outputs,ARRAY['acceptance.json','decisions.jsonl.gz','report.json'])) THEN
        RAISE EXCEPTION 'Completed evaluation identity or artifacts rejected';
    END IF;
    IF NEW.state='technical_failure' AND (NEW.error_type IS NULL OR NEW.result IS NOT NULL OR NEW.outputs IS NOT NULL) THEN
        RAISE EXCEPTION 'Technical failure cannot publish a result';
    END IF;
    NEW.finished_at=clock_timestamp(); RETURN NEW;
END $$;
CREATE TRIGGER evaluation_attempt_guard BEFORE INSERT OR UPDATE ON evaluation_attempt
    FOR EACH ROW EXECUTE FUNCTION guard_evaluation_attempt();

CREATE OR REPLACE FUNCTION guard_research_disclosure() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE c record; owner_name name;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Disclosure guards require read committed isolation'; END IF;
    PERFORM pg_advisory_xact_lock(71933509);
    IF NEW.kind='development_catalog' THEN
        IF EXISTS(SELECT FROM finalist_commitment reserved WHERE reserved.begins_at<NEW.ends_at AND reserved.ends_at>NEW.begins_at
                AND NOT EXISTS(SELECT FROM research_disclosure d WHERE d.commitment_id=reserved.id))
            OR EXISTS(SELECT FROM validation_commitment reserved WHERE reserved.begins_at<NEW.ends_at AND reserved.ends_at>NEW.begins_at
                AND NOT EXISTS(SELECT FROM research_disclosure d WHERE d.validation_id=reserved.id)) THEN
            RAISE EXCEPTION 'Research window overlaps a reserved finalist holdout or validation';
        END IF;
    ELSE
        SELECT pg_get_userbyid(relowner) INTO STRICT owner_name FROM pg_class WHERE oid='research_disclosure'::regclass;
        IF current_user<>'peritus_evaluator' AND current_user<>owner_name THEN
            RAISE EXCEPTION 'Only the evaluator or owner may abandon a finalist or release evaluation';
        END IF;
        IF NEW.validation_id IS NOT NULL THEN SELECT * INTO STRICT c FROM validation_commitment WHERE id=NEW.validation_id;
        ELSE SELECT * INTO STRICT c FROM finalist_commitment WHERE id=NEW.commitment_id; END IF;
        IF NEW.begins_at<>c.begins_at OR NEW.ends_at<>c.ends_at THEN
            RAISE EXCEPTION 'Abandonment or release must consume the entire committed window';
        END IF;
        IF NEW.kind='released_evaluation' AND NOT EXISTS(SELECT FROM evaluation_release p JOIN evaluation_run r ON r.id=p.run_id
            WHERE r.finalist_id=NEW.commitment_id OR r.validation_id=NEW.validation_id) THEN
            RAISE EXCEPTION 'Release disclosure requires a completed publication';
        END IF;
    END IF;
    NEW.disclosed_at=clock_timestamp(); RETURN NEW;
END $$;

CREATE FUNCTION guard_evaluation_release() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r evaluation_run; a evaluation_attempt; c record; warmup timestamptz;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Evaluation guards require read committed isolation'; END IF;
    PERFORM pg_advisory_xact_lock(71933509);
    SELECT * INTO STRICT r FROM evaluation_run WHERE id=NEW.run_id;
    SELECT * INTO STRICT a FROM evaluation_attempt WHERE id=NEW.attempt_id;
    IF r.finalist_id IS NOT NULL THEN SELECT * INTO STRICT c FROM finalist_commitment WHERE id=r.finalist_id;
    ELSE SELECT * INTO STRICT c FROM validation_commitment WHERE id=r.validation_id; END IF;
    warmup=c.begins_at-((r.spec->'source_spec'->>'warmup_minutes')::int+5)*interval '1 minute';
    IF a.run_id<>r.id OR a.state<>'completed' OR NEW.batch_id<>c.batch_id OR NEW.variant_id<>c.variant_id
        OR NEW.stage IS DISTINCT FROM r.spec->>'stage' OR NEW.source_hash<>r.source_hash
        OR NEW.config_hash<>c.config_hash OR NEW.outcome IS DISTINCT FROM a.result->>'outcome'
        OR NEW.summary IS DISTINCT FROM a.result->'summary'
        OR clock_timestamp()<c.ends_at-interval '1 minute'
        OR (clock_timestamp()<c.ends_at AND (a.result->'summary'->'coverage'->>'last_due_at')::timestamptz IS DISTINCT FROM c.ends_at-interval '1 minute')
        OR EXISTS(SELECT FROM research_disclosure WHERE commitment_id=r.finalist_id OR validation_id=r.validation_id)
        OR EXISTS(SELECT FROM (SELECT id,begins_at,ends_at FROM finalist_commitment UNION ALL
            SELECT id,begins_at,ends_at FROM validation_commitment) peer
            WHERE peer.id<>c.id AND peer.begins_at<c.ends_at AND peer.ends_at>warmup AND peer.ends_at>clock_timestamp()
                AND NOT EXISTS(SELECT FROM research_disclosure consumed WHERE consumed.commitment_id=peer.id OR consumed.validation_id=peer.id)) THEN
        RAISE EXCEPTION 'Evaluation release identity, consumption or overlapping reservation rejected';
    END IF;
    NEW.published_at=clock_timestamp(); RETURN NEW;
END $$;
CREATE TRIGGER evaluation_release_guard BEFORE INSERT ON evaluation_release
    FOR EACH ROW EXECUTE FUNCTION guard_evaluation_release();
CREATE FUNCTION consume_evaluation_release() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r evaluation_run; c record;
BEGIN
    SELECT * INTO STRICT r FROM evaluation_run WHERE id=NEW.run_id;
    IF r.finalist_id IS NOT NULL THEN SELECT * INTO STRICT c FROM finalist_commitment WHERE id=r.finalist_id;
    ELSE SELECT * INTO STRICT c FROM validation_commitment WHERE id=r.validation_id; END IF;
    INSERT INTO research_disclosure(id,begins_at,ends_at,kind,commitment_id,validation_id)
        VALUES(NEW.run_id,c.begins_at,c.ends_at,'released_evaluation',r.finalist_id,r.validation_id);
    RETURN NEW;
END $$;
CREATE TRIGGER evaluation_release_consumed AFTER INSERT ON evaluation_release
    FOR EACH ROW EXECUTE FUNCTION consume_evaluation_release();

CREATE FUNCTION guard_evaluation_artifact() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r evaluation_run; a evaluation_attempt; expected jsonb;
BEGIN
    SELECT * INTO STRICT r FROM evaluation_run WHERE id=NEW.run_id;
    SELECT attempt.* INTO STRICT a FROM evaluation_attempt attempt JOIN evaluation_release p ON p.attempt_id=attempt.id
        WHERE p.run_id=NEW.run_id;
    expected=(r.inputs||a.outputs)->NEW.name;
    IF expected IS NULL OR NEW.relative_path<>'research/evaluations/'||NEW.run_id::text||'/'||NEW.name
        OR NEW.sha256 IS DISTINCT FROM expected->>'sha256'
        OR NEW.byte_size IS DISTINCT FROM (expected->>'byte_size')::bigint THEN
        RAISE EXCEPTION 'Published evaluation artifact identity rejected';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER evaluation_artifact_guard BEFORE INSERT ON evaluation_artifact
    FOR EACH ROW EXECUTE FUNCTION guard_evaluation_artifact();
