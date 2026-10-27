-- Private original signer receipts, committed with the existing TS journal.
-- No role/service/key grant or production activation is installed here.
CREATE TABLE execution_signing (
 event_id uuid PRIMARY KEY REFERENCES execution_journal(id),
 intent_id uuid NOT NULL REFERENCES execution_intent(id),
 final_id uuid NOT NULL REFERENCES execution_acceptance(final_id),
 attempt integer NOT NULL CHECK(attempt BETWEEN 0 AND 2),
 evidence jsonb NOT NULL CHECK(octet_length(evidence::text)<=16384),
 canonical_evidence text NOT NULL CHECK(octet_length(canonical_evidence)<=16384),
 evidence_hash text NOT NULL CHECK(evidence_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(intent_id,attempt)
);
CREATE TRIGGER execution_signing_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_signing
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION execution_signing_valid(s public.execution_signing) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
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
    AND i.intent->>'policyHash'=r.config_hash AND o.order_id=i.id AND o.wallet=i.wallet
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
CREATE FUNCTION guard_execution_signing() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE at timestamptz;
BEGIN
 at=clock_timestamp();
 IF public.execution_signing_valid(NEW) IS NOT TRUE
   OR (NEW.evidence->>'signed_at')::timestamptz>at
   OR at-(NEW.evidence->>'signed_at')::timestamptz>interval '5 seconds' THEN
  RAISE EXCEPTION 'Signing receipt requires original journal, technical, owner, target, wallet and risk bindings';END IF;
 NEW.created_at=at;RETURN NEW;
END $$;
CREATE TRIGGER execution_signing_guard BEFORE INSERT ON execution_signing FOR EACH ROW EXECUTE FUNCTION guard_execution_signing();
CREATE FUNCTION require_original_execution_signing() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
BEGIN
 IF NEW.payload->'command'->>'kind'='signed'
   AND EXISTS(SELECT FROM public.control c JOIN public.execution_intent i ON i.id=NEW.intent_id
     WHERE c.singleton AND c.execution_wallet=i.wallet AND c.execution_mode IN ('funded','reduce_only'))
   AND NOT EXISTS(SELECT FROM public.execution_signing s WHERE s.event_id=NEW.id AND public.execution_signing_valid(s) IS TRUE) THEN
  RAISE EXCEPTION 'Funded signed bytes and original signing receipt must commit atomically';END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER execution_signing_atomic AFTER INSERT ON execution_journal
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_original_execution_signing();
REVOKE ALL ON execution_signing FROM PUBLIC;
REVOKE ALL ON FUNCTION execution_signing_valid(public.execution_signing),guard_execution_signing(),require_original_execution_signing() FROM PUBLIC;
