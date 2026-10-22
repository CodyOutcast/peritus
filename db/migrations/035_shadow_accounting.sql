-- Versioned conservative modeled shadow accounting. No wallet fill/signing authority.
CREATE OR REPLACE FUNCTION guard_shadow_book() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source public.research_run; variant public.strategy_variant; value jsonb=NEW.manifest;
BEGIN
    SELECT * INTO STRICT source FROM public.research_run WHERE id=NEW.source_run_id;
    SELECT * INTO STRICT variant FROM public.strategy_variant WHERE id=NEW.variant_id;
    IF (source.state<>'completed' OR variant.legacy OR source.kind NOT IN ('portfolio_replay','replay_study')
        OR (source.variant_id=variant.id OR EXISTS(SELECT FROM public.research_run_reference r
            WHERE r.run_id=source.id AND r.variant_id=variant.id AND r.role='candidate')) IS NOT TRUE
        OR NOT EXISTS(SELECT FROM public.strategy_trial WHERE batch_id=source.batch_id AND variant_id=variant.id)
        OR (SELECT count(*) FROM public.research_artifact WHERE run_id=source.id)<>7
        OR NOT EXISTS(SELECT FROM public.research_artifact WHERE run_id=source.id AND name='source.tar.gz' AND sha256=source.source_hash)
        OR coalesce(value->>'version','') NOT IN ('shadow_book_native_sol_v1','shadow_book_native_sol_v2')
        OR value->>'id' IS DISTINCT FROM NEW.id::text OR value->>'wallet' IS DISTINCT FROM NEW.wallet
        OR value->>'source_run_id' IS DISTINCT FROM source.id::text OR value->>'variant_id' IS DISTINCT FROM variant.id::text
        OR value->>'source_hash' IS DISTINCT FROM source.source_hash OR value->>'config_hash' IS DISTINCT FROM variant.config_hash
        OR value->>'review_hash' !~ '^[0-9a-f]{64}$'
        OR value->'spec' IS DISTINCT FROM variant.config
        OR value->'spec'->>'cost_model' IS DISTINCT FROM 'native_sol_rank_budget_v2'
        OR value->'spec'->>'account_currency' IS DISTINCT FROM 'SOL'
        OR value->'spec'->>'signal_currency' IS DISTINCT FROM 'SOL'
        OR value->'spec'->>'normalization' NOT IN ('linear_rank','equal_weight','positive_score')
        OR (value->'spec'->>'token_allocation_bps')::integer NOT BETWEEN 1 AND 2000
        OR (value->'spec'->>'maximum_drawdown_bps')::integer NOT BETWEEN 1 AND 4000
        OR (value->'spec'->>'top_n')::integer NOT BETWEEN 1 AND 5
        OR value->>'scope' IS DISTINCT FROM CASE WHEN value->>'version'='shadow_book_native_sol_v1' THEN 'shadow_reservations_only' ELSE 'conservative_shadow_simulation' END
        OR value->>'authorized_capital_lamports' IS DISTINCT FROM '0'
        OR value->'fill_authorized' IS DISTINCT FROM 'false'::jsonb OR value->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
        OR (value->>'created_at')::timestamptz IS NULL OR source.finished_at IS NULL
        OR (value->>'created_at')::timestamptz<source.finished_at OR (value->>'created_at')::timestamptz>clock_timestamp()) IS NOT FALSE THEN
        RAISE EXCEPTION 'Shadow book needs one counted completed native-SOL source and zero authority';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION shadow_uint(value text) RETURNS numeric LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
  IF value IS NULL OR value !~ '^(0|[1-9][0-9]{0,19})$' THEN RAISE EXCEPTION 'shadow_unsigned_integer'; END IF;
  RETURN value::numeric;
END $$;

