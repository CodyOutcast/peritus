-- One authority root: the existing control row. Defaults remain disabled/zero.
-- Only permanent owner-issued events can change funded authority. No current
-- application identity receives authority or a signer/transport service.
ALTER TABLE control DROP CONSTRAINT control_execution_mode_check;
ALTER TABLE control DROP CONSTRAINT control_authorized_capital_check;
ALTER TABLE control ADD CONSTRAINT control_execution_mode_check
 CHECK(execution_mode IN ('disabled','shadow','funded','reduce_only','halted'));
ALTER TABLE control ADD CONSTRAINT control_authorized_capital_check
 CHECK(authorized_capital=trunc(authorized_capital) AND authorized_capital BETWEEN 0 AND 18446744073709551615
   AND (execution_mode NOT IN ('disabled','shadow') OR authorized_capital=0));
ALTER TABLE control ADD COLUMN execution_revision bigint NOT NULL DEFAULT 0 CHECK(execution_revision>=0);
ALTER TABLE control ADD COLUMN execution_wallet text CHECK(execution_wallet~'^[1-9A-HJ-NP-Za-km-z]{32,44}$');
ALTER TABLE control ADD COLUMN execution_release_id uuid REFERENCES strategy_release(id);
ALTER TABLE control ADD COLUMN execution_envelope jsonb CHECK(octet_length(execution_envelope::text)<=32768);
ALTER TABLE control ADD COLUMN execution_engineering_hash text CHECK(execution_engineering_hash~'^[0-9a-f]{64}$');
ALTER TABLE control ADD COLUMN execution_head_hash text NOT NULL DEFAULT repeat('0',64) CHECK(execution_head_hash~'^[0-9a-f]{64}$');

