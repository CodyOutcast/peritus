-- The existing fixed source-admission trigger reads protected research metadata
-- internally. The executor receives no private research-table read grant.
ALTER FUNCTION guard_jupiter_operation() SECURITY DEFINER;
ALTER FUNCTION guard_jupiter_operation() SET search_path=pg_catalog,public;
REVOKE ALL ON FUNCTION guard_jupiter_operation() FROM PUBLIC;

-- Bind new physical quote operations to their original intent/attempt, keeping
-- legacy first-attempt orders and immutable historical signature readers.
ALTER TABLE jupiter_build_operation ADD COLUMN bound_intent_id uuid REFERENCES execution_intent(id),
 ADD COLUMN bound_attempt integer CHECK(bound_attempt BETWEEN 0 AND 2),
 ADD CONSTRAINT jupiter_original_attempt_shape CHECK((bound_intent_id IS NULL)=(bound_attempt IS NULL));
CREATE UNIQUE INDEX execution_quote_attempt_once ON jupiter_build_operation(bound_intent_id,bound_attempt)
 WHERE bound_intent_id IS NOT NULL;
CREATE FUNCTION guard_jupiter_intent_binding() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE root execution_intent; ordinal integer; release strategy_release; wallet_key text;
BEGIN
 IF NEW.bound_intent_id IS NULL THEN RETURN NEW;END IF;
 SELECT wallet INTO STRICT wallet_key FROM execution_intent WHERE id=NEW.bound_intent_id;
 PERFORM pg_advisory_xact_lock(71933540,hashtext(wallet_key));
 SELECT * INTO STRICT root FROM execution_intent WHERE id=NEW.bound_intent_id FOR SHARE;
 SELECT coalesce((SELECT (payload->'projection'->>'attempt')::int FROM execution_journal
   WHERE intent_id=root.id ORDER BY sequence DESC LIMIT 1),0) INTO ordinal;
 SELECT * INTO STRICT release FROM strategy_release WHERE id=(root.intent->>'release')::uuid;
 IF (root.phase<>'reserved' OR NEW.bound_attempt IS DISTINCT FROM ordinal
   OR (NEW.bound_attempt=0 AND NEW.order_id IS DISTINCT FROM root.id)
   OR (NEW.bound_attempt>0 AND NEW.order_id=root.id)
   OR root.intent->>'version' IS DISTINCT FROM 'execution_intent_v2'
   OR root.wallet IS DISTINCT FROM NEW.wallet OR root.intent->>'mint' IS DISTINCT FROM NEW.mint
   OR root.intent->>'side' IS DISTINCT FROM NEW.side
   OR (root.intent->>'amount')::numeric IS DISTINCT FROM NEW.amount
   OR (root.intent->>'minimumOutput')::numeric IS DISTINCT FROM NEW.minimum_output
   OR release.source_hash IS DISTINCT FROM NEW.source_hash OR release.config_hash IS DISTINCT FROM NEW.config_hash
   OR release.variant_id IS DISTINCT FROM NEW.variant_id
   OR release.manifest->'source_artifact'->>'run_id' IS DISTINCT FROM NEW.source_run_id::text) IS NOT FALSE THEN
   RAISE EXCEPTION 'Quote needs original reserved intent, attempt and released source';END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER jupiter_intent_binding_guard BEFORE INSERT ON jupiter_build_operation
 FOR EACH ROW EXECUTE FUNCTION guard_jupiter_intent_binding();
REVOKE ALL ON FUNCTION guard_jupiter_intent_binding() FROM PUBLIC;

