-- An otherwise fresh sell quote from before this position opened cannot be
-- reused as this position's exit/mark evidence.
DO $$
DECLARE source text;
BEGIN
 source=pg_get_functiondef('public.shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz)'::regprocedure);
 source=replace(source, 'q=shadow_v2_quote(book,row->''quote'',at,''sell'');',
  'q=shadow_v2_quote(book,row->''quote'',at,''sell''); IF (q->''order''->>''decision_at'')::timestamptz<(p->>''opened_at'')::timestamptz THEN RAISE EXCEPTION ''shadow_quote_precedes_position''; END IF;');
 source=replace(source, 'q=shadow_v2_quote(book,command->''quote'',at,''sell'');refund=',
  'q=shadow_v2_quote(book,command->''quote'',at,''sell''); IF (q->''order''->>''decision_at'')::timestamptz<(p->>''opened_at'')::timestamptz THEN RAISE EXCEPTION ''shadow_quote_precedes_position''; END IF; refund=');
 EXECUTE source;
END $$;
