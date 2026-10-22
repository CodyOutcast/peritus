-- Current calendars require complete future UTC periods. Preserve the older
-- minute-snapshot early-close reader for immutable v1 assignments only.
CREATE FUNCTION guard_actual_period_close() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE assignment evaluation_run; c record; batch research_batch;
BEGIN
  IF TG_TABLE_NAME='evaluation_run' THEN assignment=NEW;
  ELSE SELECT * INTO STRICT assignment FROM evaluation_run WHERE id=NEW.run_id; END IF;
  IF assignment.validation_id IS NOT NULL THEN SELECT * INTO STRICT c FROM validation_commitment WHERE id=assignment.validation_id;
  ELSE SELECT * INTO STRICT c FROM finalist_commitment WHERE id=assignment.finalist_id; END IF;
  SELECT * INTO STRICT batch FROM research_batch WHERE id=c.batch_id;
  IF batch.calendar_version='prospective_v2' AND clock_timestamp()<c.ends_at THEN
    RAISE EXCEPTION 'Actual UTC validation/shadow period is not complete';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER evaluation_complete_actual_period BEFORE INSERT ON evaluation_run FOR EACH ROW EXECUTE FUNCTION guard_actual_period_close();
CREATE TRIGGER release_complete_actual_period BEFORE INSERT ON evaluation_release FOR EACH ROW EXECUTE FUNCTION guard_actual_period_close();
REVOKE ALL ON FUNCTION guard_actual_period_close() FROM PUBLIC;

CREATE FUNCTION guard_commitment_observed_coverage() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE batch research_batch; source research_run; assigned jsonb; expected bigint;
BEGIN
  SELECT * INTO STRICT batch FROM research_batch WHERE id=NEW.batch_id;
  IF batch.calendar_version='fixed_v1' THEN RETURN NEW; END IF;
  SELECT * INTO STRICT source FROM research_run WHERE id=NEW.source_run_id;
  assigned=research_evidence_windows(batch.id,CASE WHEN TG_TABLE_NAME='validation_commitment' THEN 'development' ELSE 'calibration' END);
  SELECT sum(extract(epoch FROM ((w->>'ends_at')::timestamptz-(w->>'begins_at')::timestamptz))/60)::bigint INTO expected
    FROM jsonb_array_elements(assigned) w;
  IF (source.summary->'data'->>'expected_rounds')::bigint IS DISTINCT FROM expected
      OR (source.summary->'data'->>'rounds')::bigint IS DISTINCT FROM expected
      OR (source.summary->'data'->>'observed_hours')::numeric IS DISTINCT FROM expected::numeric/60 THEN
    RAISE EXCEPTION 'Freeze requires all actual observed minutes, excluding the gap';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER validation_observed_coverage BEFORE INSERT ON validation_commitment FOR EACH ROW EXECUTE FUNCTION guard_commitment_observed_coverage();
CREATE TRIGGER finalist_observed_coverage BEFORE INSERT ON finalist_commitment FOR EACH ROW EXECUTE FUNCTION guard_commitment_observed_coverage();
REVOKE ALL ON FUNCTION guard_commitment_observed_coverage() FROM PUBLIC;
