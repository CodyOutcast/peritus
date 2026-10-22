-- Additive diagnostic stage; original v1 candidates and policy migration stay intact.
CREATE TABLE execution_final_simulation (
    id uuid PRIMARY KEY,
    measurement_id uuid NOT NULL REFERENCES execution_simulation_attempt(id),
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
    UNIQUE(measurement_id,ordinal),
    CHECK((state='running')=(finished_at IS NULL)),
    CHECK((diagnostic IS NULL)=(diagnostic_hash IS NULL)),
    CHECK(state<>'completed' OR (diagnostic IS NOT NULL AND error_code IS NULL)),
    CHECK(state NOT IN ('technical_failure','rejected') OR error_code IS NOT NULL)
);
CREATE UNIQUE INDEX execution_final_terminal ON execution_final_simulation(measurement_id) WHERE state IN ('completed','rejected');
CREATE UNIQUE INDEX execution_final_wallet ON execution_final_simulation(wallet) WHERE state='running';
CREATE TRIGGER execution_final_permanent BEFORE DELETE OR TRUNCATE ON execution_final_simulation
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_execution_final_simulation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source public.execution_simulation_attempt; prior public.execution_final_simulation; expires timestamptz;
    measured bigint; ceiling bigint; chosen bigint; section text;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Final simulation requires read committed isolation'; END IF;
    IF TG_OP='UPDATE' THEN
        IF OLD.state<>'running' OR NEW.state='running'
            OR (to_jsonb(NEW)-ARRAY['state','finished_at','retry_at','error_code','diagnostic','diagnostic_hash']) IS DISTINCT FROM
               (to_jsonb(OLD)-ARRAY['state','finished_at','retry_at','error_code','diagnostic','diagnostic_hash']) THEN
            RAISE EXCEPTION 'Final simulation identity and terminal evidence are immutable';
        END IF;
        IF NEW.diagnostic IS NOT NULL AND (NEW.diagnostic->>'candidate_hash' IS DISTINCT FROM NEW.candidate_hash
            OR NEW.diagnostic->>'version' IS DISTINCT FROM 'unsigned_final_compute_diagnostic_v1'
            OR NEW.diagnostic->>'order_hash' IS DISTINCT FROM NEW.prepared->>'order_hash'
            OR NEW.diagnostic->>'build_hash' IS DISTINCT FROM NEW.prepared->>'build_hash'
            OR NEW.diagnostic->>'packet_hash' IS DISTINCT FROM NEW.prepared->>'packet_hash'
            OR NEW.diagnostic->'program_binaries_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'cpi_accounts_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'effects_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'simulation_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'final_simulation_verified' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
            OR NEW.diagnostic->'compute_derivation' IS DISTINCT FROM jsonb_build_object(
                'parent_candidate_hash',NEW.prepared->'parent_candidate_hash',
                'measurement_diagnostic_hash',NEW.prepared->'measurement_diagnostic_hash',
                'measured_compute_units',NEW.prepared->'measured_compute_units',
                'compute_policy',NEW.prepared->'compute_policy','compute_units',NEW.prepared->'compute_units',
                'safety_margin_capped',NEW.prepared->'safety_margin_capped')
            OR jsonb_typeof(NEW.diagnostic->'started_at') IS DISTINCT FROM 'string'
            OR jsonb_typeof(NEW.diagnostic->'received_at') IS DISTINCT FROM 'string'
            OR (NEW.diagnostic->>'started_at')::timestamptz<OLD.started_at
            OR (NEW.diagnostic->>'received_at')::timestamptz<(NEW.diagnostic->>'started_at')::timestamptz
            OR (NEW.diagnostic->>'received_at')::timestamptz>clock_timestamp()
            OR (NEW.diagnostic->>'received_at')::timestamptz>=(NEW.prepared->>'valid_until')::timestamptz) THEN
            RAISE EXCEPTION 'Final diagnostic cannot change source timing or grant execution authority';
        END IF;
        IF NEW.state='completed' THEN
            IF NEW.diagnostic->'result'->'node_simulation_succeeded' IS DISTINCT FROM 'true'::jsonb
                OR NEW.diagnostic->'trace_analysis'->'binding_failures' IS DISTINCT FROM '[]'::jsonb
                OR jsonb_typeof(NEW.diagnostic->'trace_analysis'->'bound_pump_calls') IS DISTINCT FROM 'array'
                OR jsonb_array_length(NEW.diagnostic->'trace_analysis'->'bound_pump_calls')<>1 THEN
                RAISE EXCEPTION 'Final diagnostic requires one bound Pump call and successful node result';
            END IF;
            FOREACH section IN ARRAY ARRAY['token_transfer_reconciliation','native_balance_reconciliation',
                'actual_trade_bounds','wallet_token_boundary','amm_economic_comparison','cpi_statements'] LOOP
                IF NEW.diagnostic->section->'violations' IS DISTINCT FROM '[]'::jsonb THEN
                    RAISE EXCEPTION 'Final diagnostic cannot complete with effect disagreement';
                END IF;
            END LOOP;
        END IF;
        NEW.finished_at=clock_timestamp();NEW.retry_at=NULL;
        IF NEW.state='technical_failure' AND NEW.ordinal<3 THEN
            NEW.retry_at=NEW.finished_at+power(2,NEW.ordinal-1)*(1+random()/4)*interval '1 second';
            IF NEW.retry_at>=(NEW.prepared->>'valid_until')::timestamptz THEN NEW.retry_at=NULL; END IF;
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO STRICT source FROM public.execution_simulation_attempt WHERE id=NEW.measurement_id FOR UPDATE;
    SELECT * INTO prior FROM public.execution_final_simulation WHERE measurement_id=source.id ORDER BY ordinal DESC LIMIT 1;
    expires=(NEW.prepared->>'valid_until')::timestamptz;
    measured=(source.diagnostic->'result'->>'units_consumed')::bigint;ceiling=(source.prepared->>'compute_units')::bigint;
    chosen=least(ceiling,(measured*120+99)/100);
    IF source.state<>'completed' OR NEW.wallet<>source.wallet OR NEW.state<>'running' OR NEW.review_hash<>source.review_hash
        OR NEW.maximum_network_fee_lamports<>source.maximum_network_fee_lamports
        OR NEW.prepared->>'version' IS DISTINCT FROM 'unsigned_v0_compute_candidate_v2'
        OR NEW.prepared->>'parent_candidate_hash' IS DISTINCT FROM source.candidate_hash
        OR NEW.prepared->>'measurement_diagnostic_hash' IS DISTINCT FROM source.diagnostic_hash
        OR NEW.prepared->>'compute_policy' IS DISTINCT FROM 'measured_ceil_120pct_capped_parent_v1'
        OR NEW.prepared->'measured_compute_units' IS DISTINCT FROM source.diagnostic->'result'->'units_consumed'
        OR measured IS NULL OR measured NOT BETWEEN 1 AND ceiling
        OR NEW.prepared->'compute_units' IS DISTINCT FROM to_jsonb(chosen)
        OR NEW.prepared->'safety_margin_capped' IS DISTINCT FROM to_jsonb((measured*120+99)/100>ceiling)
        OR (NEW.prepared-ARRAY['version','compute_units','message_hash','wire_hash','message_base64','transaction_base64',
                'instruction_fingerprints','parent_candidate_hash','measurement_diagnostic_hash','measured_compute_units',
                'compute_policy','safety_margin_capped','final_simulation_verified']) IS DISTINCT FROM
           (source.prepared-ARRAY['version','compute_units','message_hash','wire_hash','message_base64','transaction_base64','instruction_fingerprints'])
        OR NEW.prepared->'final_simulation_verified' IS DISTINCT FROM 'false'::jsonb
        OR expires IS NULL OR expires<>(source.prepared->>'valid_until')::timestamptz OR clock_timestamp()>=expires
        OR NEW.ordinal<>coalesce(prior.ordinal,0)+1 OR coalesce(prior.ordinal,0)>=3
        OR NEW.finished_at IS NOT NULL OR NEW.retry_at IS NOT NULL OR NEW.error_code IS NOT NULL OR NEW.diagnostic IS NOT NULL
        OR (prior.id IS NOT NULL AND (prior.state<>'technical_failure' OR prior.retry_at IS NULL OR prior.retry_at>clock_timestamp()
            OR NEW.review_hash<>prior.review_hash OR NEW.candidate_hash<>prior.candidate_hash OR NEW.prepared<>prior.prepared
            OR NEW.maximum_network_fee_lamports<>prior.maximum_network_fee_lamports)) THEN
        RAISE EXCEPTION 'Final simulation requires one original measurement and frozen bounded compute derivation';
    END IF;
    FOREACH section IN ARRAY ARRAY['token_transfer_reconciliation','native_balance_reconciliation',
        'actual_trade_bounds','wallet_token_boundary','amm_economic_comparison','cpi_statements'] LOOP
        IF source.diagnostic->section->'violations' IS DISTINCT FROM '[]'::jsonb THEN
            RAISE EXCEPTION 'Failed effect measurement cannot admit a final simulation';
        END IF;
    END LOOP;
    NEW.started_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_final_guard BEFORE INSERT OR UPDATE ON execution_final_simulation
    FOR EACH ROW EXECUTE FUNCTION guard_execution_final_simulation();
