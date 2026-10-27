-- Add definitive unlanded expiry to the same original chain observation book.
-- All095 landing/rollback readers and immutable original evidence remain intact.
ALTER TABLE execution_chain_observation DROP CONSTRAINT execution_chain_observation_action_check;
ALTER TABLE execution_chain_observation ADD CONSTRAINT execution_chain_observation_action_check
 CHECK(action IN ('waiting','confirmed','failure_pending','finalized','failed','rolled_back','expired'));
CREATE OR REPLACE FUNCTION execution_chain_observation_valid(o public.execution_chain_observation) RETURNS boolean LANGUAGE sql STABLE
 SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT CASE WHEN o.action='expired' THEN (
o.canonical_packet::jsonb=o.packet
  AND encode(sha256(convert_to(o.canonical_packet,'UTF8')),'hex')=o.packet_hash
  AND o.packet->>'version'='original_chain_expiry_v1'
  AND o.packet->'trading_authorized'='false'::jsonb AND o.packet->'submission_authorized'='false'::jsonb
  AND o.receipt_id IS NULL AND o.wallet_event_id IS NULL AND o.finality_event_id IS NULL
  AND o.journal_event_id IS NOT NULL AND o.reconciliation_event_id IS NOT NULL
  AND o.packet->'transaction'='null'::jsonb AND o.packet->'expiry'->'transaction_after'='null'::jsonb
  AND o.packet->'status_response'->'value'='[null]'::jsonb
  AND o.packet->'expiry'->'status_after'->'value'='[null]'::jsonb
  AND o.packet->>'genesis_hash'='5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d'
  AND EXISTS(SELECT FROM public.execution_signing s JOIN public.execution_intent i ON i.id=s.intent_id
    JOIN public.execution_journal signed ON signed.id=s.event_id
    JOIN public.execution_journal terminal ON terminal.id=o.journal_event_id AND terminal.intent_id=i.id
    JOIN public.execution_wallet_event first ON first.wallet=i.wallet AND first.event_hash=s.evidence->>'wallet_head_hash'
    JOIN public.execution_wallet_event last ON last.id=o.reconciliation_event_id AND last.wallet=i.wallet
    WHERE s.event_id=o.signing_event_id AND i.id=o.intent_id AND public.execution_signing_valid(s) IS TRUE
      AND terminal.payload->'command'->>'kind'='expired_unlanded'
      AND terminal.payload->'projection'->>'phase'='expired'
      AND terminal.payload->'projection'->'attempt'=to_jsonb(s.attempt)
      AND terminal.payload->'projection'->'wire'=signed.payload->'command'->'wire'
      AND first.command->>'kind'='reconcile' AND first.state->'history_complete'='true'::jsonb
      AND last.command->>'kind'='reconcile' AND last.sequence>first.sequence
      AND last.state->'history_complete'='true'::jsonb AND last.state->'pending'='{}'::jsonb
      AND last.state->'reconciliation_required'='false'::jsonb
      AND last.result->'reconciliation'->'complete'='true'::jsonb
      AND jsonb_typeof(o.packet->'expiry'->'height_before')='number'
      AND (o.packet->'expiry'->>'height_before')~'^[0-9]+$'
      AND (o.packet->'expiry'->>'height_before')::numeric>(signed.payload->'projection'->'candidate'->>'lastValidBlockHeight')::numeric
      AND jsonb_typeof((last.command->>'canonical_proof')::jsonb->'core'->'block'->'blockHeight')='number'
      AND ((last.command->>'canonical_proof')::jsonb->'core'->'block'->>'blockHeight')~'^[0-9]+$'
      AND ((last.command->>'canonical_proof')::jsonb->'core'->'block'->>'blockHeight')::numeric>=(o.packet->'expiry'->>'height_before')::numeric
      AND jsonb_typeof(o.packet->'expiry'->'height_after')='number'
      AND (o.packet->'expiry'->>'height_after')~'^[0-9]+$'
      AND (o.packet->'expiry'->>'height_after')::numeric>=((last.command->>'canonical_proof')::jsonb->'core'->'block'->>'blockHeight')::numeric
      AND (o.packet->'status_response'->'context'->>'slot')::numeric>=(first.state->'reconciled'->>'to_slot')::numeric
      AND (o.packet->'expiry'->'status_after'->'context'->>'slot')::numeric>=(last.state->'reconciled'->>'to_slot')::numeric
      AND (o.packet->>'started_at')::timestamptz<=(o.packet->'expiry'->>'height_checked_at')::timestamptz
      AND (o.packet->'expiry'->>'height_checked_at')::timestamptz<=((last.command->>'canonical_proof')::jsonb->>'started_at')::timestamptz
      AND ((last.command->>'canonical_proof')::jsonb->>'started_at')::timestamptz<=(last.state->'reconciled'->>'observed_at')::timestamptz
      AND (last.state->'reconciled'->>'observed_at')::timestamptz<=(o.packet->>'observed_at')::timestamptz
      AND (o.packet->>'observed_at')::timestamptz<=(terminal.payload->>'at')::timestamptz
      AND (terminal.payload->>'at')::timestamptz-(last.state->'reconciled'->>'observed_at')::timestamptz<=interval '5 seconds'
      AND terminal.payload->'command'->'proof'=jsonb_build_object(
        'signatureBase64',signed.payload->'command'->'wire'->>'signatureBase64',
        'finalizedBlockHeight',o.packet->'expiry'->'height_before','historySearched',true,
        'signatureAbsent',true,'transactionAbsent',true,'walletSnapshotHash',last.state->'reconciled'->>'proof_hash',
        'snapshotComplete',true,'snapshotSlot',last.state->'reconciled'->'to_slot',
        'observedAt',to_char((last.state->'reconciled'->>'observed_at')::timestamptz AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'))
      AND NOT EXISTS(SELECT FROM (
        SELECT (e.result->'reconciliation'->>'from_slot')::bigint AS start_slot,
          lag((e.result->'reconciliation'->>'to_slot')::bigint,1,(first.state->'reconciled'->>'to_slot')::bigint)
            OVER(ORDER BY e.sequence) AS previous_slot
        FROM public.execution_wallet_event e WHERE e.wallet=i.wallet AND e.sequence>first.sequence AND e.sequence<=last.sequence
          AND e.command->>'kind'='reconcile' AND e.state->'history_complete'='true'::jsonb) intervals
        WHERE start_slot IS DISTINCT FROM previous_slot)
      AND NOT EXISTS(SELECT FROM public.execution_wallet_event e
        CROSS JOIN LATERAL jsonb_each((e.command->>'canonical_proof')::jsonb->'history') address
        CROSS JOIN LATERAL jsonb_array_elements(address.value) page
        CROSS JOIN LATERAL jsonb_array_elements(page.value->'rows') item
        WHERE e.wallet=i.wallet AND e.sequence>first.sequence AND e.sequence<=last.sequence
          AND e.command->>'kind'='reconcile' AND e.state->'history_complete'='true'::jsonb
          AND item.value->>'signature'=o.packet->>'signature')
      AND NOT EXISTS(SELECT FROM public.execution_wallet_event e JOIN public.execution_wallet_receipt r
        ON r.id=(e.command->>'receipt_id')::uuid WHERE e.wallet=i.wallet AND e.sequence<last.sequence
          AND r.signature=o.packet->>'signature' AND e.command->>'kind' IN ('apply','rollback')
        GROUP BY r.id HAVING sum(CASE WHEN e.command->>'kind'='apply' AND e.result->'applied'='true'::jsonb THEN 1
          WHEN e.command->>'kind'='rollback' THEN -1 ELSE 0 END)<>0)
      AND (((terminal.payload->'projection'->>'sends')::int=0
          AND NOT EXISTS(SELECT FROM public.execution_risk_event e WHERE e.source_event_id=terminal.id))
        OR EXISTS(SELECT FROM public.execution_risk_event e WHERE e.wallet=i.wallet AND e.source_event_id=terminal.id
          AND e.command->>'kind'='outcome' AND e.command->>'outcome'='expired_unlanded'))
      AND EXISTS(SELECT FROM public.execution_risk_event e WHERE e.wallet=i.wallet AND e.command->>'kind'='observe'
        AND e.command->'observation'->>'wallet_event_id'=last.id::text))
 ) ELSE (
 o.canonical_packet::jsonb=o.packet
  AND encode(sha256(convert_to(o.canonical_packet,'UTF8')),'hex')=o.packet_hash
  AND o.packet->>'version'='original_chain_observation_v1'
  AND o.packet->'trading_authorized'='false'::jsonb AND o.packet->'submission_authorized'='false'::jsonb
  AND (o.packet->>'started_at')::timestamptz<=(o.packet->>'observed_at')::timestamptz
  AND EXISTS(SELECT FROM public.execution_signing s JOIN public.execution_intent i ON i.id=s.intent_id
    JOIN public.execution_journal signed ON signed.id=s.event_id
    WHERE s.event_id=o.signing_event_id AND s.intent_id=o.intent_id AND public.execution_signing_valid(s) IS TRUE
      AND (o.action='waiting' OR (o.packet->>'genesis_hash'='5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d'
        AND o.receipt_id IS NOT NULL AND EXISTS(SELECT FROM public.execution_wallet_receipt r
          WHERE r.id=o.receipt_id AND r.wallet=i.wallet AND r.signature=o.packet->>'signature'
            AND r.receipt->>'signature_base64'=signed.payload->'command'->'wire'->>'signatureBase64'
            AND (o.action='rolled_back' OR (o.packet->'transaction'->'transaction'->>0=signed.payload->'command'->'wire'->>'transactionBase64'
              AND o.packet->'receipt'->>'wire_hash'=signed.payload->'command'->'wire'->>'wireHash'
              AND o.packet->'receipt'->'slot'=to_jsonb(r.slot)
              AND o.packet->'block'->>'blockhash'=r.block_hash
              AND o.packet->'status_response'->'value'->0->'slot'=to_jsonb(r.slot)))))
        AND (o.action NOT IN ('confirmed','failure_pending') OR EXISTS(SELECT FROM public.execution_wallet_event e
          WHERE e.id=o.wallet_event_id AND e.wallet=i.wallet AND e.source_event_id=s.event_id
            AND e.command=jsonb_build_object('kind','apply','receipt_id',o.receipt_id::text)
            AND e.result->'applied'='true'::jsonb))
        AND (o.journal_event_id IS NULL OR EXISTS(SELECT FROM public.execution_journal j WHERE j.id=o.journal_event_id
          AND j.intent_id=i.id AND j.payload->'command'->>'kind'=CASE o.action
            WHEN 'confirmed' THEN 'confirmed' WHEN 'finalized' THEN 'finalized' WHEN 'failed' THEN 'chain_failed'
            WHEN 'rolled_back' THEN 'rolled_back' END))
        AND (o.action NOT IN ('finalized','failed') OR EXISTS(SELECT FROM public.execution_wallet_event e
          WHERE e.id=o.reconciliation_event_id AND e.wallet=i.wallet AND e.command->>'kind'='reconcile'
            AND e.state->'history_complete'='true'::jsonb AND e.state->'reconciliation_required'='false'::jsonb
            AND e.state->'pending'='{}'::jsonb AND o.journal_event_id IS NOT NULL))
        AND (o.finality_event_id IS NULL OR EXISTS(SELECT FROM public.execution_wallet_event e
          WHERE e.id=o.finality_event_id AND e.wallet=i.wallet
            AND e.command->>'kind'='finalize' AND e.command->>'receipt_id'=o.receipt_id::text))
        AND (o.action<>'rolled_back' OR EXISTS(SELECT FROM public.execution_wallet_event e WHERE e.id=o.wallet_event_id
          AND e.wallet=i.wallet AND e.command=jsonb_build_object('kind','rollback','receipt_id',o.receipt_id::text)))))
 ) END
$$;

-- A never-submitted expiry contributes no failure-rate sample and cannot block
-- the causal ingestion of later actual submission/outcome receipts.
CREATE OR REPLACE FUNCTION guard_execution_risk_event() RETURNS trigger LANGUAGE plpgsql AS $$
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
     OR e.payload->'command'->>'kind' IN ('finalized','chain_failed')
     OR (e.payload->'command'->>'kind'='expired_unlanded' AND (e.payload->'projection'->>'sends')::int>0))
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
