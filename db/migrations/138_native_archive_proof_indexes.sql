-- Exact access paths for the unchanged native readiness archive predicate.
-- Only artifacts lacking the original verified proof enter these indexes;
-- every existing identity, archive and native audit rule remains unchanged.
-- Production may prebuild concurrently to avoid holding capture writers
-- behind a full table scan. Verify the exact valid definitions before
-- accepting any prebuilt index in the immutable migration ledger.
CREATE INDEX IF NOT EXISTS artifact_native_invalid_archive_id
    ON public.artifact(id)
    WHERE verified_remote_at IS NULL OR remote_key IS DISTINCT FROM 'peritus/'||relative_path;

CREATE INDEX IF NOT EXISTS artifact_native_invalid_archive_receipt
    ON public.artifact(first_received,kind)
    WHERE verified_remote_at IS NULL OR remote_key IS DISTINCT FROM 'peritus/'||relative_path;

DO $$
DECLARE n integer;
BEGIN
    SELECT count(*) INTO n
    FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
    WHERE i.indrelid='public.artifact'::regclass AND i.indisvalid AND i.indisready
      AND pg_get_indexdef(i.indexrelid) IN (
          'CREATE INDEX artifact_native_invalid_archive_id ON public.artifact USING btree (id) WHERE ((verified_remote_at IS NULL) OR (remote_key IS DISTINCT FROM (''peritus/''::text || relative_path)))',
          'CREATE INDEX artifact_native_invalid_archive_receipt ON public.artifact USING btree (first_received, kind) WHERE ((verified_remote_at IS NULL) OR (remote_key IS DISTINCT FROM (''peritus/''::text || relative_path)))'
      );
    IF n<>2 THEN RAISE EXCEPTION 'Native archive proof indexes differ from exact reviewed definitions'; END IF;
END $$;
