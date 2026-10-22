-- Fixed reference configurations are counted trials, with immutable links to
-- their parent study. No new qualification outcome or financial grant.
ALTER TABLE research_run DROP CONSTRAINT research_run_kind_check;
ALTER TABLE research_run ADD CONSTRAINT research_run_kind_check
    CHECK(kind IN ('factor_screen','portfolio_replay','replay_study'));

CREATE TABLE research_run_reference (
    run_id uuid NOT NULL REFERENCES research_run(id),
    role text NOT NULL CHECK(role IN ('simple_momentum','uniform_top_n')),
    variant_id uuid NOT NULL REFERENCES strategy_variant(id),
    PRIMARY KEY(run_id,role),
    UNIQUE(run_id,variant_id)
);
CREATE INDEX research_reference_variant ON research_run_reference(variant_id,run_id);
CREATE TRIGGER research_reference_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_run_reference
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION guard_study_reference() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE selected_run research_run; primary_variant strategy_variant; reference_variant strategy_variant;
BEGIN
    SELECT * INTO STRICT selected_run FROM research_run WHERE id=NEW.run_id FOR UPDATE;
    IF selected_run.kind<>'replay_study' OR selected_run.state<>'running' THEN
        RAISE EXCEPTION 'Study references must precede computation completion';
    END IF;
    SELECT * INTO STRICT primary_variant FROM strategy_variant WHERE id=selected_run.variant_id;
    SELECT * INTO STRICT reference_variant FROM strategy_variant WHERE id=NEW.variant_id;
    IF primary_variant.idea_id<>reference_variant.idea_id
        OR coalesce(primary_variant.config->>'selection_role','')<>'candidate'
        OR coalesce(reference_variant.config->>'selection_role','')<>NEW.role
        OR (primary_variant.config-'selection_role') IS DISTINCT FROM (reference_variant.config-'selection_role')
        OR NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=selected_run.batch_id AND variant_id=NEW.variant_id) THEN
        RAISE EXCEPTION 'Study reference configuration or trial does not match';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER research_reference_identity BEFORE INSERT ON research_run_reference
    FOR EACH ROW EXECUTE FUNCTION guard_study_reference();

CREATE FUNCTION guard_study_completion() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind='replay_study' AND NEW.state='completed'
        AND (SELECT count(*) FROM research_run_reference WHERE run_id=NEW.id)<>2 THEN
        RAISE EXCEPTION 'A completed study requires both registered references';
    END IF;
    IF NEW.kind='replay_study' AND NEW.state='completed' AND (
        NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=NEW.variant_id)
        OR EXISTS(SELECT FROM research_run_reference ref
            JOIN strategy_variant v ON v.id=ref.variant_id
            JOIN strategy_variant primary_v ON primary_v.id=NEW.variant_id
            WHERE ref.run_id=NEW.id AND (v.idea_id<>primary_v.idea_id
                OR coalesce(primary_v.config->>'selection_role','')<>'candidate'
                OR coalesce(v.config->>'selection_role','')<>ref.role
                OR (v.config-'selection_role') IS DISTINCT FROM (NEW.config-'selection_role')
                OR NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=v.id)))) THEN
        RAISE EXCEPTION 'Completed study configuration or trials do not match references';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER research_study_completion BEFORE INSERT OR UPDATE ON research_run
    FOR EACH ROW EXECUTE FUNCTION guard_study_completion();
