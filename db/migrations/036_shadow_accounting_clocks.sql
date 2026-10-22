-- Canonical UTC strings match the independent Python journal projection.
CREATE FUNCTION shadow_stamp(at timestamptz) RETURNS text LANGUAGE sql IMMUTABLE AS $$
 SELECT to_char(at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS')||
 CASE WHEN extract(microseconds FROM at AT TIME ZONE 'UTC')::bigint % 1000000=0 THEN ''
 ELSE '.'||to_char(at AT TIME ZONE 'UTC','US') END||'+00:00'
$$;
REVOKE ALL ON FUNCTION shadow_stamp(timestamptz) FROM PUBLIC;

CREATE OR REPLACE FUNCTION shadow_v2_value(state jsonb,spec jsonb,at timestamptz) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE positions jsonb='[]'; p jsonb; nav numeric=shadow_uint(state->>'cash_lamports'); peak numeric; loss numeric; dd integer;
  reserved numeric; fresh boolean; latched boolean;
BEGIN
  FOR p IN SELECT * FROM jsonb_array_elements(state->'positions') LOOP
    fresh=coalesce(at<(p->>'mark_valid_until')::timestamptz,false);
    p=p||jsonb_build_object('mark_state',CASE WHEN fresh THEN 'fresh' ELSE 'unavailable' END,
      'mark_lamports',CASE WHEN fresh THEN p->>'mark_quote_lamports' ELSE '0' END);
    nav=nav+shadow_uint(p->>'mark_lamports');positions=positions||jsonb_build_array(p);
  END LOOP;
  peak=greatest(shadow_uint(state->>'adjusted_peak_lamports'),nav);loss=greatest(0,peak-nav);
  dd=CASE WHEN peak=0 THEN 0 ELSE ceil(loss*10000/peak)::integer END;
  latched=(state->>'entry_latched')::boolean OR (peak>0 AND loss*10000>=peak*(spec->>'maximum_drawdown_bps')::numeric);
  IF latched THEN
    state=state||jsonb_build_object('entries','[]'::jsonb);positions='[]';
    FOR p IN SELECT * FROM jsonb_array_elements(state->'positions') LOOP
      fresh=coalesce(at<(p->>'mark_valid_until')::timestamptz,false);
      p=p||jsonb_build_object('mark_state',CASE WHEN fresh THEN 'fresh' ELSE 'unavailable' END,
        'mark_lamports',CASE WHEN fresh THEN p->>'mark_quote_lamports' ELSE '0' END,
        'exit_reason','drawdown_reduction','exit_due_at',shadow_stamp(least((p->>'exit_due_at')::timestamptz,at)));
      positions=positions||jsonb_build_array(p);
    END LOOP;
  END IF;
  SELECT coalesce(sum(shadow_uint(e->>'cap_lamports')),0) INTO reserved FROM jsonb_array_elements(state->'entries') e;
  RETURN state||jsonb_build_object('nav_lamports',nav::text,'adjusted_peak_lamports',peak::text,
    'maximum_drawdown_bps',greatest((state->>'maximum_drawdown_bps')::integer,dd),'entry_latched',latched,
    'valuation_at',shadow_stamp(at),'positions',positions,'reserved_lamports',reserved::text,
    'available_lamports',(shadow_uint(state->>'cash_lamports')-reserved)::text);
END $$;

CREATE OR REPLACE FUNCTION shadow_v2_transition(book jsonb,state jsonb,command jsonb,at timestamptz) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE spec jsonb=book->'spec'; kind text=command->>'kind'; target jsonb; p jsonb; e jsonb; row jsonb; q jsonb;
  ranked jsonb; positions jsonb; entries jsonb; transfers jsonb; cost jsonb; total numeric; cap numeric; amount numeric;
  fee numeric; rent numeric; friction numeric; held numeric; refund numeric; pnl numeric; n integer; idx integer;
  numerator numeric; denominator numeric; weight numeric; weights numeric; budget numeric; previous_score numeric; previous_mint text;
  sol text='So11111111111111111111111111111111111111112'; expected jsonb; sign integer;
BEGIN
  state=shadow_v2_value(state,spec,at)||jsonb_build_object('last_postings','[]'::jsonb,'last_trade',NULL);
  IF kind='target' THEN
    target=command->'target';n=jsonb_array_length(target->'ranked');
    cap=div(shadow_uint(state->>'nav_lamports')*(spec->>'token_allocation_bps')::numeric,10000);
    IF (command-ARRAY['kind','target']<>'{}' OR target->>'version' IS DISTINCT FROM 'shadow_ranked_target_v1'
        OR target->>'book_hash' IS DISTINCT FROM book->>'book_hash' OR target->>'normalization' IS DISTINCT FROM spec->>'normalization'
        OR target->>'nav_lamports' IS DISTINCT FROM state->>'nav_lamports' OR shadow_uint(target->>'total_token_cap_lamports')<>cap
        OR target->'source_feature_semantics_accepted' IS DISTINCT FROM 'false'::jsonb
        OR target->>'feature_evidence_hash'!~'^[0-9a-f]{64}$' OR (target->>'id')::uuid IS NULL
        OR n>(spec->>'top_n')::integer OR jsonb_array_length(target->'allocations')<>n
        OR (target->>'available_at')::timestamptz>(target->>'decision_at')::timestamptz
        OR (target->>'decision_at')::timestamptz<(book->>'created_at')::timestamptz
        OR (target->>'decision_at')::timestamptz>at
        OR at-(target->>'decision_at')::timestamptz>make_interval(secs=>(spec->>'observation_max_age_seconds')::integer)
        OR (target->>'expires_at')::timestamptz<>(target->>'decision_at')::timestamptz+make_interval(secs=>(spec->>'order_timeout_seconds')::integer)
        OR (state->'target'<>'null'::jsonb AND (target->>'decision_at')::timestamptz<=(state->'target'->>'decision_at')::timestamptz)
        OR (SELECT count(DISTINCT r->>'mint') FROM jsonb_array_elements(target->'ranked') r)<>n) IS NOT FALSE THEN
      RAISE EXCEPTION 'shadow_target_bound';
    END IF;
    SELECT coalesce(sum(greatest(0,(r->>'score')::numeric)),0) INTO weights FROM jsonb_array_elements(target->'ranked') r;
    FOR idx IN 0..n-1 LOOP
      row=target->'allocations'->idx;ranked=target->'ranked'->idx;
      numerator=shadow_uint(row->>'weight_numerator');denominator=shadow_uint(row->>'weight_denominator');
      weight=CASE spec->>'normalization' WHEN 'linear_rank' THEN n-idx WHEN 'equal_weight' THEN 1 ELSE greatest(0,(ranked->>'score')::numeric) END;
      IF spec->>'normalization'='linear_rank' THEN weights=n*(n+1)/2; ELSIF spec->>'normalization'='equal_weight' THEN weights=n; END IF;
      IF (denominator=0 OR numerator>denominator OR (weights=0 AND numerator<>0) OR (weights>0 AND numerator*weights<>weight*denominator)
          OR row-ARRAY['weight_numerator','weight_denominator','budget_lamports'] IS DISTINCT FROM ranked
          OR shadow_uint(row->>'budget_lamports')<>div(cap*numerator,denominator)
          OR (ranked->>'score')!~'^-?(0|[1-9][0-9]{0,18})(\.[0-9]{1,18})?$'
          OR (idx>0 AND ((ranked->>'score')::numeric>previous_score OR ((ranked->>'score')::numeric=previous_score AND ranked->>'mint'<previous_mint)))) IS NOT FALSE THEN
        RAISE EXCEPTION 'shadow_rank_weights';
      END IF;
      previous_score=(ranked->>'score')::numeric;previous_mint=ranked->>'mint';
    END LOOP;
    state=state||jsonb_build_object('target',target);positions='[]';
    FOR p IN SELECT * FROM jsonb_array_elements(state->'positions') LOOP
      IF p->>'exit_reason'='timed_hold' AND NOT EXISTS(SELECT FROM jsonb_array_elements(target->'ranked') r WHERE r->>'mint'=p->>'mint') THEN
        p=p||jsonb_build_object('exit_reason','universe_reduction','exit_due_at',shadow_stamp(least((p->>'exit_due_at')::timestamptz,at+make_interval(secs=>(spec->>'exit_delay_seconds')::integer))));
      END IF;
      positions=positions||jsonb_build_array(p);
    END LOOP;
    state=state||jsonb_build_object('positions',positions);
  ELSIF kind='reserve' THEN
    e=command->'reservation';target=state->'target';
    SELECT r INTO row FROM jsonb_array_elements(target->'allocations') r WHERE r->>'mint'=e->>'mint';
    IF row IS NULL THEN RAISE EXCEPTION 'shadow_target_required'; END IF;
    cap=div(shadow_uint(state->>'nav_lamports')*(spec->>'token_allocation_bps')::numeric,10000);
    SELECT coalesce(sum(shadow_uint(p->>'entry_notional_lamports')),0) INTO held FROM jsonb_array_elements(state->'positions') p;
    budget=least(shadow_uint(row->>'budget_lamports'),div(cap*shadow_uint(row->>'weight_numerator'),shadow_uint(row->>'weight_denominator')),
      cap-held-shadow_uint(state->>'reserved_lamports'),shadow_uint(state->>'available_lamports')-(spec->>'minimum_cash_units')::numeric,(spec->>'maximum_operation_lamports')::numeric);
    amount=div((budget-(spec->>'network_fee_lamports')::numeric-(spec->>'account_rent_lamports')::numeric)*10000,10000+(spec->>'uncertain_friction_bps')::numeric);
    IF (command-ARRAY['kind','reservation']<>'{}' OR (state->>'entry_latched')::boolean
        OR EXISTS(SELECT FROM jsonb_array_elements(state->'positions') p WHERE p->>'mark_state'<>'fresh')
        OR at>=(target->>'expires_at')::timestamptz OR amount<=0
        OR jsonb_array_length(state->'entries')+jsonb_array_length(state->'positions')>=(spec->>'top_n')::integer
        OR EXISTS(SELECT FROM jsonb_array_elements((state->'entries')||(state->'positions')) r WHERE r->>'mint'=e->>'mint')
        OR at<(state->'cooldowns'->>(e->>'mint'))::timestamptz
        OR e->>'target_id' IS DISTINCT FROM target->>'id' OR (e->>'id')::uuid IS NULL OR e->>'pool' IS DISTINCT FROM row->>'pool'
        OR shadow_uint(e->>'cap_lamports')<>budget OR shadow_uint(e->>'network_fee_lamports')<>(spec->>'network_fee_lamports')::numeric
        OR shadow_uint(e->>'rent_lamports')<>(spec->>'account_rent_lamports')::numeric
        OR shadow_uint(e->>'uncertain_friction_lamports')<>ceil(amount*(spec->>'uncertain_friction_bps')::numeric/10000)
        OR (e->>'rank')::integer IS DISTINCT FROM (SELECT ordinal::integer FROM jsonb_array_elements(target->'allocations') WITH ORDINALITY e(r,ordinal) WHERE r->>'mint'=e->>'mint')
        OR e->>'weight_numerator' IS DISTINCT FROM row->>'weight_numerator' OR e->>'weight_denominator' IS DISTINCT FROM row->>'weight_denominator'
        OR (e->>'reserved_at')::timestamptz IS DISTINCT FROM at
        OR (e->'quote_order'->>'amount')::numeric<>amount) IS NOT FALSE THEN RAISE EXCEPTION 'shadow_reservation_bounds'; END IF;
    -- Reuse the quote identity checker at the original not-before instant with
    -- fixture provenance only for structural checking. No provider read occurs.
    PERFORM shadow_v2_quote(book,jsonb_build_object('id',e->>'id','order',e->'quote_order','build_hash',e->>'order_hash',
      'available_at',e->'quote_order'->>'not_before','valid_until',least((e->'quote_order'->>'expires_at')::timestamptz,
        (e->'quote_order'->>'not_before')::timestamptz+interval '10 seconds'),
      'minimum_output',e->'quote_order'->'minimum_output','origin','fixture'),(e->'quote_order'->>'not_before')::timestamptz,'buy');
    IF NOT EXISTS(SELECT FROM jupiter_build_operation o WHERE o.id=(e->'quote_order'->>'operation_id')::uuid AND o.request_hash=e->>'order_hash'
      AND o.decision_at=(target->>'decision_at')::timestamptz
      AND o.not_before=greatest(at,o.decision_at+make_interval(secs=>(spec->>'entry_delay_seconds')::integer))
      AND o.expires_at=least((target->>'expires_at')::timestamptz,o.decision_at+interval '120 seconds')) THEN
      RAISE EXCEPTION 'shadow_reservation_original_quote';
    END IF;
    state=state||jsonb_build_object('entries',(state->'entries')||jsonb_build_array(e));
  ELSIF kind='release' THEN
    SELECT r INTO e FROM jsonb_array_elements(state->'entries') r WHERE r->>'id'=command->>'reservation_id';
    IF (command-ARRAY['kind','reservation_id','reason']<>'{}' OR e IS NULL OR command->>'reason' NOT IN ('cancelled','expired','rejected')
        OR (command->>'reason'='expired' AND at<(e->'quote_order'->>'expires_at')::timestamptz)) IS NOT FALSE THEN RAISE EXCEPTION 'shadow_release_shape'; END IF;
    SELECT coalesce(jsonb_agg(r ORDER BY ordinal),'[]') INTO entries FROM jsonb_array_elements(state->'entries') WITH ORDINALITY e(r,ordinal) WHERE r->>'id'<>e->>'id';
    state=state||jsonb_build_object('entries',entries);
  ELSIF kind='shadow_buy' THEN
    q=shadow_v2_quote(book,command->'quote',at,'buy');
    SELECT r INTO e FROM jsonb_array_elements(state->'entries') r WHERE r->>'id'=command->>'reservation_id';
    IF (command-ARRAY['kind','reservation_id','quote']<>'{}' OR e IS NULL OR q->'order' IS DISTINCT FROM e->'quote_order'
      OR (state->>'entry_latched')::boolean OR EXISTS(SELECT FROM jsonb_array_elements(state->'positions') p WHERE p->>'mark_state'<>'fresh')) IS NOT FALSE THEN RAISE EXCEPTION 'shadow_buy_reservation'; END IF;
    amount=(q->'order'->>'amount')::numeric;fee=shadow_uint(e->>'network_fee_lamports');rent=shadow_uint(e->>'rent_lamports');friction=shadow_uint(e->>'uncertain_friction_lamports');total=amount+fee+rent+friction;
    cap=div(shadow_uint(state->>'nav_lamports')*(spec->>'token_allocation_bps')::numeric,10000);
    SELECT coalesce(sum(shadow_uint(p->>'entry_notional_lamports')),0) INTO held FROM jsonb_array_elements(state->'positions') p;
    IF total>shadow_uint(e->>'cap_lamports') OR total>div(cap*shadow_uint(e->>'weight_numerator'),shadow_uint(e->>'weight_denominator'))
      OR held+shadow_uint(state->>'reserved_lamports')-shadow_uint(e->>'cap_lamports')+total>cap
      OR shadow_uint(state->>'cash_lamports')-total<(spec->>'minimum_cash_units')::numeric THEN RAISE EXCEPTION 'shadow_fill_time_allocation'; END IF;
    state=shadow_v2_post(state,jsonb_build_array(jsonb_build_array(sol,'wallet:cash','external:pool',amount::text),
      jsonb_build_array(sol,'wallet:cash','expense:network',fee::text),jsonb_build_array(sol,'wallet:cash','expense:friction',friction::text),
      jsonb_build_array(sol,'wallet:cash','rent:'||(e->>'mint'),rent::text),jsonb_build_array(e->>'mint','external:pool','inventory:'||(e->>'mint'),q->>'minimum_output')));
    p=jsonb_build_object('id',e->>'id','mint',e->>'mint','pool',e->>'pool','base_units',q->>'minimum_output',
      'entry_notional_lamports',amount::text,'entry_cost_lamports',total::text,'rent_lamports',rent::text,
      'opened_at',shadow_stamp((q->>'available_at')::timestamptz),'planned_exit_at',shadow_stamp((q->>'available_at')::timestamptz+make_interval(mins=>(spec->>'horizon_minutes')::integer)),
      'exit_due_at',shadow_stamp((q->>'available_at')::timestamptz+make_interval(mins=>(spec->>'horizon_minutes')::integer)),
      'exit_reason','timed_hold','last_exit_at',NULL,'exit_attempts',0,'exit_expenses_lamports','0',
      'mark_quote_lamports','0','mark_lamports','0','mark_valid_until',NULL,'mark_state','unavailable','entry_quote_id',q->>'id','entry_origin',q->>'origin');
    SELECT coalesce(jsonb_agg(r ORDER BY ordinal),'[]') INTO entries FROM jsonb_array_elements(state->'entries') WITH ORDINALITY r(r,ordinal) WHERE r->>'id'<>e->>'id';
    state=state||jsonb_build_object('positions',(state->'positions')||jsonb_build_array(p),'entries',entries,
      'costs_lamports',jsonb_build_object('network',(shadow_uint(state->'costs_lamports'->>'network')+fee)::text,'friction',(shadow_uint(state->'costs_lamports'->>'friction')+friction)::text));
  ELSIF kind='mark' THEN
    IF (command-ARRAY['kind','quotes']<>'{}' OR jsonb_array_length(command->'quotes')<>jsonb_array_length(state->'positions')
      OR (SELECT count(DISTINCT r->>'mint') FROM jsonb_array_elements(command->'quotes') r)<>jsonb_array_length(command->'quotes')) IS NOT FALSE THEN RAISE EXCEPTION 'shadow_complete_mark_vector'; END IF;
    positions='[]';
    FOR p IN SELECT * FROM jsonb_array_elements(state->'positions') LOOP
      SELECT r INTO row FROM jsonb_array_elements(command->'quotes') r WHERE r->>'mint'=p->>'mint';
      IF row IS NULL OR row-ARRAY['mint','quote']<>'{}' THEN RAISE EXCEPTION 'shadow_mark_shape'; END IF;
      p=p||jsonb_build_object('mark_quote_lamports','0','mark_valid_until',NULL);
      IF row->'quote'<>'null'::jsonb THEN
        q=shadow_v2_quote(book,row->'quote',at,'sell');
        IF (q->'order'->>'mint' IS DISTINCT FROM p->>'mint' OR q->'order'->>'pool' IS DISTINCT FROM p->>'pool'
            OR (q->'order'->>'amount')::numeric<>shadow_uint(p->>'base_units')) IS NOT FALSE THEN RAISE EXCEPTION 'shadow_full_position_quote'; END IF;
        amount=(q->>'minimum_output')::numeric;friction=ceil(amount*(spec->>'uncertain_friction_bps')::numeric/10000);
        p=p||jsonb_build_object('mark_quote_lamports',greatest(0,amount-(spec->>'network_fee_lamports')::numeric-friction)::text,'mark_valid_until',shadow_stamp((q->>'valid_until')::timestamptz));
      END IF;
      positions=positions||jsonb_build_array(p);
    END LOOP;
    state=state||jsonb_build_object('positions',positions);
  ELSIF kind IN ('shadow_sell','exit_unavailable') THEN
    SELECT r INTO p FROM jsonb_array_elements(state->'positions') r WHERE r->>'id'=command->>'position_id';
    IF p IS NULL OR at<(p->>'exit_due_at')::timestamptz OR at<(p->>'last_exit_at')::timestamptz+make_interval(secs=>(spec->>'exit_retry_seconds')::integer) THEN RAISE EXCEPTION 'shadow_exit_not_due_or_backoff'; END IF;
    p=p||jsonb_build_object('last_exit_at',shadow_stamp(at),'exit_attempts',(p->>'exit_attempts')::integer+1);
    IF kind='exit_unavailable' THEN
      IF (command-ARRAY['kind','position_id','reason']<>'{}' OR command->>'reason' NOT IN ('quote_unavailable','simulation_rejected','provider_unavailable','network_cash_unavailable')) IS NOT FALSE THEN RAISE EXCEPTION 'shadow_exit_reason'; END IF;
      p=p||jsonb_build_object('mark_quote_lamports','0','mark_valid_until',NULL);
      SELECT jsonb_agg(CASE WHEN r->>'id'=p->>'id' THEN p ELSE r END ORDER BY ordinal) INTO positions FROM jsonb_array_elements(state->'positions') WITH ORDINALITY e(r,ordinal);
      state=state||jsonb_build_object('positions',positions);
    ELSE
      IF command-ARRAY['kind','position_id','quote','rent_refund_lamports']<>'{}' THEN RAISE EXCEPTION 'shadow_command_fields'; END IF;
      q=shadow_v2_quote(book,command->'quote',at,'sell');refund=shadow_uint(command->>'rent_refund_lamports');
      IF (q->'order'->>'mint' IS DISTINCT FROM p->>'mint' OR q->'order'->>'pool' IS DISTINCT FROM p->>'pool'
        OR (q->'order'->>'amount')::numeric<>shadow_uint(p->>'base_units') OR refund>shadow_uint(p->>'rent_lamports')
        OR (refund>0 AND q->>'origin'<>'fixture')) IS NOT FALSE THEN RAISE EXCEPTION 'shadow_full_position_quote_or_rent'; END IF;
      fee=(spec->>'network_fee_lamports')::numeric;amount=(q->>'minimum_output')::numeric;friction=ceil(amount*(spec->>'uncertain_friction_bps')::numeric/10000);
      IF shadow_uint(state->>'cash_lamports')<fee THEN RAISE EXCEPTION 'shadow_exit_network_cash'; END IF;
      state=shadow_v2_post(state,jsonb_build_array(jsonb_build_array(p->>'mint','inventory:'||(p->>'mint'),'external:pool',p->>'base_units'),
        jsonb_build_array(sol,'external:pool','wallet:cash',amount::text),jsonb_build_array(sol,'wallet:cash','expense:network',fee::text),
        jsonb_build_array(sol,'wallet:cash','expense:friction',friction::text),jsonb_build_array(sol,'rent:'||(p->>'mint'),'wallet:cash',refund::text)));
      pnl=amount-fee-friction+refund-shadow_uint(p->>'entry_cost_lamports')-shadow_uint(p->>'exit_expenses_lamports');
      SELECT coalesce(jsonb_agg(r ORDER BY ordinal),'[]') INTO positions FROM jsonb_array_elements(state->'positions') WITH ORDINALITY e(r,ordinal) WHERE r->>'id'<>p->>'id';
      state=state||jsonb_build_object('positions',positions,'closed_trades',(state->>'closed_trades')::integer+1,
        'realized_pnl_lamports',((state->>'realized_pnl_lamports')::numeric+pnl)::text,
        'closed_positions',(state->'closed_positions')||jsonb_build_array(p->>'id'),
        'cooldowns',(state->'cooldowns')||jsonb_build_object(p->>'mint',shadow_stamp(at+make_interval(mins=>(spec->>'cooldown_minutes')::integer))),
        'costs_lamports',jsonb_build_object('network',(shadow_uint(state->'costs_lamports'->>'network')+fee)::text,'friction',(shadow_uint(state->'costs_lamports'->>'friction')+friction)::text),
        'last_trade',jsonb_build_object('position_id',p->>'id','mint',p->>'mint','opened_at',p->>'opened_at','closed_at',shadow_stamp(at),
          'entry_notional_lamports',p->>'entry_notional_lamports','net_pnl_lamports',pnl::text,'quote_id',q->>'id','origin',q->>'origin','entry_origin',p->>'entry_origin'));
    END IF;
  ELSIF kind='clock' THEN
    IF command<>'{"kind":"clock"}'::jsonb THEN RAISE EXCEPTION 'shadow_command_fields'; END IF;
  ELSIF kind='cash_flow' THEN
    IF (command-ARRAY['kind','direction','lamports']<>'{}' OR command->>'direction' NOT IN ('deposit','withdrawal')) IS NOT FALSE THEN RAISE EXCEPTION 'shadow_flow_shape'; END IF;
    amount=shadow_uint(command->>'lamports');sign=CASE command->>'direction' WHEN 'deposit' THEN 1 ELSE -1 END;
    IF amount=0 OR (sign<0 AND amount>shadow_uint(state->>'available_lamports')) THEN RAISE EXCEPTION 'shadow_withdrawal_or_zero'; END IF;
    state=shadow_v2_post(state,jsonb_build_array(CASE WHEN sign>0 THEN jsonb_build_array(sol,'external:capital','wallet:cash',amount::text) ELSE jsonb_build_array(sol,'wallet:cash','external:capital',amount::text) END));
    state=state||jsonb_build_object('net_flows_lamports',((state->>'net_flows_lamports')::numeric+sign*amount)::text,
      'adjusted_peak_lamports',greatest(0,shadow_uint(state->>'adjusted_peak_lamports')+sign*amount)::text);
  ELSE RAISE EXCEPTION 'shadow_command_not_supported'; END IF;
  state=shadow_v2_value(state,spec,at);
  IF shadow_uint(state->>'cash_lamports')<shadow_uint(state->>'reserved_lamports')
    OR jsonb_array_length(state->'entries')+jsonb_array_length(state->'positions')>(spec->>'top_n')::integer
    OR (SELECT count(DISTINCT r->>'mint') FROM jsonb_array_elements((state->'entries')||(state->'positions')) r)<>
      jsonb_array_length(state->'entries')+jsonb_array_length(state->'positions')
    OR jsonb_array_length(state->'closed_positions')>10000 THEN RAISE EXCEPTION 'shadow_accounting_invariant'; END IF;
  RETURN state;
END $$;
