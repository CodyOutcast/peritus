-- The first real v2 SQL reservation exposed a p variable/table-alias ambiguity.
-- Keep the applied transition source; qualify SQL aliases rather than weakening
-- the financial checks or replacing the immutable migration.
DO $$
DECLARE source text;
BEGIN
  source=pg_get_functiondef('public.shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz)'::regprocedure);
  source=replace(source,'WITH ORDINALITY e(r,ordinal)','WITH ORDINALITY indexed(r,ordinal)');
  source=replace(source,'AS $function$','AS $function$'||chr(10)||'#variable_conflict use_column');
  EXECUTE source;
END $$;
