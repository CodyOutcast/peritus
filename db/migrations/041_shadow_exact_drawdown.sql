-- Keep the maximum rational loss/peak as well as a rounded display. A value
-- just below 40 percent must not become an exact 40 percent gate rejection.
DO $$
DECLARE source text;
BEGIN
 source=pg_get_functiondef('public.shadow_v2_initial(jsonb)'::regprocedure);
 source=replace(source, $old$'maximum_drawdown_bps',0,$old$,
   $new$'maximum_drawdown_bps',0,'maximum_drawdown_fraction',jsonb_build_object('loss_units','0','peak_units',book->'spec'->>'initial_cash_units'),$new$);
 EXECUTE source;
 source=pg_get_functiondef('public.shadow_v2_value(jsonb,jsonb,timestamptz)'::regprocedure);
 source=replace(source, '  RETURN state||jsonb_build_object(', $piece$
  IF peak>0 AND loss*shadow_uint(state->'maximum_drawdown_fraction'->>'peak_units')>
      shadow_uint(state->'maximum_drawdown_fraction'->>'loss_units')*peak THEN
    state=state||jsonb_build_object('maximum_drawdown_fraction',jsonb_build_object('loss_units',loss::text,'peak_units',peak::text));
  END IF;
  RETURN state||jsonb_build_object($piece$);
 EXECUTE source;
END $$;
