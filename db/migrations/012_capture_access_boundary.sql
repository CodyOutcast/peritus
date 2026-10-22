-- Aggregate operational health only; never return pool identities, prices,
-- reserves, raw pointers, selected lists or provider cursors to the web process.
CREATE FUNCTION capture_health_counts() RETURNS TABLE(
    discovered bigint, verified bigint, segments bigint, pending_uploads bigint,
    snapshot_rounds bigint, tracked_pools bigint, gaps bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
    SELECT (SELECT count(*) FROM public.market),
        (SELECT count(*) FROM public.market WHERE verification_state='verified'),
        (SELECT count(*) FROM public.artifact),
        (SELECT count(*) FROM public.artifact WHERE verified_remote_at IS NULL),
        (SELECT count(*) FROM public.snapshot_round),
        (SELECT count(*) FROM public.pool_tracking WHERE admitted_at IS NOT NULL AND removed_at IS NULL),
        (SELECT count(*) FROM public.coverage_gap WHERE recovered_at IS NULL)
$$;
REVOKE ALL ON FUNCTION capture_health_counts() FROM PUBLIC;
