-- Fixed official DeepSeek Search/Fetch, one original allowance, shared billing.
CREATE TABLE research_web_operation (
 id uuid PRIMARY KEY,
 graph_task_id text NOT NULL REFERENCES research_graph_task(id),
 decision integer NOT NULL CHECK(decision BETWEEN 0 AND 7),
 request jsonb NOT NULL CHECK(octet_length(request::text)<=8192),
 request_hash text NOT NULL CHECK(request_hash~'^[0-9a-f]{64}$'),
 state text NOT NULL CHECK(state IN ('running','interrupted','failed','completed')),
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 3),
 retry_at timestamptz,
 result jsonb CHECK(octet_length(result::text)<=65536),
 result_hash text CHECK(result_hash~'^[0-9a-f]{64}$'),
 response bytea CHECK(octet_length(response)<=2097152),
 response_hash text CHECK(response_hash~'^[0-9a-f]{64}$'),
 cached_from uuid REFERENCES research_web_operation(id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),finished_at timestamptz,
 UNIQUE(graph_task_id,decision),
 CHECK((state='completed')=(result IS NOT NULL)),CHECK((result IS NULL)=(result_hash IS NULL)),
 CHECK((response IS NULL)=(response_hash IS NULL)),
 CHECK((state='running')=(finished_at IS NULL))
);
CREATE TRIGGER research_web_permanent BEFORE DELETE OR TRUNCATE ON research_web_operation
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_research_web() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF NOT public.research_graph_admitted(NEW.graph_task_id) THEN RAISE EXCEPTION 'Web work requires live admitted research'; END IF;
 IF TG_OP='UPDATE' THEN
   IF OLD.state IN ('completed','failed') OR (to_jsonb(NEW)-ARRAY['state','attempts','retry_at','result','result_hash','response','response_hash','cached_from','finished_at']) IS DISTINCT FROM
     (to_jsonb(OLD)-ARRAY['state','attempts','retry_at','result','result_hash','response','response_hash','cached_from','finished_at'])
     OR NEW.attempts<OLD.attempts OR NEW.attempts>OLD.attempts+1
     OR (OLD.retry_at>clock_timestamp() AND NEW.attempts>OLD.attempts) THEN
     RAISE EXCEPTION 'Web identity, completed evidence and original allowance are immutable';
   END IF;
 ELSIF NEW.state<>'running' OR NEW.attempts<>0 OR NEW.result IS NOT NULL OR NEW.response IS NOT NULL OR NEW.cached_from IS NOT NULL THEN
   RAISE EXCEPTION 'Web work must begin before paid I/O';
 END IF;
 IF NEW.request->>'action' NOT IN ('search_web','fetch_web') THEN RAISE EXCEPTION 'Fixed web action required'; END IF;
 IF NEW.state='completed' THEN
   IF NEW.response IS NULL OR encode(sha256(NEW.response),'hex') IS DISTINCT FROM NEW.response_hash
      OR NEW.result->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
      OR NEW.result->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
      OR NEW.result->>'scope' IS DISTINCT FROM 'untrusted_web_evidence'
      OR NEW.result->>'response_sha256' IS DISTINCT FROM NEW.response_hash THEN RAISE EXCEPTION 'Web evidence identity/scope rejected'; END IF;
 END IF;
 NEW.finished_at=CASE WHEN NEW.state='running' THEN NULL ELSE clock_timestamp() END;
 RETURN NEW;
END $$;
CREATE TRIGGER research_web_guard BEFORE INSERT OR UPDATE ON research_web_operation FOR EACH ROW EXECUTE FUNCTION guard_research_web();
REVOKE ALL ON FUNCTION guard_research_web() FROM PUBLIC;
ALTER TABLE research_tool_call DROP CONSTRAINT research_tool_call_action_check;
ALTER TABLE research_tool_call ADD CONSTRAINT research_tool_call_action_check CHECK(action IN (
 'search_catalog','read_candidate','register_candidate','submit_run','read_job','read_run','record_note','read_notes',
 'propose_advancement','read_source','read_research_context','read_review_packet','search_web','fetch_web','retain_web_sources'));
