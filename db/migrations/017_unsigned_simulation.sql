-- Diagnostic unsigned simulations only; no fill or signing authority.
CREATE TABLE execution_simulation_attempt (
    id uuid PRIMARY KEY,
    probe_id uuid NOT NULL REFERENCES execution_account_probe(id),
    wallet text NOT NULL,
    ordinal integer NOT NULL CHECK(ordinal BETWEEN 1 AND 3),
    candidate_hash text NOT NULL CHECK(candidate_hash~'^[0-9a-f]{64}$'),
    review_hash text NOT NULL CHECK(review_hash~'^[0-9a-f]{64}$'),
    prepared jsonb NOT NULL CHECK(octet_length(prepared::text)<=65536),
    maximum_network_fee_lamports bigint NOT NULL CHECK(maximum_network_fee_lamports BETWEEN 1 AND 100000000),
    state text NOT NULL CHECK(state IN ('running','technical_failure','rejected','completed')),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),finished_at timestamptz,retry_at timestamptz,
    error_code text CHECK(error_code~'^[A-Za-z][A-Za-z0-9_]{0,99}$'),
    diagnostic jsonb CHECK(octet_length(diagnostic::text)<=4194304),
    diagnostic_hash text CHECK(diagnostic_hash~'^[0-9a-f]{64}$'),
    UNIQUE(probe_id,ordinal),
    CHECK((state='running')=(finished_at IS NULL)),
    CHECK((diagnostic IS NULL)=(diagnostic_hash IS NULL)),
    CHECK(state<>'completed' OR (diagnostic IS NOT NULL AND error_code IS NULL)),
    CHECK(state NOT IN ('technical_failure','rejected') OR error_code IS NOT NULL)
);
CREATE UNIQUE INDEX execution_simulation_terminal ON execution_simulation_attempt(probe_id) WHERE state IN ('completed','rejected');
CREATE UNIQUE INDEX execution_simulation_wallet ON execution_simulation_attempt(wallet) WHERE state='running';
CREATE TRIGGER execution_simulation_permanent BEFORE DELETE OR TRUNCATE ON execution_simulation_attempt
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_execution_simulation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE probe public.execution_account_probe; prior public.execution_simulation_attempt; expires timestamptz;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Simulation requires read committed isolation'; END IF;
    IF TG_OP='UPDATE' THEN
        IF OLD.state<>'running' OR NEW.state='running'
            OR (to_jsonb(NEW)-ARRAY['state','finished_at','retry_at','error_code','diagnostic','diagnostic_hash']) IS DISTINCT FROM
               (to_jsonb(OLD)-ARRAY['state','finished_at','retry_at','error_code','diagnostic','diagnostic_hash']) THEN
            RAISE EXCEPTION 'Simulation identity and terminal evidence are immutable';
        END IF;
        IF NEW.diagnostic IS NOT NULL AND (NEW.diagnostic->>'candidate_hash' IS DISTINCT FROM NEW.candidate_hash
            OR NEW.diagnostic->>'version' IS DISTINCT FROM 'unsigned_simulation_diagnostic_v1'
            OR NEW.diagnostic->>'order_hash' IS DISTINCT FROM NEW.prepared->>'order_hash'
            OR NEW.diagnostic->>'build_hash' IS DISTINCT FROM NEW.prepared->>'build_hash'
            OR NEW.diagnostic->>'packet_hash' IS DISTINCT FROM NEW.prepared->>'packet_hash'
            OR NEW.diagnostic->'program_binaries_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'cpi_accounts_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'effects_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'simulation_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
            OR jsonb_typeof(NEW.diagnostic->'started_at') IS DISTINCT FROM 'string'
            OR jsonb_typeof(NEW.diagnostic->'received_at') IS DISTINCT FROM 'string'
            OR (NEW.diagnostic->>'started_at')::timestamptz<OLD.started_at
            OR (NEW.diagnostic->>'received_at')::timestamptz<(NEW.diagnostic->>'started_at')::timestamptz
            OR (NEW.diagnostic->>'received_at')::timestamptz>clock_timestamp()
            OR (NEW.diagnostic->>'received_at')::timestamptz>=(NEW.prepared->>'valid_until')::timestamptz) THEN
            RAISE EXCEPTION 'Simulation diagnostic cannot grant execution authority or change timing';
        END IF;
        IF NEW.state='completed' AND (NEW.diagnostic->'result'->'node_simulation_succeeded' IS DISTINCT FROM 'true'::jsonb
            OR NEW.diagnostic->'trace_analysis'->'binding_failures' IS DISTINCT FROM '[]'::jsonb
            OR jsonb_typeof(NEW.diagnostic->'trace_analysis'->'bound_pump_calls') IS DISTINCT FROM 'array'
            OR jsonb_array_length(NEW.diagnostic->'trace_analysis'->'bound_pump_calls')<>1) THEN
            RAISE EXCEPTION 'Completed diagnostic requires one bound Pump call and a successful node result';
        END IF;
        NEW.finished_at=clock_timestamp();NEW.retry_at=NULL;
        IF NEW.state='technical_failure' AND NEW.ordinal<3 THEN
            NEW.retry_at=NEW.finished_at+power(2,NEW.ordinal-1)*(1+random()/4)*interval '1 second';
            IF NEW.retry_at>=(NEW.prepared->>'valid_until')::timestamptz THEN NEW.retry_at=NULL; END IF;
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO STRICT probe FROM public.execution_account_probe WHERE id=NEW.probe_id FOR UPDATE;
    SELECT * INTO prior FROM public.execution_simulation_attempt WHERE probe_id=probe.id ORDER BY ordinal DESC LIMIT 1;
    expires=(NEW.prepared->>'valid_until')::timestamptz;
    IF probe.state<>'completed' OR NEW.wallet<>probe.wallet OR NEW.state<>'running'
        OR NEW.prepared->>'version' IS DISTINCT FROM 'unsigned_v0_candidate_v1'
        OR NEW.prepared->>'packet_hash' IS DISTINCT FROM probe.packet_hash
        OR NEW.prepared->>'build_hash' IS DISTINCT FROM probe.build_hash
        OR NEW.prepared->>'order_hash' IS DISTINCT FROM probe.packet->>'order_hash'
        OR NEW.prepared->>'core_report_hash' IS DISTINCT FROM probe.report_hash
        OR NEW.prepared->'program_binaries_verified' IS DISTINCT FROM 'false'::jsonb
        OR NEW.prepared->'cpi_accounts_verified' IS DISTINCT FROM 'false'::jsonb
        OR NEW.prepared->'instructions_validated' IS DISTINCT FROM 'false'::jsonb
        OR NEW.prepared->'simulation_verified' IS DISTINCT FROM 'false'::jsonb
        OR NEW.prepared->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
        OR NEW.prepared->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
        OR NEW.prepared->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
        OR expires IS NULL OR expires<> (probe.report->>'valid_until')::timestamptz OR clock_timestamp()>=expires
        OR NEW.ordinal<>coalesce(prior.ordinal,0)+1 OR coalesce(prior.ordinal,0)>=3
        OR NEW.finished_at IS NOT NULL OR NEW.retry_at IS NOT NULL OR NEW.error_code IS NOT NULL OR NEW.diagnostic IS NOT NULL
        OR (prior.id IS NOT NULL AND (prior.state<>'technical_failure' OR prior.retry_at IS NULL OR prior.retry_at>clock_timestamp()
            OR NEW.review_hash<>prior.review_hash OR NEW.candidate_hash<>prior.candidate_hash OR NEW.prepared<>prior.prepared
            OR NEW.maximum_network_fee_lamports<>prior.maximum_network_fee_lamports)) THEN
        RAISE EXCEPTION 'Simulation requires one fresh probe, frozen unsigned candidate and bounded technical retry';
    END IF;
    NEW.started_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_simulation_guard BEFORE INSERT OR UPDATE ON execution_simulation_attempt
    FOR EACH ROW EXECUTE FUNCTION guard_execution_simulation();
