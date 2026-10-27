-- Supplied history is exposed retrospective data, never native readiness.
CREATE TABLE historical_export (
  export_hash text PRIMARY KEY CHECK(export_hash~'^[0-9a-f]{64}$'),
  license_hash text NOT NULL CHECK(license_hash~'^[0-9a-f]{64}$'),
  chain_review_hash text NOT NULL CHECK(chain_review_hash~'^[0-9a-f]{64}$'),
  source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
  dataset_hash text NOT NULL CHECK(dataset_hash~'^[0-9a-f]{64}$'),
  begins_at timestamptz NOT NULL,
  ends_at timestamptz NOT NULL CHECK(ends_at>begins_at AND ends_at<=begins_at+interval '25 days'),
  report jsonb NOT NULL CHECK(octet_length(report::text)<=2097152),
  files jsonb NOT NULL CHECK(octet_length(files::text)<=8192),
  published_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER historical_export_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON historical_export
  FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_historical_export() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE name text; metadata jsonb;
BEGIN
  PERFORM pg_advisory_xact_lock(71933509);
  IF (NEW.ends_at>clock_timestamp()
      OR NEW.report->>'scope' IS DISTINCT FROM 'supplied_exposed_development'
      OR NEW.report->>'integrity' IS DISTINCT FROM 'passed'
      OR NEW.report->'capture_seven_day_gate' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'native_sol_seven_day_gate' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'execution_ready' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'supplied_history'->>'version' IS DISTINCT FROM 'supplied_native_snapshots_v1'
      OR NEW.report->'supplied_history'->>'export_sha256' IS DISTINCT FROM NEW.export_hash
      OR NEW.report->'supplied_history'->'provenance'->>'license_sha256' IS DISTINCT FROM NEW.license_hash
      OR NEW.report->'supplied_history'->'provenance'->>'chain_evidence_review_sha256' IS DISTINCT FROM NEW.chain_review_hash
      OR NEW.report->'supplied_history'->>'state' NOT IN ('accepted_for_retrospective_development','insufficient_evidence')
      OR (SELECT array_agg(key ORDER BY key) FROM jsonb_object_keys(NEW.files) key) IS DISTINCT FROM
        ARRAY['acceptance.json','export.tar.gz','manifest.json','request.json','rounds.jsonl.gz','source.tar.gz']::text[]
      OR NEW.files->'export.tar.gz'->>'sha256' IS DISTINCT FROM NEW.export_hash
      OR NEW.files->'source.tar.gz'->>'sha256' IS DISTINCT FROM NEW.source_hash
      OR NOT EXISTS(SELECT FROM research_disclosure WHERE kind='development_catalog'
          AND begins_at=NEW.begins_at AND ends_at=NEW.ends_at)) IS NOT FALSE THEN
    RAISE EXCEPTION 'Supplied export needs original provenance, consumed dates and unqualified evidence';
  END IF;
  FOR name,metadata IN SELECT * FROM jsonb_each(NEW.files) LOOP
    IF (metadata-ARRAY['sha256','byte_size']<>'{}'::jsonb OR metadata->>'sha256'!~'^[0-9a-f]{64}$'
        OR (metadata->>'byte_size')::bigint NOT BETWEEN 1 AND 8589934592
        OR (name IN ('acceptance.json','request.json','source.tar.gz') AND (metadata->>'byte_size')::bigint>33554432)
        OR (name='manifest.json' AND (metadata->>'byte_size')::bigint>134217728)) IS NOT FALSE THEN
      RAISE EXCEPTION 'Supplied export packet file identity rejected';
    END IF;
  END LOOP;
  NEW.published_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER historical_export_guard BEFORE INSERT ON historical_export FOR EACH ROW EXECUTE FUNCTION guard_historical_export();

CREATE TABLE historical_artifact (
  export_hash text NOT NULL REFERENCES historical_export(export_hash),
  name text NOT NULL,
  sha256 text NOT NULL CHECK(sha256~'^[0-9a-f]{64}$'),
  byte_size bigint NOT NULL CHECK(byte_size BETWEEN 1 AND 8589934592),
  relative_path text NOT NULL,
  stage_path text NOT NULL CHECK(stage_path='job-archive/objects/'||sha256),
  remote_key text CHECK(remote_key='peritus/research/job-objects/'||sha256),
  verified_remote_at timestamptz,
  upload_attempts integer NOT NULL DEFAULT 0 CHECK(upload_attempts>=0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY(export_hash,name),
  CHECK((remote_key IS NULL)=(verified_remote_at IS NULL))
);
CREATE TRIGGER historical_artifact_permanent BEFORE DELETE OR TRUNCATE ON historical_artifact
  FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_historical_artifact() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE metadata jsonb;
BEGIN
  IF TG_OP='UPDATE' THEN
    IF (to_jsonb(NEW)-ARRAY['remote_key','verified_remote_at','upload_attempts']) IS DISTINCT FROM
        (to_jsonb(OLD)-ARRAY['remote_key','verified_remote_at','upload_attempts'])
        OR NEW.upload_attempts<OLD.upload_attempts OR (OLD.remote_key IS NOT NULL AND
          (NEW.remote_key IS DISTINCT FROM OLD.remote_key OR NEW.verified_remote_at IS DISTINCT FROM OLD.verified_remote_at)) THEN
      RAISE EXCEPTION 'Historical artifact identity and delivery are immutable';
    END IF;
  ELSE
    SELECT files->NEW.name INTO metadata FROM historical_export WHERE export_hash=NEW.export_hash;
    IF metadata IS NULL OR metadata->>'sha256' IS DISTINCT FROM NEW.sha256 OR (metadata->>'byte_size')::bigint IS DISTINCT FROM NEW.byte_size
        OR NEW.relative_path<>'evaluation/history/'||NEW.export_hash||'/'||NEW.name
        OR NEW.remote_key IS NOT NULL OR NEW.verified_remote_at IS NOT NULL OR NEW.upload_attempts<>0 THEN
      RAISE EXCEPTION 'Historical artifact must bind its original private packet';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER historical_artifact_guard BEFORE INSERT OR UPDATE ON historical_artifact FOR EACH ROW EXECUTE FUNCTION guard_historical_artifact();
REVOKE ALL ON FUNCTION guard_historical_export(),guard_historical_artifact() FROM PUBLIC;
