-- Adopt one original qualified release after a flat weekly owner handover.
-- All historical manifests/events stay immutable; policy lives in the same
-- risk projection and never clears peaks, counters, stops or allowances.
CREATE UNIQUE INDEX execution_one_adoption_per_week ON execution_control_event
 (wallet,(date_trunc('week',created_at AT TIME ZONE 'UTC'))) WHERE command->>'action'='adopt_release';
DO $$
DECLARE definition text; original text;
BEGIN
 definition=pg_get_functiondef('guard_execution_risk_event()'::regprocedure);
 original=$old$k NOT IN ('observe','valuation','invalidate','submitted','outcome','clear_stop')$old$;
 IF position(original IN definition)=0 THEN RAISE EXCEPTION 'adoption_original_risk_kinds'; END IF;
 definition=replace(definition,original,$new$k NOT IN ('observe','valuation','invalidate','submitted','outcome','clear_stop','adopt_policy')$new$);
 original=$old$NEW.operator_authorized IS DISTINCT FROM (k='clear_stop') OR (k='clear_stop' AND NOT ($old$;
 IF position(original IN definition)=0 THEN RAISE EXCEPTION 'adoption_original_owner_guard'; END IF;
 definition=replace(definition,original,$new$NEW.operator_authorized IS DISTINCT FROM (k IN ('clear_stop','adopt_policy')) OR (k IN ('clear_stop','adopt_policy') AND NOT ($new$);
 EXECUTE definition;
END $$;

CREATE FUNCTION guard_execution_policy_adoption() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE c control; previous jsonb; o jsonb;
BEGIN
 IF NEW.command->>'kind'<>'adopt_policy' THEN RETURN NEW; END IF;
 SELECT * INTO STRICT c FROM control WHERE singleton FOR UPDATE;
 SELECT state INTO STRICT previous FROM execution_risk_event WHERE wallet=NEW.wallet AND sequence=NEW.sequence-1;
 o=previous->'observation';
 IF (c.execution_mode NOT IN ('disabled','shadow','reduce_only','halted') OR c.execution_wallet<>NEW.wallet
   OR NEW.command->'owner_request'->>'action' IS DISTINCT FROM 'adopt_release'
   OR NEW.command->'owner_request'->>'wallet' IS DISTINCT FROM NEW.wallet
   OR (NEW.command->'owner_request'->>'expected_revision')::bigint IS DISTINCT FROM c.execution_revision
   OR NEW.command->'owner_request'->>'risk_head_hash' IS DISTINCT FROM NEW.previous_hash
   OR NEW.command->>'previous_policy_hash'!~'^[0-9a-f]{64}$'
   OR NOT NEW.operator_authorized OR NEW.state->'adopted_policy' IS DISTINCT FROM NEW.command->'policy'
   OR (NEW.state-ARRAY['last_at','adopted_policy','latched_reasons']) IS DISTINCT FROM
      (previous-ARRAY['last_at','adopted_policy','latched_reasons'])
   OR NOT ((NEW.state->'latched_reasons') @> (previous->'latched_reasons'))
   OR previous->'reconciliation_required' IS DISTINCT FROM 'false'::jsonb
   OR o->'complete' IS DISTINCT FROM 'true'::jsonb OR o->'holdings' IS DISTINCT FROM '[]'::jsonb
   OR o->'pending' IS DISTINCT FROM '[]'::jsonb
   OR (o->>'observed_at')::timestamptz NOT BETWEEN clock_timestamp()-interval '5 seconds' AND clock_timestamp()
   OR EXISTS(SELECT FROM execution_intent WHERE wallet=NEW.wallet AND phase NOT IN ('finalized','cancelled'))
   OR NOT EXISTS(SELECT FROM execution_wallet_book b JOIN execution_wallet_event e ON e.wallet=b.wallet AND e.event_hash=b.head_hash
     WHERE b.wallet=NEW.wallet AND e.event_hash=NEW.command->'owner_request'->>'wallet_head_hash'
       AND e.state->'pending'='{}'::jsonb AND e.state->'history_complete'='true'::jsonb
       AND e.state->'reconciliation_required'='false'::jsonb
       AND NOT EXISTS(SELECT FROM jsonb_each(e.state->'positions') p WHERE (p.value->>'units')::numeric<>0))) IS NOT FALSE THEN
   RAISE EXCEPTION 'Policy adoption needs restricted original flat heads and cannot reset financial history'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER execution_policy_adoption_guard BEFORE INSERT ON execution_risk_event
 FOR EACH ROW EXECUTE FUNCTION guard_execution_policy_adoption();

CREATE FUNCTION require_execution_policy_owner() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.command->>'kind'='adopt_policy' AND NOT EXISTS(SELECT FROM execution_control_event c
   WHERE c.id=(NEW.command->'owner_request'->>'id')::uuid AND c.wallet=NEW.wallet
     AND c.command=NEW.command->'owner_request' AND c.command->>'action'='adopt_release'
     AND c.evidence->>'risk_event_id'=NEW.id::text AND c.evidence->>'risk_head_hash'=NEW.event_hash) THEN
   RAISE EXCEPTION 'Adopted policy requires its atomic original owner handover'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER execution_policy_owner_atomic AFTER INSERT ON execution_risk_event
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.command->>'kind'='adopt_policy')
 EXECUTE FUNCTION require_execution_policy_owner();
REVOKE ALL ON FUNCTION guard_execution_policy_adoption(),require_execution_policy_owner() FROM PUBLIC;

DO $$
DECLARE definition text; original text;
BEGIN
 definition=pg_get_functiondef('guard_execution_control_event()'::regprocedure);
 original=$old$action NOT IN ('approve_envelope','activate','restrict','review_source')$old$;
 IF position(original IN definition)=0 THEN RAISE EXCEPTION 'adoption_original_owner_actions'; END IF;
 definition=replace(definition,original,$new$action NOT IN ('approve_envelope','activate','restrict','review_source','adopt_release')$new$);
 original=$old$ ELSE
   IF s->'envelope' IS DISTINCT FROM c.execution_envelope OR s->>'engineering_hash' IS DISTINCT FROM c.execution_engineering_hash THEN$old$;
 IF position(original IN definition)=0 THEN RAISE EXCEPTION 'adoption_original_owner_branch'; END IF;
 definition=replace(definition,original,$new$ ELSIF action='adopt_release' THEN
   IF (c.execution_mode NOT IN ('disabled','shadow','reduce_only','halted')
     OR s->>'mode' IS DISTINCT FROM c.execution_mode OR (s->>'capital_lamports')::numeric IS DISTINCT FROM c.authorized_capital
     OR s->'envelope' IS DISTINCT FROM c.execution_envelope OR s->>'engineering_hash' IS DISTINCT FROM c.execution_engineering_hash
     OR s->>'release_id' IS DISTINCT FROM NEW.command->>'release_id' OR (s->>'release_id')::uuid=c.execution_release_id
     OR NOT (s->'envelope'->'releases'?(s->>'release_id'))
     OR extract(isodow FROM clock_timestamp() AT TIME ZONE 'UTC')<>1
     OR (clock_timestamp() AT TIME ZONE 'UTC')::time<time '03:20'
     OR NEW.evidence->'selection'->>'revision' IS DISTINCT FROM c.execution_revision::text
     OR NEW.evidence->'selection'->>'control_head_hash' IS DISTINCT FROM c.execution_head_hash
     OR NEW.evidence->'selection'->'decision'->>'candidate' IS DISTINCT FROM s->>'release_id'
     OR NEW.evidence->'selection'->'decision'->>'action' NOT IN ('propose_switch','propose_first')
     OR NOT EXISTS(SELECT FROM strategy_release r JOIN strategy_qualification q ON q.book_id=r.book_id
       WHERE r.id=(s->>'release_id')::uuid AND r.manifest_hash=NEW.evidence->>'release_hash'
         AND r.manifest_hash=s->'envelope'->'releases'->>(s->>'release_id') AND q.report->'qualification_eligible'='true'::jsonb)
     OR fixed_strategy_entry_status((s->>'release_id')::uuid)->'eligible' IS DISTINCT FROM 'true'::jsonb
     OR NOT EXISTS(SELECT FROM execution_risk_book b JOIN execution_risk_event e ON e.wallet=b.wallet AND e.event_hash=b.head_hash
       WHERE b.wallet=NEW.wallet AND e.id=(NEW.evidence->>'risk_event_id')::uuid AND e.event_hash=NEW.evidence->>'risk_head_hash'
         AND e.command->>'kind'='adopt_policy' AND e.command->'owner_request'=NEW.command)) IS NOT FALSE THEN
     RAISE EXCEPTION 'Weekly adoption needs the original flat policy event, current qualified selection and unchanged authority'; END IF;
 ELSE
   IF s->'envelope' IS DISTINCT FROM c.execution_envelope OR s->>'engineering_hash' IS DISTINCT FROM c.execution_engineering_hash THEN$new$);
 EXECUTE definition;
END $$;
