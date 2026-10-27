-- Python/TypeScript canonical asset/account keys use binary ordering. A host
-- locale may order mixed-case base58 addresses differently and reject a valid
-- unchanged journal. Preserve old events and all arithmetic/financial guards.
DO $$
DECLARE source text; old text='ORDER BY asset,account';
BEGIN
 source=pg_get_functiondef('public.shadow_v2_post(jsonb,jsonb)'::regprocedure);
 IF (length(source)-length(replace(source,old,'')))/length(old)<>1 THEN
   RAISE EXCEPTION 'shadow_balance_binary_order_source';
 END IF;
 source=replace(source,old,'ORDER BY asset COLLATE "C",account COLLATE "C"');
 EXECUTE source;
END $$;