CREATE FUNCTION shadow_v2_initial(book jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
SELECT jsonb_build_object('version','shadow_accounting_projection_v2','account_currency','SOL',
  'cash_lamports',book->'spec'->>'initial_cash_units','reserved_lamports','0','available_lamports',book->'spec'->>'initial_cash_units',
  'nav_lamports',book->'spec'->>'initial_cash_units','adjusted_peak_lamports',book->'spec'->>'initial_cash_units',
  'maximum_drawdown_bps',0,'entry_latched',false,'valuation_at',book->>'created_at','target',NULL,
  'entries','[]'::jsonb,'positions','[]'::jsonb,'balances',jsonb_build_array(
    jsonb_build_object('asset','So11111111111111111111111111111111111111112','account','external:capital','units',(-(book->'spec'->>'initial_cash_units')::numeric)::text),
    jsonb_build_object('asset','So11111111111111111111111111111111111111112','account','wallet:cash','units',book->'spec'->>'initial_cash_units')),
  'journal_sequence',1,'last_postings','[]'::jsonb,'realized_pnl_lamports','0','net_flows_lamports','0',
  'closed_trades',0,'costs_lamports',jsonb_build_object('network','0','friction','0'),'last_trade',NULL,
  'closed_positions','[]'::jsonb,'cooldowns','{}'::jsonb,
  'quote_shadow_accepted',false,'fill_authorized',false,'trading_authorized',false)
$$;

CREATE FUNCTION shadow_v2_value(state jsonb,spec jsonb,at timestamptz) RETURNS jsonb LANGUAGE plpgsql AS $$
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
        'exit_reason','drawdown_reduction','exit_due_at',least((p->>'exit_due_at')::timestamptz,at));
      positions=positions||jsonb_build_array(p);
    END LOOP;
  END IF;
  SELECT coalesce(sum(shadow_uint(e->>'cap_lamports')),0) INTO reserved FROM jsonb_array_elements(state->'entries') e;
  RETURN state||jsonb_build_object('nav_lamports',nav::text,'adjusted_peak_lamports',peak::text,
    'maximum_drawdown_bps',greatest((state->>'maximum_drawdown_bps')::integer,dd),'entry_latched',latched,
    'valuation_at',at,'positions',positions,'reserved_lamports',reserved::text,
    'available_lamports',(shadow_uint(state->>'cash_lamports')-reserved)::text);
END $$;

CREATE FUNCTION shadow_v2_post(state jsonb,transfers jsonb) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE t jsonb; postings jsonb='[]'; balances jsonb; cash numeric; amount numeric;
BEGIN
  FOR t IN SELECT * FROM jsonb_array_elements(transfers) LOOP
    amount=shadow_uint(t->>3);
    IF t->>1=t->>2 THEN RAISE EXCEPTION 'shadow_self_transfer'; END IF;
    IF amount=0 THEN CONTINUE; END IF;
    postings=postings||jsonb_build_array(jsonb_build_object('asset',t->>0,'account',t->>1,'units',(-amount)::text),
      jsonb_build_object('asset',t->>0,'account',t->>2,'units',amount::text));
  END LOOP;
  SELECT coalesce(jsonb_agg(jsonb_build_object('asset',asset,'account',account,'units',units::text) ORDER BY asset,account),'[]') INTO balances
    FROM(SELECT r->>'asset' AS asset,r->>'account' AS account,sum((r->>'units')::numeric) AS units
      FROM jsonb_array_elements((state->'balances')||postings) r GROUP BY 1,2 HAVING sum((r->>'units')::numeric)<>0) b;
  IF EXISTS(SELECT FROM jsonb_array_elements(balances) b WHERE b->>'account'~'^(wallet:|inventory:|rent:)' AND (b->>'units')::numeric<0) THEN
    RAISE EXCEPTION 'shadow_asset_overdraft';
  END IF;
  SELECT coalesce(sum((b->>'units')::numeric),0) INTO cash FROM jsonb_array_elements(balances) b
    WHERE b->>'asset'='So11111111111111111111111111111111111111112' AND b->>'account'='wallet:cash';
  RETURN state||jsonb_build_object('balances',balances,'last_postings',postings,
    'journal_sequence',(state->>'journal_sequence')::integer+1,'cash_lamports',cash::text);
END $$;

