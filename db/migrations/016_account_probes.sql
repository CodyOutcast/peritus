-- Quote-bound independent RPC evidence; no financial or signing authority.
CREATE TABLE execution_account_probe (
    id uuid PRIMARY KEY,
    request_id uuid NOT NULL REFERENCES jupiter_request(id),
    wallet text NOT NULL,
    ordinal integer NOT NULL CHECK(ordinal BETWEEN 1 AND 3),
    build_hash text NOT NULL CHECK(build_hash~'^[0-9a-f]{64}$'),
    review_hash text NOT NULL CHECK(review_hash~'^[0-9a-f]{64}$'),
    limits jsonb NOT NULL,
    state text NOT NULL CHECK(state IN ('running','technical_failure','rejected','completed')),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(), finished_at timestamptz,
    retry_at timestamptz,
    error_code text CHECK(error_code~'^[A-Za-z][A-Za-z0-9_]{0,99}$'),
    packet jsonb CHECK(octet_length(packet::text)<=4194304),
    packet_hash text CHECK(packet_hash~'^[0-9a-f]{64}$'),
    report jsonb CHECK(octet_length(report::text)<=524288),
    report_hash text CHECK(report_hash~'^[0-9a-f]{64}$'),
    UNIQUE(request_id,ordinal),
    CHECK((state='running')=(finished_at IS NULL)),
    CHECK((packet IS NULL)=(packet_hash IS NULL)), CHECK((report IS NULL)=(report_hash IS NULL)),
    CHECK((state='completed')=(report IS NOT NULL)),
    CHECK(state<>'completed' OR (packet IS NOT NULL AND error_code IS NULL)),
    CHECK(state NOT IN ('technical_failure','rejected') OR error_code IS NOT NULL)
);
CREATE UNIQUE INDEX execution_probe_terminal ON execution_account_probe(request_id) WHERE state IN ('rejected','completed');
CREATE UNIQUE INDEX execution_probe_wallet ON execution_account_probe(wallet) WHERE state='running';
CREATE TRIGGER execution_probe_permanent BEFORE DELETE OR TRUNCATE ON execution_account_probe
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_execution_probe() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE request public.jupiter_request; operation public.jupiter_build_operation; prior public.execution_account_probe;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Probe requires read committed isolation'; END IF;
    IF TG_OP='UPDATE' THEN
        SELECT o.* INTO STRICT operation FROM public.jupiter_build_operation o
            JOIN public.jupiter_request r ON r.operation_id=o.id WHERE r.id=NEW.request_id;
        IF OLD.state<>'running' OR NEW.state='running'
            OR (to_jsonb(NEW)-ARRAY['state','finished_at','retry_at','error_code','packet','packet_hash','report','report_hash']) IS DISTINCT FROM
               (to_jsonb(OLD)-ARRAY['state','finished_at','retry_at','error_code','packet','packet_hash','report','report_hash']) THEN
            RAISE EXCEPTION 'Probe identity and terminal evidence are immutable';
        END IF;
        IF NEW.state='completed' AND (NEW.report->>'packet_hash' IS DISTINCT FROM NEW.packet_hash
            OR NEW.report->>'build_hash' IS DISTINCT FROM NEW.build_hash
            OR NEW.report->'core_state_verified' IS DISTINCT FROM 'true'::jsonb
            OR NEW.report->'program_binaries_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'cpi_accounts_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'simulation_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'instructions_validated' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'signing_authorized' IS DISTINCT FROM 'false'::jsonb) THEN
            RAISE EXCEPTION 'Probe evidence does not grant execution authority';
        END IF;
        IF NEW.packet IS NOT NULL AND (NEW.packet->>'build_hash' IS DISTINCT FROM NEW.build_hash
            OR NEW.packet->>'order_hash' IS DISTINCT FROM operation.request_hash
            OR NEW.packet->>'version' IS DISTINCT FROM 'independent_accounts_v1'
            OR jsonb_typeof(NEW.packet->'started_at') IS DISTINCT FROM 'string'
            OR jsonb_typeof(NEW.packet->'received_at') IS DISTINCT FROM 'string'
            OR (NEW.packet->>'started_at')::timestamptz<OLD.started_at
            OR (NEW.packet->>'received_at')::timestamptz<(NEW.packet->>'started_at')::timestamptz
            OR (NEW.packet->>'received_at')::timestamptz>=operation.expires_at
            OR (NEW.packet->>'received_at')::timestamptz>(NEW.packet->>'started_at')::timestamptz+interval '10 seconds'
            OR (NEW.packet->>'received_at')::timestamptz>clock_timestamp()) THEN
            RAISE EXCEPTION 'Probe packet clocks or quote identity changed';
        END IF;
        IF NEW.report IS NOT NULL AND NEW.report->>'order_hash' IS DISTINCT FROM NEW.packet->>'order_hash' THEN
            RAISE EXCEPTION 'Probe report and packet order identities differ';
        END IF;
        NEW.finished_at=clock_timestamp();NEW.retry_at=NULL;
        IF NEW.state='technical_failure' AND NEW.ordinal<3 THEN
            NEW.retry_at=NEW.finished_at+power(2,NEW.ordinal-1)*(1+random()/4)*interval '1 second';
            IF NEW.retry_at>=operation.expires_at THEN NEW.retry_at=NULL; END IF;
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO STRICT request FROM public.jupiter_request WHERE id=NEW.request_id FOR UPDATE;
    SELECT * INTO STRICT operation FROM public.jupiter_build_operation WHERE id=request.operation_id;
    SELECT * INTO prior FROM public.execution_account_probe WHERE request_id=request.id ORDER BY ordinal DESC LIMIT 1;
    IF request.state<>'succeeded' OR request.category<>'build' OR NEW.build_hash<>request.evidence_hash
        OR NEW.wallet<>operation.wallet OR clock_timestamp()>=operation.expires_at
        OR NEW.state<>'running' OR NEW.finished_at IS NOT NULL OR NEW.retry_at IS NOT NULL OR NEW.error_code IS NOT NULL
        OR NEW.packet IS NOT NULL OR NEW.report IS NOT NULL
        OR NEW.ordinal<>coalesce(prior.ordinal,0)+1 OR coalesce(prior.ordinal,0)>=3
        OR (prior.id IS NOT NULL AND (prior.state<>'technical_failure' OR prior.retry_at IS NULL
            OR prior.retry_at>clock_timestamp() OR prior.review_hash<>NEW.review_hash OR prior.limits<>NEW.limits)) THEN
        RAISE EXCEPTION 'Probe requires original quote, frozen review and bounded technical retry';
    END IF;
    NEW.started_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_probe_guard BEFORE INSERT OR UPDATE ON execution_account_probe
    FOR EACH ROW EXECUTE FUNCTION guard_execution_probe();
