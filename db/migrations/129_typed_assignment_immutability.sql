-- Preserve every original immutable assignment field without rebuilding its
-- multi-week catalog twice as part of whole-row JSON conversion.
DO $$
DECLARE definition text; original text=$old$(to_jsonb(NEW)-ARRAY['dataset_hash','inputs']) IS DISTINCT FROM
            (to_jsonb(OLD)-ARRAY['dataset_hash','inputs'])$old$;
 replacement text=$new$ROW(NEW.job_id,NEW.catalog,NEW.catalog_hash,NEW.catalog_byte_size,NEW.created_at) IS DISTINCT FROM
            ROW(OLD.job_id,OLD.catalog,OLD.catalog_hash,OLD.catalog_byte_size,OLD.created_at)$new$;
BEGIN
 IF (SELECT array_agg(attname::text ORDER BY attname) FROM pg_attribute
     WHERE attrelid='public.research_job_assignment'::regclass AND attnum>0 AND NOT attisdropped)
    IS DISTINCT FROM ARRAY['catalog','catalog_byte_size','catalog_hash','created_at','dataset_hash','inputs','job_id']::text[] THEN
   RAISE EXCEPTION 'Review assignment immutability against the actual columns before migration';
 END IF;
 definition=pg_get_functiondef('public.guard_research_job_evidence()'::regprocedure);
 IF strpos(definition,original)=0 OR strpos(substr(definition,strpos(definition,original)+length(original)),original)>0 THEN
   RAISE EXCEPTION 'Original assignment immutability guard differs from reviewed source';
 END IF;
 EXECUTE replace(definition,original,replacement);
END $$;