CREATE FUNCTION shadow_v2_quote(book jsonb,q jsonb,at timestamptz,side text) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE o jupiter_build_operation; expected jsonb; request jupiter_request;
BEGIN
  SELECT * INTO STRICT o FROM jupiter_build_operation WHERE id=(q->'order'->>'operation_id')::uuid;
  expected=jsonb_build_object('operation_id',o.id,'order_id',o.order_id,'source_hash',o.source_hash,'config_hash',o.config_hash,
    'wallet',o.wallet,'mint',o.mint,'pool',o.pool,'side',o.side,'amount',o.amount,'minimum_output',o.minimum_output,
    'slippage_bps',o.slippage_bps,'decision_at',q->'order'->'decision_at','not_before',q->'order'->'not_before','expires_at',q->'order'->'expires_at');
  IF (q-ARRAY['id','order','build_hash','available_at','valid_until','minimum_output','origin']<>'{}'
      OR (q->>'id')::uuid IS NULL OR q->>'build_hash'!~'^[0-9a-f]{64}$'
      OR q->'order' IS DISTINCT FROM expected
      OR (q->'order'->>'decision_at')::timestamptz IS DISTINCT FROM o.decision_at
      OR (q->'order'->>'not_before')::timestamptz IS DISTINCT FROM o.not_before
      OR (q->'order'->>'expires_at')::timestamptz IS DISTINCT FROM o.expires_at
      OR o.source_hash IS DISTINCT FROM book->>'source_hash' OR o.config_hash IS DISTINCT FROM book->>'config_hash'
      OR o.wallet IS DISTINCT FROM book->>'wallet' OR o.side<>side
      OR q->>'origin' NOT IN ('fixture','jupiter_build')
      OR (q->>'minimum_output')::numeric<o.minimum_output OR (q->>'minimum_output')::numeric NOT BETWEEN 1 AND 18446744073709551615
      OR (q->>'available_at')::timestamptz<o.not_before OR (q->>'available_at')::timestamptz>at
      OR (q->>'available_at')::timestamptz>=(q->>'valid_until')::timestamptz OR at>=(q->>'valid_until')::timestamptz
      OR (q->>'valid_until')::timestamptz>o.expires_at
      OR (q->>'valid_until')::timestamptz>(q->>'available_at')::timestamptz+interval '10 seconds') IS NOT FALSE THEN
    RAISE EXCEPTION 'shadow_quote_identity_or_freshness';
  END IF;
  IF q->>'origin'='jupiter_build' THEN
    SELECT * INTO request FROM jupiter_request WHERE operation_id=o.id AND state='succeeded' AND evidence_hash=q->>'build_hash';
    IF request.id IS NULL OR request.evidence->>'order_hash'<>o.request_hash
        OR (request.evidence->>'received_at')::timestamptz IS DISTINCT FROM (q->>'available_at')::timestamptz
        OR (request.evidence->'build'->>'otherAmountThreshold')::numeric IS DISTINCT FROM (q->>'minimum_output')::numeric THEN
      RAISE EXCEPTION 'shadow_quote_requires_original_provider_evidence';
    END IF;
  END IF;
  RETURN q;
END $$;

