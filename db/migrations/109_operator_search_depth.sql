-- Operator authorized request-count billing policy, 12 November 2026.
-- Original paid attempts, monetary contracts and two-per-Shanghai-day quota remain.
CREATE OR REPLACE FUNCTION guard_research_search_attempt() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE at timestamptz; value jsonb;
BEGIN
 IF NEW.provider<>'unifuncs' AND NEW.profile NOT IN ('search','fetch','deep_search') THEN RETURN NEW;END IF;
 IF TG_OP='UPDATE' THEN
   IF NEW.cost_usd IS NOT NULL AND EXISTS(SELECT FROM public.research_web_operation w WHERE w.id=NEW.task_id
     AND w.request->'contract'->>'version'='unifuncs_s3_pro_request_quota_v2') THEN
     RAISE EXCEPTION 'Quota-limited search retains unknown USD cost'; END IF;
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
   OR NEW.state<>'reserved' OR NEW.cost_usd IS NOT NULL OR NEW.finished_at IS NOT NULL OR NEW.reserved_usd<0) IS NOT FALSE THEN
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
 IF value->'contract'->>'version'='unifuncs_s3_pro_request_quota_v2' THEN
   IF (value->'contract'->>'authorization' IS DISTINCT FROM 'operator_request_quota'
       OR value->'contract'->'daily_submission_limit' IS DISTINCT FROM '2'::jsonb
       OR value->'contract'->>'timezone' IS DISTINCT FROM 'Asia/Shanghai'
       OR value->'contract'->'max_depth' IS NULL
       OR value->'contract'->'max_depth' NOT IN ('1'::jsonb,'2'::jsonb,'3'::jsonb)
       OR NEW.reserved_usd<>0) THEN
     RAISE EXCEPTION 'Operator search quota requires two daily submissions, depth at most three and unknown USD cost';END IF;
 ELSIF value->'contract'->>'version'='unifuncs_s3_pro_contract_v1' THEN
   IF NEW.reserved_usd<=0 THEN RAISE EXCEPTION 'Original reviewed charge contract needs its USD reservation';END IF;
 ELSE RAISE EXCEPTION 'Unsupported research search authorization';END IF;
 NEW.created_at=at;RETURN NEW;
END $$;
