-- A known just-closed outage is a durable reconnect confirmation before the following connected heartbeat commit.
-- Preserve historical work through a fresh, independently corroborated monitor-recovery lag.
CREATE OR REPLACE FUNCTION research_frozen_discovery_available_v1() RETURNS boolean
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET TimeZone='UTC' AS $$
DECLARE c public.control; d public.service_status; s public.service_status;
 m public.service_status; i public.service_status; begins timestamptz; ends timestamptz; monitor_as_of timestamptz;
BEGIN
 SELECT * INTO c FROM public.control WHERE singleton;
 SELECT * INTO d FROM public.service_status WHERE name='collector';
 SELECT * INTO s FROM public.service_status WHERE name='snapshot_collector';
 SELECT * INTO m FROM public.service_status WHERE name='collection_monitor';
 SELECT * INTO i FROM public.service_status WHERE name='collection_integrity';
 IF NOT coalesce(c.execution_mode='disabled' AND c.authorized_capital=0
   AND ((d.state='degraded' AND d.summary='Disconnected; waiting for bounded reconnect. Missing observations remain a coverage gap.')
     OR (d.state='observing' AND d.summary IN ('Free migration discovery connected. Canonical verification and minute snapshots run without a paid trade stream.',
       'Discovery, chain verification and minute snapshots are supervised. Transaction-level factors are outside the snapshot dataset.')))
   AND d.updated_at BETWEEN statement_timestamp()-interval '90 seconds' AND statement_timestamp()+interval '5 seconds'
   AND s.state='observing' AND s.updated_at BETWEEN statement_timestamp()-interval '150 seconds' AND statement_timestamp()+interval '5 seconds'
   AND m.state='degraded' AND m.updated_at BETWEEN statement_timestamp()-interval '150 seconds' AND statement_timestamp()+interval '5 seconds'
   AND m.details->>'version'='peritus_heartbeat_v1'
   AND jsonb_typeof(m.details->'checks_failed')='array'
   AND m.details->'checks_failed'?'monitor_collector'
   AND m.details->'checks_failed' <@ '["monitor_collector","monitor_unrecovered_gaps","monitor_overdue_verifications"]'::jsonb
   AND m.details#>'{health,snapshot_minutes}'='60'::jsonb
   AND m.details#>'{health,shadow_protection_required}'='false'::jsonb
   AND m.details#>'{health,execution_protection_required}'='false'::jsonb
   AND i.state='ready' AND i.updated_at BETWEEN statement_timestamp()-interval '150 seconds' AND statement_timestamp()+interval '5 seconds'
   AND i.details->'development_data_ready'='true'::jsonb AND i.details->'integrity_failure_rounds'='0'::jsonb
   AND i.details->>'auditor_hash'='cbdf5e05f19b9a3a15b049579b7580865e1725df6e6f6b364229bbc780a4e50a'
   AND i.details#>>'{history_exception,version}'='near_complete_discovery_v2'
   AND i.details#>>'{history_exception,policy_sha256}'='889f2aa230526c05837fdd618c0850a97bd9672c9efe39064916770940c0212d'
   AND i.details#>'{history_exception,eligible}'='true'::jsonb
   AND i.details#>'{history_exception,complete_history_accepted}'='false'::jsonb
   AND i.details#>'{history_exception,qualification_eligible}'='false'::jsonb
   AND i.details#>'{history_exception,trading_authorized}'='false'::jsonb
   AND jsonb_array_length(i.details->'development_dates')=14
   AND i.details->'development_dates'=i.details#>'{history_exception,development_dates}',false) THEN RETURN false;END IF;
 begins=(i.details->>'development_begins_at')::timestamptz;
 ends=(i.details->>'development_ends_at')::timestamptz;
 IF begins IS NULL OR ends IS NULL OR ends-begins<>interval '14 days'
   OR ends>date_trunc('day',statement_timestamp())
   OR begins IS DISTINCT FROM (i.details#>>'{history_exception,begins_at}')::timestamptz
   OR ends IS DISTINCT FROM (i.details#>>'{history_exception,ends_at}')::timestamptz THEN RETURN false;END IF;
 IF d.state='degraded' AND EXISTS(SELECT FROM public.coverage_gap WHERE source='pumpportal' AND pool IS NULL
     AND ended_at IS NULL AND started_at>=ends AND reason='stream_disconnect; backfill required') THEN
  RETURN EXISTS(SELECT FROM public.coverage_gap WHERE source='pumpportal' AND pool IS NULL
      AND ended_at IS NULL AND started_at>=ends AND reason='stream_disconnect; backfill required')
   AND NOT EXISTS(SELECT FROM public.coverage_gap WHERE ended_at IS NULL
      AND (source IS DISTINCT FROM 'pumpportal' OR pool IS NOT NULL OR started_at<ends OR reason IS DISTINCT FROM 'stream_disconnect; backfill required'));
 END IF;
 -- A fresh confirmed recovery can supersede the monitor's preceding disconnect
 -- observation. Require the retained known closed gap and a newer connected
 -- heartbeat; allow only the existing five-second observation/commit tolerance.
 monitor_as_of=(m.details->>'as_of')::timestamptz;
 IF monitor_as_of IS NULL OR monitor_as_of NOT BETWEEN statement_timestamp()-interval '150 seconds' AND statement_timestamp()+interval '5 seconds' THEN RETURN false;END IF;
 RETURN NOT EXISTS(SELECT FROM public.coverage_gap WHERE ended_at IS NULL)
   AND EXISTS(SELECT FROM public.coverage_gap WHERE source='pumpportal' AND pool IS NULL
     AND reason='stream_disconnect; backfill required' AND started_at>=ends
     AND ended_at>=monitor_as_of-interval '5 seconds'
     AND ((d.state='observing' AND ended_at<=d.updated_at)
       OR (d.state='degraded' AND ended_at BETWEEN statement_timestamp()-interval '5 seconds' AND statement_timestamp()
           AND ended_at>=d.updated_at)));
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;
