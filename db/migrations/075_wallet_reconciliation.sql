-- Complete history is computed from original finalized RPC indexes and one raw bank.
-- This changes no runtime grants or signing/funded authority.
CREATE OR REPLACE FUNCTION guard_execution_wallet_event() RETURNS trigger LANGUAGE plpgsql AS $$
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
   OR NEW.state->'history_complete' NOT IN ('false'::jsonb,'true'::jsonb)
   OR NEW.state->'reconciliation_required' IS DISTINCT FROM to_jsonb(NOT (NEW.state->>'history_complete')::boolean)
   OR (NEW.state->'history_complete'='true'::jsonb AND (k<>'reconcile'
      OR NEW.result->'reconciliation'->'complete' IS DISTINCT FROM 'true'::jsonb
      OR NEW.state->'reconciled'->>'proof_hash' IS DISTINCT FROM encode(sha256(convert_to(NEW.command->>'canonical_proof','UTF8')),'hex')
      OR NEW.result->'reconciliation'->>'proof_hash' IS DISTINCT FROM NEW.state->'reconciled'->>'proof_hash'))
   OR k NOT IN ('apply','finalize','rollback','invalidate','reconcile','source_observation')) IS NOT FALSE THEN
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

-- Raw owner fixtures remain numerical diagnostics. A bound observation must
-- reference one original complete wallet event, never a caller's balance hash.
CREATE FUNCTION guard_execution_risk_wallet_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE o jsonb; e execution_wallet_event; native_cash numeric;
BEGIN
 o=NEW.command->'observation';
 IF NEW.command->>'kind'<>'observe' OR o->>'wallet_event_id' IS NULL THEN RETURN NEW;END IF;
 SELECT * INTO STRICT e FROM execution_wallet_event WHERE id=(o->>'wallet_event_id')::uuid AND wallet=NEW.wallet;
 SELECT (e.state->>'wallet_lamports')::numeric+coalesce(sum((value->>'amount')::numeric)
   FILTER(WHERE value->>'mint'='So11111111111111111111111111111111111111112'),0)
   INTO native_cash FROM jsonb_each(e.state->'token_accounts') WHERE value<>'null'::jsonb;
 IF (e.command->>'kind' IS DISTINCT FROM 'reconcile'
   OR e.state->'history_complete' IS DISTINCT FROM 'true'::jsonb
   OR e.state->'reconciliation_required' IS DISTINCT FROM 'false'::jsonb
   OR e.result->'reconciliation'->'complete' IS DISTINCT FROM 'true'::jsonb
   OR o->'complete' IS DISTINCT FROM 'true'::jsonb
   OR o->>'ledger_head_hash' IS DISTINCT FROM e.event_hash
   OR o->>'snapshot_hash' IS DISTINCT FROM e.state->'reconciled'->>'proof_hash'
   OR o->'slot' IS DISTINCT FROM e.result->'reconciliation'->'to_slot'
   OR (o->>'observed_at')::timestamptz IS DISTINCT FROM (e.state->'reconciled'->>'observed_at')::timestamptz
   OR (o->>'cash_lamports')::numeric IS DISTINCT FROM native_cash
   OR EXISTS(SELECT FROM jsonb_array_elements(o->'holdings') h
      WHERE h->>'recovery_lamports' IS DISTINCT FROM '0' OR h->'mark_available_at' IS DISTINCT FROM 'null'::jsonb
        OR h->'mark_valid_until' IS DISTINCT FROM 'null'::jsonb OR h->'controls_known' IS DISTINCT FROM 'true'::jsonb)) IS NOT FALSE THEN
   RAISE EXCEPTION 'Wallet risk requires its original computed wallet source';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER execution_risk_wallet_source_guard BEFORE INSERT ON execution_risk_event
 FOR EACH ROW EXECUTE FUNCTION guard_execution_risk_wallet_source();
REVOKE ALL ON FUNCTION guard_execution_risk_wallet_source() FROM PUBLIC;
