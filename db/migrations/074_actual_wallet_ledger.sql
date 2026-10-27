-- Original node observations and the one actual-wallet asset/basis projection.
-- No current runtime grants, history acceptance, capital or signing authority.
CREATE TABLE execution_wallet_book (
 wallet text PRIMARY KEY CHECK(wallet~'^[1-9A-HJ-NP-Za-km-z]{32,44}$'),
 manifest jsonb NOT NULL CHECK(octet_length(manifest::text)<=16384),
 manifest_hash text NOT NULL CHECK(manifest_hash~'^[0-9a-f]{64}$'),
 sequence bigint NOT NULL DEFAULT 0 CHECK(sequence>=0),
 head_hash text NOT NULL CHECK(head_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 trading_authorized boolean NOT NULL DEFAULT false CHECK(NOT trading_authorized)
);
CREATE TABLE execution_wallet_receipt (
 id uuid PRIMARY KEY,
 wallet text NOT NULL REFERENCES execution_wallet_book(wallet),
 signature text NOT NULL CHECK(signature~'^[1-9A-HJ-NP-Za-km-z]{64,88}$'),
 slot bigint NOT NULL CHECK(slot BETWEEN 1 AND 9007199254740991),
 block_hash text NOT NULL CHECK(block_hash~'^[1-9A-HJ-NP-Za-km-z]{32,44}$'),
 transaction_index integer NOT NULL CHECK(transaction_index>=0),
 raw_result jsonb NOT NULL CHECK(octet_length(raw_result::text)<=3145728),
 canonical_result text NOT NULL CHECK(octet_length(canonical_result)<=2097152),
 result_hash text NOT NULL CHECK(result_hash~'^[0-9a-f]{64}$'),
 receipt jsonb NOT NULL CHECK(octet_length(receipt::text)<=2097152),
 receipt_hash text NOT NULL CHECK(receipt_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(wallet,signature,block_hash),UNIQUE(wallet,block_hash,transaction_index),UNIQUE(id,wallet)
);
CREATE TABLE execution_wallet_event (
 id uuid PRIMARY KEY,
 wallet text NOT NULL REFERENCES execution_wallet_book(wallet),
 sequence bigint NOT NULL CHECK(sequence>0),
 previous_hash text NOT NULL CHECK(previous_hash~'^[0-9a-f]{64}$'),
 at timestamptz NOT NULL,
 command jsonb NOT NULL CHECK(octet_length(command::text)<=3145728),
 source_event_id uuid REFERENCES execution_journal(id),
 state jsonb NOT NULL CHECK(octet_length(state::text)<=6291456),
 result jsonb NOT NULL CHECK(octet_length(result::text)<=2097152),
 canonical_event text NOT NULL CHECK(octet_length(canonical_event)<=8388608),
 event_hash text NOT NULL CHECK(event_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(wallet,sequence)
);
CREATE UNIQUE INDEX execution_wallet_receipt_applied_once ON execution_wallet_event(wallet,(command->>'receipt_id'))
 WHERE command->>'kind'='apply' AND result->'applied'='true'::jsonb;
CREATE TRIGGER execution_wallet_book_permanent BEFORE DELETE OR TRUNCATE ON execution_wallet_book
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER execution_wallet_receipt_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_wallet_receipt
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER execution_wallet_event_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_wallet_event
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION guard_execution_wallet_book() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='UPDATE' THEN
  IF pg_trigger_depth()<>2 OR NEW.wallet<>OLD.wallet OR NEW.manifest<>OLD.manifest OR NEW.manifest_hash<>OLD.manifest_hash
   OR NEW.created_at<>OLD.created_at OR NEW.trading_authorized<>OLD.trading_authorized OR NEW.sequence<>OLD.sequence+1 THEN
   RAISE EXCEPTION 'Actual wallet advances require original appended events';
  END IF;
 ELSIF (NEW.sequence<>0 OR NEW.head_hash<>NEW.manifest_hash
   OR NEW.manifest->>'version' IS DISTINCT FROM 'actual_wallet_book_v1'
   OR NEW.manifest->>'scope' IS DISTINCT FROM 'disabled_actual_wallet_accounting'
   OR NEW.manifest->>'wallet' IS DISTINCT FROM NEW.wallet
   OR NEW.manifest->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.manifest->'trading_authorized' IS DISTINCT FROM 'false'::jsonb) IS NOT FALSE THEN
   RAISE EXCEPTION 'Actual wallet has no funded or signing authority';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER execution_wallet_book_guard BEFORE INSERT OR UPDATE ON execution_wallet_book FOR EACH ROW EXECUTE FUNCTION guard_execution_wallet_book();
CREATE FUNCTION guard_execution_wallet_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM 1 FROM execution_wallet_book WHERE wallet=NEW.wallet FOR UPDATE;
 IF (NEW.canonical_result::jsonb IS DISTINCT FROM NEW.raw_result
   OR NEW.result_hash<>encode(sha256(convert_to(NEW.canonical_result,'UTF8')),'hex')
   OR NEW.receipt->>'version' IS DISTINCT FROM 'actual_wallet_receipt_v1'
   OR NEW.receipt->>'raw_result_hash' IS DISTINCT FROM NEW.result_hash
   OR NEW.receipt->>'signature' IS DISTINCT FROM NEW.signature
   OR NEW.receipt->'slot' IS DISTINCT FROM to_jsonb(NEW.slot)
   OR NEW.receipt->'wire_signature_verified' IS DISTINCT FROM 'true'::jsonb
   OR NEW.receipt->'metadata_signature_verified' IS DISTINCT FROM 'false'::jsonb
   OR NEW.receipt->'effects_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.receipt->'history_complete' IS DISTINCT FROM 'false'::jsonb
   OR NEW.receipt->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.receipt->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR EXISTS(SELECT FROM execution_wallet_receipt WHERE wallet=NEW.wallet AND block_hash=NEW.block_hash AND slot<>NEW.slot)) IS NOT FALSE THEN
   RAISE EXCEPTION 'Actual wallet receipt original or authority mismatch';
 END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_wallet_receipt_guard BEFORE INSERT ON execution_wallet_receipt FOR EACH ROW EXECUTE FUNCTION guard_execution_wallet_receipt();
CREATE FUNCTION guard_execution_wallet_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE b execution_wallet_book; body jsonb; r execution_wallet_receipt; j execution_journal; original_wallet text; k text;
BEGIN
 SELECT * INTO STRICT b FROM execution_wallet_book WHERE wallet=NEW.wallet FOR UPDATE;
 body=NEW.canonical_event::jsonb;k=NEW.command->>'kind';
 IF (NEW.sequence<>b.sequence+1 OR NEW.previous_hash<>b.head_hash
   OR NEW.event_hash<>encode(sha256(convert_to(NEW.canonical_event,'UTF8')),'hex')
   OR body->>'id' IS DISTINCT FROM NEW.id::text OR body->>'wallet' IS DISTINCT FROM NEW.wallet
   OR body->'sequence' IS DISTINCT FROM to_jsonb(NEW.sequence) OR body->>'previous_hash' IS DISTINCT FROM NEW.previous_hash
   OR (body->>'at')::timestamptz IS DISTINCT FROM NEW.at OR body->'command' IS DISTINCT FROM NEW.command
   OR body->>'source_event_id' IS DISTINCT FROM NEW.source_event_id::text
   OR body->'state' IS DISTINCT FROM NEW.state OR body->'result' IS DISTINCT FROM NEW.result
   OR NEW.state->>'version' IS DISTINCT FROM 'actual_wallet_ledger_state_v1'
   OR NEW.state->>'wallet' IS DISTINCT FROM NEW.wallet
   OR NEW.state->'signing_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.state->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.state->'history_complete' IS DISTINCT FROM 'false'::jsonb
   OR NEW.state->'reconciliation_required' IS DISTINCT FROM 'true'::jsonb
   OR k NOT IN ('apply','finalize','rollback','invalidate')) IS NOT FALSE THEN
   RAISE EXCEPTION 'Actual wallet chain, state or authority mismatch';
 END IF;
 IF k IN ('apply','finalize','rollback') THEN
  SELECT * INTO STRICT r FROM execution_wallet_receipt WHERE id=(NEW.command->>'receipt_id')::uuid AND wallet=NEW.wallet;
 ELSE
  IF NEW.command ? 'receipt_id' THEN RAISE EXCEPTION 'Unexpected actual wallet receipt';END IF;
 END IF;
 IF NEW.source_event_id IS NOT NULL THEN
  SELECT * INTO STRICT j FROM execution_journal WHERE id=NEW.source_event_id;
  SELECT wallet INTO STRICT original_wallet FROM execution_intent WHERE id=j.intent_id;
  IF (k<>'apply' OR original_wallet<>NEW.wallet OR j.payload->'command'->>'kind' IS DISTINCT FROM 'signed'
    OR j.payload->'command'->'wire'->>'wireHash' IS DISTINCT FROM r.receipt->>'wire_hash'
    OR j.payload->'command'->'wire'->>'signatureBase64' IS DISTINCT FROM r.receipt->>'signature_base64') IS NOT FALSE THEN
   RAISE EXCEPTION 'Actual wallet requires exact original signed intent';
  END IF;
 END IF;
 UPDATE execution_wallet_book SET sequence=NEW.sequence,head_hash=NEW.event_hash WHERE wallet=NEW.wallet;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_wallet_event_guard BEFORE INSERT ON execution_wallet_event FOR EACH ROW EXECUTE FUNCTION guard_execution_wallet_event();
REVOKE ALL ON execution_wallet_book,execution_wallet_receipt,execution_wallet_event FROM PUBLIC;
REVOKE ALL ON FUNCTION guard_execution_wallet_book(),guard_execution_wallet_receipt(),guard_execution_wallet_event() FROM PUBLIC;