CREATE FUNCTION shadow_v2_transition(book jsonb,state jsonb,command jsonb,at timestamptz) RETURNS jsonb LANGUAGE plpgsql AS $$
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
        p=p||jsonb_build_object('exit_reason','universe_reduction','exit_due_at',least((p->>'exit_due_at')::timestamptz,at+make_interval(secs=>(spec->>'exit_delay_seconds')::integer)));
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
      'opened_at',q->>'available_at','planned_exit_at',(q->>'available_at')::timestamptz+make_interval(mins=>(spec->>'horizon_minutes')::integer),
      'exit_due_at',(q->>'available_at')::timestamptz+make_interval(mins=>(spec->>'horizon_minutes')::integer),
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
        p=p||jsonb_build_object('mark_quote_lamports',greatest(0,amount-(spec->>'network_fee_lamports')::numeric-friction)::text,'mark_valid_until',q->>'valid_until');
      END IF;
      positions=positions||jsonb_build_array(p);
    END LOOP;
    state=state||jsonb_build_object('positions',positions);
  ELSIF kind IN ('shadow_sell','exit_unavailable') THEN
    SELECT r INTO p FROM jsonb_array_elements(state->'positions') r WHERE r->>'id'=command->>'position_id';
    IF p IS NULL OR at<(p->>'exit_due_at')::timestamptz OR at<(p->>'last_exit_at')::timestamptz+make_interval(secs=>(spec->>'exit_retry_seconds')::integer) THEN RAISE EXCEPTION 'shadow_exit_not_due_or_backoff'; END IF;
    p=p||jsonb_build_object('last_exit_at',at,'exit_attempts',(p->>'exit_attempts')::integer+1);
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
        'cooldowns',(state->'cooldowns')||jsonb_build_object(p->>'mint',at+make_interval(mins=>(spec->>'cooldown_minutes')::integer)),
        'costs_lamports',jsonb_build_object('network',(shadow_uint(state->'costs_lamports'->>'network')+fee)::text,'friction',(shadow_uint(state->'costs_lamports'->>'friction')+friction)::text),
        'last_trade',jsonb_build_object('position_id',p->>'id','mint',p->>'mint','opened_at',p->>'opened_at','closed_at',at,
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

CREATE OR REPLACE FUNCTION guard_shadow_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE book public.shadow_book; prior public.shadow_event; spec jsonb; old jsonb; expected jsonb; target jsonb;
    row jsonb; ranked jsonb; entry jsonb; operation public.jupiter_build_operation; kind text=NEW.command->>'kind';
    cash numeric; cap numeric; reserved numeric; budget numeric; amount numeric; raw_total numeric; raw_weight numeric;
    n integer; idx integer; numerator numeric; denominator numeric; previous_score numeric; previous_mint text;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Shadow journal requires read committed isolation'; END IF;
    SELECT * INTO STRICT book FROM public.shadow_book WHERE id=NEW.book_id FOR UPDATE;
    IF book.manifest->>'version'='shadow_book_native_sol_v2' THEN
      SELECT * INTO prior FROM public.shadow_event WHERE book_id=book.id ORDER BY sequence DESC LIMIT 1;
      IF NEW.sequence<>coalesce(prior.sequence,0)+1 OR NEW.previous_hash<>coalesce(prior.event_hash,book.book_hash)
          OR NEW.at<coalesce(prior.at,(book.manifest->>'created_at')::timestamptz) OR NEW.at>clock_timestamp() THEN
        RAISE EXCEPTION 'Shadow journal requires the exact serialized predecessor and causal clock';
      END IF;
      expected=shadow_v2_transition(book.manifest||jsonb_build_object('book_hash',book.book_hash),
        coalesce(prior.projection,shadow_v2_initial(book.manifest)),NEW.command,NEW.at);
      IF NEW.projection IS DISTINCT FROM expected OR (kind='reserve' AND NEW.operation_id IS DISTINCT FROM
          (NEW.command->'reservation'->'quote_order'->>'operation_id')::uuid) THEN
        RAISE EXCEPTION 'Shadow accounting projection disagrees with independent SQL transition';
      END IF;
      NEW.created_at=clock_timestamp();RETURN NEW;
    END IF;
    spec=book.manifest->'spec';cash=(spec->>'initial_cash_units')::numeric;
    cap=div(cash*(spec->>'token_allocation_bps')::numeric,10000);
    SELECT * INTO prior FROM public.shadow_event WHERE book_id=book.id ORDER BY sequence DESC LIMIT 1;
    old=coalesce(prior.projection,jsonb_build_object('version','shadow_reservation_projection_v1','account_currency','SOL',
        'cash_lamports',cash::text,'reserved_lamports','0','available_lamports',cash::text,'target',NULL,'entries','[]'::jsonb,
        'positions','[]'::jsonb,'quote_shadow_accepted',false,'fill_authorized',false,'trading_authorized',false));
    IF NEW.sequence<>coalesce(prior.sequence,0)+1 OR NEW.previous_hash<>coalesce(prior.event_hash,book.book_hash)
        OR NEW.at<coalesce(prior.at,(book.manifest->>'created_at')::timestamptz) OR NEW.at>clock_timestamp() THEN
        RAISE EXCEPTION 'Shadow journal requires the exact serialized predecessor and causal clock';
    END IF;
    expected=old;
    IF kind='target' THEN
        target=NEW.command->'target';n=jsonb_array_length(target->'ranked');
        IF (NEW.command-ARRAY['kind','target']<>'{}'::jsonb OR target->>'version' IS DISTINCT FROM 'shadow_ranked_target_v1'
            OR target->>'book_hash' IS DISTINCT FROM book.book_hash OR target->>'normalization' IS DISTINCT FROM spec->>'normalization'
            OR target->>'nav_lamports' IS DISTINCT FROM cash::text OR target->>'total_token_cap_lamports' IS DISTINCT FROM cap::text
            OR target->'source_feature_semantics_accepted' IS DISTINCT FROM 'false'::jsonb
            OR target->>'feature_evidence_hash' !~ '^[0-9a-f]{64}$' OR (target->>'id')::uuid IS NULL
            OR n>(spec->>'top_n')::integer OR jsonb_array_length(target->'allocations')<>n
            OR (target->>'available_at')::timestamptz>(target->>'decision_at')::timestamptz
            OR (target->>'decision_at')::timestamptz<(book.manifest->>'created_at')::timestamptz
            OR (target->>'decision_at')::timestamptz>NEW.at
            OR NEW.at-(target->>'decision_at')::timestamptz>make_interval(secs=>(spec->>'observation_max_age_seconds')::integer)
            OR (target->>'expires_at')::timestamptz<>(target->>'decision_at')::timestamptz+make_interval(secs=>(spec->>'order_timeout_seconds')::integer)
            OR (old->'target'<>'null'::jsonb AND (target->>'decision_at')::timestamptz<=(old->'target'->>'decision_at')::timestamptz)
            OR (SELECT count(DISTINCT r->>'mint') FROM jsonb_array_elements(target->'ranked') r)<>n) IS NOT FALSE THEN
            RAISE EXCEPTION 'Shadow target must freeze one causal bounded ranking and total allocation';
        END IF;
        SELECT coalesce(sum(greatest(0,(r->>'score')::numeric)),0) INTO raw_total FROM jsonb_array_elements(target->'ranked') r;
        FOR idx IN 0..n-1 LOOP
            row=target->'allocations'->idx;ranked=target->'ranked'->idx;
            numerator=(row->>'weight_numerator')::numeric;denominator=(row->>'weight_denominator')::numeric;
            raw_weight=CASE spec->>'normalization' WHEN 'linear_rank' THEN n-idx WHEN 'equal_weight' THEN 1 ELSE greatest(0,(ranked->>'score')::numeric) END;
            IF spec->>'normalization'='linear_rank' THEN raw_total=n*(n+1)/2;
            ELSIF spec->>'normalization'='equal_weight' THEN raw_total=n; END IF;
            IF (numerator IS NULL OR denominator IS NULL OR numerator<>trunc(numerator) OR denominator<>trunc(denominator)
                OR numerator<0 OR denominator<=0 OR numerator>denominator
                OR (raw_total=0 AND numerator<>0) OR (raw_total>0 AND numerator*raw_total<>raw_weight*denominator)
                OR row-ARRAY['weight_numerator','weight_denominator','budget_lamports'] IS DISTINCT FROM ranked
                OR (row->>'budget_lamports')::numeric IS DISTINCT FROM div(cap*numerator,denominator)
                OR (ranked->>'score') !~ '^-?(0|[1-9][0-9]{0,18})(\.[0-9]{1,18})?$'
                OR (idx>0 AND ((ranked->>'score')::numeric>previous_score
                    OR ((ranked->>'score')::numeric=previous_score AND ranked->>'mint'<previous_mint)))) IS NOT FALSE THEN
                RAISE EXCEPTION 'Shadow rank weights or integer allocation disagree';
            END IF;
            previous_score=(ranked->>'score')::numeric;previous_mint=ranked->>'mint';
        END LOOP;
        expected=old||jsonb_build_object('target',target);
    ELSIF kind='reserve' THEN
        entry=NEW.command->'reservation';target=old->'target';
        SELECT r INTO row FROM jsonb_array_elements(target->'allocations') r WHERE r->>'mint'=entry->>'mint';
        IF row IS NULL THEN RAISE EXCEPTION 'Shadow reservation requires the current target mint'; END IF;
        SELECT * INTO STRICT operation FROM public.jupiter_build_operation WHERE id=NEW.operation_id;
        budget=least((row->>'budget_lamports')::numeric,cap-(old->>'reserved_lamports')::numeric,
            (old->>'available_lamports')::numeric-(spec->>'minimum_cash_units')::numeric,(spec->>'maximum_operation_lamports')::numeric);
        amount=div((budget-(spec->>'network_fee_lamports')::numeric-(spec->>'account_rent_lamports')::numeric)*10000,
            10000+(spec->>'uncertain_friction_bps')::numeric);
        IF (NEW.command-ARRAY['kind','reservation']<>'{}'::jsonb OR entry->>'target_id' IS DISTINCT FROM target->>'id'
            OR (entry->>'id')::uuid IS NULL OR entry->>'pool' IS DISTINCT FROM row->>'pool'
            OR (entry->>'cap_lamports')::numeric IS DISTINCT FROM budget OR amount<=0
            OR (entry->>'network_fee_lamports')::numeric IS DISTINCT FROM (spec->>'network_fee_lamports')::numeric
            OR (entry->>'rent_lamports')::numeric IS DISTINCT FROM (spec->>'account_rent_lamports')::numeric
            OR (entry->>'rank')::integer IS DISTINCT FROM (SELECT ordinal::integer FROM jsonb_array_elements(target->'allocations') WITH ORDINALITY e(r,ordinal) WHERE r->>'mint'=entry->>'mint')
            OR (entry->>'uncertain_friction_lamports')::numeric IS DISTINCT FROM ceil(amount*(spec->>'uncertain_friction_bps')::numeric/10000)
            OR operation.amount<>amount OR operation.side<>'buy' OR operation.wallet<>book.wallet
            OR operation.source_run_id<>book.source_run_id OR operation.variant_id<>book.variant_id
            OR operation.mint<>entry->>'mint' OR operation.pool<>entry->>'pool'
            OR operation.request_hash<>entry->>'order_hash' OR entry->'quote_order' IS DISTINCT FROM jsonb_build_object(
                'operation_id',operation.id,'order_id',operation.order_id,'source_hash',operation.source_hash,
                'config_hash',operation.config_hash,'wallet',operation.wallet,'mint',operation.mint,'pool',operation.pool,
                'side',operation.side,'amount',operation.amount,'minimum_output',operation.minimum_output,'slippage_bps',operation.slippage_bps,
                'decision_at',entry->'quote_order'->'decision_at','not_before',entry->'quote_order'->'not_before','expires_at',entry->'quote_order'->'expires_at')
            OR (entry->'quote_order'->>'decision_at')::timestamptz<>operation.decision_at
            OR (entry->'quote_order'->>'not_before')::timestamptz<>operation.not_before
            OR (entry->'quote_order'->>'expires_at')::timestamptz<>operation.expires_at
            OR operation.decision_at<>(target->>'decision_at')::timestamptz
            OR operation.not_before<greatest(NEW.at,operation.decision_at+make_interval(secs=>(spec->>'entry_delay_seconds')::integer))
            OR operation.expires_at<>least((target->>'expires_at')::timestamptz,operation.decision_at+interval '120 seconds')
            OR (entry->>'reserved_at')::timestamptz<>NEW.at OR NEW.at>=(target->>'expires_at')::timestamptz
            OR jsonb_array_length(old->'entries')>=(spec->>'top_n')::integer
            OR EXISTS(SELECT FROM jsonb_array_elements(old->'entries') e WHERE e->>'mint'=entry->>'mint')) IS NOT FALSE THEN
            RAISE EXCEPTION 'Shadow reservation must atomically bind cash, rank, costs and exact quote operation';
        END IF;
        expected=old||jsonb_build_object('entries',(old->'entries')||jsonb_build_array(entry));
    ELSIF kind='release' THEN
        SELECT r INTO entry FROM jsonb_array_elements(old->'entries') r WHERE r->>'id'=NEW.command->>'reservation_id';
        IF (NEW.command-ARRAY['kind','reservation_id','reason']<>'{}'::jsonb OR entry IS NULL
            OR NEW.command->>'reason' NOT IN ('cancelled','expired','rejected')
            OR (NEW.command->>'reason'='expired' AND NEW.at<(entry->'quote_order'->>'expires_at')::timestamptz)) IS NOT FALSE THEN
            RAISE EXCEPTION 'Shadow release requires one active reservation and explicit causal reason';
        END IF;
        SELECT coalesce(jsonb_agg(r ORDER BY ordinal),'[]'::jsonb) INTO row
            FROM jsonb_array_elements(old->'entries') WITH ORDINALITY e(r,ordinal) WHERE r->>'id'<>entry->>'id';
        expected=old||jsonb_build_object('entries',row);
    ELSE RAISE EXCEPTION 'Shadow command cannot settle diagnostics or create fills';
    END IF;
    SELECT coalesce(sum((r->>'cap_lamports')::numeric),0) INTO reserved FROM jsonb_array_elements(expected->'entries') r;
    expected=expected||jsonb_build_object('reserved_lamports',reserved::text,'available_lamports',(cash-reserved)::text);
    IF NEW.projection IS DISTINCT FROM expected OR reserved>cap OR cash-reserved<(spec->>'minimum_cash_units')::numeric THEN
        RAISE EXCEPTION 'Shadow projection cannot change cash, inventory, allocation or execution authority';
    END IF;
    NEW.created_at=clock_timestamp();RETURN NEW;
END $$;

CREATE UNIQUE INDEX shadow_quote_buy_once ON shadow_event(book_id,(command->'quote'->>'id')) WHERE command->>'kind'='shadow_buy';
CREATE UNIQUE INDEX shadow_position_sell_once ON shadow_event(book_id,(command->>'position_id')) WHERE command->>'kind'='shadow_sell';
REVOKE ALL ON FUNCTION shadow_uint(text),shadow_v2_initial(jsonb),shadow_v2_value(jsonb,jsonb,timestamptz),
  shadow_v2_post(jsonb,jsonb),shadow_v2_quote(jsonb,jsonb,timestamptz,text),shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz) FROM PUBLIC;
