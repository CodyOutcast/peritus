-- Wallet lifetime risk survives terminal intents, restarts and release rotation.
-- This diagnostic engineering path has no signer/funded permission or service.
CREATE TABLE execution_risk_book (
 wallet text PRIMARY KEY CHECK(wallet~'^[1-9A-HJ-NP-Za-km-z]{32,44}$'),
 manifest jsonb NOT NULL CHECK(octet_length(manifest::text)<=16384),
 manifest_hash text NOT NULL CHECK(manifest_hash~'^[0-9a-f]{64}$'),
 sequence bigint NOT NULL DEFAULT 0 CHECK(sequence>=0),
 head_hash text NOT NULL CHECK(head_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 trading_authorized boolean NOT NULL DEFAULT false CHECK(NOT trading_authorized)
);
CREATE TABLE execution_risk_event (
 id uuid PRIMARY KEY,
 wallet text NOT NULL REFERENCES execution_risk_book(wallet),
 sequence bigint NOT NULL CHECK(sequence>0),
 previous_hash text NOT NULL CHECK(previous_hash~'^[0-9a-f]{64}$'),
 at timestamptz NOT NULL,
 command jsonb NOT NULL CHECK(octet_length(command::text)<=131072),
 state jsonb NOT NULL CHECK(octet_length(state::text)<=131072),
 source_event_id uuid UNIQUE REFERENCES execution_journal(id),
 attempt_id text CHECK(attempt_id~'^[0-9a-f]{64}$'),
 operator_authorized boolean NOT NULL DEFAULT false,
 canonical_event text NOT NULL CHECK(octet_length(canonical_event)<=262144),
 event_hash text NOT NULL CHECK(event_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(wallet,sequence)
);
CREATE UNIQUE INDEX execution_risk_original_attempt ON execution_risk_event(wallet,attempt_id,(command->>'kind'))
 WHERE command->>'kind' IN ('submitted','outcome');
CREATE TRIGGER execution_risk_book_permanent BEFORE DELETE OR TRUNCATE ON execution_risk_book
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER execution_risk_event_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_risk_event
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_execution_risk_book() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='UPDATE' THEN
  IF pg_trigger_depth()<>2 OR NEW.wallet<>OLD.wallet OR NEW.manifest<>OLD.manifest OR NEW.manifest_hash<>OLD.manifest_hash
   OR NEW.created_at<>OLD.created_at OR NEW.trading_authorized<>OLD.trading_authorized OR NEW.sequence<>OLD.sequence+1 THEN
   RAISE EXCEPTION 'Wallet risk advances require original appended events';
  END IF;
 ELSE
  IF NEW.sequence<>0 OR NEW.head_hash<>NEW.manifest_hash
   OR NEW.manifest->>'version' IS DISTINCT FROM 'execution_risk_book_v1'
   OR NEW.manifest->>'wallet' IS DISTINCT FROM NEW.wallet
   OR NEW.manifest->>'scope' IS DISTINCT FROM 'disabled_execution_risk'
   OR NEW.manifest->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.manifest->'trading_authorized' IS DISTINCT FROM 'false'::jsonb THEN
   RAISE EXCEPTION 'Wallet risk has no funded or signing authority';
  END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER execution_risk_book_guard BEFORE INSERT OR UPDATE ON execution_risk_book FOR EACH ROW EXECUTE FUNCTION guard_execution_risk_book();
CREATE FUNCTION guard_execution_risk_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE b execution_risk_book; body jsonb; original execution_journal; original_wallet text; k text; earliest uuid;
BEGIN
 SELECT * INTO STRICT b FROM execution_risk_book WHERE wallet=NEW.wallet FOR UPDATE;
 body=NEW.canonical_event::jsonb;k=NEW.command->>'kind';
 IF (NEW.sequence<>b.sequence+1 OR NEW.previous_hash<>b.head_hash
   OR NEW.event_hash<>encode(sha256(convert_to(NEW.canonical_event,'UTF8')),'hex')
   OR body->>'id' IS DISTINCT FROM NEW.id::text OR body->>'wallet' IS DISTINCT FROM NEW.wallet
   OR body->'sequence' IS DISTINCT FROM to_jsonb(NEW.sequence)
   OR body->>'previous_hash' IS DISTINCT FROM NEW.previous_hash OR (body->>'at')::timestamptz IS DISTINCT FROM NEW.at
   OR body->'command' IS DISTINCT FROM NEW.command OR body->'state' IS DISTINCT FROM NEW.state
   OR body->>'source_event_id' IS DISTINCT FROM NEW.source_event_id::text OR body->>'attempt_id' IS DISTINCT FROM NEW.attempt_id
   OR body->'operator_authorized' IS DISTINCT FROM to_jsonb(NEW.operator_authorized)
   OR NEW.state->>'version' IS DISTINCT FROM 'execution_risk_projection_v1'
   OR NEW.state->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.state->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR (NEW.state->>'last_at')::timestamptz IS DISTINCT FROM NEW.at
   OR k NOT IN ('observe','valuation','invalidate','submitted','outcome','clear_stop')) IS NOT FALSE THEN
  RAISE EXCEPTION 'Wallet risk chain, state or authority mismatch';
 END IF;
 IF k IN ('submitted','outcome') THEN
  SELECT * INTO STRICT original FROM execution_journal WHERE id=NEW.source_event_id;
  SELECT wallet INTO STRICT original_wallet FROM execution_intent WHERE id=original.intent_id;
  SELECT e.id INTO earliest FROM execution_journal e JOIN execution_intent i ON i.id=e.intent_id
   WHERE i.wallet=NEW.wallet AND ((e.payload->'command'->>'kind'='broadcast_started' AND e.payload->'projection'->'sends'='1'::jsonb)
     OR e.payload->'command'->>'kind' IN ('finalized','chain_failed','expired_unlanded'))
   AND NOT EXISTS(SELECT FROM execution_risk_event r WHERE r.source_event_id=e.id) ORDER BY e.created_at,e.id LIMIT 1;
  IF (earliest IS DISTINCT FROM NEW.source_event_id OR original_wallet<>NEW.wallet
    OR NEW.at<original.created_at
    OR NEW.attempt_id<>encode(sha256(convert_to('["'||original.intent_id::text||'",'||(original.payload->'projection'->>'attempt')||']','UTF8')),'hex')
    OR NEW.command->>'evidence_hash' IS DISTINCT FROM original.event_hash
    OR NEW.command->>'attempt_id' IS DISTINCT FROM NEW.attempt_id
    OR (k='submitted' AND (original.payload->'command'->>'kind' IS DISTINCT FROM 'broadcast_started'
       OR original.payload->'projection'->'sends' IS DISTINCT FROM '1'::jsonb))
    OR (k='outcome' AND CASE NEW.command->>'outcome'
       WHEN 'success' THEN original.payload->'command'->>'kind' IS DISTINCT FROM 'finalized'
       WHEN 'failed' THEN original.payload->'command'->>'kind' IS DISTINCT FROM 'chain_failed'
       WHEN 'expired_unlanded' THEN original.payload->'command'->>'kind' IS DISTINCT FROM 'expired_unlanded'
       ELSE true END)) IS NOT FALSE THEN RAISE EXCEPTION 'Wallet failure counts require original order evidence';END IF;
 ELSE
  IF NEW.source_event_id IS NOT NULL OR NEW.attempt_id IS NOT NULL THEN RAISE EXCEPTION 'Unexpected wallet order reference';END IF;
 END IF;
 IF NEW.operator_authorized IS DISTINCT FROM (k='clear_stop') OR (k='clear_stop' AND NOT (
   current_user=pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid='execution_risk_book'::regclass))
   AND (session_user=current_user OR (SELECT rolsuper FROM pg_roles WHERE rolname=session_user)))) THEN
  RAISE EXCEPTION 'Only the database owner can record operator risk clearance';
 END IF;
 UPDATE execution_risk_book SET sequence=NEW.sequence,head_hash=NEW.event_hash WHERE wallet=NEW.wallet;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_risk_event_guard BEFORE INSERT ON execution_risk_event FOR EACH ROW EXECUTE FUNCTION guard_execution_risk_event();
REVOKE ALL ON execution_risk_book,execution_risk_event FROM PUBLIC;
REVOKE ALL ON FUNCTION guard_execution_risk_book(),guard_execution_risk_event() FROM PUBLIC;
