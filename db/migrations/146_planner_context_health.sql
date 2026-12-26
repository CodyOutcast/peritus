-- One bounded observation for a planner that can fail before any task exists.
-- No graph, evidence, inventory or provider authority attaches to this row.
CREATE FUNCTION research_context_status(frontier text, outcome text, result_bytes integer)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE
  prior public.service_status%ROWTYPE;
  observed timestamptz:=clock_timestamp();
  repeated boolean;
  succeeded timestamptz;
BEGIN
  IF frontier IS NULL OR frontier !~ '^[0-9a-f]{64}$' OR outcome IS NULL OR outcome NOT IN
    ('check','admitted','idle','scoped_context_exceeds_result_bound','scoped_context_exceeds_admission_bound',
     'scoped_context_unavailable','scoped_context_busy','scoped_context_rejected','scoped_context_identity_changed')
    OR (result_bytes IS NOT NULL AND (result_bytes<=48000 OR outcome<>'scoped_context_exceeds_result_bound'))
    OR NOT EXISTS (SELECT FROM pg_locks WHERE pid=pg_backend_pid() AND locktype='advisory'
                   AND classid=0 AND objid=71933507 AND objsubid=1 AND mode='ExclusiveLock' AND granted) THEN
    RAISE EXCEPTION 'Invalid planner observation';
  END IF;
  SELECT * INTO prior FROM public.service_status WHERE name='research_context';
  IF outcome='check' THEN
    IF prior.details->>'frontier'=frontier AND prior.details->>'reason' IN
      ('scoped_context_exceeds_result_bound','scoped_context_exceeds_admission_bound')
      AND prior.updated_at BETWEEN observed-interval '2 minutes' AND observed THEN
      RETURN prior.details->>'reason';
    END IF;
    RETURN NULL;
  END IF;
  IF outcome='idle' AND prior.state IS DISTINCT FROM 'waiting' THEN RETURN NULL; END IF;
  repeated:=prior.details->>'frontier'=frontier AND prior.details->>'reason'=outcome;
  succeeded:=CASE WHEN outcome='admitted' THEN observed ELSE (prior.details->>'last_success')::timestamptz END;
  INSERT INTO public.service_status(name,state,summary,updated_at,details)
  VALUES ('research_context',CASE WHEN outcome IN ('admitted','idle') THEN outcome ELSE 'waiting' END,
    'Research planner context check.',observed,jsonb_strip_nulls(jsonb_build_object(
      'frontier',frontier,'reason',outcome,'result_bytes',result_bytes,
      'limit_bytes',CASE outcome WHEN 'scoped_context_exceeds_result_bound' THEN 48000
        WHEN 'scoped_context_exceeds_admission_bound' THEN 32768 END,
      'first_seen',CASE WHEN repeated THEN (prior.details->>'first_seen')::timestamptz ELSE observed END,
      'attempts',CASE WHEN repeated THEN (prior.details->>'attempts')::bigint+1 ELSE 1 END,
      'last_success',succeeded)))
  ON CONFLICT(name) DO UPDATE SET state=excluded.state,summary=excluded.summary,
    updated_at=excluded.updated_at,details=excluded.details;
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION research_context_status(text,text,integer) FROM PUBLIC;
DO $$ BEGIN
  IF to_regrole('peritus_agent') IS NOT NULL THEN
    GRANT EXECUTE ON FUNCTION research_context_status(text,text,integer) TO peritus_agent;
  END IF;
END $$;
