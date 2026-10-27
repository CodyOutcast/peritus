-- Original full-position liquidation marks in the existing wallet risk journal.
-- No key, provider call, new financial table or funded authority.
CREATE OR REPLACE FUNCTION guard_execution_risk_wallet_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE o jsonb; e execution_wallet_event; native_cash numeric; h jsonb; ref uuid; a execution_acceptance;
  ord jupiter_build_operation; fin execution_final_simulation; release strategy_release; fact jsonb; expected numeric; minimum numeric; latest text;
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
   OR jsonb_typeof(coalesce(o->'mark_final_ids','{}'::jsonb)) IS DISTINCT FROM 'object'
   OR (SELECT count(*) FROM jsonb_object_keys(coalesce(o->'mark_final_ids','{}'::jsonb)))>5
   OR EXISTS(SELECT FROM jsonb_object_keys(coalesce(o->'mark_final_ids','{}'::jsonb)) mint
      WHERE NOT EXISTS(SELECT FROM jsonb_array_elements(o->'holdings') held WHERE held->>'mint'=mint))) IS NOT FALSE THEN
   RAISE EXCEPTION 'Wallet risk requires its original computed wallet source';
 END IF;
 FOR h IN SELECT * FROM jsonb_array_elements(o->'holdings') LOOP
   IF h->'controls_known' IS DISTINCT FROM 'true'::jsonb THEN
     RAISE EXCEPTION 'Original wallet mark needs known controls'; END IF;
   IF NOT coalesce(o->'mark_final_ids','{}'::jsonb)?(h->>'mint') THEN
     IF (h->>'recovery_lamports' IS DISTINCT FROM '0' OR h->'mark_available_at' IS DISTINCT FROM 'null'::jsonb
       OR h->'mark_valid_until' IS DISTINCT FROM 'null'::jsonb) IS NOT FALSE THEN
       RAISE EXCEPTION 'Unobserved wallet marks must remain zero'; END IF;
     CONTINUE;
   END IF;
   ref=(o->'mark_final_ids'->>(h->>'mint'))::uuid;
   SELECT * INTO STRICT a FROM execution_acceptance WHERE final_id=ref;
   SELECT * INTO STRICT fin FROM execution_final_simulation WHERE id=ref;
   SELECT operation.* INTO STRICT ord FROM execution_final_simulation f
     JOIN execution_simulation_attempt m ON m.id=f.measurement_id JOIN execution_account_probe p ON p.id=m.probe_id
     JOIN jupiter_request q ON q.id=p.request_id JOIN jupiter_build_operation operation ON operation.id=q.operation_id WHERE f.id=ref;
   SELECT * INTO STRICT release FROM strategy_release WHERE id=(e.state->'positions'->(h->>'mint')->>'release_id')::uuid;
   PERFORM pg_advisory_xact_lock(71933542,hashtext(ord.source_hash));
   SELECT hash INTO latest FROM execution_semantics_review WHERE source_hash=ord.source_hash ORDER BY revision DESC LIMIT 1;
   fact=e.state->'reconciled'->'account_facts'->(a.report->'actual_wallet_amounts'->>'input_account');
   SELECT (q.evidence->'build'->>'otherAmountThreshold')::numeric INTO STRICT minimum FROM execution_final_simulation f
     JOIN execution_simulation_attempt m ON m.id=f.measurement_id JOIN execution_account_probe p ON p.id=m.probe_id
     JOIN jupiter_request q ON q.id=p.request_id WHERE f.id=ref;
   expected=greatest(0,minimum-greatest((a.report->'wallet_operating_costs'->>'network_fee_lamports')::numeric,
     (release.manifest->'configuration'->>'network_fee_lamports')::numeric)
     -(a.report->'wallet_operating_costs'->>'unrecovered_setup_lamports')::numeric
     -ceil(minimum*(release.manifest->'configuration'->>'uncertain_friction_bps')::numeric/10000));
   IF (a.report->'technically_verified' IS DISTINCT FROM 'true'::jsonb OR a.review_hash IS DISTINCT FROM latest
     OR ord.wallet<>NEW.wallet OR ord.mint IS DISTINCT FROM h->>'mint' OR ord.side<>'sell'
     OR ord.amount IS DISTINCT FROM (h->>'units')::numeric
     OR (h->>'units') IS DISTINCT FROM e.state->'positions'->(h->>'mint')->>'units'
     OR ord.source_hash<>release.source_hash OR ord.config_hash<>release.config_hash
     OR a.created_at>NEW.at OR NEW.at>=(a.report->>'valid_until')::timestamptz
     OR (h->>'mark_available_at')::timestamptz IS DISTINCT FROM a.created_at
     OR (h->>'mark_valid_until')::timestamptz IS DISTINCT FROM (a.report->>'valid_until')::timestamptz
     OR (h->>'recovery_lamports')::numeric IS DISTINCT FROM expected
     OR fact->>'owner' IS DISTINCT FROM NEW.wallet OR fact->>'mint' IS DISTINCT FROM h->>'mint'
     OR fact->>'amount' IS DISTINCT FROM h->>'units'
     OR EXISTS(SELECT FROM jsonb_array_elements(fin.diagnostic->'result'->'balance_metadata'->'pre_tokens') t
       WHERE t->>'owner'=NEW.wallet AND NOT EXISTS(SELECT FROM jsonb_each(e.state->'reconciled'->'account_facts') actual
         WHERE actual.key=fin.prepared->'resolved_accounts'->((t->>'account_index')::integer)->>'pubkey'
           AND actual.value->>'owner'=NEW.wallet AND actual.value->>'mint'=t->>'mint'
           AND actual.value->>'program'=t->>'program'))
     OR (e.state->>'wallet_lamports')::numeric<(a.report->'wallet_operating_costs'->>'minimum_native_cash_lamports')::numeric
     OR a.report->'wallet_operating_costs'->>'minimum_native_cash_lamports' IS NULL) IS NOT FALSE THEN
     RAISE EXCEPTION 'Wallet mark needs a current full-unit original sell receipt, custody and conservative cost';
   END IF;
 END LOOP;
 RETURN NEW;
END $$;
