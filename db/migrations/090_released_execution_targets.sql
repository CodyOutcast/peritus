-- Permanent native released-engine decisions. No funded role/service/key grant.
CREATE TABLE execution_target (
 id uuid PRIMARY KEY,
 wallet text NOT NULL CHECK(wallet~'^[1-9A-HJ-NP-Za-km-z]{32,44}$'),
 release_id uuid NOT NULL REFERENCES strategy_release(id),
 release_hash text NOT NULL CHECK(release_hash~'^[0-9a-f]{64}$'),
 source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
 config_hash text NOT NULL CHECK(config_hash~'^[0-9a-f]{64}$'),
 decision_at timestamptz NOT NULL,
 state text NOT NULL CHECK(state IN ('formed','skipped')),
 target_hash text UNIQUE CHECK(target_hash~'^[0-9a-f]{64}$'),
 target jsonb,canonical_target text,
 evidence jsonb NOT NULL CHECK(octet_length(evidence::text)<=2097152),
 canonical_evidence text NOT NULL CHECK(octet_length(canonical_evidence)<=1048576),
 evidence_hash text NOT NULL CHECK(evidence_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(wallet,release_id,decision_at),
 CHECK((state='formed')=(target IS NOT NULL AND target_hash IS NOT NULL AND canonical_target IS NOT NULL))
);
CREATE TRIGGER execution_target_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_target
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION execution_target_valid(t public.execution_target) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 SELECT t.canonical_evidence::jsonb=t.evidence AND encode(sha256(convert_to(t.canonical_evidence,'UTF8')),'hex')=t.evidence_hash
   AND t.evidence->>'version'='released_native_execution_target_v1'
   AND t.evidence->>'wallet'=t.wallet AND t.evidence->>'release_id'=t.release_id::text
   AND t.evidence->>'release_hash'=t.release_hash AND t.evidence->>'source_hash'=t.source_hash
   AND t.evidence->>'config_hash'=t.config_hash AND (t.evidence->>'decision_at')::timestamptz=t.decision_at
   AND t.evidence->'decision'->>'status'=t.state AND (t.evidence->'decision'->>'decision_at')::timestamptz=t.decision_at
   AND t.evidence->'signing_authorized'='false'::jsonb AND t.evidence->'submission_authorized'='false'::jsonb
   AND t.evidence->'trading_authorized'='false'::jsonb AND jsonb_typeof(t.evidence->'input_refs')='array'
   AND EXISTS(SELECT FROM public.strategy_release r WHERE r.id=t.release_id AND r.manifest_hash=t.release_hash
     AND r.source_hash=t.source_hash AND r.config_hash=t.config_hash)
   AND EXISTS(SELECT FROM public.execution_control_event c WHERE c.wallet=t.wallet
     AND c.revision::text=t.evidence->>'authority_revision' AND c.event_hash=t.evidence->>'authority_head_hash'
     AND c.state->>'mode'='funded' AND c.state->>'release_id'=t.release_id::text
     AND c.state->>'engineering_hash'=t.evidence->>'engineering_hash')
   AND (EXISTS(SELECT FROM public.execution_risk_book r WHERE r.wallet=t.wallet AND r.manifest_hash=t.evidence->>'risk_head_hash')
     OR EXISTS(SELECT FROM public.execution_risk_event e WHERE e.wallet=t.wallet AND e.event_hash=t.evidence->>'risk_head_hash'))
   AND (EXISTS(SELECT FROM public.execution_wallet_book w WHERE w.wallet=t.wallet AND w.manifest_hash=t.evidence->>'wallet_head_hash')
     OR EXISTS(SELECT FROM public.execution_wallet_event e WHERE e.wallet=t.wallet AND e.event_hash=t.evidence->>'wallet_head_hash'))
   AND NOT EXISTS(SELECT FROM jsonb_array_elements(t.evidence->'input_refs') ref WHERE NOT EXISTS(
     SELECT FROM public.snapshot_round s JOIN public.artifact a ON a.id=s.id
     WHERE s.id::text=ref->>'id' AND public.collection_round_identity(s.id)=ref->>'input_hash'
       AND s.due_at=(ref->>'due_at')::timestamptz AND s.due_at<=t.decision_at
       AND s.decided_at<=t.decision_at AND a.created_at<=t.decision_at AND a.first_received<=t.decision_at
       AND greatest(s.decided_at,a.created_at)=(ref->>'available_at')::timestamptz))
   AND ((t.state='skipped' AND t.target IS NULL AND t.target_hash IS NULL AND t.canonical_target IS NULL AND t.evidence->'target'='null'::jsonb)
     OR (t.state='formed' AND jsonb_typeof(t.target)='object' AND t.canonical_target::jsonb=t.target-'id'
       AND encode(sha256(convert_to(t.canonical_target,'UTF8')),'hex')=t.target_hash
       AND t.target->>'id'=t.target_hash AND t.evidence->'target'=t.target
       AND t.target->>'wallet'=t.wallet AND (t.target->>'decision_at')::timestamptz=t.decision_at
       AND t.target->>'nav_lamports'=t.evidence->>'nav_lamports' AND jsonb_typeof(t.target->'ranked')='array'
       AND jsonb_array_length(t.target->'ranked') BETWEEN 1 AND 5
       AND (t.target->>'expires_at')::timestamptz>t.decision_at
       AND (t.target->>'expires_at')::timestamptz<=t.decision_at+interval '5 minutes'))
$$;
CREATE FUNCTION guard_execution_target() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE c public.control; r public.strategy_release; at timestamptz; spec jsonb; ref jsonb; prior_due timestamptz;
BEGIN
 PERFORM pg_advisory_xact_lock(71933540,hashtext(NEW.wallet));
 SELECT * INTO STRICT c FROM public.control WHERE singleton FOR SHARE;
 SELECT * INTO STRICT r FROM public.strategy_release WHERE id=NEW.release_id;
 spec=r.manifest->'configuration';
 at=clock_timestamp();
 IF public.execution_target_valid(NEW) IS NOT TRUE OR c.execution_mode<>'funded' OR c.authorized_capital<=0
   OR c.execution_wallet IS DISTINCT FROM NEW.wallet OR c.execution_release_id IS DISTINCT FROM NEW.release_id
   OR c.execution_engineering_hash IS DISTINCT FROM NEW.evidence->>'engineering_hash'
   OR c.execution_revision::text IS DISTINCT FROM NEW.evidence->>'authority_revision'
   OR c.execution_head_hash IS DISTINCT FROM NEW.evidence->>'authority_head_hash'
   OR NEW.decision_at>at OR at-NEW.decision_at>interval '120 seconds'
   OR extract(epoch FROM NEW.decision_at)::numeric%(60*(r.manifest->'configuration'->>'decision_minutes')::int)<>0
   OR NOT EXISTS(SELECT FROM public.execution_risk_book WHERE wallet=NEW.wallet AND head_hash=NEW.evidence->>'risk_head_hash')
   OR NOT EXISTS(SELECT FROM public.execution_wallet_book WHERE wallet=NEW.wallet AND head_hash=NEW.evidence->>'wallet_head_hash') THEN
   RAISE EXCEPTION 'Execution target requires original released engine, causal capture and current owner/wallet/risk heads';END IF;
 IF jsonb_array_length(NEW.evidence->'input_refs')>(spec->>'warmup_minutes')::int+7 THEN
   RAISE EXCEPTION 'Execution target native history bound';END IF;
 FOR ref IN SELECT * FROM jsonb_array_elements(NEW.evidence->'input_refs') LOOP
   IF (ref->>'due_at')::timestamptz<NEW.decision_at-make_interval(mins=>(spec->>'warmup_minutes')::int+6)
     OR (ref->>'due_at')::timestamptz<=prior_due THEN RAISE EXCEPTION 'Execution target original causal order';END IF;
   prior_due=(ref->>'due_at')::timestamptz;
 END LOOP;
 IF NEW.state='formed' AND (jsonb_array_length(NEW.evidence->'input_refs')<(spec->>'warmup_minutes')::int+1
   OR jsonb_typeof(NEW.evidence->'decision'->'cohort') IS DISTINCT FROM 'array'
   OR NEW.evidence->'decision'->>'feature_available_at' IS NULL
   OR jsonb_array_length(NEW.evidence->'decision'->'cohort')<(spec->>'minimum_names')::int
   OR jsonb_array_length(NEW.target->'ranked')<>(spec->>'top_n')::int
   OR (NEW.evidence->'decision'->>'feature_available_at')::timestamptz>NEW.decision_at
   OR (SELECT count(*) FROM jsonb_array_elements(NEW.evidence->'decision'->'cohort') p WHERE p->'selected'='true'::jsonb)
      <>jsonb_array_length(NEW.target->'ranked')
   OR EXISTS(SELECT FROM jsonb_array_elements(NEW.target->'ranked') ranked WHERE NOT EXISTS(
     SELECT FROM jsonb_array_elements(NEW.evidence->'decision'->'cohort') p WHERE p->'selected'='true'::jsonb
       AND p->>'mint'=ranked->>'mint' AND (p->>'score')::numeric=(ranked->>'score')::numeric))) IS NOT FALSE THEN
   RAISE EXCEPTION 'Execution target must match complete original native computed cohort';END IF;
 NEW.created_at=at;RETURN NEW;
END $$;
CREATE TRIGGER execution_target_guard BEFORE INSERT ON execution_target FOR EACH ROW EXECUTE FUNCTION guard_execution_target();
REVOKE ALL ON execution_target FROM PUBLIC;
REVOKE ALL ON FUNCTION execution_target_valid(public.execution_target),guard_execution_target() FROM PUBLIC;