CREATE TABLE execution_control_event (
 id uuid PRIMARY KEY,
 wallet text NOT NULL CHECK(wallet~'^[1-9A-HJ-NP-Za-km-z]{32,44}$'),
 revision bigint NOT NULL UNIQUE CHECK(revision>0),
 previous_hash text NOT NULL CHECK(previous_hash~'^[0-9a-f]{64}$'),
 command jsonb NOT NULL CHECK(octet_length(command::text)<=32768),
 evidence jsonb NOT NULL CHECK(octet_length(evidence::text)<=65536),
 state jsonb NOT NULL CHECK(octet_length(state::text)<=65536),
 canonical_event text NOT NULL CHECK(octet_length(canonical_event)<=131072),
 event_hash text NOT NULL UNIQUE CHECK(event_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER execution_control_event_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_control_event
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_execution_control_root() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='INSERT' THEN
   IF (NEW.execution_mode<>'disabled' OR NEW.authorized_capital<>0 OR NEW.execution_revision<>0
     OR NEW.execution_wallet IS NOT NULL OR NEW.execution_release_id IS NOT NULL OR NEW.execution_envelope IS NOT NULL
     OR NEW.execution_engineering_hash IS NOT NULL OR NEW.execution_head_hash<>repeat('0',64)) IS NOT FALSE THEN
     RAISE EXCEPTION 'Execution control must start disabled with no capital or approval'; END IF;
   RETURN NEW;
 END IF;
 IF (to_jsonb(NEW)-ARRAY['execution_mode','authorized_capital','execution_revision','execution_wallet',
     'execution_release_id','execution_envelope','execution_engineering_hash','execution_head_hash','updated_at'])
   IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['execution_mode','authorized_capital','execution_revision','execution_wallet',
     'execution_release_id','execution_envelope','execution_engineering_hash','execution_head_hash','updated_at']) THEN
   -- Research controls remain their independently guarded authority. They may
   -- not change execution fields in the same direct write.
   IF (NEW.execution_mode,NEW.authorized_capital,NEW.execution_revision,NEW.execution_wallet,NEW.execution_release_id,
       NEW.execution_envelope,NEW.execution_engineering_hash,NEW.execution_head_hash)
     IS DISTINCT FROM (OLD.execution_mode,OLD.authorized_capital,OLD.execution_revision,OLD.execution_wallet,OLD.execution_release_id,
       OLD.execution_envelope,OLD.execution_engineering_hash,OLD.execution_head_hash) THEN
     RAISE EXCEPTION 'Research and execution authority change separately'; END IF;
 END IF;
 IF (NEW.execution_mode,NEW.authorized_capital,NEW.execution_revision,NEW.execution_wallet,NEW.execution_release_id,
     NEW.execution_envelope,NEW.execution_engineering_hash,NEW.execution_head_hash)
   IS DISTINCT FROM (OLD.execution_mode,OLD.authorized_capital,OLD.execution_revision,OLD.execution_wallet,OLD.execution_release_id,
     OLD.execution_envelope,OLD.execution_engineering_hash,OLD.execution_head_hash) THEN
   IF pg_trigger_depth()<>2 OR NEW.execution_revision<>OLD.execution_revision+1
     OR NOT EXISTS(SELECT FROM execution_control_event e WHERE e.event_hash=NEW.execution_head_hash
       AND e.previous_hash=OLD.execution_head_hash AND e.revision=NEW.execution_revision) THEN
     RAISE EXCEPTION 'Execution authority requires its permanent original event'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER execution_control_root_guard BEFORE INSERT OR UPDATE ON control
 FOR EACH ROW EXECUTE FUNCTION guard_execution_control_root();
CREATE TRIGGER execution_control_root_permanent BEFORE DELETE OR TRUNCATE ON control
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION guard_execution_control_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE c control; s jsonb=NEW.state; action text=NEW.command->>'action';
BEGIN
 IF NOT (current_user=pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid='execution_control_event'::regclass))
   AND (session_user=current_user OR (SELECT rolsuper FROM pg_roles WHERE rolname=session_user))) THEN
   RAISE EXCEPTION 'Execution activation requires the database owner'; END IF;
 PERFORM pg_advisory_xact_lock(71933540,hashtext(NEW.wallet));
 SELECT * INTO STRICT c FROM control WHERE singleton FOR UPDATE;
 IF (NEW.revision<>c.execution_revision+1 OR NEW.previous_hash<>c.execution_head_hash
   OR (NEW.command->>'expected_revision')::bigint IS DISTINCT FROM c.execution_revision
   OR (c.execution_wallet IS NOT NULL AND c.execution_wallet<>NEW.wallet)
   OR NEW.canonical_event::jsonb IS DISTINCT FROM jsonb_build_object('id',NEW.id::text,'wallet',NEW.wallet,
      'revision',NEW.revision,'previous_hash',NEW.previous_hash,'command',NEW.command,'evidence',NEW.evidence,'state',s)
   OR NEW.event_hash<>encode(sha256(convert_to(NEW.canonical_event,'UTF8')),'hex')
   OR s->>'version' IS DISTINCT FROM 'execution_authority_v1'
   OR s->>'wallet' IS DISTINCT FROM NEW.wallet
   OR s->>'mode' NOT IN ('disabled','shadow','funded','reduce_only','halted')
   OR s->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
   OR s->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
   OR s->>'engineering_hash'!~'^[0-9a-f]{64}$'
   OR action NOT IN ('approve_envelope','activate','restrict')) IS NOT FALSE THEN
   RAISE EXCEPTION 'Execution control identity, revision, source or authority mismatch'; END IF;
 IF action='approve_envelope' THEN
   IF s->>'mode'<>'disabled' OR s->>'capital_lamports'<>'0' OR s->>'release_id' IS DISTINCT FROM c.execution_release_id::text
     OR NEW.command->'envelope' IS DISTINCT FROM s->'envelope' THEN
     RAISE EXCEPTION 'Envelope approval alone grants no funded authority'; END IF;
 ELSE
   IF s->'envelope' IS DISTINCT FROM c.execution_envelope OR s->>'engineering_hash' IS DISTINCT FROM c.execution_engineering_hash THEN
     RAISE EXCEPTION 'An execution action cannot replace its approved envelope or source'; END IF;
 END IF;
 IF action='activate' THEN
   IF (s->>'mode'<>'funded' OR (s->>'capital_lamports')::numeric<=0
     OR (c.execution_release_id IS NOT NULL AND (s->>'release_id')::uuid<>c.execution_release_id)
     OR (s->>'capital_lamports')::numeric>(s->'envelope'->>'maximum_capital_lamports')::numeric
     OR NOT (s->'envelope'->'releases'?(s->>'release_id'))
     OR NOT EXISTS(SELECT FROM strategy_release r JOIN strategy_qualification q ON q.book_id=r.book_id
       WHERE r.id=(s->>'release_id')::uuid AND r.manifest_hash=s->'envelope'->'releases'->>(s->>'release_id')
         AND q.report->'qualification_eligible'='true'::jsonb)
     OR NEW.evidence->'daily_eligible' IS DISTINCT FROM 'true'::jsonb
     OR (fixed_strategy_entry_status((s->>'release_id')::uuid)->'eligible') IS DISTINCT FROM 'true'::jsonb
     OR NOT EXISTS(SELECT FROM execution_wallet_book w JOIN execution_wallet_event e ON e.wallet=w.wallet
       WHERE w.wallet=NEW.wallet AND e.event_hash=w.head_hash AND e.id=(NEW.evidence->>'wallet_event_id')::uuid
         AND e.state->'history_complete'='true'::jsonb AND e.state->'reconciliation_required'='false'::jsonb
         AND e.command->>'kind'='reconcile' AND e.state->'pending'='{}'::jsonb
         AND NOT EXISTS(SELECT FROM jsonb_each(e.state->'positions') p WHERE (p.value->>'units')::numeric<>0)
         AND clock_timestamp()<(e.state->'reconciled'->>'observed_at')::timestamptz+interval '5 seconds')
     OR EXISTS(SELECT FROM execution_intent WHERE wallet=NEW.wallet AND phase NOT IN ('finalized','cancelled'))
     OR NOT EXISTS(SELECT FROM execution_risk_book b JOIN execution_risk_event r ON r.wallet=b.wallet AND r.event_hash=b.head_hash
       WHERE b.wallet=NEW.wallet AND b.head_hash=NEW.evidence->>'risk_head_hash'
         AND r.state->'latched_reasons'='[]'::jsonb AND r.state->'reconciliation_required'='false'::jsonb
         AND r.state->'observation'->>'wallet_event_id'=NEW.evidence->>'wallet_event_id'
         AND (r.state->'observation'->>'cash_lamports')::numeric<=(s->>'capital_lamports')::numeric)) IS NOT FALSE THEN
     RAISE EXCEPTION 'Activation needs original current qualification, daily eligibility and a flat reconciled wallet/risk book'; END IF;
 ELSIF action='restrict' THEN
   IF s->>'mode' NOT IN ('disabled','shadow','reduce_only','halted')
     OR (s->>'capital_lamports')::numeric>c.authorized_capital
     OR s->>'release_id' IS DISTINCT FROM c.execution_release_id::text THEN
     RAISE EXCEPTION 'Restriction cannot increase authority or change its release'; END IF;
   IF s->>'mode' IN ('disabled','shadow') AND (EXISTS(SELECT FROM execution_intent WHERE wallet=NEW.wallet AND phase NOT IN ('finalized','cancelled'))
     OR NOT EXISTS(SELECT FROM execution_wallet_event e JOIN execution_wallet_book b ON b.head_hash=e.event_hash AND b.wallet=e.wallet
       WHERE e.wallet=NEW.wallet AND e.state->'history_complete'='true'::jsonb AND e.state->'reconciliation_required'='false'::jsonb
         AND (e.state->'reconciled'->>'observed_at')::timestamptz BETWEEN clock_timestamp()-interval '5 seconds' AND clock_timestamp()
         AND e.state->'pending'='{}'::jsonb AND NOT EXISTS(
           SELECT FROM jsonb_each(e.state->'positions') p WHERE (p.value->>'units')::numeric<>0))) THEN
     RAISE EXCEPTION 'Disable/shadow requires a flat wallet; retain reduce-only protection or halt explicitly'; END IF;
 END IF;
 UPDATE control SET execution_mode=s->>'mode',authorized_capital=(s->>'capital_lamports')::numeric,
   execution_revision=NEW.revision,execution_wallet=NEW.wallet,execution_release_id=(s->>'release_id')::uuid,
   execution_envelope=s->'envelope',execution_engineering_hash=s->>'engineering_hash',execution_head_hash=NEW.event_hash,
   updated_at=clock_timestamp() WHERE singleton;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_control_event_guard AFTER INSERT ON execution_control_event
 FOR EACH ROW EXECUTE FUNCTION guard_execution_control_event();
REVOKE ALL ON execution_control_event FROM PUBLIC;
REVOKE ALL ON FUNCTION guard_execution_control_root(),guard_execution_control_event() FROM PUBLIC;
