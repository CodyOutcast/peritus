-- Logical model identities survive graph restarts; no model tools or scheduling.
CREATE TABLE model_operation (
    id uuid PRIMARY KEY,
    request_hash text NOT NULL CHECK(request_hash~'^[0-9a-f]{64}$'),
    policy_hash text NOT NULL CHECK(policy_hash~'^[0-9a-f]{64}$'),
    state text NOT NULL CHECK(state IN ('running','interrupted','failed','completed')),
    result jsonb CHECK(octet_length(result::text)<=524288 AND jsonb_typeof(result)='object'),
    result_hash text CHECK(result_hash~'^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),finished_at timestamptz,retry_at timestamptz,
    CHECK((state='running')=(finished_at IS NULL)),
    CHECK((state='completed')=(result IS NOT NULL)),CHECK((result IS NULL)=(result_hash IS NULL))
);
CREATE TRIGGER model_operation_permanent BEFORE DELETE OR TRUNCATE ON model_operation
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_model_operation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE last_slot integer;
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
            SELECT coalesce(max(route_slot),0) INTO last_slot FROM public.llm_request WHERE task_id=NEW.id;
            IF last_slot<3 THEN NEW.retry_at=clock_timestamp()+power(2,greatest(0,last_slot-1))*(1+random()/4)*interval '1 second'; END IF;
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
CREATE TRIGGER model_operation_guard BEFORE INSERT OR UPDATE ON model_operation
    FOR EACH ROW EXECUTE FUNCTION guard_model_operation();
ALTER TABLE llm_request ADD COLUMN route_slot integer CHECK(route_slot BETWEEN 1 AND 3);
ALTER TABLE llm_request ADD CONSTRAINT llm_charge_finite CHECK(
    reserved_usd NOT IN ('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)
    AND (cost_usd IS NULL OR cost_usd NOT IN ('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)));
CREATE UNIQUE INDEX model_request_slot ON llm_request(task_id,route_slot) WHERE route_slot IS NOT NULL;
CREATE FUNCTION guard_model_attempt() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE operation public.model_operation; attempts integer; last_slot integer;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF (OLD.state<>'reserved' OR NEW.state='reserved'
            OR (to_jsonb(NEW)-ARRAY['state','usage','cost_usd','finished_at']) IS DISTINCT FROM
               (to_jsonb(OLD)-ARRAY['state','usage','cost_usd','finished_at'])) THEN
            RAISE EXCEPTION 'Logical model request identity and terminal charge are immutable';
        END IF;
    ELSIF NEW.route_slot IS NOT NULL THEN
        SELECT * INTO STRICT operation FROM public.model_operation WHERE id=NEW.task_id FOR UPDATE;
        SELECT count(*),coalesce(max(route_slot),0) INTO attempts,last_slot FROM public.llm_request WHERE task_id=NEW.task_id;
        IF operation.state<>'running' OR attempts>=3 OR NEW.route_slot<=last_slot OR NEW.state<>'reserved'
            OR NEW.finished_at IS NOT NULL OR NEW.cost_usd IS NOT NULL
            OR (NEW.provider='deepseek' AND EXISTS(SELECT FROM public.llm_request WHERE task_id=NEW.task_id AND provider='deepseek')) THEN
            RAISE EXCEPTION 'Logical model operation has a frozen three-slot allowance and one fallback';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER model_attempt_guard BEFORE INSERT OR UPDATE ON llm_request
    FOR EACH ROW EXECUTE FUNCTION guard_model_attempt();
CREATE TRIGGER model_spend_permanent BEFORE DELETE OR TRUNCATE ON llm_request
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
