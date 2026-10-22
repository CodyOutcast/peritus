-- An explicit v2 study adds two counted neighboring candidate configurations.
-- V1 identities and completed records remain unchanged. No qualification grant.
ALTER TABLE research_run_reference DROP CONSTRAINT research_run_reference_role_check;
ALTER TABLE research_run_reference ADD CONSTRAINT research_run_reference_role_check
    CHECK(role IN ('simple_momentum','uniform_top_n','shorter_lookback','longer_lookback'));

CREATE FUNCTION study_reference_matches(primary_config jsonb, reference_config jsonb, reference_role text)
RETURNS boolean LANGUAGE sql IMMUTABLE AS $$
    SELECT coalesce(primary_config->>'kind'='replay_study'
        AND primary_config->>'selection_role'='candidate'
        AND reference_config->>'selection_role'=reference_role
        AND CASE
            WHEN primary_config->>'study_version' IN ('matched_replay_stress_v1','matched_replay_stability_v2')
                AND reference_role IN ('simple_momentum','uniform_top_n') THEN
                (primary_config-'selection_role')=(reference_config-'selection_role')
            WHEN primary_config->>'study_version'='matched_replay_stability_v2'
                AND reference_role IN ('shorter_lookback','longer_lookback') THEN
                (primary_config-ARRAY['selection_role','lookback_minutes'])=
                    (reference_config-ARRAY['selection_role','lookback_minutes'])
                AND (reference_config->>'lookback_minutes')::int=(primary_config->>'lookback_minutes')::int+
                    CASE WHEN reference_role='shorter_lookback' THEN -5 ELSE 5 END
                AND (reference_config->>'lookback_minutes')::int BETWEEN 1 AND 240
                AND (primary_config->>'warmup_minutes')::int >= (primary_config->>'lookback_minutes')::int+5
            ELSE false END,false)
$$;

CREATE OR REPLACE FUNCTION guard_study_reference() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE selected_run research_run; primary_variant strategy_variant; reference_variant strategy_variant;
BEGIN
    SELECT * INTO STRICT selected_run FROM research_run WHERE id=NEW.run_id FOR UPDATE;
    IF selected_run.kind<>'replay_study' OR selected_run.state<>'running' THEN
        RAISE EXCEPTION 'Study references must precede computation completion';
    END IF;
    SELECT * INTO STRICT primary_variant FROM strategy_variant WHERE id=selected_run.variant_id;
    SELECT * INTO STRICT reference_variant FROM strategy_variant WHERE id=NEW.variant_id;
    IF primary_variant.idea_id<>reference_variant.idea_id
        OR NOT study_reference_matches(primary_variant.config,reference_variant.config,NEW.role)
        OR NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=selected_run.batch_id AND variant_id=NEW.variant_id) THEN
        RAISE EXCEPTION 'Study reference configuration or trial does not match';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION guard_study_completion() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE required_roles text[];
BEGIN
    IF NEW.kind<>'replay_study' OR NEW.state<>'completed' THEN RETURN NEW; END IF;
    CASE NEW.config->>'study_version'
        WHEN 'matched_replay_stress_v1' THEN required_roles=ARRAY['simple_momentum','uniform_top_n'];
        WHEN 'matched_replay_stability_v2' THEN required_roles=ARRAY['longer_lookback','shorter_lookback','simple_momentum','uniform_top_n'];
        ELSE RAISE EXCEPTION 'Unreviewed completed study protocol';
    END CASE;
    IF (SELECT array_agg(role ORDER BY role) FROM research_run_reference WHERE run_id=NEW.id)
        IS DISTINCT FROM required_roles THEN
        RAISE EXCEPTION 'A completed study requires all registered references';
    END IF;
    IF NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=NEW.variant_id)
        OR EXISTS(SELECT FROM research_run_reference ref
            JOIN strategy_variant v ON v.id=ref.variant_id
            JOIN strategy_variant primary_v ON primary_v.id=NEW.variant_id
            WHERE ref.run_id=NEW.id AND (v.idea_id<>primary_v.idea_id
                OR NOT study_reference_matches(NEW.config,v.config,ref.role)
                OR NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=v.id))) THEN
        RAISE EXCEPTION 'Completed study configuration or trials do not match references';
    END IF;
    RETURN NEW;
END $$;
