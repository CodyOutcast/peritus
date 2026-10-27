-- Prospective owner review and original technical unsigned-execution evidence.
-- No signing, submission, capital or strategy-qualification authority is added.
CREATE TABLE execution_semantics_review (
 hash text PRIMARY KEY CHECK(hash~'^[0-9a-f]{64}$'),
 revision bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
 source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
 verifier_hash text NOT NULL CHECK(verifier_hash~'^[0-9a-f]{64}$'),
 review jsonb NOT NULL CHECK(octet_length(review::text)<=65536),
 canonical_review text NOT NULL CHECK(octet_length(canonical_review)<=65536),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER execution_semantics_review_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_semantics_review
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_execution_semantics_review() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NOT (current_user=pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid='execution_semantics_review'::regclass))
   AND (session_user=current_user OR (SELECT rolsuper FROM pg_roles WHERE rolname=session_user))) THEN
   RAISE EXCEPTION 'Execution semantics review requires the database owner';
 END IF;
 PERFORM pg_advisory_xact_lock(71933542,hashtext(NEW.source_hash));
 IF (NEW.canonical_review::jsonb IS DISTINCT FROM NEW.review
   OR NEW.hash<>encode(sha256(convert_to(NEW.canonical_review,'UTF8')),'hex')
   OR NEW.review->>'version' IS DISTINCT FROM 'owner_execution_semantics_v1'
   OR NEW.review->>'scope' IS DISTINCT FROM 'unsigned_execution_acceptance_only'
   OR NEW.review->>'source_hash' IS DISTINCT FROM NEW.source_hash
   OR NEW.review->>'verifier_hash' IS DISTINCT FROM NEW.verifier_hash
   OR NEW.review->>'admission' NOT IN ('enabled','paused')
   OR (NEW.review->>'reviewed_at')::timestamptz>clock_timestamp()
   OR (NEW.review->>'expires_at')::timestamptz<=clock_timestamp()
   OR NEW.review->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.review->'trading_authorized' IS DISTINCT FROM 'false'::jsonb) IS NOT FALSE THEN
   RAISE EXCEPTION 'Execution semantics review identity, clock or authority mismatch';
 END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_semantics_review_guard BEFORE INSERT ON execution_semantics_review
 FOR EACH ROW EXECUTE FUNCTION guard_execution_semantics_review();
ALTER TABLE execution_final_simulation ADD COLUMN semantics_review_hash text REFERENCES execution_semantics_review(hash);
CREATE FUNCTION guard_final_execution_semantics() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r execution_semantics_review; q jupiter_request; o jupiter_build_operation; latest text;
BEGIN
 IF NEW.semantics_review_hash IS NULL THEN RETURN NEW;END IF;
 SELECT * INTO STRICT r FROM execution_semantics_review WHERE hash=NEW.semantics_review_hash;
 IF TG_OP='INSERT' THEN
  SELECT j.* INTO STRICT q FROM execution_simulation_attempt m JOIN execution_account_probe p ON p.id=m.probe_id
    JOIN jupiter_request j ON j.id=p.request_id WHERE m.id=NEW.measurement_id;
  SELECT * INTO STRICT o FROM jupiter_build_operation WHERE id=q.operation_id;
  PERFORM pg_advisory_xact_lock(71933542,hashtext(o.source_hash));
  SELECT hash INTO latest FROM execution_semantics_review WHERE source_hash=o.source_hash ORDER BY revision DESC LIMIT 1;
  IF (r.hash IS DISTINCT FROM latest OR r.source_hash<>o.source_hash OR r.review->>'admission'<>'enabled'
    OR r.created_at>q.started_at OR (r.review->>'expires_at')::timestamptz<=clock_timestamp()) IS NOT FALSE THEN
    RAISE EXCEPTION 'Final simulation needs a current review predating the quote';
  END IF;
 ELSIF NEW.diagnostic IS NOT NULL AND NEW.diagnostic->'runtime_observations'->>'review_hash' IS DISTINCT FROM r.hash THEN
  RAISE EXCEPTION 'Final simulation runtime observations require their original owner review';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER final_execution_semantics_guard BEFORE INSERT OR UPDATE ON execution_final_simulation
 FOR EACH ROW EXECUTE FUNCTION guard_final_execution_semantics();
