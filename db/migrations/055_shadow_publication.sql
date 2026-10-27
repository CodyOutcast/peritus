-- Original source/evidence/report packet, once per prospective book. Publication
-- consumes the window but never turns modeled quotes into accepted execution.
CREATE TABLE shadow_publication (
  book_id uuid PRIMARY KEY REFERENCES shadow_session(book_id),
  finalist_id uuid NOT NULL UNIQUE REFERENCES finalist_commitment(id),
  sequence integer NOT NULL CHECK(sequence BETWEEN 0 AND 100000),
  head_hash text NOT NULL CHECK(head_hash~'^[0-9a-f]{64}$'),
  as_of timestamptz NOT NULL,
  report jsonb NOT NULL CHECK(octet_length(report::text)<=2097152),
  report_hash text NOT NULL CHECK(report_hash~'^[0-9a-f]{64}$'),
  files jsonb NOT NULL CHECK(octet_length(files::text)<=16384),
  published_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER shadow_publication_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON shadow_publication
  FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

ALTER TABLE research_disclosure DROP CONSTRAINT disclosure_kind;
ALTER TABLE research_disclosure DROP CONSTRAINT disclosure_target;
ALTER TABLE research_disclosure ADD CONSTRAINT disclosure_kind CHECK(kind IN (
  'development_catalog','abandoned_finalist','abandoned_validation','released_evaluation','released_shadow'));
ALTER TABLE research_disclosure ADD CONSTRAINT disclosure_target CHECK(
  (kind='development_catalog' AND commitment_id IS NULL AND validation_id IS NULL) OR
  (kind IN ('abandoned_finalist','released_shadow') AND commitment_id IS NOT NULL AND validation_id IS NULL) OR
  (kind='abandoned_validation' AND commitment_id IS NULL AND validation_id IS NOT NULL) OR
  (kind='released_evaluation' AND num_nonnulls(commitment_id,validation_id)=1));

CREATE FUNCTION guard_shadow_publication() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE book shadow_book; finalist finalist_commitment; event shadow_event; name text; metadata jsonb;
BEGIN
  IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Shadow publication requires read committed isolation'; END IF;
  PERFORM pg_advisory_xact_lock(71933509);
  SELECT * INTO STRICT book FROM shadow_book WHERE id=NEW.book_id FOR UPDATE;
  SELECT c.* INTO STRICT finalist FROM shadow_session s JOIN finalist_commitment c ON c.id=s.finalist_id WHERE s.book_id=book.id;
  SELECT * INTO event FROM shadow_event WHERE book_id=book.id ORDER BY sequence DESC LIMIT 1;
  IF (NEW.finalist_id<>finalist.id OR NEW.as_of<finalist.ends_at OR NEW.as_of>clock_timestamp()
      OR NEW.sequence<>coalesce(event.sequence,0) OR NEW.head_hash<>coalesce(event.event_hash,book.book_hash)
      OR NEW.as_of<coalesce(event.at,(book.manifest->>'created_at')::timestamptz)
      OR EXISTS(SELECT FROM research_disclosure WHERE commitment_id=finalist.id)
      OR NEW.report->>'version' IS DISTINCT FROM 'prospective_shadow_coverage_v1'
      OR NEW.report->>'book_hash' IS DISTINCT FROM book.book_hash
      OR NEW.report->>'source_hash' IS DISTINCT FROM book.manifest->>'source_hash'
      OR NEW.report->>'config_hash' IS DISTINCT FROM book.manifest->>'config_hash'
      OR NEW.report->>'head_hash' IS DISTINCT FROM NEW.head_hash
      OR (NEW.report->>'as_of')::timestamptz IS DISTINCT FROM NEW.as_of
      OR (NEW.report->>'begins_at')::timestamptz IS DISTINCT FROM finalist.begins_at
      OR (NEW.report->>'ends_at')::timestamptz IS DISTINCT FROM finalist.ends_at
      OR NEW.report->'period_closed' IS DISTINCT FROM 'true'::jsonb
      OR NEW.report->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'quote_shadow_accepted' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'numeric_gate'->'execution_accepted' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'numeric_gate'->'operational_ok' IS DISTINCT FROM 'false'::jsonb
      OR NEW.report->'numeric_gate'->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
      OR (SELECT array_agg(key ORDER BY key) FROM jsonb_object_keys(NEW.files) key) IS DISTINCT FROM
        ARRAY['binding.json','decisions.jsonl.gz','events.jsonl.gz','native.jsonl.gz','quotes.jsonl.gz','report.json','runtime.tar.gz','source.tar.gz']::text[]
      OR NEW.files->'source.tar.gz'->>'sha256' IS DISTINCT FROM book.manifest->>'source_hash') IS NOT FALSE THEN
    RAISE EXCEPTION 'Shadow publication needs its exact closed period, original head/source and unqualified evidence';
  END IF;
  FOR name,metadata IN SELECT * FROM jsonb_each(NEW.files) LOOP
    IF (metadata->>'sha256'!~'^[0-9a-f]{64}$' OR (metadata->>'byte_size')::bigint NOT BETWEEN 0 AND 8589934592
        OR metadata-ARRAY['sha256','byte_size']<>'{}'::jsonb
        OR (name IN ('binding.json','report.json','source.tar.gz','runtime.tar.gz') AND (metadata->>'byte_size')::bigint>33554432)) IS NOT FALSE THEN
      RAISE EXCEPTION 'Shadow packet file identity or size rejected';
    END IF;
  END LOOP;
  NEW.published_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER shadow_publication_guard BEFORE INSERT ON shadow_publication FOR EACH ROW EXECUTE FUNCTION guard_shadow_publication();

DO $$
DECLARE definition text;
BEGIN
  definition=pg_get_functiondef('guard_research_disclosure()'::regprocedure);
  definition=replace(definition,$old$IF NEW.kind='released_evaluation'$old$,$new$IF NEW.kind='released_shadow' AND NOT EXISTS(
      SELECT FROM shadow_publication p WHERE p.finalist_id=NEW.commitment_id) THEN
      RAISE EXCEPTION 'Shadow disclosure requires its original publication';
    END IF;
    IF NEW.kind='released_evaluation'$new$);
  EXECUTE definition;
END $$;
CREATE FUNCTION consume_shadow_publication() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE c finalist_commitment;
BEGIN
  SELECT * INTO STRICT c FROM finalist_commitment WHERE id=NEW.finalist_id;
  INSERT INTO research_disclosure(id,begins_at,ends_at,kind,commitment_id)
    VALUES(NEW.book_id,c.begins_at,c.ends_at,'released_shadow',c.id);
  RETURN NEW;
END $$;
CREATE TRIGGER shadow_publication_consumed AFTER INSERT ON shadow_publication FOR EACH ROW EXECUTE FUNCTION consume_shadow_publication();

CREATE FUNCTION guard_published_shadow_decision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM id FROM shadow_book WHERE id=NEW.book_id FOR UPDATE;
  IF EXISTS(SELECT FROM shadow_publication WHERE book_id=NEW.book_id) THEN RAISE EXCEPTION 'Published shadow decisions cannot be extended'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER shadow_decision_published BEFORE INSERT ON shadow_decision FOR EACH ROW EXECUTE FUNCTION guard_published_shadow_decision();

CREATE TABLE shadow_artifact (
  book_id uuid NOT NULL REFERENCES shadow_publication(book_id),
  name text NOT NULL,
  sha256 text NOT NULL CHECK(sha256~'^[0-9a-f]{64}$'),
  byte_size bigint NOT NULL CHECK(byte_size BETWEEN 0 AND 8589934592),
  relative_path text NOT NULL,
  stage_path text NOT NULL CHECK(stage_path='job-archive/objects/'||sha256),
  remote_key text CHECK(remote_key='peritus/research/job-objects/'||sha256),
  verified_remote_at timestamptz,
  upload_attempts integer NOT NULL DEFAULT 0 CHECK(upload_attempts>=0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY(book_id,name),
  CHECK((remote_key IS NULL)=(verified_remote_at IS NULL))
);
CREATE TRIGGER shadow_artifact_permanent BEFORE DELETE OR TRUNCATE ON shadow_artifact
  FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_shadow_artifact() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE metadata jsonb;
BEGIN
  IF TG_OP='UPDATE' THEN
    IF (to_jsonb(NEW)-ARRAY['remote_key','verified_remote_at','upload_attempts']) IS DISTINCT FROM
        (to_jsonb(OLD)-ARRAY['remote_key','verified_remote_at','upload_attempts'])
        OR NEW.upload_attempts<OLD.upload_attempts OR (OLD.remote_key IS NOT NULL AND
          (NEW.remote_key IS DISTINCT FROM OLD.remote_key OR NEW.verified_remote_at IS DISTINCT FROM OLD.verified_remote_at)) THEN
      RAISE EXCEPTION 'Shadow artifact identity and verified delivery are immutable';
    END IF;
  ELSE
    SELECT files->NEW.name INTO metadata FROM shadow_publication WHERE book_id=NEW.book_id;
    IF metadata IS NULL OR metadata->>'sha256' IS DISTINCT FROM NEW.sha256 OR (metadata->>'byte_size')::bigint IS DISTINCT FROM NEW.byte_size
        OR NEW.relative_path<>'evaluation/shadow/'||NEW.book_id||'/'||NEW.name OR NEW.remote_key IS NOT NULL
        OR NEW.verified_remote_at IS NOT NULL OR NEW.upload_attempts<>0 THEN
      RAISE EXCEPTION 'Shadow artifact must bind its original private packet';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER shadow_artifact_guard BEFORE INSERT OR UPDATE ON shadow_artifact FOR EACH ROW EXECUTE FUNCTION guard_shadow_artifact();
REVOKE ALL ON FUNCTION guard_shadow_publication(),consume_shadow_publication(),guard_published_shadow_decision(),guard_shadow_artifact() FROM PUBLIC;
