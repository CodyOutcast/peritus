-- Explicit reviewed deployment pins and private independent full-code evidence.
-- Stable program bytes are stored once, rather than copied per order forever.
CREATE TABLE execution_program_data (
    data_sha256 text PRIMARY KEY CHECK(data_sha256~'^[0-9a-f]{64}$'),
    byte_size integer NOT NULL CHECK(byte_size BETWEEN 0 AND 4194349),
    data bytea NOT NULL,
    first_observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK(octet_length(data)=byte_size AND encode(sha256(data),'hex')=data_sha256)
);
CREATE TRIGGER execution_program_data_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_program_data
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TABLE execution_program_probe (
    id uuid PRIMARY KEY,
    probe_id uuid NOT NULL REFERENCES execution_account_probe(id),
    wallet text NOT NULL,
    ordinal integer NOT NULL CHECK(ordinal BETWEEN 1 AND 3),
    review_hash text NOT NULL CHECK(review_hash~'^[0-9a-f]{64}$'),
    review jsonb NOT NULL CHECK(octet_length(review::text)<=16384),
    verifier_hash text NOT NULL CHECK(verifier_hash~'^[0-9a-f]{64}$'),
    state text NOT NULL CHECK(state IN ('running','technical_failure','rejected','completed')),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),finished_at timestamptz,retry_at timestamptz,
    error_code text CHECK(error_code~'^[A-Za-z][A-Za-z0-9_]{0,99}$'),
    packet jsonb CHECK(octet_length(packet::text)<=65536),
    packet_hash text CHECK(packet_hash~'^[0-9a-f]{64}$'),
    report jsonb CHECK(octet_length(report::text)<=65536),
    report_hash text CHECK(report_hash~'^[0-9a-f]{64}$'),
    UNIQUE(probe_id,ordinal),
    CHECK((state='running')=(finished_at IS NULL)),
    CHECK((packet IS NULL)=(packet_hash IS NULL)),CHECK((report IS NULL)=(report_hash IS NULL)),
    CHECK((state='completed')=(report IS NOT NULL)),
    CHECK(state<>'completed' OR (packet IS NOT NULL AND error_code IS NULL)),
    CHECK(state NOT IN ('technical_failure','rejected') OR error_code IS NOT NULL)
);
CREATE UNIQUE INDEX execution_program_terminal ON execution_program_probe(probe_id) WHERE state IN ('completed','rejected');
CREATE UNIQUE INDEX execution_program_wallet ON execution_program_probe(wallet) WHERE state='running';
CREATE TRIGGER execution_program_permanent BEFORE DELETE OR TRUNCATE ON execution_program_probe
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_execution_program() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source public.execution_account_probe; prior public.execution_program_probe; expires timestamptz;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Program review requires read committed isolation'; END IF;
    SELECT * INTO STRICT source FROM public.execution_account_probe WHERE id=NEW.probe_id FOR UPDATE;
    expires=(source.report->>'valid_until')::timestamptz;
    IF TG_OP='UPDATE' THEN
        IF OLD.state<>'running' OR NEW.state='running'
            OR (to_jsonb(NEW)-ARRAY['state','finished_at','retry_at','error_code','packet','packet_hash','report','report_hash']) IS DISTINCT FROM
               (to_jsonb(OLD)-ARRAY['state','finished_at','retry_at','error_code','packet','packet_hash','report','report_hash']) THEN
            RAISE EXCEPTION 'Program probe identity and terminal evidence are immutable';
        END IF;
        IF NEW.packet IS NOT NULL AND (NEW.packet->>'version' IS DISTINCT FROM 'independent_program_code_ref_v1'
            OR jsonb_typeof(NEW.packet->'full_packet_hash') IS DISTINCT FROM 'string'
            OR NOT (NEW.packet->>'full_packet_hash'~'^[0-9a-f]{64}$')
            OR jsonb_typeof(NEW.packet->'bank'->'keys') IS DISTINCT FROM 'array'
            OR jsonb_typeof(NEW.packet->'bank'->'values') IS DISTINCT FROM 'array'
            OR jsonb_array_length(NEW.packet->'bank'->'keys') NOT BETWEEN 1 AND 16
            OR jsonb_array_length(NEW.packet->'bank'->'keys')<>jsonb_array_length(NEW.packet->'bank'->'values')
            OR NEW.packet->>'review_hash' IS DISTINCT FROM NEW.review_hash
            OR NEW.packet->>'core_packet_hash' IS DISTINCT FROM source.packet_hash
            OR NEW.packet->>'build_hash' IS DISTINCT FROM source.build_hash
            OR NEW.packet->>'order_hash' IS DISTINCT FROM source.packet->>'order_hash'
            OR jsonb_typeof(NEW.packet->'started_at') IS DISTINCT FROM 'string'
            OR jsonb_typeof(NEW.packet->'received_at') IS DISTINCT FROM 'string'
            OR (NEW.packet->>'started_at')::timestamptz<OLD.started_at
            OR (NEW.packet->>'received_at')::timestamptz<(NEW.packet->>'started_at')::timestamptz
            OR (NEW.packet->>'received_at')::timestamptz>=expires
            OR (NEW.packet->>'received_at')::timestamptz>clock_timestamp()) THEN
            RAISE EXCEPTION 'Program packet source bindings or original clocks changed';
        END IF;
        IF NEW.packet IS NOT NULL AND EXISTS(SELECT FROM jsonb_array_elements(NEW.packet->'bank'->'values') value
            WHERE jsonb_typeof(value->'data_ref') IS DISTINCT FROM 'string' OR value ? 'data'
                OR NOT EXISTS(SELECT FROM public.execution_program_data d WHERE d.data_sha256=value->>'data_ref'
                    AND d.byte_size=(value->>'space')::integer)) THEN
            RAISE EXCEPTION 'Program packet requires immutable checksum-verified byte references';
        END IF;
        IF NEW.report IS NOT NULL AND (NEW.report->>'version' IS DISTINCT FROM 'program_deployment_review_v1'
            OR NEW.report->>'packet_hash' IS DISTINCT FROM NEW.packet_hash
            OR NEW.report->>'full_packet_hash' IS DISTINCT FROM NEW.packet->>'full_packet_hash'
            OR NEW.report->>'review_hash' IS DISTINCT FROM NEW.review_hash
            OR NEW.report->>'core_packet_hash' IS DISTINCT FROM source.packet_hash
            OR NEW.report->>'build_hash' IS DISTINCT FROM source.build_hash
            OR NEW.report->>'order_hash' IS DISTINCT FROM source.packet->>'order_hash'
            OR NEW.report->>'valid_until' IS DISTINCT FROM source.report->>'valid_until'
            OR NEW.report->>'verifier_hash' IS DISTINCT FROM NEW.verifier_hash
            OR NEW.report->>'review_evidence_hash' IS DISTINCT FROM NEW.review->>'review_evidence_hash'
            OR NEW.report->>'observed_at' IS DISTINCT FROM NEW.packet->>'received_at'
            OR NEW.report->'slot' IS DISTINCT FROM NEW.packet->'bank'->'slot'
            OR NEW.report->'bpf_binary_identities_verified' IS DISTINCT FROM 'true'::jsonb
            OR NEW.report->'native_runtime_binary_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'program_binaries_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'cpi_accounts_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'effects_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'instructions_validated' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'simulation_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
            OR NEW.report->'submission_authorized' IS DISTINCT FROM 'false'::jsonb) THEN
            RAISE EXCEPTION 'Deployment identity cannot grant execution or native runtime authority';
        END IF;
        NEW.finished_at=clock_timestamp();NEW.retry_at=NULL;
        IF NEW.state='technical_failure' AND NEW.ordinal<3 THEN
            NEW.retry_at=NEW.finished_at+power(2,NEW.ordinal-1)*(1+random()/4)*interval '1 second';
            IF NEW.retry_at>=expires THEN NEW.retry_at=NULL; END IF;
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO prior FROM public.execution_program_probe WHERE probe_id=source.id ORDER BY ordinal DESC LIMIT 1;
    IF source.state<>'completed' OR NEW.wallet<>source.wallet OR expires IS NULL OR clock_timestamp()>=expires
        OR NEW.review->>'version' IS DISTINCT FROM 'reviewed_program_deployments_v1'
        OR NEW.review->>'genesis_hash' IS DISTINCT FROM '5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d'
        OR jsonb_typeof(NEW.review->'reviewed_at') IS DISTINCT FROM 'string'
        OR (NEW.review->>'reviewed_at')::timestamptz>clock_timestamp()
        OR jsonb_typeof(NEW.review->'pins') IS DISTINCT FROM 'object' OR NEW.review->'pins'='{}'::jsonb
        OR NEW.state<>'running' OR NEW.finished_at IS NOT NULL OR NEW.retry_at IS NOT NULL OR NEW.error_code IS NOT NULL
        OR NEW.packet IS NOT NULL OR NEW.report IS NOT NULL
        OR NEW.ordinal<>coalesce(prior.ordinal,0)+1 OR coalesce(prior.ordinal,0)>=3
        OR (prior.id IS NOT NULL AND (prior.state<>'technical_failure' OR prior.retry_at IS NULL OR prior.retry_at>clock_timestamp()
            OR prior.review_hash<>NEW.review_hash OR prior.review<>NEW.review OR prior.verifier_hash<>NEW.verifier_hash)) THEN
        RAISE EXCEPTION 'Program review requires frozen explicit pins, original source and bounded technical retry';
    END IF;
    NEW.started_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_program_guard BEFORE INSERT OR UPDATE ON execution_program_probe
    FOR EACH ROW EXECUTE FUNCTION guard_execution_program();
