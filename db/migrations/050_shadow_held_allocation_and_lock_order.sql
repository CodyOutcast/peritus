-- Match the existing research book: held risk uses the greater of full entry
-- cost and conservative liquidation value before admitting any additional buy.
DO $$
DECLARE definition text; original text=$old$sum(shadow_uint(p->>'entry_notional_lamports'))$old$;
BEGIN
  definition=pg_get_functiondef('shadow_v2_transition(jsonb,jsonb,jsonb,timestamptz)'::regprocedure);
  IF position(original in definition)=0 THEN RAISE EXCEPTION 'shadow_held_allocation_migration_source'; END IF;
  definition=replace(definition,original,$new$sum(greatest(shadow_uint(p->>'entry_cost_lamports'),shadow_uint(p->>'mark_lamports')))$new$);
  EXECUTE definition;
  -- Arming opens a root while holding the wallet lock. Close must acquire the
  -- same wallet lock before the root lock, including direct private SQL calls.
  definition=pg_get_functiondef('guard_shadow_book_close()'::regprocedure);
  definition=replace(definition,'WHERE id=NEW.book_id FOR UPDATE;','WHERE id=NEW.book_id;');
  definition=replace(definition,'PERFORM pg_advisory_xact_lock(71933517,hashtext(book.wallet));',
    'PERFORM pg_advisory_xact_lock(71933517,hashtext(book.wallet)); PERFORM id FROM shadow_book WHERE id=book.id FOR UPDATE;');
  EXECUTE definition;
END $$;
