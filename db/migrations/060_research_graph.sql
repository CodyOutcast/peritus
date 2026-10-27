-- Library-owned LangGraph checkpoints, pinned postgres adapter3.2.0 schema0–9.
-- Task metadata is untrusted orchestration; experiment/gate facts stay elsewhere.
ALTER TABLE control ADD COLUMN research_engineering_hash text CHECK(research_engineering_hash~'^[0-9a-f]{64}$');
CREATE TABLE research_graph_task (
  id text PRIMARY KEY CHECK(id~'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
  idea_id uuid NOT NULL REFERENCES alpha_idea(id),
  source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
  input_hash text NOT NULL UNIQUE CHECK(input_hash~'^[0-9a-f]{64}$'),
  manifest jsonb NOT NULL CHECK(octet_length(manifest::text)<=32768),
  owner_pid integer NOT NULL,
  state text NOT NULL DEFAULT 'active' CHECK(state IN ('active','completed','failed')),
  result jsonb CHECK(octet_length(result::text)<=32768),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  finished_at timestamptz,
  CHECK((state='active')=(finished_at IS NULL)),
  CHECK((state='active')=(result IS NULL))
);
CREATE UNIQUE INDEX research_graph_one_active ON research_graph_task((true)) WHERE state='active';
CREATE TRIGGER research_graph_task_permanent BEFORE DELETE OR TRUNCATE ON research_graph_task
  FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION research_graph_health() RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path=pg_catalog,public AS $$
  SELECT jsonb_build_object('research_running',c.research_running,'engineering_hash',c.research_engineering_hash,
    'collector_state',s.state,'collector_at',s.updated_at,'monitor_state',m.state,'monitor_at',m.updated_at,
    'integrity_state',i.state,'integrity_at',i.updated_at,'data',jsonb_build_object(
      'development_data_ready',i.details->'development_data_ready','development_dates',i.details->'development_dates',
      'development_begins_at',i.details->'development_begins_at','development_ends_at',i.details->'development_ends_at',
      'auditor_hash',i.details->'auditor_hash','audit_backlog',i.details->'audit_backlog',
      'integrity_failure_rounds',i.details->'integrity_failure_rounds'),
    'trading_authorized',false,'qualification_eligible',false)
  FROM public.control c LEFT JOIN public.service_status s ON s.name='snapshot_collector'
    LEFT JOIN public.service_status m ON m.name='collection_monitor'
    LEFT JOIN public.service_status i ON i.name='collection_integrity' WHERE c.singleton
$$;

CREATE FUNCTION research_graph_admitted(task_id text) RETURNS boolean LANGUAGE sql VOLATILE SECURITY DEFINER
  SET search_path=pg_catalog,public AS $$
  SELECT EXISTS(SELECT FROM public.research_graph_task t CROSS JOIN public.control c
    JOIN public.service_status s ON s.name='snapshot_collector'
    JOIN public.service_status m ON m.name='collection_monitor'
    JOIN public.service_status i ON i.name='collection_integrity'
    WHERE t.id=task_id AND t.state='active' AND c.singleton AND c.research_running
      AND c.research_engineering_hash=t.source_hash AND s.state='observing' AND m.state='healthy'
      AND s.updated_at BETWEEN clock_timestamp()-interval '150 seconds' AND clock_timestamp()
      AND m.updated_at BETWEEN clock_timestamp()-interval '150 seconds' AND clock_timestamp()
      AND i.state='ready' AND i.updated_at BETWEEN clock_timestamp()-interval '1 hour' AND clock_timestamp()
      AND i.details->'development_data_ready'='true'::jsonb AND jsonb_array_length(i.details->'development_dates')=14
      AND i.details->>'auditor_hash'=t.manifest->>'auditor_hash'
      AND EXISTS(SELECT FROM pg_catalog.pg_locks l WHERE l.locktype='advisory' AND l.pid=t.owner_pid
        AND l.classid=0 AND l.objid=71933506 AND l.objsubid=1 AND l.granted))
$$;

CREATE FUNCTION guard_research_graph_task() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
  SET search_path=pg_catalog,public AS $$
DECLARE c public.control; n public.research_note; health jsonb;
BEGIN
  SELECT * INTO STRICT c FROM public.control WHERE singleton;
  IF TG_OP='UPDATE' THEN
    IF OLD.state<>'active' OR (to_jsonb(NEW)-ARRAY['state','result','owner_pid','finished_at']) IS DISTINCT FROM
        (to_jsonb(OLD)-ARRAY['state','result','owner_pid','finished_at']) THEN
      RAISE EXCEPTION 'Research task admission and terminal receipt are immutable';
    END IF;
  ELSE
    IF NEW.state<>'active' OR NEW.result IS NOT NULL OR NEW.finished_at IS NOT NULL
      OR NEW.manifest->>'version' IS DISTINCT FROM 'bounded_research_graph_v1'
      OR NEW.manifest->>'source_hash' IS DISTINCT FROM NEW.source_hash
      OR NEW.manifest->>'idea_id' IS DISTINCT FROM NEW.idea_id::text
      OR NEW.manifest->'maximum_decisions' IS DISTINCT FROM '8'::jsonb
      OR coalesce(NEW.manifest->>'auditor_hash','')!~'^[0-9a-f]{64}$'
      OR NEW.manifest->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
      OR NEW.manifest->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb THEN
      RAISE EXCEPTION 'Research task requires its fixed untrusted admission manifest';
    END IF;
    NEW.created_at=clock_timestamp();
    health=public.research_graph_health();
    IF health->>'collector_state' IS DISTINCT FROM 'observing' OR health->>'monitor_state' IS DISTINCT FROM 'healthy'
      OR health->>'integrity_state' IS DISTINCT FROM 'ready'
      OR health->'data'->'development_data_ready' IS DISTINCT FROM 'true'::jsonb
      OR coalesce(jsonb_array_length(health->'data'->'development_dates'),0)<>14
      OR health->'data'->>'auditor_hash' IS DISTINCT FROM NEW.manifest->>'auditor_hash'
      OR (health->>'collector_at')::timestamptz<clock_timestamp()-interval '150 seconds'
      OR (health->>'monitor_at')::timestamptz<clock_timestamp()-interval '150 seconds'
      OR (health->>'integrity_at')::timestamptz<clock_timestamp()-interval '1 hour' THEN
      RAISE EXCEPTION 'Research task requires fourteen audited dates and fresh collection protection';
    END IF;
  END IF;
  IF NEW.owner_pid<>pg_backend_pid() OR NOT EXISTS(SELECT FROM pg_catalog.pg_locks l
      WHERE l.locktype='advisory' AND l.pid=pg_backend_pid() AND l.classid=0 AND l.objid=71933506 AND l.objsubid=1 AND l.granted)
    OR NOT c.research_running OR c.research_engineering_hash IS DISTINCT FROM NEW.source_hash THEN
    RAISE EXCEPTION 'Research task requires its live serial owner and deliberate source approval';
  END IF;
  IF NEW.state<>'active' THEN
    IF NEW.result->'trading_authorized' IS DISTINCT FROM 'false'::jsonb OR
      NEW.result->'qualification_eligible' IS DISTINCT FROM 'false'::jsonb OR
      NEW.result->>'scope' IS DISTINCT FROM 'untrusted_research_task' THEN RAISE EXCEPTION 'Research task cannot publish gate authority'; END IF;
    IF NEW.state='completed' THEN
      SELECT * INTO STRICT n FROM public.research_note WHERE id=(NEW.result->>'note_id')::uuid;
      IF n.idea_id<>NEW.idea_id THEN RAISE EXCEPTION 'Research task requires its scoped durable conclusion'; END IF;
    END IF;
    NEW.finished_at=clock_timestamp();
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER research_graph_task_guard BEFORE INSERT OR UPDATE ON research_graph_task
  FOR EACH ROW EXECUTE FUNCTION guard_research_graph_task();

-- Derived from the pinned library's public SQL migrations. Runtime .setup() is
-- not permitted: application identities have no schema creation authority.
CREATE TABLE checkpoint_migrations(v integer PRIMARY KEY);
INSERT INTO checkpoint_migrations SELECT generate_series(0,9);
CREATE TABLE checkpoints(
 thread_id text NOT NULL REFERENCES research_graph_task(id),checkpoint_ns text NOT NULL DEFAULT '' CHECK(checkpoint_ns=''),
 checkpoint_id text NOT NULL CHECK(length(checkpoint_id)<=64),parent_checkpoint_id text,type text,
 checkpoint jsonb NOT NULL CHECK(octet_length(checkpoint::text)<=65536),
 metadata jsonb NOT NULL DEFAULT '{}' CHECK(octet_length(metadata::text)<=4096),
 PRIMARY KEY(thread_id,checkpoint_ns,checkpoint_id));
CREATE TABLE checkpoint_blobs(
 thread_id text NOT NULL REFERENCES research_graph_task(id),checkpoint_ns text NOT NULL DEFAULT '' CHECK(checkpoint_ns=''),
 channel text NOT NULL CHECK(length(channel)<=128),version text NOT NULL CHECK(length(version)<=128),
 type text NOT NULL CHECK(type IN ('json','empty')),blob bytea CHECK(octet_length(blob)<=65536),
 PRIMARY KEY(thread_id,checkpoint_ns,channel,version));
CREATE TABLE checkpoint_writes(
 thread_id text NOT NULL REFERENCES research_graph_task(id),checkpoint_ns text NOT NULL DEFAULT '' CHECK(checkpoint_ns=''),
 checkpoint_id text NOT NULL CHECK(length(checkpoint_id)<=64),task_id text NOT NULL,idx integer NOT NULL,
 channel text NOT NULL CHECK(length(channel)<=128),type text CHECK(type='json'),blob bytea NOT NULL CHECK(octet_length(blob)<=65536),
 task_path text NOT NULL DEFAULT '' CHECK(length(task_path)<=1024),
 PRIMARY KEY(thread_id,checkpoint_ns,checkpoint_id,task_id,idx));
CREATE INDEX checkpoints_thread_id_idx ON checkpoints(thread_id);
CREATE INDEX checkpoint_blobs_thread_id_idx ON checkpoint_blobs(thread_id);
CREATE INDEX checkpoint_writes_thread_id_idx ON checkpoint_writes(thread_id);

CREATE FUNCTION guard_research_checkpoint() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
  SET search_path=pg_catalog,public AS $$
DECLARE count_rows integer; limit_rows integer;
BEGIN
  IF TG_OP='DELETE' THEN
    IF EXISTS(SELECT FROM public.research_graph_task WHERE id=OLD.thread_id AND state='active') THEN
      RAISE EXCEPTION 'Active task checkpoints are pinned';
    END IF;
    RETURN OLD;
  END IF;
  IF NOT public.research_graph_admitted(NEW.thread_id) THEN RAISE EXCEPTION 'Checkpoint requires its live admitted research owner'; END IF;
  IF TG_OP='INSERT' THEN
    IF TG_TABLE_NAME='checkpoints' THEN
      SELECT count(*) INTO count_rows FROM public.checkpoints WHERE thread_id=NEW.thread_id;limit_rows=256;
    ELSIF TG_TABLE_NAME='checkpoint_blobs' THEN
      SELECT count(*) INTO count_rows FROM public.checkpoint_blobs WHERE thread_id=NEW.thread_id;limit_rows=1024;
    ELSE
      SELECT count(*) INTO count_rows FROM public.checkpoint_writes WHERE thread_id=NEW.thread_id;limit_rows=2048;
    END IF;
    IF count_rows>=limit_rows THEN RAISE EXCEPTION 'Bounded task checkpoint capacity reached'; END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER checkpoint_guard BEFORE INSERT OR UPDATE OR DELETE ON checkpoints FOR EACH ROW EXECUTE FUNCTION guard_research_checkpoint();
CREATE TRIGGER checkpoint_blob_guard BEFORE INSERT OR UPDATE OR DELETE ON checkpoint_blobs FOR EACH ROW EXECUTE FUNCTION guard_research_checkpoint();
CREATE TRIGGER checkpoint_write_guard BEFORE INSERT OR UPDATE OR DELETE ON checkpoint_writes FOR EACH ROW EXECUTE FUNCTION guard_research_checkpoint();
REVOKE ALL ON FUNCTION research_graph_health(),research_graph_admitted(text),guard_research_graph_task(),guard_research_checkpoint() FROM PUBLIC;

ALTER TABLE research_tool_call DROP CONSTRAINT research_tool_call_action_check;
ALTER TABLE research_tool_call ADD CONSTRAINT research_tool_call_action_check CHECK(action IN (
 'search_catalog','read_candidate','register_candidate','submit_run','read_job','read_run','record_note','read_notes',
 'propose_advancement','read_source','read_research_context','read_review_packet'));
CREATE INDEX research_note_scope_kind ON research_note(idea_id,kind,created_at DESC);

ALTER TABLE research_tool_call ADD COLUMN graph_task_id text REFERENCES research_graph_task(id);
CREATE FUNCTION check_graph_tool_publication() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
  SET search_path=pg_catalog,public AS $$
BEGIN
  IF NEW.graph_task_id IS NOT NULL AND NOT public.research_graph_admitted(NEW.graph_task_id) THEN
    RAISE EXCEPTION 'Graph tool publication lost its admitted serial owner';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER graph_tool_publication_guard AFTER INSERT ON research_tool_call
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_graph_tool_publication();
REVOKE ALL ON FUNCTION check_graph_tool_publication() FROM PUBLIC;

CREATE FUNCTION research_graph_job(task_id text,job_id uuid) RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path=pg_catalog,public AS $$
  SELECT jsonb_build_object('job_id',j.id,'state',j.state,'run_id',j.run_id,'ready_at',j.ready_at,
    'attempt',j.attempt,'error_code',j.error_code,'trading_authorized',false,'qualification_eligible',false)
    FROM public.research_run_job j JOIN public.strategy_variant v ON v.id=j.variant_id
    JOIN public.research_graph_task t ON t.idea_id=v.idea_id WHERE t.id=task_id AND j.id=job_id
$$;
REVOKE ALL ON FUNCTION research_graph_job(text,uuid) FROM PUBLIC;

ALTER TABLE research_run_job ADD COLUMN engineering_hash text CHECK(engineering_hash~'^[0-9a-f]{64}$');
