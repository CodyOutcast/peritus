-- Private transport ledger. Only fixed job files; remote delivery is not a verdict.
CREATE TABLE research_job_archive (
    job_id uuid NOT NULL REFERENCES research_run_job(id),
    phase text NOT NULL CHECK(phase IN ('source','assignment','input','output')),
    name text NOT NULL,
    sha256 text NOT NULL CHECK(sha256~'^[0-9a-f]{64}$'),
    byte_size bigint NOT NULL CHECK(byte_size BETWEEN 0 AND 8589934592),
    relative_path text NOT NULL,
    stage_path text NOT NULL,
    remote_key text,
    verified_remote_at timestamptz,
    upload_attempts integer NOT NULL DEFAULT 0 CHECK(upload_attempts>=0),
    stage_pruned_at timestamptz,
    original_pruned_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(job_id,phase,name),
    CHECK((remote_key IS NULL)=(verified_remote_at IS NULL)),
    CHECK(remote_key IS NULL OR remote_key='peritus/research/job-objects/'||sha256),
    CHECK(stage_path='job-archive/objects/'||sha256)
);
CREATE INDEX research_job_archive_pending ON research_job_archive(created_at) WHERE verified_remote_at IS NULL;
CREATE TRIGGER research_job_archive_permanent BEFORE DELETE OR TRUNCATE ON research_job_archive
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_research_job_archive() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE job public.research_run_job; assignment public.research_job_assignment; result public.research_job_result;
    expected jsonb; expected_path text;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF (to_jsonb(NEW)-ARRAY['remote_key','verified_remote_at','upload_attempts','stage_pruned_at','original_pruned_at']) IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['remote_key','verified_remote_at','upload_attempts','stage_pruned_at','original_pruned_at'])
            OR NEW.upload_attempts<OLD.upload_attempts OR (OLD.remote_key IS NOT NULL AND
                (NEW.remote_key IS DISTINCT FROM OLD.remote_key OR NEW.verified_remote_at IS DISTINCT FROM OLD.verified_remote_at)) THEN
            RAISE EXCEPTION 'Job archive identity and verified delivery are immutable';
        END IF;
        IF (NEW.stage_pruned_at IS NOT NULL OR NEW.original_pruned_at IS NOT NULL) AND NEW.verified_remote_at IS NULL THEN
            RAISE EXCEPTION 'Unarchived job bytes must remain pinned'; END IF;
        RETURN NEW;
    ELSIF NEW.remote_key IS NOT NULL OR NEW.upload_attempts<>0 OR NEW.stage_pruned_at IS NOT NULL OR NEW.original_pruned_at IS NOT NULL THEN
        RAISE EXCEPTION 'Job archive delivery starts unverified';
    END IF;
    SELECT * INTO STRICT job FROM public.research_run_job WHERE id=NEW.job_id;
    IF NEW.phase='source' THEN
        IF NEW.name<>'source.tar.gz' OR NEW.sha256<>job.source_hash OR NEW.byte_size>33554432 THEN
            RAISE EXCEPTION 'Queued archive requires its original source'; END IF;
        expected_path=job.source_path;
    ELSIF NEW.phase='assignment' THEN
        SELECT * INTO STRICT assignment FROM public.research_job_assignment WHERE job_id=job.id;
        IF NEW.name<>'catalog.json' OR NEW.byte_size>134217729 THEN RAISE EXCEPTION 'Invalid catalog archive'; END IF;
        expected_path='research/jobs/'||job.id||'/catalog.json';
    ELSE
        SELECT * INTO STRICT assignment FROM public.research_job_assignment WHERE job_id=job.id;
        IF NEW.phase='input' THEN
            expected=assignment.inputs->NEW.name;
            expected_path='research/jobs/'||job.id||'/input/'||NEW.name;
        ELSE
            SELECT * INTO STRICT result FROM public.research_job_result WHERE job_id=job.id;
            expected=result.outputs->NEW.name;
            expected_path='research/jobs/'||job.id||'/attempts/'||result.ordinal||'/output/'||NEW.name;
        END IF;
        IF expected IS NULL OR expected->>'sha256' IS DISTINCT FROM NEW.sha256
            OR (expected->>'byte_size')::bigint IS DISTINCT FROM NEW.byte_size THEN
            RAISE EXCEPTION 'Archive does not bind the original input or sealed output'; END IF;
    END IF;
    IF NEW.relative_path<>expected_path THEN RAISE EXCEPTION 'Job restore path is fixed by its identity'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER research_job_archive_guard BEFORE INSERT OR UPDATE ON research_job_archive
    FOR EACH ROW EXECUTE FUNCTION guard_research_job_archive();
