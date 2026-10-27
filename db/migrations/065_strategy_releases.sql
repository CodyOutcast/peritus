-- Immutable eligible manifests. With064's diagnostic-only execution assessment,
-- there is deliberately no production-positive qualification producer yet.
CREATE TABLE strategy_release (
 id uuid PRIMARY KEY,
 book_id uuid NOT NULL UNIQUE REFERENCES strategy_qualification(book_id),
 variant_id uuid NOT NULL REFERENCES strategy_variant(id),
 source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
 config_hash text NOT NULL CHECK(config_hash~'^[0-9a-f]{64}$'),
 qualification_hash text NOT NULL CHECK(qualification_hash~'^[0-9a-f]{64}$'),
 manifest jsonb NOT NULL CHECK(octet_length(manifest::text)<=4194304),
 manifest_hash text NOT NULL UNIQUE CHECK(manifest_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER strategy_release_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON strategy_release
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_strategy_release() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE q strategy_qualification; f finalist_commitment; b research_batch; source research_artifact; v strategy_variant;
BEGIN
 SELECT * INTO STRICT q FROM strategy_qualification WHERE book_id=NEW.book_id;
 SELECT * INTO STRICT f FROM finalist_commitment WHERE id=q.finalist_id;
 SELECT * INTO STRICT b FROM research_batch WHERE id=q.batch_id;
 SELECT * INTO STRICT v FROM strategy_variant WHERE id=q.variant_id;
 SELECT * INTO STRICT source FROM research_artifact WHERE run_id=f.source_run_id AND name='source.tar.gz';
 IF (q.report->'qualification_eligible' IS DISTINCT FROM 'true'::jsonb
   OR q.report->>'outcome' IS DISTINCT FROM 'qualified_for_proposal'
   OR NEW.variant_id<>q.variant_id OR NEW.source_hash<>q.source_hash OR NEW.config_hash<>q.config_hash
   OR NEW.qualification_hash<>q.report_hash OR NEW.manifest->>'version' IS DISTINCT FROM 'immutable_strategy_release_v1'
   OR NEW.manifest->>'id' IS DISTINCT FROM NEW.id::text OR NEW.manifest->>'book_id' IS DISTINCT FROM NEW.book_id::text
   OR NEW.manifest->>'variant_id' IS DISTINCT FROM NEW.variant_id::text
   OR NEW.manifest->>'source_hash' IS DISTINCT FROM NEW.source_hash OR NEW.manifest->>'config_hash' IS DISTINCT FROM NEW.config_hash
   OR NEW.manifest->>'qualification_hash' IS DISTINCT FROM q.report_hash
   OR NEW.manifest->'qualification' IS DISTINCT FROM q.report OR NEW.manifest->'original_evidence' IS DISTINCT FROM q.evidence
   OR NEW.manifest->'configuration' IS DISTINCT FROM v.config OR NEW.manifest->'policy' IS DISTINCT FROM b.policy
   OR NEW.manifest->'risk' IS DISTINCT FROM q.evidence->'risk'
   OR NEW.manifest->'dependencies' IS DISTINCT FROM q.evidence->'dependencies'
   OR NEW.manifest->'source_artifact' IS DISTINCT FROM jsonb_build_object('run_id',source.run_id::text,
     'relative_path',source.relative_path,'sha256',source.sha256,'byte_size',source.byte_size,
     'remote_key',source.remote_key,'verified_remote_at',to_char(source.verified_remote_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US')||'+00:00')
   OR source.verified_remote_at IS NULL OR source.remote_key<>'peritus/research/objects/'||source.sha256
   OR NEW.manifest->'release_eligible' IS DISTINCT FROM 'true'::jsonb
   OR NEW.manifest->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.manifest->'operator_activation_required' IS DISTINCT FROM 'true'::jsonb) IS NOT FALSE THEN
   RAISE EXCEPTION 'Strategy release requires an exact qualified original manifest; no activation is granted';
 END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER strategy_release_guard BEFORE INSERT ON strategy_release FOR EACH ROW EXECUTE FUNCTION guard_strategy_release();
REVOKE ALL ON FUNCTION guard_strategy_release() FROM PUBLIC;
