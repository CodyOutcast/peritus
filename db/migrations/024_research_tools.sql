-- Fixed trusted research tools; model identities receive no direct write access.
CREATE TABLE research_tool_call (
    id uuid PRIMARY KEY,
    action text NOT NULL CHECK(action IN ('search_catalog','read_candidate','register_candidate','submit_run',
        'read_job','read_run','record_note','read_notes','propose_advancement','read_source')),
    request jsonb NOT NULL CHECK(octet_length(request::text)<=16384 AND jsonb_typeof(request)='object'),
    request_hash text NOT NULL CHECK(request_hash~'^[0-9a-f]{64}$'),
    result jsonb NOT NULL CHECK(octet_length(result::text)<=65536 AND jsonb_typeof(result)='object'),
    result_hash text NOT NULL CHECK(result_hash~'^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK(request->>'action'=action),
    CHECK(result->'trading_authorized'='false'::jsonb AND result->'qualification_eligible'='false'::jsonb)
);
CREATE TRIGGER research_tool_call_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_tool_call
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TABLE research_note (
    id uuid PRIMARY KEY,
    tool_call_id uuid NOT NULL UNIQUE REFERENCES research_tool_call(id) DEFERRABLE INITIALLY DEFERRED,
    idea_id uuid NOT NULL REFERENCES alpha_idea(id),
    variant_id uuid REFERENCES strategy_variant(id),run_id uuid REFERENCES research_run(id),
    kind text NOT NULL CHECK(kind IN ('hypothesis','finding','falsifier','limitation','source_review')),
    text text NOT NULL CHECK(length(text) BETWEEN 10 AND 4000),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER research_note_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_note
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TABLE research_advancement_proposal (
    id uuid PRIMARY KEY,
    tool_call_id uuid NOT NULL UNIQUE REFERENCES research_tool_call(id) DEFERRABLE INITIALLY DEFERRED,
    run_id uuid NOT NULL REFERENCES research_run(id),
    stage text NOT NULL CHECK(stage IN ('validation','calibration','combined_shadow','canary','retire')),
    rationale text NOT NULL CHECK(length(rationale) BETWEEN 20 AND 2000),
    report_sha256 text NOT NULL CHECK(report_sha256~'^[0-9a-f]{64}$'),
    scope text NOT NULL DEFAULT 'proposal_only' CHECK(scope='proposal_only'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER research_advancement_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_advancement_proposal
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TABLE research_run_job (
    id uuid PRIMARY KEY,
    variant_id uuid NOT NULL REFERENCES strategy_variant(id),batch_id uuid NOT NULL REFERENCES research_batch(id),
    period text NOT NULL CHECK(period IN ('development','calibration')),
    config_hash text NOT NULL CHECK(config_hash~'^[0-9a-f]{64}$'),
    source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
    source_path text NOT NULL CHECK(source_path~'^research/requests/[0-9a-f]{64}/source.tar.gz$'),
    begins_at timestamptz NOT NULL,ends_at timestamptz NOT NULL,ready_at timestamptz NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','technical_failure','completed','cancelled')),
    attempt integer NOT NULL DEFAULT 0 CHECK(attempt BETWEEN 0 AND 2),
    run_id uuid REFERENCES research_run(id),error_code text CHECK(error_code~'^[A-Za-z][A-Za-z0-9_]{0,99}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),finished_at timestamptz,
    UNIQUE(variant_id,batch_id,period,source_hash),
    CHECK((state IN ('queued','running'))=(finished_at IS NULL)),
    CHECK(state<>'completed' OR run_id IS NOT NULL),
    CHECK((state='technical_failure')=(error_code IS NOT NULL))
);
CREATE TRIGGER research_run_job_permanent BEFORE DELETE OR TRUNCATE ON research_run_job
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE UNIQUE INDEX research_run_job_serial ON research_run_job((true)) WHERE state='running';
CREATE TABLE research_source_reference (
    id uuid PRIMARY KEY,
    url text NOT NULL CHECK(length(url)<=2048 AND url~'^https://[a-zA-Z0-9.-]+(:443)?/' AND url!~'[@?#]'),
    title text NOT NULL CHECK(length(title) BETWEEN 3 AND 200),
    claim text NOT NULL CHECK(length(claim) BETWEEN 10 AND 2000),
    excerpt text NOT NULL CHECK(octet_length(excerpt)<=16384),
    sha256 text NOT NULL CHECK(sha256~'^[0-9a-f]{64}$'),
    content bytea NOT NULL CHECK(octet_length(content)<=2097152 AND encode(sha256(content),'hex')=sha256),
    retrieved_at timestamptz NOT NULL CHECK(retrieved_at<=clock_timestamp()),
    UNIQUE(url,sha256)
);
CREATE TRIGGER research_source_reference_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_source_reference
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_research_tool_record() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE variant public.strategy_variant; batch public.research_batch; run public.research_run;
BEGIN
    IF TG_TABLE_NAME='research_tool_call' THEN
        IF NEW.request->>'action' IS DISTINCT FROM NEW.action
            OR NEW.result->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
            OR NEW.result->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
            OR NEW.result->>'action' IS DISTINCT FROM NEW.action THEN RAISE EXCEPTION 'Research tools cannot publish authority'; END IF;
    ELSIF TG_TABLE_NAME='research_note' THEN
        IF NEW.variant_id IS NOT NULL THEN
            SELECT * INTO STRICT variant FROM public.strategy_variant WHERE id=NEW.variant_id;
            IF variant.idea_id<>NEW.idea_id THEN RAISE EXCEPTION 'Note belongs to another idea'; END IF;
        END IF;
        IF NEW.run_id IS NOT NULL THEN
            SELECT * INTO STRICT run FROM public.research_run WHERE id=NEW.run_id;
            SELECT * INTO STRICT variant FROM public.strategy_variant WHERE id=run.variant_id;
            IF run.state<>'completed' OR variant.idea_id<>NEW.idea_id
                OR (NEW.variant_id IS NOT NULL AND NEW.variant_id<>run.variant_id) THEN RAISE EXCEPTION 'Note requires its own published run'; END IF;
        END IF;
    ELSIF TG_TABLE_NAME='research_advancement_proposal' THEN
        SELECT * INTO STRICT run FROM public.research_run WHERE id=NEW.run_id;
        IF run.state<>'completed' OR (run.kind NOT IN ('portfolio_replay','replay_study') AND NOT (run.kind='factor_screen' AND NEW.stage='retire')) THEN
            RAISE EXCEPTION 'Advancement proposal requires completed deterministic book evidence'; END IF;
        IF NOT EXISTS(SELECT FROM public.research_artifact WHERE run_id=run.id AND name='report.json' AND sha256=NEW.report_sha256) THEN
            RAISE EXCEPTION 'Advancement proposal requires its exact published report'; END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER research_tool_call_guard BEFORE INSERT ON research_tool_call FOR EACH ROW EXECUTE FUNCTION guard_research_tool_record();
CREATE TRIGGER research_note_guard BEFORE INSERT ON research_note FOR EACH ROW EXECUTE FUNCTION guard_research_tool_record();
CREATE TRIGGER research_advancement_guard BEFORE INSERT ON research_advancement_proposal FOR EACH ROW EXECUTE FUNCTION guard_research_tool_record();
-- Effects are inserted before their receipt in one transaction. Check the
-- exact typed request at commit, rather than accepting an unrelated receipt.
CREATE FUNCTION guard_research_tool_effect() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE receipt public.research_tool_call;
BEGIN
    SELECT * INTO STRICT receipt FROM public.research_tool_call WHERE id=NEW.tool_call_id;
    IF TG_TABLE_NAME='research_note' THEN
        IF receipt.action<>'record_note' OR receipt.request->>'idea_id' IS DISTINCT FROM NEW.idea_id::text
            OR receipt.request->>'variant_id' IS DISTINCT FROM NEW.variant_id::text
            OR receipt.request->>'run_id' IS DISTINCT FROM NEW.run_id::text
            OR receipt.request->>'kind' IS DISTINCT FROM NEW.kind OR receipt.request->>'text' IS DISTINCT FROM NEW.text
            OR receipt.result->'data'->>'note_id' IS DISTINCT FROM NEW.id::text THEN
            RAISE EXCEPTION 'Research note must match its exact tool receipt';
        END IF;
    ELSE
        IF receipt.action<>'propose_advancement' OR receipt.request->>'run_id' IS DISTINCT FROM NEW.run_id::text
            OR receipt.request->>'stage' IS DISTINCT FROM NEW.stage OR receipt.request->>'rationale' IS DISTINCT FROM NEW.rationale
            OR receipt.result->'data'->>'proposal_id' IS DISTINCT FROM NEW.id::text
            OR receipt.result->'data'->>'report_sha256' IS DISTINCT FROM NEW.report_sha256 THEN
            RAISE EXCEPTION 'Advancement proposal must match its exact tool receipt';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER research_note_receipt AFTER INSERT ON research_note DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION guard_research_tool_effect();
CREATE CONSTRAINT TRIGGER research_advancement_receipt AFTER INSERT ON research_advancement_proposal DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION guard_research_tool_effect();
CREATE FUNCTION guard_research_run_job() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE variant public.strategy_variant; batch public.research_batch; run public.research_run;
BEGIN
    SELECT * INTO STRICT variant FROM public.strategy_variant WHERE id=NEW.variant_id;
    SELECT * INTO STRICT batch FROM public.research_batch WHERE id=NEW.batch_id;
    IF variant.legacy OR variant.idea_id<>batch.idea_id OR variant.config_hash<>NEW.config_hash
        OR variant.config->>'cost_model' IS DISTINCT FROM 'native_sol_rank_budget_v2'
        OR variant.config->>'account_currency' IS DISTINCT FROM 'SOL'
        OR (variant.config->>'kind'='replay_study' AND variant.config->>'selection_role' IS DISTINCT FROM 'candidate')
        OR NOT EXISTS(SELECT FROM public.strategy_trial WHERE batch_id=batch.id AND variant_id=variant.id)
        OR NEW.begins_at<>batch.starts_at
        OR NEW.ends_at<>(CASE WHEN NEW.period='development' THEN batch.development_end ELSE batch.validation_end END)
        OR NEW.ready_at<>NEW.ends_at+interval '2 minutes'
        OR NEW.source_path<>'research/requests/'||NEW.source_hash||'/source.tar.gz' THEN
        RAISE EXCEPTION 'Research job requires one counted SOL configuration and exact anchored source/period';
    END IF;
    IF TG_OP='UPDATE' THEN
        IF (to_jsonb(NEW)-ARRAY['state','attempt','run_id','error_code','finished_at']) IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['state','attempt','run_id','error_code','finished_at'])
            OR OLD.state IN ('completed','cancelled') OR (OLD.run_id IS NOT NULL AND NEW.run_id IS DISTINCT FROM OLD.run_id)
            OR (OLD.run_id IS NULL AND NEW.run_id IS NOT NULL AND NEW.state<>'running')
            OR (NEW.state='running' AND NOT (
                (OLD.state IN ('queued','technical_failure') AND NEW.attempt=OLD.attempt+1 AND NEW.attempt<=2 AND NEW.ready_at<=clock_timestamp())
                OR (OLD.state='running' AND OLD.run_id IS NULL AND NEW.run_id IS NOT NULL AND NEW.attempt=OLD.attempt)))
            OR (NEW.state<>'running' AND NEW.attempt<>OLD.attempt)
            OR (OLD.state='running' AND NEW.state NOT IN ('running','technical_failure','completed','cancelled'))
            OR (OLD.state IN ('queued','technical_failure') AND NEW.state NOT IN ('running','cancelled')) THEN
            RAISE EXCEPTION 'Research job identity, bounded attempts and assigned result are immutable';
        END IF;
    ELSIF NEW.state<>'queued' OR NEW.attempt<>0 OR NEW.run_id IS NOT NULL OR NEW.finished_at IS NOT NULL OR NEW.error_code IS NOT NULL THEN
        RAISE EXCEPTION 'Research job begins queued before execution';
    END IF;
    IF NEW.run_id IS NOT NULL THEN
        SELECT * INTO STRICT run FROM public.research_run WHERE id=NEW.run_id;
        IF run.variant_id IS DISTINCT FROM variant.id OR run.batch_id IS DISTINCT FROM batch.id
            OR run.source_hash<>NEW.source_hash OR run.config_hash<>NEW.config_hash
            OR (NEW.state='completed' AND run.state<>'completed') THEN RAISE EXCEPTION 'Research job cannot change its assigned computation'; END IF;
    END IF;
    NEW.finished_at=CASE WHEN NEW.state IN ('queued','running') THEN NULL ELSE clock_timestamp() END;
    RETURN NEW;
END $$;
CREATE TRIGGER research_run_job_guard BEFORE INSERT OR UPDATE ON research_run_job FOR EACH ROW EXECUTE FUNCTION guard_research_run_job();
