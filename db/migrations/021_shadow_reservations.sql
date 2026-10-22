-- One persistent simulated SOL book; no accepted settlement/fill or funded authority.
CREATE TABLE shadow_book (
    id uuid PRIMARY KEY,
    wallet text NOT NULL UNIQUE CHECK(wallet~'^[1-9A-HJ-NP-Za-km-z]{32,44}$'),
    source_run_id uuid NOT NULL REFERENCES research_run(id),
    variant_id uuid NOT NULL REFERENCES strategy_variant(id),
    book_hash text NOT NULL UNIQUE CHECK(book_hash~'^[0-9a-f]{64}$'),
    manifest jsonb NOT NULL CHECK(octet_length(manifest::text)<=32768)
);
CREATE TRIGGER shadow_book_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON shadow_book
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_shadow_book() RETURNS trigger LANGUAGE plpgsql AS $$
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
        OR value->>'version' IS DISTINCT FROM 'shadow_book_native_sol_v1'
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
        OR value->>'scope' IS DISTINCT FROM 'shadow_reservations_only'
        OR value->>'authorized_capital_lamports' IS DISTINCT FROM '0'
        OR value->'fill_authorized' IS DISTINCT FROM 'false'::jsonb OR value->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
        OR (value->>'created_at')::timestamptz IS NULL OR source.finished_at IS NULL
        OR (value->>'created_at')::timestamptz<source.finished_at OR (value->>'created_at')::timestamptz>clock_timestamp()) IS NOT FALSE THEN
        RAISE EXCEPTION 'Shadow book needs one counted completed native-SOL source and zero authority';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER shadow_book_guard BEFORE INSERT ON shadow_book FOR EACH ROW EXECUTE FUNCTION guard_shadow_book();

CREATE TABLE shadow_event (
    id uuid PRIMARY KEY,
    book_id uuid NOT NULL REFERENCES shadow_book(id),
    sequence integer NOT NULL CHECK(sequence BETWEEN 1 AND 100000),
    previous_hash text NOT NULL CHECK(previous_hash~'^[0-9a-f]{64}$'),
    command jsonb NOT NULL CHECK(octet_length(command::text)<=32768),
    command_hash text NOT NULL CHECK(command_hash~'^[0-9a-f]{64}$'),
    projection jsonb NOT NULL CHECK(octet_length(projection::text)<=65536),
    projection_hash text NOT NULL CHECK(projection_hash~'^[0-9a-f]{64}$'),
    event_hash text NOT NULL UNIQUE CHECK(event_hash~'^[0-9a-f]{64}$'),
    at timestamptz NOT NULL,
    operation_id uuid UNIQUE REFERENCES jupiter_build_operation(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(book_id,sequence),
    CHECK((command->>'kind'='reserve')=(operation_id IS NOT NULL))
);
CREATE UNIQUE INDEX shadow_target_once ON shadow_event(book_id,(command->'target'->>'id')) WHERE command->>'kind'='target';
CREATE UNIQUE INDEX shadow_reservation_once ON shadow_event(book_id,(command->'reservation'->>'id')) WHERE command->>'kind'='reserve';
CREATE UNIQUE INDEX shadow_release_once ON shadow_event(book_id,(command->>'reservation_id')) WHERE command->>'kind'='release';
CREATE TRIGGER shadow_event_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON shadow_event
    FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE FUNCTION guard_shadow_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE book public.shadow_book; prior public.shadow_event; spec jsonb; old jsonb; expected jsonb; target jsonb;
    row jsonb; ranked jsonb; entry jsonb; operation public.jupiter_build_operation; kind text=NEW.command->>'kind';
    cash numeric; cap numeric; reserved numeric; budget numeric; amount numeric; raw_total numeric; raw_weight numeric;
    n integer; idx integer; numerator numeric; denominator numeric; previous_score numeric; previous_mint text;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Shadow journal requires read committed isolation'; END IF;
    SELECT * INTO STRICT book FROM public.shadow_book WHERE id=NEW.book_id FOR UPDATE;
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
CREATE TRIGGER shadow_event_guard BEFORE INSERT ON shadow_event FOR EACH ROW EXECUTE FUNCTION guard_shadow_event();
