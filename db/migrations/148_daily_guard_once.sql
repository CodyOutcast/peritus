-- One statement snapshot protects the whole day. Resolve the trigger epoch once,
-- then fall back to original bytes for any absent, dirty or mismatched identity.
DO $$
DECLARE
  definition text:=pg_get_functiondef('public.collection_daily_evidence(date)'::regprocedure);
  anchor constant text:=$old$identities AS MATERIALIZED (
   -- Original exact UTC native identity; guarded projection or exact fallback.
   -- Retain the same valid-round membership and matching audit receipt.
   SELECT s.id,public.collection_round_identity(s.id) AS input_hash FROM valid s
 )$old$;
BEGIN
  IF strpos(definition,anchor)=0 THEN RAISE EXCEPTION 'Unexpected daily identity projection'; END IF;
  EXECUTE replace(definition,anchor,$new$epoch AS MATERIALIZED (
   SELECT public.native_round_identity_guard_epoch_v1() AS value
 ), identities AS MATERIALIZED (
   SELECT s.id,coalesce(p.input_hash,public.collection_round_identity_exact_v1(s.id)) AS input_hash
   FROM valid s CROSS JOIN epoch
   LEFT JOIN public.native_round_identity_projection p ON p.round_id=s.id AND p.guard_epoch=epoch.value
 )$new$);
END $$;
