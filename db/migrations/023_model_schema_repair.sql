-- One explicit correction request inside the original logical three-route slots.
ALTER TABLE llm_request ADD COLUMN response_sha256 text CHECK(response_sha256~'^[0-9a-f]{64}$');
ALTER TABLE llm_request ADD COLUMN validation_state text CHECK(validation_state IN ('valid','schema_invalid','envelope_invalid','incomplete'));
ALTER TABLE llm_request ADD COLUMN retry_after_until timestamptz;
CREATE TABLE model_schema_repair (
    operation_id uuid PRIMARY KEY REFERENCES model_operation(id),
    source_request_id uuid NOT NULL REFERENCES llm_request(id),
    source_response_sha256 text NOT NULL CHECK(source_response_sha256~'^[0-9a-f]{64}$'),
    contract_hash text NOT NULL CHECK(contract_hash~'^[0-9a-f]{64}$'),
    prompt_hash text NOT NULL CHECK(prompt_hash~'^[0-9a-f]{64}$'),
    error_codes jsonb NOT NULL CHECK(jsonb_typeof(error_codes)='array' AND octet_length(error_codes::text)<=2048),
    request_id uuid UNIQUE REFERENCES llm_request(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER model_schema_repair_permanent BEFORE DELETE OR TRUNCATE ON model_schema_repair
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_model_schema_repair() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE operation public.model_operation; source public.llm_request; request public.llm_request;
BEGIN
    SELECT * INTO STRICT operation FROM public.model_operation WHERE id=NEW.operation_id FOR UPDATE;
    SELECT * INTO STRICT source FROM public.llm_request WHERE id=NEW.source_request_id;
    IF operation.state<>'running' OR source.task_id<>operation.id OR source.state<>'completed' OR source.route_slot IS NULL OR source.route_slot>=3
        OR source.validation_state IS DISTINCT FROM 'schema_invalid' OR source.response_sha256 IS DISTINCT FROM NEW.source_response_sha256
        OR jsonb_array_length(NEW.error_codes) NOT BETWEEN 1 AND 16
        OR EXISTS(SELECT FROM jsonb_array_elements(NEW.error_codes) e WHERE jsonb_typeof(e)<>'string'
            OR e#>>'{}' !~ '^[a-z][a-z0-9_]{0,63}$') THEN
        RAISE EXCEPTION 'Model schema repair requires one recorded invalid response inside original allowance';
    END IF;
    IF TG_OP='UPDATE' THEN
        IF OLD.request_id IS NOT NULL OR NEW.request_id IS NULL
            OR (to_jsonb(NEW)-'request_id') IS DISTINCT FROM (to_jsonb(OLD)-'request_id') THEN
            RAISE EXCEPTION 'Model schema repair can be issued once and identity is immutable';
        END IF;
        SELECT * INTO STRICT request FROM public.llm_request WHERE id=NEW.request_id;
        IF request.task_id<>operation.id OR request.state<>'reserved' OR request.route_slot IS NULL OR request.route_slot<=source.route_slot THEN
            RAISE EXCEPTION 'Model correction must use one later original route slot';
        END IF;
    ELSIF NEW.request_id IS NOT NULL THEN RAISE EXCEPTION 'Model correction plan must precede its paid request';
    END IF;
    RETURN NEW;
END $$;
CREATE FUNCTION guard_model_result_validation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE request public.llm_request; repair public.model_schema_repair;
BEGIN
    IF NEW.state='completed' THEN
        SELECT * INTO STRICT request FROM public.llm_request WHERE id=(NEW.result->>'request_id')::uuid;
        SELECT * INTO repair FROM public.model_schema_repair WHERE operation_id=NEW.id;
        IF request.validation_state IS DISTINCT FROM 'valid' OR request.response_sha256 IS NULL
            OR NEW.result->>'response_contract_hash' IS NULL OR NEW.result->>'response_contract_hash' !~ '^[0-9a-f]{64}$'
            OR NEW.result->'schema_repair_used' IS DISTINCT FROM to_jsonb(repair.operation_id IS NOT NULL)
            OR (repair.operation_id IS NOT NULL AND (repair.request_id IS DISTINCT FROM request.id
                OR repair.contract_hash IS DISTINCT FROM NEW.result->>'response_contract_hash')) THEN
            RAISE EXCEPTION 'Model operation completion requires its valid original or single corrected response';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER model_result_validation_guard BEFORE UPDATE ON model_operation
    FOR EACH ROW EXECUTE FUNCTION guard_model_result_validation();
CREATE TRIGGER model_schema_repair_guard BEFORE INSERT OR UPDATE ON model_schema_repair
    FOR EACH ROW EXECUTE FUNCTION guard_model_schema_repair();
CREATE OR REPLACE FUNCTION guard_model_attempt() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE operation public.model_operation; attempts integer; last_slot integer;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF OLD.state<>'reserved' OR NEW.state='reserved'
            OR (to_jsonb(NEW)-ARRAY['state','usage','cost_usd','finished_at','response_sha256','validation_state','retry_after_until']) IS DISTINCT FROM
               (to_jsonb(OLD)-ARRAY['state','usage','cost_usd','finished_at','response_sha256','validation_state','retry_after_until']) THEN
            RAISE EXCEPTION 'Logical model request identity and terminal charge are immutable';
        END IF;
        IF NEW.validation_state IS NOT NULL AND NEW.response_sha256 IS NULL THEN RAISE EXCEPTION 'Model validation needs response identity'; END IF;
    ELSIF NEW.route_slot IS NOT NULL THEN
        SELECT * INTO STRICT operation FROM public.model_operation WHERE id=NEW.task_id FOR UPDATE;
        SELECT count(*),coalesce(max(route_slot),0) INTO attempts,last_slot FROM public.llm_request WHERE task_id=NEW.task_id;
        IF operation.state<>'running' OR attempts>=3 OR NEW.route_slot<=last_slot OR NEW.state<>'reserved'
            OR NEW.finished_at IS NOT NULL OR NEW.cost_usd IS NOT NULL OR NEW.response_sha256 IS NOT NULL OR NEW.validation_state IS NOT NULL OR NEW.retry_after_until IS NOT NULL
            OR (NEW.provider='deepseek' AND EXISTS(SELECT FROM public.llm_request WHERE task_id=NEW.task_id AND provider='deepseek')) THEN
            RAISE EXCEPTION 'Logical model operation has a frozen three-slot allowance and one fallback';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION guard_model_operation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE last_slot integer; provider_wait timestamptz;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF (OLD.state NOT IN ('running','interrupted')) OR (OLD.state='interrupted' AND NEW.state<>'running')
            OR (OLD.state='running' AND NEW.state='running')
            OR (OLD.state='interrupted' AND OLD.retry_at>clock_timestamp())
            OR (to_jsonb(NEW)-ARRAY['state','result','result_hash','finished_at','retry_at']) IS DISTINCT FROM
               (to_jsonb(OLD)-ARRAY['state','result','result_hash','finished_at','retry_at']) THEN
            RAISE EXCEPTION 'Model operation identity and terminal result are immutable';
        END IF;
        NEW.finished_at=CASE WHEN NEW.state='running' THEN NULL ELSE clock_timestamp() END;
        NEW.retry_at=NULL;
        IF NEW.state='interrupted' THEN
            SELECT coalesce(max(route_slot),0),max(retry_after_until) INTO last_slot,provider_wait
                FROM public.llm_request WHERE task_id=NEW.id;
            IF last_slot<3 THEN NEW.retry_at=greatest(provider_wait,
                clock_timestamp()+power(2,greatest(0,last_slot-1))*(1+random()/4)*interval '1 second'); END IF;
        END IF;
    ELSIF NEW.state<>'running' OR NEW.result IS NOT NULL OR NEW.finished_at IS NOT NULL OR NEW.retry_at IS NOT NULL THEN
        RAISE EXCEPTION 'Model operation must begin before provider I/O';
    END IF;
    IF NEW.state='completed' AND (NEW.result->>'operation_id' IS DISTINCT FROM NEW.id::text
        OR jsonb_typeof(NEW.result->'result') IS DISTINCT FROM 'object'
        OR NOT EXISTS(SELECT FROM public.llm_request r WHERE r.id=(NEW.result->>'request_id')::uuid
            AND r.task_id=NEW.id AND r.state='completed' AND r.provider=NEW.result->>'provider' AND r.route_slot IS NOT NULL)) THEN
        RAISE EXCEPTION 'Model result must bind its completed paid request and logical operation';
    END IF;
    RETURN NEW;
END $$;
