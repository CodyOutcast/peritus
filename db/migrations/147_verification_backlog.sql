-- Extend the effective monitor, including both 053 and 099 supervision checks.
-- A retained artifact takes precedence over missing signatures and exhaustion.
DO $$
DECLARE
  definition text:=pg_get_functiondef('public.collection_health()'::regprocedure);
  anchor constant text:=$old$'overdue_verifications',(SELECT count(*) FROM public.market WHERE verification_state='unverified' AND first_seen<now()-interval '15 minutes'),$old$;
BEGIN
  IF position(anchor IN definition)=0 OR position('shadow_protection_required' IN definition)=0
      OR position('execution_protection_required' IN definition)=0 THEN
    RAISE EXCEPTION 'verification_backlog_health_source';
  END IF;
  EXECUTE replace(definition,anchor,anchor||$new$
    'verification_backlog',(SELECT jsonb_build_object(
      'retained',count(*) FILTER (WHERE reason='retained'),
      'missing_signature',count(*) FILTER (WHERE reason='missing_signature'),
      'exhausted',count(*) FILTER (WHERE reason='exhausted'),
      'fetchable',count(*) FILTER (WHERE reason='fetchable'),
      'oldest_fetchable_seconds',floor(extract(epoch FROM now()-(min(first_seen) FILTER (WHERE reason='fetchable'))))::bigint)
      FROM (SELECT first_seen,
        CASE WHEN verification_artifact IS NOT NULL THEN 'retained'
             WHEN migration_signature IS NULL THEN 'missing_signature'
             WHEN verification_attempts>=8 THEN 'exhausted'
             ELSE 'fetchable' END AS reason
        FROM public.market WHERE verification_state='unverified' AND first_seen<now()-interval '15 minutes') overdue),$new$);
END $$;
