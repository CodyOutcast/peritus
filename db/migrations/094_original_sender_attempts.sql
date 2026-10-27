-- One durable original-byte send attempt before I/O. No service/role activation.
CREATE TABLE execution_sender_attempt (
 event_id uuid PRIMARY KEY REFERENCES execution_journal(id),
 intent_id uuid NOT NULL REFERENCES execution_intent(id),
 signing_event_id uuid NOT NULL REFERENCES execution_signing(event_id),
 attempt integer NOT NULL CHECK(attempt BETWEEN 0 AND 2),
 send integer NOT NULL CHECK(send BETWEEN 1 AND 3),
 request jsonb NOT NULL CHECK(octet_length(request::text)<=8192),
 canonical_request text NOT NULL CHECK(octet_length(canonical_request)<=8192),
 request_hash text NOT NULL CHECK(request_hash~'^[0-9a-f]{64}$'),
 evidence jsonb NOT NULL CHECK(octet_length(evidence::text)<=16384),
 canonical_evidence text NOT NULL CHECK(octet_length(canonical_evidence)<=16384),
 evidence_hash text NOT NULL CHECK(evidence_hash~'^[0-9a-f]{64}$'),
 state text NOT NULL DEFAULT 'reserved' CHECK(state IN ('reserved','accepted','unknown','rejected')),
 started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 call_deadline timestamptz NOT NULL DEFAULT clock_timestamp()+interval '2 seconds',
 finished_at timestamptz,
 result_event_id uuid UNIQUE REFERENCES execution_journal(id),
 http_status integer CHECK(http_status BETWEEN 100 AND 599),
 response_hash text CHECK(response_hash~'^[0-9a-f]{64}$'),
 error_code text CHECK(error_code~'^[a-z][a-z0-9_]{0,79}$'),
 retry_after_seconds integer NOT NULL DEFAULT 0 CHECK(retry_after_seconds BETWEEN 0 AND 86400),
 retry_at timestamptz,
 CHECK((state='reserved')=(finished_at IS NULL)),
 CHECK((state='reserved')=(result_event_id IS NULL)),
 UNIQUE(intent_id,attempt,send)
);
CREATE TRIGGER execution_sender_attempt_permanent BEFORE DELETE OR TRUNCATE ON execution_sender_attempt
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION execution_sender_attempt_valid(a public.execution_sender_attempt) RETURNS boolean LANGUAGE sql STABLE
 SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT a.canonical_request::jsonb=a.request AND a.canonical_evidence::jsonb=a.evidence
  AND encode(sha256(convert_to(a.canonical_request,'UTF8')),'hex')=a.request_hash
  AND encode(sha256(convert_to(a.canonical_evidence,'UTF8')),'hex')=a.evidence_hash
  AND a.evidence->>'version'='original_sender_admission_v1'
  AND a.evidence->>'endpoint'='https://sender.helius-rpc.com/fast?swqos_only=true'
  AND a.evidence->'submission_authorized'='false'::jsonb AND a.evidence->'trading_authorized'='false'::jsonb
  AND a.call_deadline=a.started_at+interval '2 seconds'
  AND (a.evidence->'height'->>'started_at')::timestamptz<=(a.evidence->'height'->>'received_at')::timestamptz
  AND (a.evidence->'height'->>'received_at')::timestamptz<=a.started_at
  AND a.started_at-(a.evidence->'height'->>'received_at')::timestamptz<=interval '5 seconds'
  AND EXISTS(SELECT FROM public.execution_journal j JOIN public.execution_signing s ON s.event_id=a.signing_event_id
    JOIN public.execution_journal signed ON signed.id=s.event_id
    JOIN public.execution_intent i ON i.id=a.intent_id
    JOIN public.execution_final_simulation f ON f.id=s.final_id
    JOIN public.execution_control_event c ON c.wallet=i.wallet AND c.revision::text=a.evidence->>'authority_revision'
    WHERE j.id=a.event_id AND j.intent_id=a.intent_id AND s.intent_id=a.intent_id AND s.attempt=a.attempt
      AND public.execution_signing_valid(s) IS TRUE
      AND c.event_hash=a.evidence->>'authority_head_hash'
      AND c.state->>'mode'=ANY(CASE WHEN i.intent->>'side'='buy' THEN ARRAY['funded'] ELSE ARRAY['funded','reduce_only'] END)
      AND j.payload->'command'=jsonb_build_object('kind','broadcast_started',
        'wireHash',signed.payload->'command'->'wire'->>'wireHash','currentBlockHeight',a.evidence->'height'->'value')
      AND j.payload->'projection'->'wire'=signed.payload->'command'->'wire'
      AND (j.payload->'projection'->>'sends')::int=a.send AND (j.payload->'projection'->>'attempt')::int=a.attempt
      AND (a.evidence->'height'->>'value')::bigint<=(j.payload->'projection'->'candidate'->>'lastValidBlockHeight')::bigint
      AND f.diagnostic->'slot'=a.evidence->'minimum_slot' AND (a.evidence->>'minimum_slot')::bigint>0
      AND a.request=jsonb_build_object('jsonrpc','2.0','id',a.event_id::text,'method','sendTransaction',
        'params',jsonb_build_array(signed.payload->'command'->'wire'->>'transactionBase64',
          jsonb_build_object('encoding','base64','skipPreflight',false,'preflightCommitment','confirmed',
            'maxRetries',0,'minContextSlot',(a.evidence->>'minimum_slot')::bigint)))
      AND (EXISTS(SELECT FROM public.execution_wallet_book b WHERE b.wallet=i.wallet AND b.manifest_hash=a.evidence->>'wallet_head_hash')
        OR EXISTS(SELECT FROM public.execution_wallet_event e WHERE e.wallet=i.wallet AND e.event_hash=a.evidence->>'wallet_head_hash'))
      AND (EXISTS(SELECT FROM public.execution_risk_book b WHERE b.wallet=i.wallet AND b.manifest_hash=a.evidence->>'risk_head_hash')
        OR EXISTS(SELECT FROM public.execution_risk_event e WHERE e.wallet=i.wallet AND e.event_hash=a.evidence->>'risk_head_hash'))
      AND ((a.state='reserved' AND a.result_event_id IS NULL AND a.finished_at IS NULL
          AND a.http_status IS NULL AND a.response_hash IS NULL AND a.error_code IS NULL AND a.retry_after_seconds=0 AND a.retry_at IS NULL)
        OR (a.state IN ('accepted','unknown','rejected') AND a.finished_at>=a.started_at
          AND a.retry_at=a.finished_at+a.retry_after_seconds*interval '1 second'
          AND (a.state<>'accepted' OR (a.http_status=200 AND a.response_hash IS NOT NULL AND a.retry_after_seconds=0)) AND EXISTS(
          SELECT FROM public.execution_journal result WHERE result.id=a.result_event_id AND result.intent_id=a.intent_id
            AND result.payload->'command'=jsonb_build_object('kind','submission_result','outcome',a.state,
              'wireHash',signed.payload->'command'->'wire'->>'wireHash',
              'signatureBase64',signed.payload->'command'->'wire'->>'signatureBase64')))))
