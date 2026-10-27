-- Once-only trusted original-evidence assessments. This version cannot accept
-- incomplete diagnostic effects as financial execution. The positive execution
-- producer remains required local work and needs a later reviewed migration.
CREATE TABLE shadow_execution_acceptance (
 id uuid PRIMARY KEY,
 book_id uuid NOT NULL UNIQUE REFERENCES shadow_publication(book_id),
 source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
 config_hash text NOT NULL CHECK(config_hash~'^[0-9a-f]{64}$'),
 shadow_report_hash text NOT NULL CHECK(shadow_report_hash~'^[0-9a-f]{64}$'),
 outcome text NOT NULL CHECK(outcome IN ('insufficient_evidence','rejected')),
 evidence jsonb NOT NULL CHECK(octet_length(evidence::text)<=2097152),
 evidence_hash text NOT NULL CHECK(evidence_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER shadow_execution_acceptance_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON shadow_execution_acceptance
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_shadow_execution_acceptance() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p shadow_publication;
BEGIN
 SELECT * INTO STRICT p FROM shadow_publication WHERE book_id=NEW.book_id;
 IF (NEW.shadow_report_hash<>p.report_hash OR NEW.source_hash<>p.report->>'source_hash'
   OR NEW.config_hash<>p.report->>'config_hash' OR NEW.evidence->>'version' IS DISTINCT FROM 'shadow_execution_assessment_v1'
   OR NEW.evidence->>'book_id' IS DISTINCT FROM NEW.book_id::text
   OR NEW.evidence->>'shadow_report_hash' IS DISTINCT FROM NEW.shadow_report_hash
   OR NEW.evidence->>'source_hash' IS DISTINCT FROM NEW.source_hash OR NEW.evidence->>'config_hash' IS DISTINCT FROM NEW.config_hash
   OR NEW.evidence->>'outcome' IS DISTINCT FROM NEW.outcome
   OR NEW.evidence->'execution_accepted' IS DISTINCT FROM 'false'::jsonb
   OR NEW.evidence->'operational_ok' IS DISTINCT FROM 'false'::jsonb
   OR NEW.evidence->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
   OR NEW.evidence->'trading_authorized' IS DISTINCT FROM 'false'::jsonb) IS NOT FALSE THEN
   RAISE EXCEPTION 'Diagnostic execution assessment cannot claim accepted financial effects';
 END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER shadow_execution_acceptance_guard BEFORE INSERT ON shadow_execution_acceptance
 FOR EACH ROW EXECUTE FUNCTION guard_shadow_execution_acceptance();

CREATE TABLE strategy_qualification (
 book_id uuid PRIMARY KEY REFERENCES shadow_publication(book_id),
 finalist_id uuid NOT NULL UNIQUE REFERENCES finalist_commitment(id),
 variant_id uuid NOT NULL REFERENCES strategy_variant(id),
 batch_id uuid NOT NULL REFERENCES research_batch(id),
 source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
 config_hash text NOT NULL CHECK(config_hash~'^[0-9a-f]{64}$'),
 policy_hash text NOT NULL CHECK(policy_hash~'^[0-9a-f]{64}$'),
 shadow_report_hash text NOT NULL CHECK(shadow_report_hash~'^[0-9a-f]{64}$'),
 evidence jsonb NOT NULL CHECK(octet_length(evidence::text)<=4194304),
 evidence_hash text NOT NULL CHECK(evidence_hash~'^[0-9a-f]{64}$'),
 report jsonb NOT NULL CHECK(octet_length(report::text)<=262144),
 report_hash text NOT NULL CHECK(report_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER strategy_qualification_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON strategy_qualification
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_strategy_qualification() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p shadow_publication; f finalist_commitment; b research_batch; v validation_commitment;
  record jsonb; source research_run; stage text; actual_trials jsonb; receipt shadow_execution_acceptance;
BEGIN
 SELECT * INTO STRICT p FROM shadow_publication WHERE book_id=NEW.book_id;
 SELECT * INTO STRICT f FROM finalist_commitment WHERE id=p.finalist_id;
 SELECT * INTO STRICT b FROM research_batch WHERE id=f.batch_id;
 SELECT * INTO STRICT v FROM validation_commitment WHERE batch_id=b.id;
 SELECT coalesce(jsonb_agg(variant_id::text ORDER BY variant_id),'[]') INTO actual_trials FROM strategy_trial WHERE batch_id=b.id;
 IF (NEW.finalist_id<>f.id OR NEW.variant_id<>f.variant_id OR NEW.batch_id<>b.id
   OR NEW.source_hash<>f.source_hash OR NEW.config_hash<>f.config_hash OR NEW.policy_hash<>b.policy_hash
   OR NEW.shadow_report_hash<>p.report_hash OR b.calendar_version<>'prospective_v2'
   OR NEW.evidence->>'version' IS DISTINCT FROM 'original_qualification_evidence_v1'
   OR NEW.evidence->'policy' IS DISTINCT FROM b.policy OR NEW.evidence->'shadow' IS DISTINCT FROM p.report
   OR NEW.evidence->'trials' IS DISTINCT FROM actual_trials
   OR jsonb_array_length(actual_trials) NOT BETWEEN 1 AND 10
   OR NEW.evidence->>'book_id' IS DISTINCT FROM NEW.book_id::text
   OR NEW.evidence->>'finalist_id' IS DISTINCT FROM f.id::text OR NEW.evidence->>'variant_id' IS DISTINCT FROM f.variant_id::text
   OR NEW.evidence->>'batch_id' IS DISTINCT FROM b.id::text
   OR NEW.evidence->>'source_hash' IS DISTINCT FROM f.source_hash OR NEW.evidence->>'config_hash' IS DISTINCT FROM f.config_hash
   OR NEW.evidence->>'shadow_report_hash' IS DISTINCT FROM p.report_hash
   OR NEW.report->>'version' IS DISTINCT FROM 'strategy_qualification_v1'
   OR coalesce(NEW.report->>'verifier_hash','')!~'^[0-9a-f]{64}$'
   OR NEW.report->>'book_id' IS DISTINCT FROM NEW.book_id::text OR NEW.report->>'finalist_id' IS DISTINCT FROM f.id::text
   OR NEW.report->>'variant_id' IS DISTINCT FROM f.variant_id::text OR NEW.report->>'batch_id' IS DISTINCT FROM b.id::text
   OR NEW.report->>'source_hash' IS DISTINCT FROM f.source_hash OR NEW.report->>'config_hash' IS DISTINCT FROM f.config_hash
   OR NEW.report->>'policy_hash' IS DISTINCT FROM b.policy_hash OR NEW.report->>'shadow_report_hash' IS DISTINCT FROM p.report_hash
   OR NEW.report->>'evidence_hash' IS DISTINCT FROM NEW.evidence_hash
   OR NEW.report->>'scope' IS DISTINCT FROM 'trusted_qualification_assessment'
   OR NEW.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.report->'activation_required' IS DISTINCT FROM 'true'::jsonb
   OR NEW.report->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
   OR NEW.report->>'outcome' NOT IN ('insufficient_evidence','rejected')
   OR NEW.report->'shadow_gate'->'execution_accepted' IS DISTINCT FROM 'false'::jsonb
   OR NEW.report->'shadow_gate'->'operational_ok' IS DISTINCT FROM 'false'::jsonb
   OR NEW.report->'shadow_gate'->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
   OR NEW.report->'shadow_gate'->'trading_authorized' IS DISTINCT FROM 'false'::jsonb) IS NOT FALSE THEN
   RAISE EXCEPTION 'Qualification requires original prospective evidence; accepted execution producer remains pending';
 END IF;
 FOREACH stage IN ARRAY ARRAY['development','calibration'] LOOP
   record=NEW.evidence->stage;
   SELECT * INTO STRICT source FROM research_run WHERE id=CASE WHEN stage='development' THEN v.source_run_id ELSE f.source_run_id END;
   IF (record->>'run_id' IS DISTINCT FROM source.id::text OR record->>'source_hash' IS DISTINCT FROM source.source_hash
     OR record->>'dataset_hash' IS DISTINCT FROM source.dataset_hash OR record->>'outcome' IS DISTINCT FROM source.outcome
     OR NOT EXISTS(SELECT FROM research_artifact a WHERE a.run_id=source.id AND a.name='report.json' AND a.sha256=record->>'report_hash')
     OR (SELECT count(*) FROM research_artifact a WHERE a.run_id=source.id AND a.verified_remote_at IS NOT NULL
        AND a.remote_key='peritus/research/objects/'||a.sha256)<>7) IS NOT FALSE THEN
     RAISE EXCEPTION 'Qualification source stage differs from its original archived run';
   END IF;
 END LOOP;
 record=NEW.evidence->'validation';
 IF record IS DISTINCT FROM 'null'::jsonb AND (NOT EXISTS(SELECT FROM evaluation_release r JOIN evaluation_run a ON a.id=r.run_id
     JOIN evaluation_artifact x ON x.run_id=r.run_id AND x.name='report.json'
     WHERE a.validation_id=v.id AND record->>'run_id'=r.run_id::text AND record->>'report_hash'=x.sha256
       AND record->>'outcome'=r.outcome AND record->'numeric_gate' IS NOT DISTINCT FROM r.summary->'numeric_gate'
       AND record->'coverage'=r.summary->'coverage' AND record->'insufficient_reasons'=r.summary->'insufficient_reasons')) THEN
   RAISE EXCEPTION 'Qualification validation differs from original release';
 END IF;
 SELECT * INTO receipt FROM shadow_execution_acceptance WHERE book_id=NEW.book_id;
 IF FOUND THEN
   IF NEW.evidence->'execution' IS DISTINCT FROM receipt.evidence||jsonb_build_object('id',receipt.id::text,'original_evidence_verified',true) THEN
     RAISE EXCEPTION 'Qualification execution assessment differs from original receipt'; END IF;
 ELSIF NEW.evidence->'execution' IS DISTINCT FROM 'null'::jsonb THEN RAISE EXCEPTION 'Invented execution acceptance rejected'; END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER strategy_qualification_guard BEFORE INSERT ON strategy_qualification FOR EACH ROW EXECUTE FUNCTION guard_strategy_qualification();
REVOKE ALL ON FUNCTION guard_shadow_execution_acceptance(),guard_strategy_qualification() FROM PUBLIC;
