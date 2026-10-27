-- One existing attempt/spend ledger: two S3-pro submissions per Shanghai day.
-- Historical Search/Fetch receipts remain; new legacy dispatch is refused.
ALTER TABLE llm_request DROP CONSTRAINT llm_request_provider_check;
ALTER TABLE llm_request ADD CONSTRAINT llm_request_provider_check CHECK(provider IN ('deepinfra','deepseek','unifuncs'));
CREATE FUNCTION research_search_day(at timestamptz) RETURNS date LANGUAGE sql IMMUTABLE
 RETURN (at AT TIME ZONE 'Asia/Shanghai')::date;
CREATE FUNCTION research_search_quota() RETURNS jsonb LANGUAGE sql VOLATILE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 WITH clock AS (SELECT clock_timestamp() AS at), usage AS (
  SELECT count(*) AS n FROM public.llm_request r,clock
  WHERE (r.provider='unifuncs' OR r.profile IN ('search','fetch','deep_search'))
    AND public.research_search_day(r.created_at)=public.research_search_day(clock.at))
 SELECT jsonb_build_object('provider','unifuncs','model','s3-pro','timezone','Asia/Shanghai',
   'day',public.research_search_day(at),'used',n,'remaining',greatest(0,2-n),
   'resets_at',(public.research_search_day(at)+1)::timestamp AT TIME ZONE 'Asia/Shanghai') FROM clock,usage
$$;

CREATE FUNCTION research_prepared_search(identity uuid,task text) RETURNS jsonb LANGUAGE plpgsql VOLATILE
 SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE c public.research_tool_call; m public.research_tool_call;
BEGIN
 IF NOT public.research_graph_admitted(task) THEN RAISE EXCEPTION 'Prepared search requires current graph admission'; END IF;
 SELECT * INTO STRICT c FROM public.research_tool_call WHERE id=identity AND action='prepare_deep_search' AND graph_task_id=task;
 SELECT * INTO STRICT m FROM public.research_tool_call WHERE id=(c.request->>'memory_call_id')::uuid
   AND action='read_research_memory' AND graph_task_id=task;
 IF (c.result->'data'->>'version' IS DISTINCT FROM 'prepared_deep_search_v1'
   OR c.result->'data'->>'prepared_call_id' IS DISTINCT FROM c.id::text
   OR c.result->'data'->>'memory_result_hash' IS DISTINCT FROM m.result_hash
   OR c.result->'data'->>'scope' IS DISTINCT FROM 'untrusted_named_knowledge_gap'
   OR c.result->'data'->'provider_called' IS DISTINCT FROM 'false'::jsonb
   OR c.result->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR c.result->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb) IS NOT FALSE THEN
   RAISE EXCEPTION 'Prepared search original evidence mismatch'; END IF;
 RETURN c.result->'data';
END $$;

CREATE FUNCTION guard_research_search_attempt() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE at timestamptz; value jsonb;
BEGIN
 IF NEW.provider<>'unifuncs' AND NEW.profile NOT IN ('search','fetch','deep_search') THEN RETURN NEW;END IF;
 IF TG_OP='UPDATE' THEN
   IF NEW.provider<>'unifuncs' THEN RETURN NEW;END IF;
   IF NEW.usage<>'{}'::jsonb THEN
     IF (octet_length(NEW.usage::text)>3145728
       OR NEW.usage->>'version' IS DISTINCT FROM 'unifuncs_response_evidence_v1'
       OR NEW.usage->>'response_sha256' IS DISTINCT FROM NEW.response_sha256
       OR encode(sha256(decode(NEW.usage->>'response_base64','base64')),'hex') IS DISTINCT FROM NEW.response_sha256
       OR octet_length(decode(NEW.usage->>'response_base64','base64'))>2097152) IS NOT FALSE THEN
       RAISE EXCEPTION 'Original S3-pro response bytes or hash mismatch';END IF;
   ELSIF NEW.state='completed' THEN RAISE EXCEPTION 'Completed S3-pro request retains its original response';END IF;
   RETURN NEW;
 END IF;
 IF (NEW.provider<>'unifuncs' OR NEW.model<>'s3-pro' OR NEW.profile<>'deep_search' OR NEW.route_slot IS NOT NULL
   OR NEW.state<>'reserved' OR NEW.cost_usd IS NOT NULL OR NEW.finished_at IS NOT NULL OR NEW.reserved_usd<=0) IS NOT FALSE THEN
   RAISE EXCEPTION 'Only reserved S3-pro research search is supported';END IF;
 -- Shared with every inference/search spend reservation. Recompute time after
 -- the lock, including a caller blocked across Shanghai midnight.
 PERFORM pg_advisory_xact_lock(71933504);at=clock_timestamp();
 IF (SELECT count(*) FROM llm_request WHERE (provider='unifuncs' OR profile IN ('search','fetch','deep_search'))
   AND research_search_day(created_at)=research_search_day(at))>=2 THEN
   RAISE EXCEPTION 'Research search Shanghai-day quota exhausted';END IF;
 SELECT request INTO STRICT value FROM research_web_operation WHERE id=NEW.task_id AND request->>'action'='deep_search'
   AND state='running';
 IF value->>'model' IS DISTINCT FROM 's3-pro' OR coalesce(value->>'contract_hash' ~ '^[0-9a-f]{64}$',false) IS NOT TRUE THEN
   RAISE EXCEPTION 'Search attempt needs its prepared operation and frozen reviewed contract';END IF;
 NEW.created_at=at;RETURN NEW;
