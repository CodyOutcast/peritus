-- Aggregate operational need only: expose no wallet, mint, source or P&L to
-- the independent monitor. Held protection remains required after window end.
DO $$
DECLARE definition text; original text=$old$'database_at',now(),$old$;
BEGIN
  definition=pg_get_functiondef('collection_health()'::regprocedure);
  IF position(original in definition)=0 THEN RAISE EXCEPTION 'shadow_supervision_health_source'; END IF;
  definition=replace(definition,original,$new$'database_at',now(),
    'shadow_protection_required',EXISTS(SELECT FROM public.shadow_session s
      JOIN public.finalist_commitment c ON c.id=s.finalist_id
      LEFT JOIN LATERAL(SELECT projection FROM public.shadow_event WHERE book_id=s.book_id ORDER BY sequence DESC LIMIT 1) e ON true
      WHERE NOT EXISTS(SELECT FROM public.shadow_book_close x WHERE x.book_id=s.book_id)
        AND ((c.begins_at<=now() AND now()<c.ends_at) OR coalesce(jsonb_array_length(e.projection->'positions'),0)>0)),$new$);
  EXECUTE definition;
END $$;
