-- One serial job architecture. Recent checks neither add trials nor retune
-- variants, and can never stand in for untouched validation/shadow evidence.
ALTER TABLE research_run DROP CONSTRAINT research_run_kind_check;
ALTER TABLE research_run ADD CONSTRAINT research_run_kind_check CHECK(kind IN (
 'factor_screen','portfolio_replay','replay_study','fixed_revalidation'));
ALTER TABLE research_run_job DROP CONSTRAINT research_run_job_period_check;
ALTER TABLE research_run_job ADD CONSTRAINT research_run_job_period_check CHECK(period IN ('development','calibration','revalidation'));
ALTER TABLE research_run_job ADD COLUMN release_id uuid REFERENCES strategy_release(id);
ALTER TABLE research_run_job ADD COLUMN revalidation_spec jsonb;
ALTER TABLE research_run_job ADD CONSTRAINT revalidation_job_binding CHECK(
 (period='revalidation')=(release_id IS NOT NULL AND revalidation_spec IS NOT NULL)
 AND (period='revalidation' OR (release_id IS NULL AND revalidation_spec IS NULL)));
ALTER TABLE research_run_job DROP CONSTRAINT research_run_job_variant_id_batch_id_period_source_hash_key;
CREATE UNIQUE INDEX original_development_job_once ON research_run_job(variant_id,batch_id,period,source_hash) WHERE period<>'revalidation';
CREATE UNIQUE INDEX original_revalidation_job_once ON research_run_job(release_id,ends_at) WHERE period='revalidation';

