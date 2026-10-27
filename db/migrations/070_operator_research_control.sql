-- Research-only operator controls. No funded-mode/capital constraint is relaxed.
ALTER TABLE control ADD COLUMN research_revision bigint NOT NULL DEFAULT 0 CHECK(research_revision>=0);
CREATE TABLE research_control_event (
 id uuid PRIMARY KEY,
 action text NOT NULL CHECK(action IN ('approve_source','enable','pause')),
 source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
 auditor_hash text NOT NULL CHECK(auditor_hash~'^[0-9a-f]{64}$'),
 expected_revision bigint NOT NULL CHECK(expected_revision>=0),
 revision bigint NOT NULL UNIQUE CHECK(revision=expected_revision+1),
 actor_hash text CHECK(actor_hash~'^[0-9a-f]{64}$'),
 previous_enabled boolean NOT NULL,
 enabled boolean NOT NULL,
 evidence jsonb NOT NULL CHECK(octet_length(evidence::text)<=16384),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK((action='enable')=enabled),
 CHECK((action='approve_source')=(actor_hash IS NULL))
);
CREATE TRIGGER research_control_event_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_control_event
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION research_enable_blockers(source text,auditor text) RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
DECLARE h jsonb; reasons jsonb='[]';dates jsonb; start_date date; valid_dates boolean=false;
BEGIN
 h=public.research_graph_health();dates=h->'data'->'development_dates';
 IF coalesce(source,'')!~'^[0-9a-f]{64}$' OR h->>'engineering_hash' IS DISTINCT FROM source THEN
  reasons=reasons||'"engineering_source_not_approved"'::jsonb;
 END IF;
 IF h->>'collector_state' IS DISTINCT FROM 'observing' OR coalesce((h->>'collector_at')::timestamptz
    BETWEEN statement_timestamp()-interval '150 seconds' AND statement_timestamp(),false) IS NOT TRUE THEN
  reasons=reasons||'"collector_not_healthy"'::jsonb;
 END IF;
 IF h->>'monitor_state' IS DISTINCT FROM 'healthy' OR coalesce((h->>'monitor_at')::timestamptz
    BETWEEN statement_timestamp()-interval '150 seconds' AND statement_timestamp(),false) IS NOT TRUE THEN
  reasons=reasons||'"monitor_not_healthy"'::jsonb;
 END IF;
 IF jsonb_typeof(dates)='array' AND jsonb_array_length(dates)=14 THEN
  BEGIN
   start_date=(dates->>0)::date;
   SELECT bool_and(jsonb_typeof(value)='string' AND value#>>'{}'=to_char(start_date+(ordinality::int-1),'YYYY-MM-DD')
      AND (value#>>'{}')::date<(statement_timestamp() AT TIME ZONE 'UTC')::date) INTO valid_dates
    FROM jsonb_array_elements(dates) WITH ORDINALITY;
  EXCEPTION WHEN OTHERS THEN valid_dates=false;END;
 END IF;
 IF (h->>'integrity_state' IS DISTINCT FROM 'ready' OR coalesce((h->>'integrity_at')::timestamptz
     BETWEEN statement_timestamp()-interval '300 seconds' AND statement_timestamp(),false) IS NOT TRUE
   OR h->'data'->'development_data_ready' IS DISTINCT FROM 'true'::jsonb OR valid_dates IS NOT TRUE
   OR coalesce(auditor,'')!~'^[0-9a-f]{64}$' OR h->'data'->>'auditor_hash' IS DISTINCT FROM auditor) THEN
  reasons=reasons||'"fourteen_audited_days_unavailable"'::jsonb;
 END IF;
 RETURN reasons;
END $$;

CREATE FUNCTION research_operator_state(source text,auditor text) RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 SELECT jsonb_build_object('version','research_operator_control_v1','revision',c.research_revision,
   'enabled',c.research_running,'approved_source_hash',c.research_engineering_hash,'runtime_source_hash',source,
   'auditor_hash',auditor,'blockers',public.research_enable_blockers(source,auditor),
   'can_enable',public.research_enable_blockers(source,auditor)='[]'::jsonb AND NOT c.research_running,
   'can_pause',c.research_running,'execution_mode',c.execution_mode,'authorized_capital',c.authorized_capital,
   'trading_authorized',false,'latest_action',(SELECT jsonb_build_object('id',e.id,'action',e.action,'revision',e.revision,
       'created_at',e.created_at) FROM public.research_control_event e ORDER BY revision DESC LIMIT 1))
 FROM public.control c WHERE singleton
$$;

-- Owner-only approval is separate from a browser/session's decision to enable.
-- Approving any source pauses research and advances the revision, so a stale
-- browser cannot enable a newly deployed source with its old confirmation.
CREATE FUNCTION research_approve_source(request_id uuid,source text,auditor text,expected bigint) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE c public.control; old public.research_control_event; body jsonb;
BEGIN
 SELECT * INTO STRICT c FROM public.control WHERE singleton FOR UPDATE;
 SELECT * INTO old FROM public.research_control_event WHERE id=request_id;
 IF FOUND THEN
  IF old.action<>'approve_source' OR old.source_hash IS DISTINCT FROM source OR old.auditor_hash IS DISTINCT FROM auditor
    OR old.expected_revision IS DISTINCT FROM expected THEN RAISE EXCEPTION 'Control request identity reused';END IF;
  RETURN old.evidence||jsonb_build_object('id',old.id,'deduplicated',true);
 END IF;
 IF source!~'^[0-9a-f]{64}$' OR auditor!~'^[0-9a-f]{64}$' OR source IS NULL OR auditor IS NULL
   OR expected IS DISTINCT FROM c.research_revision THEN RAISE EXCEPTION 'Source approval requires exact identity and current revision';END IF;
 body=jsonb_build_object('version','research_control_receipt_v1','action','approve_source','source_hash',source,
   'auditor_hash',auditor,'revision',expected+1,'enabled',false,'trading_authorized',false);
 INSERT INTO public.research_control_event(id,action,source_hash,auditor_hash,expected_revision,revision,actor_hash,previous_enabled,enabled,evidence)
   VALUES(request_id,'approve_source',source,auditor,expected,expected+1,NULL,c.research_running,false,body);
 UPDATE public.control SET research_running=false,research_engineering_hash=source,research_revision=expected+1,updated_at=clock_timestamp() WHERE singleton;
 RETURN body||jsonb_build_object('id',request_id,'deduplicated',false);
END $$;

CREATE FUNCTION research_set_enabled(request_id uuid,action text,source text,auditor text,expected bigint,actor text,password_identity text)
 RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE c public.control; old public.research_control_event; body jsonb; blockers jsonb;
BEGIN
 -- Recheck session at the mutation boundary, not only in HTTP middleware.
 SELECT * INTO STRICT c FROM public.control WHERE singleton FOR UPDATE;
 PERFORM FROM public.dashboard_session s WHERE s.token_hash=actor AND s.password_fingerprint=password_identity
     AND s.expires_at>clock_timestamp() AND s.last_seen>clock_timestamp()-interval '30 minutes' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'Current owner session required';END IF;
 SELECT * INTO old FROM public.research_control_event WHERE id=request_id;
 IF FOUND THEN
  IF old.action IS DISTINCT FROM action OR old.source_hash IS DISTINCT FROM source OR old.auditor_hash IS DISTINCT FROM auditor
    OR old.expected_revision IS DISTINCT FROM expected OR old.actor_hash IS DISTINCT FROM actor THEN RAISE EXCEPTION 'Control request identity reused';END IF;
  RETURN old.evidence||jsonb_build_object('id',old.id,'deduplicated',true);
 END IF;
 IF action IS NULL OR action NOT IN ('enable','pause') OR source IS NULL OR source!~'^[0-9a-f]{64}$'
   OR auditor IS NULL OR auditor!~'^[0-9a-f]{64}$' OR expected IS DISTINCT FROM c.research_revision THEN
  RAISE EXCEPTION 'Control requires a valid action and current revision';
 END IF;
 blockers=public.research_enable_blockers(source,auditor);
 IF action='enable' AND blockers<>'[]'::jsonb THEN
  RETURN jsonb_build_object('state','denied','blockers',blockers,'revision',c.research_revision,'trading_authorized',false);
 END IF;
 body=jsonb_build_object('version','research_control_receipt_v1','action',action,'source_hash',source,
   'auditor_hash',auditor,'revision',expected+1,'enabled',action='enable','trading_authorized',false);
 INSERT INTO public.research_control_event(id,action,source_hash,auditor_hash,expected_revision,revision,actor_hash,previous_enabled,enabled,evidence)
   VALUES(request_id,action,source,auditor,expected,expected+1,actor,c.research_running,action='enable',body);
 UPDATE public.control SET research_running=(action='enable'),research_revision=expected+1,updated_at=clock_timestamp() WHERE singleton;
 RETURN body||jsonb_build_object('id',request_id,'deduplicated',false);
END $$;
REVOKE ALL ON research_control_event FROM PUBLIC;
REVOKE ALL ON FUNCTION research_enable_blockers(text,text),research_operator_state(text,text),research_approve_source(uuid,text,text,bigint),
 research_set_enabled(uuid,text,text,text,bigint,text,text) FROM PUBLIC;

-- Keep scheduled/paid task admission on the same source/data/health contract.
-- Research task ownership and the existing global work fence remain mandatory.
CREATE OR REPLACE FUNCTION research_graph_admitted(task_id text) RETURNS boolean LANGUAGE sql VOLATILE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 SELECT EXISTS(SELECT FROM public.research_graph_task t CROSS JOIN public.control c
   WHERE t.id=task_id AND t.state='active' AND c.singleton AND c.research_running
     AND public.research_enable_blockers(t.source_hash,t.manifest->>'auditor_hash')='[]'::jsonb
     AND EXISTS(SELECT FROM pg_catalog.pg_locks l WHERE l.locktype='advisory' AND l.pid=t.owner_pid
       AND l.classid=0 AND l.objid=71933506 AND l.objsubid=1 AND l.granted))
$$;
