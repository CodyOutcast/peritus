-- Model and web attempts share one admission boundary and fixed logical slots.
ALTER TABLE model_operation ADD COLUMN graph_task_id text REFERENCES research_graph_task(id);
ALTER TABLE model_operation ADD COLUMN graph_decision integer CHECK(graph_decision BETWEEN 0 AND 11);
ALTER TABLE model_operation ADD CONSTRAINT graph_model_pair CHECK((graph_task_id IS NULL)=(graph_decision IS NULL));
CREATE UNIQUE INDEX graph_model_slot ON model_operation(graph_task_id,graph_decision) WHERE graph_task_id IS NOT NULL;
CREATE FUNCTION guard_graph_model_admission() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE task text;
BEGIN
 IF TG_TABLE_NAME='model_operation' THEN
   IF NEW.graph_task_id IS NOT NULL AND (TG_OP='INSERT' OR NEW.state='completed')
      AND NOT public.research_graph_admitted(NEW.graph_task_id) THEN RAISE EXCEPTION 'Model publication lost graph admission'; END IF;
 ELSE
   SELECT graph_task_id INTO task FROM public.model_operation WHERE id=NEW.task_id;
   IF task IS NULL THEN SELECT graph_task_id INTO task FROM public.research_web_operation WHERE id=NEW.task_id; END IF;
   IF task IS NOT NULL AND NOT public.research_graph_admitted(task) THEN RAISE EXCEPTION 'Paid attempt lost graph admission'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER graph_model_admission BEFORE INSERT OR UPDATE ON model_operation FOR EACH ROW EXECUTE FUNCTION guard_graph_model_admission();
CREATE TRIGGER graph_paid_admission BEFORE INSERT ON llm_request FOR EACH ROW EXECUTE FUNCTION guard_graph_model_admission();
REVOKE ALL ON FUNCTION guard_graph_model_admission() FROM PUBLIC;
