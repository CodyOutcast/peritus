-- Prospective v2 wallet risk observations, exact held-bank marks and stable
-- conservative protection deadlines. Existing v1 history remains immutable.
CREATE OR REPLACE FUNCTION guard_execution_risk_wallet_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE o jsonb; e execution_wallet_event; native_cash numeric; h jsonb; ref uuid; a execution_acceptance;
  opening record; opening_time bigint; fallback_time jsonb; deadline timestamptz;
  ord jupiter_build_operation; fin execution_final_simulation; release strategy_release; fact jsonb; expected numeric; minimum numeric; latest text;
BEGIN
 o=NEW.command->'observation';
 IF NEW.command->>'kind'<>'observe' OR o->>'wallet_event_id' IS NULL THEN RETURN NEW;END IF;
 SELECT * INTO STRICT e FROM execution_wallet_event WHERE id=(o->>'wallet_event_id')::uuid AND wallet=NEW.wallet;
 SELECT (e.state->>'wallet_lamports')::numeric+coalesce(sum((value->>'amount')::numeric)
   FILTER(WHERE value->>'mint'='So11111111111111111111111111111111111111112'),0)
   INTO native_cash FROM jsonb_each(e.state->'token_accounts') WHERE value<>'null'::jsonb;
 IF (o->>'version' IS DISTINCT FROM 'execution_risk_observation_v2'
   OR e.command->>'kind' IS DISTINCT FROM 'reconcile'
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
   SELECT * INTO STRICT release FROM strategy_release WHERE id=(e.state->'positions'->(h->>'mint')->>'release_id')::uuid;
   SELECT r.raw_result->'blockTime' AS at,r.id,applied.sequence INTO STRICT opening
     FROM execution_wallet_event applied LEFT JOIN execution_wallet_event prev ON prev.wallet=applied.wallet AND prev.sequence=applied.sequence-1
     JOIN execution_wallet_receipt r ON r.id=(applied.command->>'receipt_id')::uuid
     WHERE applied.wallet=NEW.wallet AND applied.sequence<=e.sequence AND applied.command->>'kind'='apply'
       AND applied.result->'applied'='true'::jsonb AND (applied.state->'positions'->(h->>'mint')->>'units')::numeric>0
       AND coalesce((prev.state->'positions'->(h->>'mint')->>'units')::numeric,0)=0
     ORDER BY applied.sequence DESC LIMIT 1;
   opening_time=NULL;
   IF jsonb_typeof(opening.at)='number' THEN
     IF opening.at::text~'^[0-9]+$' AND opening.at::text::numeric<=extract(epoch FROM (o->>'observed_at')::timestamptz) THEN
       opening_time=opening.at::text::bigint;END IF;
   END IF;
   IF opening_time IS NULL THEN
     SELECT command->'proof'->'block'->'blockTime' INTO fallback_time FROM execution_wallet_event
       WHERE wallet=NEW.wallet AND sequence<=e.sequence AND command->>'kind'='finalize'
         AND command->>'receipt_id'=opening.id::text LIMIT 1;
     IF jsonb_typeof(fallback_time)='number' THEN
       IF fallback_time::text~'^[0-9]+$' AND fallback_time::text::numeric<=extract(epoch FROM (o->>'observed_at')::timestamptz) THEN
         opening_time=fallback_time::text::bigint;END IF;
     END IF;
   END IF;
   IF opening_time IS NULL THEN
     SELECT (state->'reconciled'->>'observed_at')::timestamptz INTO STRICT deadline FROM execution_wallet_event
       WHERE wallet=NEW.wallet AND sequence>opening.sequence AND sequence<=e.sequence
         AND command->>'kind'='reconcile' AND state->'history_complete'='true'::jsonb ORDER BY sequence LIMIT 1;
   ELSE
     IF opening_time<0 OR to_timestamp(opening_time)>(o->>'observed_at')::timestamptz THEN
       RAISE EXCEPTION 'Wallet risk original opening clock is invalid';END IF;
     deadline=to_timestamp(opening_time)+make_interval(mins=>(release.manifest->'configuration'->>'horizon_minutes')::int);
   END IF;
   IF ((h->>'exit_due_at')::timestamptz IS DISTINCT FROM deadline
     OR h->>'units' IS DISTINCT FROM e.state->'positions'->(h->>'mint')->>'units'
     OR (h->>'retained_basis_lamports')::numeric IS DISTINCT FROM
       (e.state->'positions'->(h->>'mint')->>'basis_lamports')::numeric+coalesce((SELECT sum((value->>'lamports')::numeric)
         FROM jsonb_each(e.state->'token_accounts') WHERE value->>'mint'=h->>'mint'),0)) IS NOT FALSE THEN
     RAISE EXCEPTION 'Wallet risk needs original held units, basis and stable protection deadline';END IF;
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
   expected=greatest(0,minimum-greatest((a.report->'wallet_operating_costs'->>'network_fee_lamports')::numeric+
       (a.report->'wallet_operating_costs'->>'sender_tip_lamports')::numeric,
     (release.manifest->'configuration'->>'network_fee_lamports')::numeric)
     -(a.report->'wallet_operating_costs'->>'unrecovered_setup_lamports')::numeric
     -ceil(minimum*(release.manifest->'configuration'->>'uncertain_friction_bps')::numeric/10000));
   IF (a.report->'technically_verified' IS DISTINCT FROM 'true'::jsonb OR a.review_hash IS DISTINCT FROM latest
     OR ord.sender_tip_lamports<=0
     OR (a.report->'wallet_operating_costs'->>'sender_tip_lamports')::numeric IS DISTINCT FROM ord.sender_tip_lamports
     OR (a.report->'wallet_operating_costs'->>'network_fee_lamports')::numeric+ord.sender_tip_lamports>
       (release.manifest->'configuration'->>'network_fee_lamports')::numeric
     OR (SELECT least((core.packet->>'anchor_slot')::numeric,(fin.diagnostic->>'slot')::numeric)
       FROM execution_simulation_attempt m JOIN execution_account_probe core ON core.id=m.probe_id WHERE m.id=fin.measurement_id)
       <(e.state->'reconciled'->>'to_slot')::numeric
     OR fin.diagnostic->'result'->'balance_metadata'->'pre_lamports'->>0 IS DISTINCT FROM e.state->>'wallet_lamports'
     OR EXISTS(SELECT FROM jsonb_array_elements(fin.diagnostic->'result'->'balance_metadata'->'pre_tokens') t
       LEFT JOIN LATERAL (SELECT value FROM jsonb_each(e.state->'token_accounts') owned
         WHERE owned.key=fin.prepared->'resolved_accounts'->((t->>'account_index')::integer)->>'pubkey') actual ON true
       WHERE t->>'owner'=NEW.wallet AND (actual.value IS NULL
         OR actual.value->>'amount' IS DISTINCT FROM t->>'amount' OR actual.value->>'decimals' IS DISTINCT FROM t->>'decimals'
         OR actual.value->>'lamports' IS DISTINCT FROM fin.diagnostic->'result'->'balance_metadata'->'pre_lamports'->>((t->>'account_index')::int)))
     OR EXISTS(SELECT FROM jsonb_each(e.state->'token_accounts') owned
       JOIN LATERAL jsonb_array_elements(fin.prepared->'resolved_accounts') WITH ORDINALITY account(value,ord) ON account.value->>'pubkey'=owned.key
       WHERE owned.value<>'null'::jsonb AND (NOT EXISTS(SELECT FROM jsonb_array_elements(fin.diagnostic->'result'->'balance_metadata'->'pre_tokens') t
           WHERE t->>'owner'=NEW.wallet AND (t->>'account_index')::int=account.ord-1)
         OR owned.value->>'lamports' IS DISTINCT FROM fin.diagnostic->'result'->'balance_metadata'->'pre_lamports'->>(account.ord::int-1)))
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
