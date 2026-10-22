-- Mutable cache-presence metadata is separate from immutable result identity.
ALTER TABLE evaluation_artifact ADD COLUMN private_pruned_at timestamptz;
CREATE FUNCTION guard_evaluation_artifact_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (to_jsonb(NEW)-ARRAY['remote_key','verified_remote_at','upload_attempts','local_pruned_at','private_pruned_at']) IS DISTINCT FROM
       (to_jsonb(OLD)-ARRAY['remote_key','verified_remote_at','upload_attempts','local_pruned_at','private_pruned_at']) THEN
        RAISE EXCEPTION 'Evaluation artifact identity is immutable';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER evaluation_artifact_identity ON evaluation_artifact;
CREATE TRIGGER evaluation_artifact_identity BEFORE UPDATE ON evaluation_artifact
    FOR EACH ROW EXECUTE FUNCTION guard_evaluation_artifact_identity();
