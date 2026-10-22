-- Explicit labeled landed-failure mechanics, never fees for read-only HTTP/RPC.
DO $$
DECLARE source text;
BEGIN
 source=pg_get_functiondef('public.shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz)'::regprocedure);
 source=replace(source, E'  ELSIF kind=''cash_flow'' THEN', $branch$
  ELSIF kind='modeled_failure' THEN
    IF command-ARRAY['kind','reservation_id','position_id','origin']<>'{}' OR command->>'origin' IS DISTINCT FROM 'fixture'
      OR ((command->>'reservation_id' IS NULL)=(command->>'position_id' IS NULL)) THEN RAISE EXCEPTION 'shadow_modeled_failure_fixture'; END IF;
    IF command->>'reservation_id' IS NOT NULL THEN
      SELECT r INTO e FROM jsonb_array_elements(state->'entries') r WHERE r->>'id'=command->>'reservation_id';
      IF e IS NULL THEN RAISE EXCEPTION 'shadow_failure_reservation'; END IF;
      SELECT coalesce(jsonb_agg(r ORDER BY ordinal),'[]') INTO entries FROM jsonb_array_elements(state->'entries') WITH ORDINALITY indexed(r,ordinal) WHERE r->>'id'<>e->>'id';
      state=state||jsonb_build_object('entries',entries);
    ELSE
      SELECT r INTO p FROM jsonb_array_elements(state->'positions') r WHERE r->>'id'=command->>'position_id';
      IF p IS NULL OR at<(p->>'exit_due_at')::timestamptz OR at<(p->>'last_exit_at')::timestamptz+make_interval(secs=>(spec->>'exit_retry_seconds')::integer) THEN RAISE EXCEPTION 'shadow_exit_not_due_or_backoff'; END IF;
      p=p||jsonb_build_object('last_exit_at',shadow_stamp(at),'exit_attempts',(p->>'exit_attempts')::integer+1,
        'exit_expenses_lamports',(shadow_uint(p->>'exit_expenses_lamports')+(spec->>'network_fee_lamports')::numeric)::text);
      SELECT jsonb_agg(CASE WHEN r->>'id'=p->>'id' THEN p ELSE r END ORDER BY ordinal) INTO positions FROM jsonb_array_elements(state->'positions') WITH ORDINALITY indexed(r,ordinal);
      state=state||jsonb_build_object('positions',positions);
    END IF;
    fee=(spec->>'network_fee_lamports')::numeric;
    state=shadow_v2_post(state,jsonb_build_array(jsonb_build_array(sol,'wallet:cash','expense:network',fee::text)));
    state=jsonb_set(state,ARRAY['costs_lamports','network'],to_jsonb((shadow_uint(state->'costs_lamports'->>'network')+fee)::text));
  ELSIF kind='cash_flow' THEN
$branch$);
 EXECUTE source;
END $$;
