-- Operational projections only. No research, capture or financial evidence changes.
ALTER TABLE issue ADD COLUMN alert_revision bigint NOT NULL DEFAULT 1 CHECK(alert_revision>0);
ALTER TABLE issue ADD COLUMN alert_attempt_revision bigint;
ALTER TABLE issue ADD COLUMN alert_attempted_at timestamptz;
ALTER TABLE issue ADD COLUMN alert_delivered_revision bigint;
ALTER TABLE issue ADD COLUMN alert_delivered_at timestamptz;
ALTER TABLE issue ADD CHECK(alert_attempt_revision IS NULL OR alert_attempt_revision BETWEEN 1 AND alert_revision);
ALTER TABLE issue ADD CHECK(alert_delivered_revision IS NULL OR alert_delivered_revision BETWEEN 1 AND alert_revision);

CREATE FUNCTION issue_alert_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.summary,NEW.action,NEW.severity,NEW.resolved_at) IS DISTINCT FROM
     (OLD.summary,OLD.action,OLD.severity,OLD.resolved_at) THEN
    NEW.alert_revision=OLD.alert_revision+1;
  ELSE
    NEW.alert_revision=OLD.alert_revision;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER issue_alert_revision BEFORE UPDATE ON issue FOR EACH ROW EXECUTE FUNCTION issue_alert_revision();
CREATE INDEX artifact_archive_overdue ON artifact(created_at) WHERE verified_remote_at IS NULL;
CREATE INDEX market_verification_overdue ON market(first_seen) WHERE verification_state='unverified';

-- Bounded aggregate health; no pool identities, native values, paths or cursors.
CREATE FUNCTION collection_health() RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
  SELECT jsonb_build_object(
    'database_at',now(),
    'snapshot_minutes',(SELECT count(*) FROM public.snapshot_round
      WHERE due_at BETWEEN date_trunc('minute',now())-interval '61 minutes'
                       AND date_trunc('minute',now())-interval '2 minutes'),
    'future_rounds',EXISTS(SELECT FROM public.snapshot_round WHERE due_at>=now()-interval '1 hour'
      AND (due_at>now()+interval '1 minute' OR decided_at>now()+interval '5 seconds')),
    'overdue_archives',(SELECT count(*) FROM public.artifact WHERE verified_remote_at IS NULL AND created_at<now()-interval '5 minutes'),
    'unrecovered_gaps',(SELECT count(*) FROM public.coverage_gap WHERE recovered_at IS NULL),
    'overdue_verifications',(SELECT count(*) FROM public.market WHERE verification_state='unverified' AND first_seen<now()-interval '15 minutes'),
    'rpc_daily',coalesce((SELECT (details->>'calls')::bigint FROM public.provider_cursor
      WHERE source='helius_rpc_'||to_char(now() AT TIME ZONE 'UTC','YYYY-MM-DD')),0),
    'rpc_monthly',(SELECT coalesce(sum((details->>'calls')::bigint),0) FROM public.provider_cursor
      WHERE source LIKE 'helius_rpc_'||to_char(now() AT TIME ZONE 'UTC','YYYY-MM-')||'%'))
$$;
REVOKE ALL ON FUNCTION collection_health(),issue_alert_revision() FROM PUBLIC;