CREATE TABLE execution_acceptance (
 final_id uuid PRIMARY KEY REFERENCES execution_final_simulation(id),
 program_probe_id uuid NOT NULL REFERENCES execution_program_probe(id),
 review_hash text NOT NULL REFERENCES execution_semantics_review(hash),
 report jsonb NOT NULL CHECK(octet_length(report::text)<=131072),
 canonical_report text NOT NULL CHECK(octet_length(canonical_report)<=131072),
 report_hash text NOT NULL CHECK(report_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER execution_acceptance_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_acceptance
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_whole_execution_acceptance() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE f execution_final_simulation; m execution_simulation_attempt; p execution_account_probe; code execution_program_probe;
 r execution_semantics_review; q jupiter_request; o jupiter_build_operation; latest text;
BEGIN
 SELECT * INTO STRICT f FROM execution_final_simulation WHERE id=NEW.final_id;
 SELECT * INTO STRICT m FROM execution_simulation_attempt WHERE id=f.measurement_id;
 SELECT * INTO STRICT p FROM execution_account_probe WHERE id=m.probe_id;
 SELECT * INTO STRICT q FROM jupiter_request WHERE id=p.request_id;
 SELECT * INTO STRICT o FROM jupiter_build_operation WHERE id=q.operation_id;
 SELECT * INTO STRICT code FROM execution_program_probe WHERE id=NEW.program_probe_id;
 SELECT * INTO STRICT r FROM execution_semantics_review WHERE hash=NEW.review_hash;
 PERFORM pg_advisory_xact_lock(71933542,hashtext(o.source_hash));
 SELECT hash INTO latest FROM execution_semantics_review WHERE source_hash=o.source_hash ORDER BY revision DESC LIMIT 1;
 IF (f.state NOT IN ('completed','rejected') OR f.diagnostic IS NULL OR code.state<>'completed' OR code.probe_id<>p.id
   OR code.review IS DISTINCT FROM r.review->'program_deployments'
   OR f.semantics_review_hash IS DISTINCT FROM r.hash OR r.source_hash<>o.source_hash
   OR NEW.canonical_report::jsonb IS DISTINCT FROM NEW.report
   OR NEW.report_hash<>encode(sha256(convert_to(NEW.canonical_report,'UTF8')),'hex')
   OR NEW.report->>'version' IS DISTINCT FROM 'whole_unsigned_execution_v1'
   OR NEW.report->>'candidate_hash' IS DISTINCT FROM f.candidate_hash
   OR NEW.report->>'order_hash' IS DISTINCT FROM f.prepared->>'order_hash'
   OR NEW.report->>'build_hash' IS DISTINCT FROM q.evidence_hash
   OR NEW.report->>'core_hash' IS DISTINCT FROM p.packet_hash
   OR NEW.report->>'diagnostic_hash' IS DISTINCT FROM f.diagnostic_hash
   OR NEW.report->>'owner_review_hash' IS DISTINCT FROM r.hash
   OR NEW.report->>'source_hash' IS DISTINCT FROM o.source_hash OR NEW.report->>'config_hash' IS DISTINCT FROM o.config_hash
   OR NEW.report->>'wallet' IS DISTINCT FROM o.wallet OR NEW.report->>'verifier_hash' IS DISTINCT FROM r.verifier_hash
   OR NEW.report->>'outcome' NOT IN ('rejected','insufficient_evidence','technically_verified')
   OR NEW.report->'technically_verified' IS DISTINCT FROM to_jsonb(NEW.report->>'outcome'='technically_verified')
   OR NEW.report->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.report->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb) IS NOT FALSE THEN
   RAISE EXCEPTION 'Whole execution acceptance requires original source, review and diagnostic evidence';
 END IF;
 IF NEW.report->'technically_verified'='true'::jsonb AND (f.state<>'completed' OR r.hash IS DISTINCT FROM latest
   OR r.review->>'admission'<>'enabled' OR r.created_at>q.started_at
   OR (r.review->>'expires_at')::timestamptz<=clock_timestamp()
   OR (NEW.report->>'valid_until')::timestamptz<=clock_timestamp()
   OR NEW.report->'pending' IS DISTINCT FROM '[]'::jsonb OR NEW.report->'violations' IS DISTINCT FROM '[]'::jsonb
   OR NEW.report->'same_execution_financial_equations_verified' IS DISTINCT FROM 'true'::jsonb) IS NOT FALSE THEN
   RAISE EXCEPTION 'Whole execution verification requires current prospective complete effects';
 END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER whole_execution_acceptance_guard BEFORE INSERT ON execution_acceptance
 FOR EACH ROW EXECUTE FUNCTION guard_whole_execution_acceptance();
REVOKE ALL ON execution_semantics_review,execution_acceptance FROM PUBLIC;
REVOKE ALL ON FUNCTION guard_execution_semantics_review(),guard_final_execution_semantics(),guard_whole_execution_acceptance() FROM PUBLIC;