END $$;
CREATE TRIGGER research_search_attempt_guard BEFORE INSERT OR UPDATE ON llm_request
 FOR EACH ROW EXECUTE FUNCTION guard_research_search_attempt();

CREATE OR REPLACE FUNCTION guard_research_web() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE prepared jsonb;
BEGIN
 IF NOT public.research_graph_admitted(NEW.graph_task_id) THEN RAISE EXCEPTION 'Web work requires live admitted research'; END IF;
 IF TG_OP='UPDATE' THEN
   IF OLD.state IN ('completed','failed') OR (to_jsonb(NEW)-ARRAY['state','attempts','retry_at','result','result_hash','response','response_hash','cached_from','finished_at']) IS DISTINCT FROM
     (to_jsonb(OLD)-ARRAY['state','attempts','retry_at','result','result_hash','response','response_hash','cached_from','finished_at'])
     OR NEW.attempts<OLD.attempts OR NEW.attempts>OLD.attempts+1
     OR (OLD.retry_at>clock_timestamp() AND NEW.attempts>OLD.attempts) THEN
     RAISE EXCEPTION 'Web identity, completed evidence and original allowance are immutable'; END IF;
 ELSIF NEW.state<>'running' OR NEW.attempts<>0 OR NEW.result IS NOT NULL OR NEW.response IS NOT NULL OR NEW.cached_from IS NOT NULL THEN
   RAISE EXCEPTION 'Web work must begin before paid I/O';
 END IF;
 IF NEW.request->>'action'<>'deep_search' THEN
   -- Old original receipts keep their reader, never their former paid path.
   IF TG_OP='INSERT' OR NEW.attempts<>OLD.attempts OR NEW.state<>'failed' THEN RAISE EXCEPTION 'Legacy research Search/Fetch retired'; END IF;
 ELSE
   prepared=public.research_prepared_search((NEW.request->>'prepared_call_id')::uuid,NEW.graph_task_id);
   IF (NEW.request->>'topic_hash' IS DISTINCT FROM prepared->>'topic_hash'
     OR NEW.request->>'question' IS DISTINCT FROM prepared->>'question'
     OR NEW.request->>'model' IS DISTINCT FROM 's3-pro') IS NOT FALSE THEN RAISE EXCEPTION 'Frozen original named gap required'; END IF;
 END IF;
 IF NEW.state='completed' THEN
   IF NEW.response IS NULL OR encode(sha256(NEW.response),'hex') IS DISTINCT FROM NEW.response_hash
      OR NEW.result->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
      OR NEW.result->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb
      OR NEW.result->>'scope' IS DISTINCT FROM 'untrusted_web_evidence'
      OR NEW.result->>'response_sha256' IS DISTINCT FROM NEW.response_hash
      OR NEW.result->>'provider' IS DISTINCT FROM 'unifuncs' OR NEW.result->>'model' IS DISTINCT FROM 's3-pro'
      OR NEW.result->>'topic_hash' IS DISTINCT FROM NEW.request->>'topic_hash' THEN RAISE EXCEPTION 'Web evidence identity/scope rejected'; END IF;
 END IF;
 NEW.finished_at=CASE WHEN NEW.state='running' THEN NULL ELSE clock_timestamp() END;
 RETURN NEW;
END $$;
ALTER TABLE research_tool_call DROP CONSTRAINT research_tool_call_action_check;
ALTER TABLE research_tool_call ADD CONSTRAINT research_tool_call_action_check CHECK(action IN (
 'search_catalog','read_candidate','register_candidate','submit_run','read_job','read_run','record_note','read_notes',
 'propose_advancement','read_source','read_research_context','read_review_packet','search_web','fetch_web','retain_web_sources',
 'read_research_memory','read_memory_evidence','propose_hypothesis','prepare_deep_search'));
REVOKE ALL ON FUNCTION research_search_day(timestamptz),research_search_quota(),research_prepared_search(uuid,text),guard_research_search_attempt() FROM PUBLIC;
