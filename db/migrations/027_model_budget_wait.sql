-- Budget denial consumes no provider slot. Its UTC reset survives reply loss.
CREATE TABLE model_budget_wait (
    operation_id uuid NOT NULL REFERENCES model_operation(id),
    kind text NOT NULL CHECK(kind IN ('daily','monthly')),
    observed_at timestamptz NOT NULL,
    wait_until timestamptz NOT NULL,
    PRIMARY KEY(operation_id,observed_at)
);
CREATE TRIGGER model_budget_wait_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON model_budget_wait
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_model_budget_wait() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE operation public.model_operation; deadline timestamptz;
BEGIN
    IF TG_TABLE_NAME='model_budget_wait' THEN
        SELECT * INTO STRICT operation FROM public.model_operation WHERE id=NEW.operation_id;
        IF operation.state<>'running' OR NEW.observed_at<operation.created_at
            OR NEW.observed_at>clock_timestamp()+interval '1 second'
            OR NEW.observed_at<clock_timestamp()-interval '1 minute' THEN
            RAISE EXCEPTION 'Budget denial requires a fresh observation of its running operation'; END IF;
        NEW.wait_until=(CASE WHEN NEW.kind='monthly' THEN date_trunc('month',NEW.observed_at AT TIME ZONE 'UTC')+interval '1 month'
            ELSE date_trunc('day',NEW.observed_at AT TIME ZONE 'UTC')+interval '1 day' END) AT TIME ZONE 'UTC';
    ELSE
        IF TG_TABLE_NAME='model_operation' THEN
            IF OLD.state<>'interrupted' OR NEW.state<>'running' THEN RETURN NEW; END IF;
            SELECT max(wait_until) INTO deadline FROM public.model_budget_wait WHERE operation_id=NEW.id;
        ELSE
            IF NEW.route_slot IS NULL THEN RETURN NEW; END IF;
            SELECT max(wait_until) INTO deadline FROM public.model_budget_wait WHERE operation_id=NEW.task_id;
        END IF;
        IF deadline>clock_timestamp() THEN RAISE EXCEPTION 'Original model budget deadline has not elapsed'; END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER model_budget_wait_guard BEFORE INSERT ON model_budget_wait FOR EACH ROW EXECUTE FUNCTION guard_model_budget_wait();
CREATE TRIGGER model_budget_resume_guard BEFORE UPDATE ON model_operation FOR EACH ROW EXECUTE FUNCTION guard_model_budget_wait();
CREATE TRIGGER model_budget_attempt_guard BEFORE INSERT ON llm_request FOR EACH ROW EXECUTE FUNCTION guard_model_budget_wait();
