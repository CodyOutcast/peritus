-- Prospective commitment and disclosure memory. This does not certify sealed
-- capture, implement the evaluator, or add any qualification outcome.
CREATE TABLE finalist_commitment (
    id uuid PRIMARY KEY,
    batch_id uuid NOT NULL UNIQUE REFERENCES research_batch(id),
    variant_id uuid NOT NULL REFERENCES strategy_variant(id),
    source_run_id uuid NOT NULL REFERENCES research_run(id),
    config_hash text NOT NULL CHECK(length(config_hash)=64),
    source_hash text NOT NULL CHECK(length(source_hash)=64),
    policy_hash text NOT NULL CHECK(length(policy_hash)=64),
    relative_path text NOT NULL UNIQUE,
    begins_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK(ends_at>begins_at),
    committed_at timestamptz NOT NULL DEFAULT clock_timestamp() CHECK(committed_at<begins_at)
);
CREATE TABLE research_disclosure (
    id uuid PRIMARY KEY,
    begins_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK(ends_at>begins_at),
    kind text NOT NULL CHECK(kind IN ('development_catalog','abandoned_finalist')),
    commitment_id uuid UNIQUE REFERENCES finalist_commitment(id),
    disclosed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK((kind='development_catalog' AND commitment_id IS NULL) OR
          (kind='abandoned_finalist' AND commitment_id IS NOT NULL))
);
CREATE INDEX research_disclosure_window ON research_disclosure(begins_at,ends_at);
CREATE TRIGGER finalist_commitment_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON finalist_commitment
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER research_disclosure_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_disclosure
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION guard_finalist_commitment() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE batch research_batch; variant strategy_variant;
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
    IF NEW.begins_at<>batch.validation_end OR NEW.ends_at<>batch.holdout_end
        OR clock_timestamp()>=NEW.begins_at THEN
        RAISE EXCEPTION 'Finalist must commit before its exact future holdout window';
    END IF;
    IF EXISTS(SELECT FROM research_disclosure WHERE begins_at<NEW.ends_at AND ends_at>NEW.begins_at) THEN
        RAISE EXCEPTION 'Previously disclosed or consumed dates cannot become untouched evidence';
    END IF;
    NEW.committed_at=clock_timestamp();
    IF NEW.committed_at>=NEW.begins_at THEN
        RAISE EXCEPTION 'Finalist must commit before its exact future holdout window';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER finalist_commitment_guard BEFORE INSERT ON finalist_commitment
    FOR EACH ROW EXECUTE FUNCTION guard_finalist_commitment();

CREATE FUNCTION guard_research_disclosure() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE commitment finalist_commitment; owner_name name;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'Disclosure guards require read committed isolation';
    END IF;
    PERFORM pg_advisory_xact_lock(71933509);
    IF NEW.kind='development_catalog' THEN
        IF EXISTS(SELECT FROM finalist_commitment c WHERE c.begins_at<NEW.ends_at AND c.ends_at>NEW.begins_at
            AND NOT EXISTS(SELECT FROM research_disclosure d WHERE d.commitment_id=c.id)) THEN
            RAISE EXCEPTION 'Research window overlaps a reserved finalist holdout';
        END IF;
    ELSE
        SELECT pg_get_userbyid(relowner) INTO STRICT owner_name FROM pg_class
            WHERE oid='research_disclosure'::regclass;
        IF current_user<>'peritus_evaluator' AND current_user<>owner_name THEN
            RAISE EXCEPTION 'Only the evaluator or owner may abandon a finalist';
        END IF;
        SELECT * INTO STRICT commitment FROM finalist_commitment WHERE id=NEW.commitment_id;
        IF NEW.begins_at<>commitment.begins_at OR NEW.ends_at<>commitment.ends_at THEN
            RAISE EXCEPTION 'Abandonment must consume the entire committed window';
        END IF;
    END IF;
    NEW.disclosed_at=clock_timestamp();
    RETURN NEW;
END $$;
CREATE TRIGGER research_disclosure_guard BEFORE INSERT ON research_disclosure
    FOR EACH ROW EXECUTE FUNCTION guard_research_disclosure();
