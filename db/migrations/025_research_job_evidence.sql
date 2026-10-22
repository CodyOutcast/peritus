-- Private original assignment and sealed output; no model or funding authority.
CREATE TABLE research_job_assignment (
    job_id uuid PRIMARY KEY REFERENCES research_run_job(id),
    catalog jsonb NOT NULL CHECK(jsonb_typeof(catalog)='object' AND octet_length(catalog::text)<=134217728),
    catalog_hash text NOT NULL CHECK(catalog_hash~'^[0-9a-f]{64}$'),
    catalog_byte_size bigint NOT NULL CHECK(catalog_byte_size BETWEEN 1 AND 134217728),
    dataset_hash text CHECK(dataset_hash~'^[0-9a-f]{64}$'),
    inputs jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK((dataset_hash IS NULL)=(inputs IS NULL))
);
CREATE TRIGGER research_job_assignment_permanent BEFORE DELETE OR TRUNCATE ON research_job_assignment
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TABLE research_job_result (
    job_id uuid PRIMARY KEY REFERENCES research_job_assignment(job_id),
    run_id uuid NOT NULL REFERENCES research_run(id),
    report jsonb NOT NULL CHECK(jsonb_typeof(report)='object' AND octet_length(report::text)<=16777216),
    report_hash text NOT NULL CHECK(report_hash~'^[0-9a-f]{64}$'),
    outputs jsonb NOT NULL,
    ordinal integer NOT NULL CHECK(ordinal BETWEEN 1 AND 2),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER research_job_result_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_job_result
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_research_job_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE job public.research_run_job; assignment public.research_job_assignment; run public.research_run;
    file_name text; metadata jsonb; expected text[];
BEGIN
    IF TG_TABLE_NAME='research_run_job' THEN
        IF EXISTS(SELECT FROM public.research_job_result WHERE job_id=OLD.id)
            AND (NEW.state NOT IN ('running','completed') OR NEW.attempt<>OLD.attempt) THEN
            RAISE EXCEPTION 'Sealed research output awaits publication without another attempt';
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO STRICT job FROM public.research_run_job WHERE id=NEW.job_id;
    IF job.state<>'running' THEN RAISE EXCEPTION 'Job evidence requires the running original assignment'; END IF;
    IF TG_TABLE_NAME='research_job_assignment' THEN
        IF TG_OP='UPDATE' AND ((to_jsonb(NEW)-ARRAY['dataset_hash','inputs']) IS DISTINCT FROM
            (to_jsonb(OLD)-ARRAY['dataset_hash','inputs']) OR OLD.inputs IS NOT NULL OR NEW.inputs IS NULL) THEN
            RAISE EXCEPTION 'Original job catalog and audited inputs are immutable';
        END IF;
        IF NEW.catalog->>'version' IS DISTINCT FROM 'queued_development_catalog_v1'
            OR NEW.catalog->>'job_id' IS DISTINCT FROM job.id::text
            OR NEW.catalog->>'source_hash' IS DISTINCT FROM job.source_hash
            OR NEW.catalog->>'config_hash' IS DISTINCT FROM job.config_hash
            OR NEW.catalog->>'period' IS DISTINCT FROM job.period
            OR (NEW.catalog->>'begins_at')::timestamptz IS DISTINCT FROM job.begins_at
            OR (NEW.catalog->>'ends_at')::timestamptz IS DISTINCT FROM job.ends_at
            OR jsonb_typeof(NEW.catalog->'records') IS DISTINCT FROM 'array'
            OR jsonb_typeof(NEW.catalog->'gaps') IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'Job catalog must bind its original source and anchored period';
        END IF;
        IF NEW.inputs IS NULL THEN RETURN NEW; END IF;
        metadata=NEW.inputs;expected=ARRAY['manifest.json','rounds.jsonl.gz','source.tar.gz','spec.json'];
        IF metadata->'source.tar.gz'->>'sha256' IS DISTINCT FROM job.source_hash THEN
            RAISE EXCEPTION 'Job input source cannot change'; END IF;
    ELSE
        SELECT * INTO STRICT assignment FROM public.research_job_assignment WHERE job_id=NEW.job_id;
        SELECT * INTO STRICT run FROM public.research_run WHERE id=NEW.run_id;
        IF assignment.dataset_hash IS NULL OR NEW.run_id IS DISTINCT FROM job.run_id OR NEW.ordinal<>job.attempt
            OR run.config_hash<>job.config_hash OR run.source_hash<>job.source_hash
            OR run.variant_id IS DISTINCT FROM job.variant_id OR run.batch_id IS DISTINCT FROM job.batch_id
            OR run.dataset_hash<>assignment.dataset_hash
            OR NEW.report->>'source_hash' IS DISTINCT FROM job.source_hash
            OR NEW.report->>'config_hash' IS DISTINCT FROM job.config_hash
            OR NEW.report->>'dataset_hash' IS DISTINCT FROM assignment.dataset_hash
            OR NEW.report->>'kind' IS DISTINCT FROM run.kind
            OR coalesce(NEW.report->>'outcome','') NOT IN ('insufficient_evidence','exploratory_only')
            OR NEW.report->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'execution_pnl' IS DISTINCT FROM 'null'::jsonb THEN
            RAISE EXCEPTION 'Sealed output requires its exact research-only job/run/inputs';
        END IF;
        metadata=NEW.outputs;expected=ARRAY['acceptance.json','decisions.jsonl.gz','report.json'];
    END IF;
    IF jsonb_typeof(metadata) IS DISTINCT FROM 'object' OR (SELECT array_agg(key ORDER BY key) FROM jsonb_object_keys(metadata) key) IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'Job artifact set is incomplete'; END IF;
    FOR file_name IN SELECT jsonb_object_keys(metadata) LOOP
        IF jsonb_typeof(metadata->file_name) IS DISTINCT FROM 'object'
            OR metadata->file_name->>'sha256' IS NULL OR metadata->file_name->>'sha256'!~'^[0-9a-f]{64}$'
            OR jsonb_typeof(metadata->file_name->'byte_size') IS DISTINCT FROM 'number'
            OR metadata->file_name->>'byte_size'!~'^[0-9]{1,10}$'
            OR (metadata->file_name->>'byte_size')::bigint>(CASE WHEN file_name='rounds.jsonl.gz' THEN 8589934592 ELSE 67108864 END) THEN
            RAISE EXCEPTION 'Job artifact checksum/size rejected'; END IF;
    END LOOP;
    RETURN NEW;
END $$;
CREATE TRIGGER research_job_assignment_guard BEFORE INSERT OR UPDATE ON research_job_assignment
    FOR EACH ROW EXECUTE FUNCTION guard_research_job_evidence();
CREATE TRIGGER research_job_result_guard BEFORE INSERT ON research_job_result
    FOR EACH ROW EXECUTE FUNCTION guard_research_job_evidence();
CREATE TRIGGER research_run_job_result_guard BEFORE UPDATE ON research_run_job
    FOR EACH ROW EXECUTE FUNCTION guard_research_job_evidence();