CREATE OR REPLACE FUNCTION execution_signing_valid(s public.execution_signing) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 SELECT s.canonical_evidence::jsonb=s.evidence
  AND encode(sha256(convert_to(s.canonical_evidence,'UTF8')),'hex')=s.evidence_hash
  AND s.evidence->>'version'='original_execution_signing_v1'
  AND s.evidence->>'event_id'=s.event_id::text AND s.evidence->>'intent_id'=s.intent_id::text
  AND s.evidence->>'final_id'=s.final_id::text AND (s.evidence->>'attempt')::int=s.attempt
  AND s.evidence->'submission_authorized'='false'::jsonb AND s.evidence->'trading_authorized'='false'::jsonb
  AND EXISTS(SELECT FROM public.execution_journal j JOIN public.execution_intent i ON i.id=j.intent_id
   JOIN public.execution_acceptance a ON a.final_id=s.final_id
   JOIN public.execution_final_simulation f ON f.id=s.final_id
   JOIN public.strategy_release r ON r.id=(i.intent->>'release')::uuid
   JOIN public.execution_simulation_attempt m ON m.id=f.measurement_id
   JOIN public.execution_account_probe p ON p.id=m.probe_id
   JOIN public.jupiter_request q ON q.id=p.request_id
   JOIN public.jupiter_build_operation o ON o.id=q.operation_id
   JOIN public.execution_control_event c ON c.wallet=i.wallet AND c.revision::text=s.evidence->>'authority_revision'
   WHERE j.id=s.event_id AND i.id=s.intent_id AND j.payload->'command'->>'kind'='signed'
    AND j.payload->'projection'->>'phase'='signed' AND (j.payload->'projection'->>'attempt')::int=s.attempt
    AND j.payload->>'at'=s.evidence->>'signed_at'
    AND j.payload->'command'->'wire'->>'wireHash'=s.evidence->>'signed_wire_hash'
    AND j.payload->'projection'->'candidate'->>'messageHash'=s.evidence->>'message_hash'
    AND j.payload->'projection'->'candidate'->>'messageHash'=f.prepared->>'message_hash'
    AND j.payload->'projection'->'candidate'->>'unsignedWireHash'=f.prepared->>'wire_hash'
    AND i.intent->>'targetVersion'=s.evidence->>'target_hash'
    AND i.intent->>'expectedEffectsHash'=j.payload->'projection'->'candidate'->>'effectsHash'
    AND a.report_hash=s.evidence->>'technical_report_hash'
    AND a.report->>'source_hash'=r.source_hash AND a.report->>'config_hash'=r.config_hash
    AND i.intent->>'policyHash'=r.config_hash AND ((o.bound_intent_id=i.id AND o.bound_attempt=s.attempt
        AND ((s.attempt=0 AND o.order_id=i.id) OR (s.attempt>0 AND o.order_id<>i.id)))
      OR (o.bound_intent_id IS NULL AND o.bound_attempt IS NULL AND o.order_id=i.id
        AND (s.attempt=0 OR (s.evidence->>'signed_at')::timestamptz<
          (SELECT applied_at FROM public.schema_migration WHERE name='098_original_quote_attempt_binding.sql'))))
    AND o.wallet=i.wallet
    AND o.mint=i.intent->>'mint' AND o.side=i.intent->>'side' AND o.amount::numeric=(i.intent->>'amount')::numeric
    AND o.minimum_output::numeric=(i.intent->>'minimumOutput')::numeric
    AND a.report->'technically_verified'='true'::jsonb AND a.report->>'wallet'=i.wallet
    AND (a.report->>'observed_at')::timestamptz<=(s.evidence->>'signed_at')::timestamptz
    AND (s.evidence->>'signed_at')::timestamptz<(a.report->>'valid_until')::timestamptz
    AND c.event_hash=s.evidence->>'authority_head_hash' AND c.state->>'release_id'=i.intent->>'release'
    AND c.state->>'mode'=ANY(CASE WHEN i.intent->>'side'='buy' THEN ARRAY['funded'] ELSE ARRAY['funded','reduce_only'] END)
    AND (i.intent->>'side'<>'buy' OR EXISTS(SELECT FROM public.execution_target t
       WHERE t.wallet=i.wallet AND t.release_id::text=i.intent->>'release' AND t.target_hash=i.intent->>'targetVersion' AND t.state='formed'))
    AND (EXISTS(SELECT FROM public.execution_risk_book b WHERE b.wallet=i.wallet AND b.manifest_hash=s.evidence->>'risk_head_hash')
      OR EXISTS(SELECT FROM public.execution_risk_event e WHERE e.wallet=i.wallet AND e.event_hash=s.evidence->>'risk_head_hash'))
    AND (EXISTS(SELECT FROM public.execution_wallet_book b WHERE b.wallet=i.wallet AND b.manifest_hash=s.evidence->>'wallet_head_hash')
      OR EXISTS(SELECT FROM public.execution_wallet_event e WHERE e.wallet=i.wallet AND e.event_hash=s.evidence->>'wallet_head_hash')))
$$;

-- Prospective expiry v2 rejects impossible block-height/slot combinations;
-- v1 originals retain their original factual reader without new replacement authority.
CREATE OR REPLACE FUNCTION execution_chain_observation_valid(o public.execution_chain_observation) RETURNS boolean LANGUAGE sql STABLE
 SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT CASE WHEN o.action='expired' THEN (
o.canonical_packet::jsonb=o.packet
  AND encode(sha256(convert_to(o.canonical_packet,'UTF8')),'hex')=o.packet_hash
  AND o.packet->>'version' IN ('original_chain_expiry_v1','original_chain_expiry_v2')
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
      AND (o.packet->>'version'='original_chain_expiry_v1' OR (
        ((last.command->>'canonical_proof')::jsonb->'core'->'block'->>'blockHeight')::numeric<=(last.state->'reconciled'->>'to_slot')::numeric
        AND (o.packet->'expiry'->>'height_after')::numeric<=(o.packet->'expiry'->'status_after'->'context'->>'slot')::numeric))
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

