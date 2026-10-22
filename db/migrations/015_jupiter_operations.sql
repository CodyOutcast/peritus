-- Quote-only operations and one request allowance for all known Jupiter paths.
-- No record in this migration grants cash, inventory, fill or signer authority.
CREATE TABLE jupiter_policy (
    hash text PRIMARY KEY CHECK(hash~'^[0-9a-f]{64}$'),
    policy jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER jupiter_policy_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON jupiter_policy
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TABLE jupiter_gate (
    singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
    policy_hash text NOT NULL REFERENCES jupiter_policy(hash),
    blocked_until timestamptz NOT NULL DEFAULT '-infinity',
    paused boolean NOT NULL DEFAULT false
);
CREATE TABLE jupiter_usage (
    day date PRIMARY KEY,
    calls integer NOT NULL CHECK(calls>=0),
    background integer NOT NULL CHECK(background BETWEEN 0 AND calls)
);
CREATE TRIGGER jupiter_usage_permanent BEFORE DELETE OR TRUNCATE ON jupiter_usage
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TABLE jupiter_build_operation (
    id uuid PRIMARY KEY, order_id uuid NOT NULL UNIQUE,
    source_run_id uuid NOT NULL REFERENCES research_run(id),
    variant_id uuid NOT NULL REFERENCES strategy_variant(id),
    source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
    config_hash text NOT NULL CHECK(config_hash~'^[0-9a-f]{64}$'),
    request_hash text NOT NULL UNIQUE CHECK(request_hash~'^[0-9a-f]{64}$'),
    wallet text NOT NULL CHECK(wallet~'^[1-9A-HJ-NP-Za-km-z]{32,44}$'),
    mint text NOT NULL CHECK(mint~'^[1-9A-HJ-NP-Za-km-z]{32,44}$'),
    pool text NOT NULL CHECK(pool~'^[1-9A-HJ-NP-Za-km-z]{32,44}$'),
    side text NOT NULL CHECK(side IN ('buy','sell')),
    amount numeric NOT NULL CHECK(amount=trunc(amount) AND amount BETWEEN 1 AND 18446744073709551615),
    minimum_output numeric NOT NULL CHECK(minimum_output=trunc(minimum_output) AND minimum_output BETWEEN 1 AND 18446744073709551615),
    slippage_bps integer NOT NULL CHECK(slippage_bps BETWEEN 0 AND 300 AND (side='sell' OR slippage_bps<=100)),
    decision_at timestamptz NOT NULL, not_before timestamptz NOT NULL, expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK(decision_at<=not_before AND not_before<expires_at AND expires_at<=decision_at+interval '120 seconds')
);
CREATE TRIGGER jupiter_operation_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON jupiter_build_operation
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_jupiter_operation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source public.research_run; variant public.strategy_variant; existing public.jupiter_build_operation;
BEGIN
    SELECT * INTO existing FROM public.jupiter_build_operation WHERE order_id=NEW.order_id;
    IF existing.id IS NOT NULL THEN
        IF (to_jsonb(NEW)-'created_at') IS DISTINCT FROM (to_jsonb(existing)-'created_at') THEN
            RAISE EXCEPTION 'jupiter_operation_immutable';
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO STRICT source FROM public.research_run WHERE id=NEW.source_run_id;
    SELECT * INTO STRICT variant FROM public.strategy_variant WHERE id=NEW.variant_id;
    IF source.state<>'completed' OR source.kind NOT IN ('portfolio_replay','replay_study')
        OR source.source_hash<>NEW.source_hash OR variant.config_hash<>NEW.config_hash OR variant.legacy
        OR (source.variant_id=variant.id OR EXISTS(SELECT FROM public.research_run_reference r
            WHERE r.run_id=source.id AND r.variant_id=variant.id AND r.role IN ('candidate','shorter_lookback','longer_lookback'))) IS NOT TRUE
        OR NOT EXISTS(SELECT FROM public.strategy_trial WHERE batch_id=source.batch_id AND variant_id=variant.id)
        OR (SELECT count(*) FROM public.research_artifact WHERE run_id=source.id)<>7
        OR NOT EXISTS(SELECT FROM public.research_artifact WHERE run_id=source.id AND name='source.tar.gz' AND sha256=NEW.source_hash)
        OR NOT EXISTS(SELECT FROM public.market WHERE mint=NEW.mint AND pool=NEW.pool AND verification_state='verified'
            AND quote_mint='So11111111111111111111111111111111111111112')
        OR (NEW.side='buy' AND NEW.amount>coalesce((variant.config->>'maximum_operation_lamports')::numeric,0))
        OR source.finished_at IS NULL OR NEW.decision_at<source.finished_at
        OR NEW.decision_at>clock_timestamp() OR NEW.expires_at<=clock_timestamp() THEN
        RAISE EXCEPTION 'jupiter_operation_admission';
    END IF;
    NEW.created_at=clock_timestamp(); RETURN NEW;
END $$;
CREATE TRIGGER jupiter_operation_guard BEFORE INSERT ON jupiter_build_operation
    FOR EACH ROW EXECUTE FUNCTION guard_jupiter_operation();

CREATE TABLE jupiter_request (
    id uuid PRIMARY KEY,
    category text NOT NULL CHECK(category IN ('price','check','build')),
    operation_id uuid REFERENCES jupiter_build_operation(id),
    wallet text,
    attempt integer,
    policy_hash text NOT NULL REFERENCES jupiter_policy(hash),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    call_deadline timestamptz NOT NULL DEFAULT clock_timestamp()+interval '10 seconds',
    state text NOT NULL DEFAULT 'reserved' CHECK(state IN ('reserved','succeeded','failed','unknown')),
    finished_at timestamptz,
    http_status integer CHECK(http_status BETWEEN 100 AND 599),
    error_code text CHECK(error_code~'^[a-z][a-z0-9_]{0,79}$'),
    retryable boolean NOT NULL DEFAULT false,
    retry_at timestamptz,
    rate_wait_seconds double precision CHECK(rate_wait_seconds BETWEEN 0 AND 86400),
    provider_paused boolean NOT NULL DEFAULT false,
    evidence jsonb CHECK(octet_length(evidence::text)<=524288),
    evidence_hash text CHECK(evidence_hash~'^[0-9a-f]{64}$'),
    CHECK((category='build' AND operation_id IS NOT NULL AND attempt BETWEEN 1 AND 3)
        OR (category<>'build' AND operation_id IS NULL AND attempt IS NULL)),
    CHECK((state='reserved')=(finished_at IS NULL)),
    CHECK((evidence IS NULL)=(evidence_hash IS NULL)),
    CHECK((category='build' AND state='succeeded')=(evidence IS NOT NULL)),
    CHECK(retryable=(retry_at IS NOT NULL)),
    UNIQUE(operation_id,attempt)
);
CREATE INDEX jupiter_request_clock ON jupiter_request(started_at);
CREATE INDEX jupiter_interrupted_reads ON jupiter_request(call_deadline) WHERE state='reserved' AND category<>'build';
CREATE UNIQUE INDEX jupiter_build_once ON jupiter_request(operation_id) WHERE state='succeeded';
CREATE UNIQUE INDEX jupiter_wallet_outstanding ON jupiter_request(wallet) WHERE state='reserved' AND category='build';
CREATE TRIGGER jupiter_request_permanent BEFORE DELETE OR TRUNCATE ON jupiter_request
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_jupiter_request() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
    SET search_path=pg_catalog,public AS $$
DECLARE gate public.jupiter_gate; limits jsonb; clock_at timestamptz=clock_timestamp();
    today date=(clock_at AT TIME ZONE 'UTC')::date; usage public.jupiter_usage;
    month_calls bigint; month_background bigint; recent integer; recent_background integer;
    operation public.jupiter_build_operation; previous public.jupiter_request;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF OLD.state<>'reserved' OR NEW.state='reserved'
            OR (to_jsonb(NEW)-ARRAY['state','finished_at','http_status','error_code','retryable','retry_at','evidence','evidence_hash','rate_wait_seconds','provider_paused'])
                IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','finished_at','http_status','error_code','retryable','retry_at','evidence','evidence_hash','rate_wait_seconds','provider_paused']) THEN
            RAISE EXCEPTION 'jupiter_request_immutable';
        END IF;
        NEW.finished_at=clock_at; RETURN NEW;
    END IF;
    PERFORM pg_advisory_xact_lock(71933515);
    clock_at=clock_timestamp();today=(clock_at AT TIME ZONE 'UTC')::date;
    SELECT * INTO STRICT gate FROM public.jupiter_gate WHERE singleton FOR UPDATE;
    SELECT policy INTO STRICT limits FROM public.jupiter_policy WHERE hash=gate.policy_hash;
    IF NEW.policy_hash<>gate.policy_hash THEN RAISE EXCEPTION 'jupiter_policy_drift'; END IF;
    IF gate.paused OR gate.blocked_until>clock_at THEN RAISE EXCEPTION 'jupiter_provider_backoff'; END IF;
    UPDATE public.jupiter_request SET state='unknown',error_code='interrupted'
        WHERE category<>'build' AND state='reserved' AND call_deadline<clock_at;
    IF NEW.category='build' THEN
        SELECT * INTO STRICT operation FROM public.jupiter_build_operation WHERE id=NEW.operation_id;
        SELECT * INTO previous FROM public.jupiter_request WHERE operation_id=operation.id ORDER BY attempt DESC LIMIT 1;
        IF clock_at<operation.not_before OR clock_at>=operation.expires_at THEN RAISE EXCEPTION 'jupiter_operation_expired_or_early'; END IF;
        IF previous.id IS NOT NULL AND (previous.state='reserved' OR previous.state='succeeded'
            OR NOT previous.retryable OR previous.retry_at>clock_at OR previous.attempt>=3) THEN
            RAISE EXCEPTION 'jupiter_attempt_not_due';
        END IF;
        NEW.attempt=coalesce(previous.attempt,0)+1;
        NEW.wallet=operation.wallet;
    ELSE
        NEW.wallet=NULL;
    END IF;
    SELECT count(*),count(*) FILTER(WHERE category<>'price') INTO recent,recent_background
        FROM public.jupiter_request WHERE started_at>=clock_at-interval '70 seconds';
    IF recent>=(limits->>'requests_per_minute')::int OR (NEW.category<>'price'
        AND recent_background>=(limits->>'background_per_minute')::int) THEN RAISE EXCEPTION 'jupiter_rate_window'; END IF;
    SELECT * INTO usage FROM public.jupiter_usage WHERE day=today;
    SELECT coalesce(sum(calls),0),coalesce(sum(background),0) INTO month_calls,month_background
        FROM public.jupiter_usage WHERE day>=date_trunc('month',today::timestamp)::date;
    IF coalesce(usage.calls,0)>=(limits->>'daily_limit')::int OR month_calls>=(limits->>'monthly_limit')::int
        OR (NEW.category<>'price' AND (coalesce(usage.background,0)>=(limits->>'background_daily_limit')::int
            OR month_background>=(limits->>'background_monthly_limit')::int)) THEN RAISE EXCEPTION 'jupiter_request_cap'; END IF;
    INSERT INTO public.jupiter_usage(day,calls,background) VALUES(today,1,(NEW.category<>'price')::int)
        ON CONFLICT(day) DO UPDATE SET calls=jupiter_usage.calls+1,background=jupiter_usage.background+(NEW.category<>'price')::int;
    NEW.started_at=clock_at;NEW.call_deadline=clock_at+interval '10 seconds';
    IF NEW.state<>'reserved' OR NEW.finished_at IS NOT NULL OR NEW.evidence IS NOT NULL
        OR NEW.http_status IS NOT NULL OR NEW.error_code IS NOT NULL OR NEW.retryable OR NEW.retry_at IS NOT NULL
        OR NEW.evidence_hash IS NOT NULL OR NEW.rate_wait_seconds IS NOT NULL OR NEW.provider_paused THEN
        RAISE EXCEPTION 'jupiter_invalid_request_start';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER jupiter_request_guard BEFORE INSERT OR UPDATE ON jupiter_request
    FOR EACH ROW EXECUTE FUNCTION guard_jupiter_request();

CREATE FUNCTION reserve_jupiter_price(expected_policy text) RETURNS public.jupiter_request
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
    INSERT INTO public.jupiter_request(id,category,policy_hash) VALUES(gen_random_uuid(),'price',expected_policy) RETURNING *;
$$;
CREATE FUNCTION reserve_jupiter_check(expected_policy text) RETURNS public.jupiter_request
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
    INSERT INTO public.jupiter_request(id,category,policy_hash) VALUES(gen_random_uuid(),'check',expected_policy) RETURNING *;
$$;
CREATE FUNCTION reserve_jupiter_build(operation uuid,expected_policy text) RETURNS public.jupiter_request
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
    INSERT INTO public.jupiter_request(id,category,operation_id,policy_hash)
        VALUES(gen_random_uuid(),'build',operation,expected_policy) RETURNING *;
$$;

CREATE FUNCTION complete_jupiter_request(category_name text,identity uuid,result_state text,status_code integer,
    failure_code text,can_retry boolean,provider_wait_seconds double precision,pause_provider boolean,
    result_evidence jsonb,result_hash text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
    SET search_path=pg_catalog,public AS $$
DECLARE request public.jupiter_request; operation public.jupiter_build_operation;
    clock_at timestamptz=clock_timestamp(); next_time timestamptz; gate public.jupiter_gate;
BEGIN
    PERFORM pg_advisory_xact_lock(71933515);
    clock_at=clock_timestamp();
    SELECT * INTO STRICT gate FROM public.jupiter_gate WHERE singleton FOR UPDATE;
    SELECT * INTO STRICT request FROM public.jupiter_request WHERE id=identity AND category=category_name FOR UPDATE;
    IF result_state NOT IN ('succeeded','failed','unknown') THEN RAISE EXCEPTION 'jupiter_invalid_completion'; END IF;
    IF provider_wait_seconds IS NOT NULL THEN
        IF provider_wait_seconds NOT BETWEEN 0 AND 86400 THEN RAISE EXCEPTION 'jupiter_invalid_backoff'; END IF;
        UPDATE public.jupiter_gate SET blocked_until=greatest(blocked_until,clock_at+provider_wait_seconds*interval '1 second') WHERE singleton;
    END IF;
    IF pause_provider THEN UPDATE public.jupiter_gate SET paused=true WHERE singleton; END IF;
    IF category_name='build' THEN
        SELECT * INTO STRICT operation FROM public.jupiter_build_operation WHERE id=request.operation_id;
        IF result_state='succeeded' AND (result_evidence->>'order_hash' IS DISTINCT FROM operation.request_hash
            OR result_evidence->>'version' IS DISTINCT FROM 'jupiter-v2-build-evidence-v1'
            OR jsonb_typeof(result_evidence->'request_started_at') IS DISTINCT FROM 'string'
            OR jsonb_typeof(result_evidence->'received_at') IS DISTINCT FROM 'string'
            OR result_evidence->'instructions_validated' IS DISTINCT FROM 'false'::jsonb
            OR result_evidence->'simulation_verified' IS DISTINCT FROM 'false'::jsonb
            OR result_evidence->'fill_authorized' IS DISTINCT FROM 'false'::jsonb
            OR result_evidence->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
            OR (result_evidence->>'request_started_at')::timestamptz<request.started_at
            OR (result_evidence->>'received_at')::timestamptz<(result_evidence->>'request_started_at')::timestamptz
            OR (result_evidence->>'received_at')::timestamptz>clock_at
            OR (result_evidence->>'received_at')::timestamptz>least(operation.expires_at,request.call_deadline)) THEN
            RAISE EXCEPTION 'jupiter_evidence_binding';
        END IF;
        IF can_retry AND result_state IN ('failed','unknown') AND request.attempt<3 AND NOT pause_provider AND NOT gate.paused THEN
            next_time=greatest(clock_at+power(2,request.attempt-1)*(1+random()/4)*interval '1 second',
                coalesce(gate.blocked_until,clock_at),clock_at+coalesce(provider_wait_seconds,0)*interval '1 second');
            IF next_time>=operation.expires_at THEN next_time=NULL; END IF;
        END IF;
    END IF;
    UPDATE public.jupiter_request SET state=result_state,http_status=status_code,error_code=failure_code,
        retryable=(next_time IS NOT NULL),retry_at=next_time,evidence=result_evidence,evidence_hash=result_hash,
        rate_wait_seconds=provider_wait_seconds,provider_paused=pause_provider WHERE id=identity;
END $$;
CREATE FUNCTION finish_jupiter_price(identity uuid,result_state text,status_code integer,failure_code text,
    wait_seconds double precision,paused boolean) RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
    SELECT public.complete_jupiter_request('price',identity,result_state,status_code,failure_code,false,wait_seconds,paused,NULL,NULL);
$$;
CREATE FUNCTION finish_jupiter_check(identity uuid,result_state text,status_code integer,failure_code text,
    wait_seconds double precision,paused boolean) RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
    SELECT public.complete_jupiter_request('check',identity,result_state,status_code,failure_code,false,wait_seconds,paused,NULL,NULL);
$$;
CREATE FUNCTION finish_jupiter_build(identity uuid,result_state text,status_code integer,failure_code text,
    can_retry boolean,wait_seconds double precision,paused boolean,evidence jsonb,evidence_hash text)
    RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
    SELECT public.complete_jupiter_request('build',identity,result_state,status_code,failure_code,can_retry,wait_seconds,paused,evidence,evidence_hash);
$$;
REVOKE ALL ON FUNCTION guard_jupiter_request(),reserve_jupiter_price(text),reserve_jupiter_check(text),reserve_jupiter_build(uuid,text),
    complete_jupiter_request(text,uuid,text,integer,text,boolean,double precision,boolean,jsonb,text),
    finish_jupiter_price(uuid,text,integer,text,double precision,boolean),
    finish_jupiter_check(uuid,text,integer,text,double precision,boolean),
    finish_jupiter_build(uuid,text,integer,text,boolean,double precision,boolean,jsonb,text) FROM PUBLIC;
