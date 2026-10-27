-- Current market eligibility may disappear after entry. A full-position
-- read-only sell/mark quote remains available for the exact retained book; it
-- grants no accepted effect, wallet fill or funded execution authority.
DO $$
DECLARE definition text; original text=$old$OR NOT EXISTS(SELECT FROM public.market WHERE mint=NEW.mint AND pool=NEW.pool AND verification_state='verified'
            AND quote_mint='So11111111111111111111111111111111111111112')$old$;
BEGIN
  definition=pg_get_functiondef('guard_jupiter_operation()'::regprocedure);
  IF position(original in definition)=0 THEN RAISE EXCEPTION 'shadow_held_quote_recovery_source'; END IF;
  definition=replace(definition,original,$new$OR (NOT EXISTS(SELECT FROM public.market WHERE mint=NEW.mint AND pool=NEW.pool AND verification_state='verified'
            AND quote_mint='So11111111111111111111111111111111111111112')
        AND NOT (NEW.side='sell' AND EXISTS(SELECT FROM shadow_book b
          JOIN LATERAL(SELECT projection FROM shadow_event WHERE book_id=b.id ORDER BY sequence DESC LIMIT 1) e ON true,
          jsonb_array_elements(e.projection->'positions') p
          WHERE b.wallet=NEW.wallet AND b.source_run_id=NEW.source_run_id AND b.variant_id=NEW.variant_id
            AND b.manifest->>'source_hash'=NEW.source_hash AND b.manifest->>'config_hash'=NEW.config_hash
            AND NOT EXISTS(SELECT FROM shadow_book_close c WHERE c.book_id=b.id)
            AND p->>'mint'=NEW.mint AND p->>'pool'=NEW.pool AND (p->>'base_units')::numeric=NEW.amount)))$new$);
  EXECUTE definition;
END $$;
