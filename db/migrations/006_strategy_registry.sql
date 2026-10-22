-- Permanent research memory is separate from disposable operational activity.
CREATE TABLE alpha_idea (
    id uuid PRIMARY KEY,
    dedup_hash text NOT NULL UNIQUE CHECK(length(dedup_hash)=64),
    mechanism_key text NOT NULL,
    title text NOT NULL,
    feature_family text NOT NULL,
    universe text NOT NULL,
    mechanism text NOT NULL,
    falsifier text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX alpha_idea_family ON alpha_idea(feature_family,universe);
CREATE TABLE strategy_variant (
    id uuid PRIMARY KEY,
    idea_id uuid NOT NULL REFERENCES alpha_idea(id),
    config_hash text NOT NULL CHECK(length(config_hash)=64),
    config jsonb NOT NULL,
    legacy boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(idea_id,config_hash),
    CHECK(legacy OR coalesce((config->>'direction'='long_only' AND (config->>'top_n')::int BETWEEN 1 AND 5
        AND (config->>'horizon_minutes')::int BETWEEN 5 AND 60),false))
);
CREATE TABLE research_batch (
    id uuid PRIMARY KEY,
    idea_id uuid NOT NULL REFERENCES alpha_idea(id),
    starts_at timestamptz NOT NULL,
    development_end timestamptz NOT NULL,
    validation_end timestamptz NOT NULL,
    holdout_end timestamptz NOT NULL,
    policy_hash text NOT NULL CHECK(length(policy_hash)=64),
    policy jsonb NOT NULL,
    scope text NOT NULL DEFAULT 'plan_only' CHECK(scope='plan_only'),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(idea_id,starts_at),
    CHECK(development_end=starts_at+interval '14 days'
        AND validation_end=development_end+interval '7 days'
        AND holdout_end=validation_end+interval '3 days'),
    CHECK(starts_at=date_trunc('day',starts_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
);
CREATE TABLE strategy_trial (
    batch_id uuid NOT NULL REFERENCES research_batch(id),
    variant_id uuid NOT NULL REFERENCES strategy_variant(id),
    reserved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(batch_id,variant_id)
);
ALTER TABLE research_run ADD COLUMN variant_id uuid REFERENCES strategy_variant(id);
ALTER TABLE research_run ADD COLUMN batch_id uuid REFERENCES research_batch(id);
CREATE INDEX research_run_variant ON research_run(variant_id,created_at DESC);
CREATE TABLE strategy_review (
    week_start date PRIMARY KEY,
    policy_hash text NOT NULL CHECK(length(policy_hash)=64),
    summary jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE activity_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    importance text NOT NULL CHECK(importance IN ('activity','routine','error')),
    service text NOT NULL CHECK(length(service)<=80),
    message text NOT NULL CHECK(length(message)<=1000),
    details jsonb NOT NULL DEFAULT '{}' CHECK(octet_length(details::text)<=8192),
    issue_code text REFERENCES issue(code),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX activity_log_expiry ON activity_log(importance,created_at);
ALTER TABLE artifact ADD COLUMN local_pruned_at timestamptz;
ALTER TABLE research_artifact ADD COLUMN local_pruned_at timestamptz;

CREATE FUNCTION permanent_research_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Permanent research records are append-only'; END $$;
CREATE TRIGGER alpha_idea_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON alpha_idea
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER strategy_variant_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON strategy_variant
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER research_batch_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_batch
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER strategy_trial_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON strategy_trial
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER strategy_review_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON strategy_review
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION guard_research_links() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE variant strategy_variant; batch research_batch;
BEGIN
    IF NEW.variant_id IS NOT NULL THEN
        SELECT * INTO STRICT variant FROM strategy_variant WHERE id=NEW.variant_id;
        IF variant.config_hash<>NEW.config_hash OR variant.config IS DISTINCT FROM NEW.config THEN
            RAISE EXCEPTION 'Variant configuration identity mismatch';
        END IF;
    END IF;
    IF NEW.batch_id IS NOT NULL THEN
        SELECT * INTO STRICT batch FROM research_batch WHERE id=NEW.batch_id;
        IF NEW.variant_id IS NULL OR variant.idea_id<>batch.idea_id THEN
            RAISE EXCEPTION 'Batch and variant must belong to the same idea';
        END IF;
    END IF;
    IF TG_OP='UPDATE' AND OLD.state='completed' THEN
        IF (to_jsonb(NEW)-'variant_id'-'batch_id') IS DISTINCT FROM (to_jsonb(OLD)-'variant_id'-'batch_id')
            OR (OLD.variant_id IS NOT NULL AND NEW.variant_id IS DISTINCT FROM OLD.variant_id)
            OR (OLD.batch_id IS NOT NULL AND NEW.batch_id IS DISTINCT FROM OLD.batch_id) THEN
            RAISE EXCEPTION 'Completed evidence is immutable';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER research_run_links BEFORE INSERT OR UPDATE ON research_run
    FOR EACH ROW EXECUTE FUNCTION guard_research_links();
CREATE TRIGGER research_run_permanent BEFORE DELETE OR TRUNCATE ON research_run
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION guard_trial_budget() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE selected research_batch; family uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(71933508);
    SELECT * INTO STRICT selected FROM research_batch WHERE id=NEW.batch_id;
    SELECT idea_id INTO STRICT family FROM strategy_variant WHERE id=NEW.variant_id;
    IF family<>selected.idea_id THEN RAISE EXCEPTION 'Trial family mismatch'; END IF;
    IF NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=NEW.variant_id)
        AND (SELECT count(*) FROM strategy_trial WHERE batch_id=NEW.batch_id)>=least(10,(selected.policy->>'maximum_trials')::int) THEN
        RAISE EXCEPTION 'Research batch trial allowance exhausted';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER strategy_trial_budget BEFORE INSERT ON strategy_trial
    FOR EACH ROW EXECUTE FUNCTION guard_trial_budget();

CREATE FUNCTION guard_batch_calendar() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE latest timestamptz;
BEGIN
    PERFORM pg_advisory_xact_lock(71933508);
    IF EXISTS(SELECT FROM research_batch WHERE idea_id=NEW.idea_id AND starts_at=NEW.starts_at) THEN RETURN NEW; END IF;
    SELECT max(starts_at) INTO latest FROM research_batch WHERE idea_id=NEW.idea_id;
    IF latest IS NOT NULL AND NEW.starts_at<latest+interval '7 days' THEN
        RAISE EXCEPTION 'Batch step cannot reset a search budget';
    END IF;
    IF EXISTS(SELECT FROM research_batch WHERE idea_id=NEW.idea_id AND validation_end<NEW.holdout_end AND holdout_end>NEW.validation_end) THEN
        RAISE EXCEPTION 'Reserved holdout periods cannot overlap';
    END IF;
    IF coalesce((NEW.policy->>'maximum_trials')::int,0) NOT BETWEEN 1 AND 10 THEN
        RAISE EXCEPTION 'Invalid research batch trial allowance';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER research_batch_calendar BEFORE INSERT ON research_batch
    FOR EACH ROW EXECUTE FUNCTION guard_batch_calendar();

CREATE FUNCTION guard_artifact_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (to_jsonb(NEW)-ARRAY['remote_key','verified_remote_at','upload_attempts','local_pruned_at']) IS DISTINCT FROM
       (to_jsonb(OLD)-ARRAY['remote_key','verified_remote_at','upload_attempts','local_pruned_at']) THEN
        RAISE EXCEPTION 'Research artifact identity is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER research_artifact_identity BEFORE UPDATE ON research_artifact
    FOR EACH ROW EXECUTE FUNCTION guard_artifact_identity();
CREATE TRIGGER research_artifact_permanent BEFORE DELETE OR TRUNCATE ON research_artifact
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
