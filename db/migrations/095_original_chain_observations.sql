-- New actual receipt reader; old raw receipts/projections remain immutable.
CREATE OR REPLACE FUNCTION guard_execution_wallet_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM 1 FROM execution_wallet_book WHERE wallet=NEW.wallet FOR UPDATE;
 IF (NEW.canonical_result::jsonb IS DISTINCT FROM NEW.raw_result
   OR NEW.result_hash<>encode(sha256(convert_to(NEW.canonical_result,'UTF8')),'hex')
   OR NOT coalesce(NEW.receipt->>'version' IN ('actual_wallet_receipt_v1','actual_wallet_receipt_v2'),false)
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
CREATE TABLE execution_chain_observation (
 id uuid PRIMARY KEY,
 intent_id uuid NOT NULL REFERENCES execution_intent(id),
 signing_event_id uuid NOT NULL REFERENCES execution_signing(event_id),
 packet jsonb NOT NULL CHECK(octet_length(packet::text)<=4194304),
 canonical_packet text NOT NULL CHECK(octet_length(canonical_packet)<=4194304),
 packet_hash text NOT NULL CHECK(packet_hash~'^[0-9a-f]{64}$'),
 action text NOT NULL CHECK(action IN ('waiting','confirmed','failure_pending','finalized','failed','rolled_back')),
 receipt_id uuid REFERENCES execution_wallet_receipt(id),
 wallet_event_id uuid REFERENCES execution_wallet_event(id),
 journal_event_id uuid UNIQUE REFERENCES execution_journal(id),
 finality_event_id uuid REFERENCES execution_wallet_event(id),
 reconciliation_event_id uuid REFERENCES execution_wallet_event(id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER execution_chain_observation_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_chain_observation
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION execution_chain_observation_valid(o public.execution_chain_observation) RETURNS boolean LANGUAGE sql STABLE
 SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT o.canonical_packet::jsonb=o.packet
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
$$;
CREATE FUNCTION guard_execution_chain_observation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF public.execution_chain_observation_valid(NEW) IS NOT TRUE
   OR (NEW.packet->>'observed_at')::timestamptz>clock_timestamp() THEN
  RAISE EXCEPTION 'Chain observation requires original signed source, wallet and journal facts';END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER execution_chain_observation_guard BEFORE INSERT ON execution_chain_observation
 FOR EACH ROW EXECUTE FUNCTION guard_execution_chain_observation();
REVOKE ALL ON execution_chain_observation FROM PUBLIC;
REVOKE ALL ON FUNCTION execution_chain_observation_valid(public.execution_chain_observation),guard_execution_chain_observation() FROM PUBLIC;
