-- Disabled order recovery journal. No funded activation, signing permission,
-- provider path or service identity is installed by this migration.
CREATE TABLE execution_intent (
 id uuid PRIMARY KEY,
 identity_hash text NOT NULL UNIQUE CHECK(identity_hash~'^[0-9a-f]{64}$'),
 wallet text NOT NULL CHECK(wallet~'^[1-9A-HJ-NP-Za-km-z]{32,44}$'),
 intent jsonb NOT NULL CHECK(octet_length(intent::text)<=16384),
 intent_hash text NOT NULL CHECK(intent_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 phase text NOT NULL DEFAULT 'reserved' CHECK(phase IN ('reserved','quoted','simulated','signed','unresolved','confirmed','finalized','failed','expired','cancelled')),
 sequence integer NOT NULL DEFAULT 0 CHECK(sequence BETWEEN 0 AND 128),
 head_hash text NOT NULL CHECK(head_hash~'^[0-9a-f]{64}$'),
 trading_authorized boolean NOT NULL DEFAULT false CHECK(NOT trading_authorized)
);
CREATE UNIQUE INDEX execution_one_active_wallet ON execution_intent(wallet) WHERE phase NOT IN ('finalized','cancelled');
CREATE TABLE execution_journal (
 id uuid PRIMARY KEY,
 intent_id uuid NOT NULL REFERENCES execution_intent(id),
 sequence integer NOT NULL CHECK(sequence BETWEEN 1 AND 128),
 previous_hash text NOT NULL CHECK(previous_hash~'^[0-9a-f]{64}$'),
 payload jsonb NOT NULL CHECK(octet_length(payload::text)<=65536),
 canonical_payload text NOT NULL CHECK(octet_length(canonical_payload)<=65536),
 event_hash text NOT NULL CHECK(event_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(intent_id,sequence)
);
CREATE TRIGGER execution_journal_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_journal
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER execution_intent_permanent BEFORE DELETE OR TRUNCATE ON execution_intent
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_execution_intent() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='UPDATE' THEN
  IF pg_trigger_depth()<>2 OR NEW.id<>OLD.id OR NEW.identity_hash<>OLD.identity_hash OR NEW.wallet<>OLD.wallet
   OR NEW.intent<>OLD.intent OR NEW.intent_hash<>OLD.intent_hash OR NEW.created_at<>OLD.created_at
   OR NEW.trading_authorized<>OLD.trading_authorized OR NEW.sequence<>OLD.sequence+1 THEN
   RAISE EXCEPTION 'Execution root changes require an appended journal event';
  END IF;
 ELSE
  IF NEW.phase<>'reserved' OR NEW.sequence<>0 OR NEW.head_hash<>NEW.intent_hash
   OR NEW.intent->>'version' IS DISTINCT FROM 'execution_intent_v1'
   OR NEW.intent->>'wallet' IS DISTINCT FROM NEW.wallet THEN
   RAISE EXCEPTION 'Execution root must start reserved without authority';
  END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER execution_intent_guard BEFORE INSERT OR UPDATE ON execution_intent FOR EACH ROW EXECUTE FUNCTION guard_execution_intent();
CREATE FUNCTION guard_execution_journal() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r execution_intent; k text; next_phase text; p jsonb;
BEGIN
 SELECT * INTO STRICT r FROM execution_intent WHERE id=NEW.intent_id FOR UPDATE;
 p=NEW.payload->'projection';k=NEW.payload->'command'->>'kind';
 next_phase=CASE
  WHEN k='quoted' AND r.phase='reserved' THEN 'quoted'
  WHEN k='simulated' AND r.phase='quoted' THEN 'simulated'
  WHEN k='signed' AND r.phase='simulated' THEN 'signed'
  WHEN k='broadcast_started' AND r.phase IN ('signed','unresolved') THEN 'unresolved'
  WHEN k='submission_result' AND r.phase='unresolved' THEN 'unresolved'
  WHEN k='confirmed' AND r.phase IN ('signed','unresolved') THEN 'confirmed'
  WHEN k='finalized' AND r.phase='confirmed' THEN 'finalized'
  WHEN k='rolled_back' AND r.phase='confirmed' THEN 'unresolved'
  WHEN k='chain_failed' AND r.phase IN ('signed','unresolved') THEN 'failed'
  WHEN k='expired_unlanded' AND r.phase IN ('signed','unresolved') THEN 'expired'
  WHEN k='replacement' AND r.phase IN ('failed','expired') THEN 'reserved'
  WHEN k='cancelled' AND r.phase IN ('reserved','quoted','simulated','failed','expired') THEN 'cancelled'
 END;
 IF (NEW.sequence<>r.sequence+1 OR NEW.previous_hash<>r.head_hash OR next_phase IS NULL
   OR NEW.canonical_payload::jsonb IS DISTINCT FROM NEW.payload
   OR NEW.event_hash<>encode(sha256(convert_to(NEW.previous_hash||E'\n'||NEW.canonical_payload,'UTF8')),'hex')
   OR p->>'version' IS DISTINCT FROM 'execution_projection_v1' OR p->>'phase' IS DISTINCT FROM next_phase
   OR p->'tradingAuthorized' IS DISTINCT FROM 'false'::jsonb
   OR p->>'lastAt' IS DISTINCT FROM NEW.payload->>'at') IS NOT FALSE THEN
  RAISE EXCEPTION 'Execution journal sequence, identity or transition mismatch';
 END IF;
 UPDATE execution_intent SET phase=next_phase,sequence=NEW.sequence,head_hash=NEW.event_hash WHERE id=r.id;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_journal_guard BEFORE INSERT ON execution_journal FOR EACH ROW EXECUTE FUNCTION guard_execution_journal();
REVOKE ALL ON execution_intent,execution_journal FROM PUBLIC;
REVOKE ALL ON FUNCTION guard_execution_intent(),guard_execution_journal() FROM PUBLIC;
