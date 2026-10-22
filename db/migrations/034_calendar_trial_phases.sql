-- Retain the same ten counted configurations. Calibration can add remaining
-- trials only after the actual validation pass; freezing cannot reset a budget.
CREATE FUNCTION guard_prospective_trial_phase() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE batch research_batch; validation validation_commitment;
BEGIN
  PERFORM pg_advisory_xact_lock(71933508);
  SELECT * INTO STRICT batch FROM research_batch WHERE id=NEW.batch_id;
  IF batch.calendar_version='fixed_v1' OR EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=NEW.variant_id) THEN
    RETURN NEW;
  END IF;
  IF EXISTS(SELECT FROM finalist_commitment WHERE batch_id=NEW.batch_id) THEN
    RAISE EXCEPTION 'Finalist is frozen; no further batch configurations';
  END IF;
  SELECT * INTO validation FROM validation_commitment WHERE batch_id=NEW.batch_id;
  IF FOUND THEN PERFORM research_evidence_windows(NEW.batch_id,'calibration'); END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER strategy_trial_phase BEFORE INSERT ON strategy_trial FOR EACH ROW EXECUTE FUNCTION guard_prospective_trial_phase();
REVOKE ALL ON FUNCTION guard_prospective_trial_phase() FROM PUBLIC;