$$;
CREATE FUNCTION guard_execution_sender_attempt() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE j public.execution_journal; s public.execution_signing; signed public.execution_journal;
 i public.execution_intent; at timestamptz; options jsonb;
BEGIN
 at=clock_timestamp();
 IF TG_OP='UPDATE' THEN
  SELECT * INTO STRICT j FROM public.execution_journal WHERE id=NEW.result_event_id;
  SELECT * INTO STRICT signed FROM public.execution_journal WHERE id=OLD.signing_event_id;
  IF OLD.state<>'reserved' OR NEW.state NOT IN ('accepted','unknown','rejected')
    OR (to_jsonb(NEW)-ARRAY['state','finished_at','result_event_id','http_status','response_hash','error_code','retry_after_seconds'])
      IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','finished_at','result_event_id','http_status','response_hash','error_code','retry_after_seconds'])
    OR j.intent_id IS DISTINCT FROM OLD.intent_id
    OR j.payload->'command' IS DISTINCT FROM jsonb_build_object('kind','submission_result','outcome',NEW.state,
      'wireHash',signed.payload->'command'->'wire'->>'wireHash',
      'signatureBase64',signed.payload->'command'->'wire'->>'signatureBase64')
    OR (NEW.state='accepted' AND (NEW.http_status IS DISTINCT FROM 200 OR NEW.response_hash IS NULL OR NEW.retry_after_seconds<>0)) THEN
   RAISE EXCEPTION 'Sender outcome must close its original reserved request once';END IF;
  NEW.finished_at=at;NEW.retry_at=at+NEW.retry_after_seconds*interval '1 second';
  IF public.execution_sender_attempt_valid(NEW) IS NOT TRUE THEN RAISE EXCEPTION 'Original Sender outcome proof mismatch';END IF;
  RETURN NEW;
 END IF;
 SELECT * INTO STRICT j FROM public.execution_journal WHERE id=NEW.event_id;
 SELECT * INTO STRICT s FROM public.execution_signing WHERE event_id=NEW.signing_event_id;
 SELECT * INTO STRICT signed FROM public.execution_journal WHERE id=s.event_id;
 SELECT * INTO STRICT i FROM public.execution_intent WHERE id=NEW.intent_id;
 options=NEW.request->'params'->1;
 IF NEW.state<>'reserved' OR NEW.result_event_id IS NOT NULL OR NEW.finished_at IS NOT NULL
   OR NEW.http_status IS NOT NULL OR NEW.response_hash IS NOT NULL OR NEW.error_code IS NOT NULL
   OR NEW.retry_after_seconds<>0 OR NEW.retry_at IS NOT NULL
   OR s.intent_id<>NEW.intent_id OR j.intent_id<>NEW.intent_id OR s.attempt<>NEW.attempt
   OR public.execution_signing_valid(s) IS NOT TRUE
   OR j.payload->'command'->>'kind' IS DISTINCT FROM 'broadcast_started'
   OR (j.payload->'projection'->>'sends')::int IS DISTINCT FROM NEW.send
   OR (j.payload->'projection'->>'attempt')::int IS DISTINCT FROM NEW.attempt
   OR j.payload->'projection'->'wire' IS DISTINCT FROM signed.payload->'command'->'wire'
   OR NEW.request->>'jsonrpc' IS DISTINCT FROM '2.0' OR NEW.request->>'method' IS DISTINCT FROM 'sendTransaction'
   OR NEW.request->>'id' IS DISTINCT FROM NEW.event_id::text
   OR jsonb_array_length(NEW.request->'params') IS DISTINCT FROM 2
   OR NEW.request->'params'->>0 IS DISTINCT FROM signed.payload->'command'->'wire'->>'transactionBase64'
   OR options IS DISTINCT FROM jsonb_build_object('encoding','base64','skipPreflight',false,
      'preflightCommitment','confirmed','maxRetries',0,'minContextSlot',(NEW.evidence->>'minimum_slot')::bigint)
   OR NEW.request IS DISTINCT FROM NEW.canonical_request::jsonb
   OR encode(sha256(convert_to(NEW.canonical_request,'UTF8')),'hex')<>NEW.request_hash
   OR NEW.evidence IS DISTINCT FROM NEW.canonical_evidence::jsonb
   OR encode(sha256(convert_to(NEW.canonical_evidence,'UTF8')),'hex')<>NEW.evidence_hash
   OR NEW.evidence->>'version' IS DISTINCT FROM 'original_sender_admission_v1'
   OR NEW.evidence->>'endpoint' IS DISTINCT FROM 'https://sender.helius-rpc.com/fast?swqos_only=true'
   OR NOT EXISTS(SELECT FROM public.execution_final_simulation f WHERE f.id=s.final_id
     AND f.diagnostic->'slot'=NEW.evidence->'minimum_slot' AND (NEW.evidence->>'minimum_slot')::bigint>0)
   OR NEW.evidence->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.evidence->'submission_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.evidence->'height'->'value' IS DISTINCT FROM j.payload->'command'->'currentBlockHeight'
   OR (NEW.evidence->'height'->>'value')::bigint>(j.payload->'projection'->'candidate'->>'lastValidBlockHeight')::bigint
   OR (NEW.evidence->'height'->>'received_at')::timestamptz>at
   OR (NEW.evidence->'height'->>'started_at')::timestamptz>(NEW.evidence->'height'->>'received_at')::timestamptz
   OR at-(NEW.evidence->'height'->>'received_at')::timestamptz>interval '5 seconds'
   OR NOT EXISTS(SELECT FROM public.control c WHERE c.singleton AND c.execution_wallet=i.wallet
     AND c.execution_revision::text=NEW.evidence->>'authority_revision'
     AND c.execution_head_hash=NEW.evidence->>'authority_head_hash'
     AND c.execution_mode=ANY(CASE WHEN i.intent->>'side'='buy' THEN ARRAY['funded'] ELSE ARRAY['funded','reduce_only'] END))
   OR NOT EXISTS(SELECT FROM public.execution_wallet_book b WHERE b.wallet=i.wallet AND b.head_hash=NEW.evidence->>'wallet_head_hash')
   OR NOT EXISTS(SELECT FROM public.execution_risk_book b WHERE b.wallet=i.wallet AND b.head_hash=NEW.evidence->>'risk_head_hash') THEN
  RAISE EXCEPTION 'Sender requires original signed bytes, preflight, height, authority, wallet and risk';END IF;
 NEW.started_at=at;NEW.call_deadline=at+interval '2 seconds';
 IF public.execution_sender_attempt_valid(NEW) IS NOT TRUE THEN RAISE EXCEPTION 'Original Sender request proof mismatch';END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER execution_sender_attempt_guard BEFORE INSERT OR UPDATE ON execution_sender_attempt
 FOR EACH ROW EXECUTE FUNCTION guard_execution_sender_attempt();
CREATE FUNCTION require_sender_outcome_before_settlement() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.payload->'command'->>'kind' IN ('confirmed','finalized','chain_failed','expired_unlanded','replacement','cancelled')
   AND EXISTS(SELECT FROM public.execution_sender_attempt a WHERE a.intent_id=NEW.intent_id AND a.state='reserved') THEN
  RAISE EXCEPTION 'Recover original pending Sender request before settlement or replacement';END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER execution_sender_settlement_guard BEFORE INSERT ON execution_journal
 FOR EACH ROW EXECUTE FUNCTION require_sender_outcome_before_settlement();
REVOKE ALL ON execution_sender_attempt FROM PUBLIC;
REVOKE ALL ON FUNCTION guard_execution_sender_attempt() FROM PUBLIC;
REVOKE ALL ON FUNCTION execution_sender_attempt_valid(public.execution_sender_attempt) FROM PUBLIC;
REVOKE ALL ON FUNCTION require_sender_outcome_before_settlement() FROM PUBLIC;
