-- Missing cooldown/last-attempt state means no preceding cooldown, not a
-- malformed reservation. Keep required financial/evidence fields fail-closed.
DO $$
DECLARE source text;
BEGIN
  source=pg_get_functiondef('public.shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz)'::regprocedure);
  source=replace(source,'OR at<(state->''cooldowns''->>(e->>''mint''))::timestamptz',
    'OR coalesce(at<(state->''cooldowns''->>(e->>''mint''))::timestamptz,false)');
  source=replace(source,'IF row IS NULL OR row-ARRAY[''mint'',''quote'']<>''{}'' THEN',
    'IF row IS NULL OR NOT(row ? ''quote'') OR row-ARRAY[''mint'',''quote'']<>''{}'' THEN');
  EXECUTE source;
  source=pg_get_functiondef('public.shadow_v2_quote(jsonb,jsonb,timestamptz,text)'::regprocedure);
  source=replace(source,'OR o.source_hash IS DISTINCT FROM book->>''source_hash''',
    'OR o.source_run_id::text IS DISTINCT FROM book->>''source_run_id'' OR o.variant_id::text IS DISTINCT FROM book->>''variant_id'' OR o.source_hash IS DISTINCT FROM book->>''source_hash''');
  EXECUTE source;
END $$;