CREATE FUNCTION guard_fixed_revalidation_job() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE release strategy_release; q strategy_qualification; batch research_batch; v strategy_variant; p jsonb;
BEGIN
 IF NEW.period<>'revalidation' THEN RETURN NEW; END IF;
 SELECT * INTO STRICT release FROM strategy_release WHERE id=NEW.release_id;
 SELECT * INTO STRICT q FROM strategy_qualification WHERE book_id=release.book_id;
 SELECT * INTO STRICT batch FROM research_batch WHERE id=q.batch_id;
 SELECT * INTO STRICT v FROM strategy_variant WHERE id=release.variant_id;
 p=NEW.revalidation_spec;
 IF (release.manifest->'release_eligible' IS DISTINCT FROM 'true'::jsonb
   OR q.report->'qualification_eligible' IS DISTINCT FROM 'true'::jsonb
   OR release.qualification_hash<>q.report_hash OR release.variant_id<>NEW.variant_id OR NEW.batch_id<>q.batch_id
   OR NEW.config_hash<>release.config_hash OR NEW.source_hash<>release.source_hash
   OR p->>'version' IS DISTINCT FROM 'fixed_library_revalidation_v1' OR p->>'stage' IS DISTINCT FROM 'weekly'
   OR p->>'release_id' IS DISTINCT FROM release.id::text OR p->>'release_hash' IS DISTINCT FROM release.manifest_hash
   OR p->>'source_hash' IS DISTINCT FROM release.source_hash OR p->>'strategy_config_hash' IS DISTINCT FROM release.config_hash
   OR p->'policy' IS DISTINCT FROM batch.policy
   OR (p->>'period_end')::timestamptz IS DISTINCT FROM NEW.ends_at
   OR NEW.ends_at<>date_trunc('day',NEW.ends_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
   OR NEW.begins_at<>NEW.ends_at-interval '7 days' OR NEW.ready_at<>NEW.ends_at+interval '2 minutes'
   OR NEW.ends_at>clock_timestamp()-interval '2 minutes'
   OR p->>'candidate_role' NOT IN ('candidate','shorter_lookback','longer_lookback')
   OR NOT EXISTS(SELECT FROM finalist_commitment f JOIN research_run r ON r.id=f.source_run_id
     WHERE f.id=q.finalist_id AND p->'source_spec'=r.config
       AND (CASE WHEN p->>'candidate_role'='candidate' THEN r.config
         ELSE (SELECT rv.config FROM research_run_reference ref JOIN strategy_variant rv ON rv.id=ref.variant_id
           WHERE ref.run_id=r.id AND ref.role=p->>'candidate_role') END)=v.config)) IS NOT FALSE THEN
   RAISE EXCEPTION 'Fixed revalidation needs an original eligible release and unchanged counted rules/policy';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fixed_revalidation_job_guard BEFORE INSERT OR UPDATE ON research_run_job
 FOR EACH ROW EXECUTE FUNCTION guard_fixed_revalidation_job();

-- Retain the established transition/retry/result guards. Extend only their
-- source/calendar alternatives; the historical immutable migrations stay intact.
DO $$
DECLARE definition text;
BEGIN
 definition=pg_get_functiondef('guard_research_run_job()'::regprocedure);
 definition=replace(definition,'evidence=research_evidence_windows(batch.id,NEW.period);',
   $new$evidence=CASE WHEN NEW.period='revalidation' THEN jsonb_build_array(jsonb_build_object('ends_at',NEW.ends_at))
     ELSE research_evidence_windows(batch.id,NEW.period) END;$new$);
 definition=replace(definition,$old$(variant.config->>'kind'='replay_study' AND variant.config->>'selection_role' IS DISTINCT FROM 'candidate')$old$,
   $new$(NEW.period<>'revalidation' AND variant.config->>'kind'='replay_study' AND variant.config->>'selection_role' IS DISTINCT FROM 'candidate')$new$);
 definition=replace(definition,'NEW.begins_at<>batch.starts_at',
   $new$NEW.begins_at<>(CASE WHEN NEW.period='revalidation' THEN NEW.ends_at-interval '7 days' ELSE batch.starts_at END)$new$);
 EXECUTE definition;
 definition=pg_get_functiondef('guard_research_job_evidence()'::regprocedure);
 definition=replace(definition,$old$CASE WHEN calendar_version='prospective_v2' THEN 'queued_development_catalog_v2' ELSE 'queued_development_catalog_v1' END$old$,
   $new$CASE WHEN job.period='revalidation' THEN 'queued_revalidation_catalog_v1' WHEN calendar_version='prospective_v2' THEN 'queued_development_catalog_v2' ELSE 'queued_development_catalog_v1' END$new$);
 EXECUTE definition;
END $$;

CREATE FUNCTION guard_revalidation_catalog() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE job research_run_job;
BEGIN
 SELECT * INTO STRICT job FROM research_run_job WHERE id=NEW.job_id;
 IF job.period='revalidation' AND (jsonb_array_length(NEW.catalog->'records')>10325 OR EXISTS(
   SELECT FROM jsonb_array_elements(NEW.catalog->'records') r WHERE
   (r->>'due_at')::timestamptz NOT BETWEEN job.begins_at-interval '245 minutes' AND job.ends_at-interval '1 microsecond'
   OR (r->>'decided_at')::timestamptz>=job.ends_at)) THEN
   RAISE EXCEPTION 'Fixed revalidation catalog escapes its original seven-day/warmup window';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fixed_revalidation_catalog_guard BEFORE INSERT OR UPDATE ON research_job_assignment
 FOR EACH ROW EXECUTE FUNCTION guard_revalidation_catalog();

CREATE FUNCTION guard_revalidation_not_development() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS(SELECT FROM research_run WHERE id=NEW.source_run_id AND kind='fixed_revalidation') THEN
   RAISE EXCEPTION 'Recent fixed-rule revalidation cannot replace original development/calibration evidence';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER revalidation_not_development BEFORE INSERT ON validation_commitment
 FOR EACH ROW EXECUTE FUNCTION guard_revalidation_not_development();
CREATE TRIGGER revalidation_not_calibration BEFORE INSERT ON finalist_commitment
 FOR EACH ROW EXECUTE FUNCTION guard_revalidation_not_development();

CREATE TABLE strategy_revalidation (
 job_id uuid PRIMARY KEY REFERENCES research_job_result(job_id),
 release_id uuid NOT NULL REFERENCES strategy_release(id),
 ends_at timestamptz NOT NULL,
 report_hash text NOT NULL CHECK(report_hash~'^[0-9a-f]{64}$'),
 assessment jsonb NOT NULL CHECK(octet_length(assessment::text)<=32768),
 assessment_hash text NOT NULL CHECK(assessment_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(release_id,ends_at)
);
CREATE INDEX strategy_revalidation_recent ON strategy_revalidation(ends_at DESC,release_id);
CREATE TRIGGER strategy_revalidation_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON strategy_revalidation
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_strategy_revalidation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE j research_run_job; r research_job_result; release strategy_release;
BEGIN
 SELECT * INTO STRICT j FROM research_run_job WHERE id=NEW.job_id;
 SELECT * INTO STRICT r FROM research_job_result WHERE job_id=j.id;
 SELECT * INTO STRICT release FROM strategy_release WHERE id=j.release_id;
 IF (j.period<>'revalidation' OR j.state<>'completed' OR NEW.release_id<>j.release_id OR NEW.ends_at<>j.ends_at
   OR NEW.report_hash<>r.report_hash OR NEW.assessment->>'version' IS DISTINCT FROM 'fixed_revalidation_assessment_v1'
   OR NEW.assessment->>'job_id' IS DISTINCT FROM j.id::text OR NEW.assessment->>'release_id' IS DISTINCT FROM release.id::text
   OR NEW.assessment->>'release_hash' IS DISTINCT FROM release.manifest_hash
   OR NEW.assessment->>'source_hash' IS DISTINCT FROM j.source_hash OR NEW.assessment->>'config_hash' IS DISTINCT FROM j.config_hash
   OR NEW.assessment->>'report_hash' IS DISTINCT FROM r.report_hash
   OR (NEW.assessment->>'ends_at')::timestamptz IS DISTINCT FROM j.ends_at
   OR NEW.assessment->>'dataset_hash' IS DISTINCT FROM r.report->>'dataset_hash'
   OR NEW.assessment->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.assessment->'activation' IS DISTINCT FROM 'false'::jsonb
   OR NEW.assessment->>'outcome' NOT IN ('eligible','insufficient_evidence','rejected')
   OR (NEW.assessment->'eligible'='true'::jsonb AND (
     NEW.assessment->>'outcome'<>'eligible' OR r.report->>'outcome'<>'exploratory_only'
     OR r.report->'summary'->'numeric_gate'->'outcome' IS DISTINCT FROM '"passed"'::jsonb
     OR r.report->'summary'->'numeric_gate'->'numeric_pass' IS DISTINCT FROM 'true'::jsonb
     OR NEW.assessment->'missing_reasons' IS DISTINCT FROM '[]'::jsonb
     OR NEW.assessment->'failed_reasons' IS DISTINCT FROM '[]'::jsonb))) IS NOT FALSE THEN
   RAISE EXCEPTION 'Revalidation must bind its original completed fixed-rule result; no activation';
 END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER strategy_revalidation_guard BEFORE INSERT ON strategy_revalidation
 FOR EACH ROW EXECUTE FUNCTION guard_strategy_revalidation();

REVOKE ALL ON FUNCTION guard_fixed_revalidation_job(),guard_revalidation_catalog(),guard_strategy_revalidation(),guard_revalidation_not_development() FROM PUBLIC;

-- Every future entry adapter must require this in addition to its activated
-- release, wallet/risk/position checks. It cannot grant capital or activation.
CREATE FUNCTION fixed_strategy_entry_status(identity uuid) RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=public,pg_catalog SET TimeZone='UTC' AS $$
 SELECT jsonb_build_object('release_id',identity,'eligible',coalesce((SELECT
   a.assessment->'eligible'='true' AND q.report->'qualification_eligible'='true'
     AND a.created_at BETWEEN statement_timestamp()-interval '36 hours' AND statement_timestamp()
     AND a.ends_at BETWEEN statement_timestamp()-interval '36 hours' AND statement_timestamp()
     AND a.ends_at=date_trunc('day',statement_timestamp()-interval '2 minutes')
     AND a.assessment->>'release_hash'=r.manifest_hash AND a.assessment->>'source_hash'=r.source_hash
     AND a.assessment->>'config_hash'=r.config_hash AND j.state='completed'
   FROM strategy_release r JOIN strategy_qualification q ON q.book_id=r.book_id
   JOIN strategy_revalidation a ON a.release_id=r.id JOIN research_run_job j ON j.id=a.job_id
   WHERE r.id=identity ORDER BY a.ends_at DESC LIMIT 1),false),
   'scope','current_fixed_rule_entry_gate','activation',false,'trading_authorized',false)
$$;
REVOKE ALL ON FUNCTION fixed_strategy_entry_status(uuid) FROM PUBLIC;
