-- Separate a confirmed out-of-window discovery reconnect from frozen-data/resource health.
-- Original live-monitor severity, current capture, native audit and financial gates stay strict.
CREATE FUNCTION research_frozen_discovery_available_v1() RETURNS boolean
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET TimeZone='UTC' AS $$
DECLARE c public.control; d public.service_status; s public.service_status;
 m public.service_status; i public.service_status; begins timestamptz; ends timestamptz;
BEGIN
 SELECT * INTO c FROM public.control WHERE singleton;
 SELECT * INTO d FROM public.service_status WHERE name='collector';
 SELECT * INTO s FROM public.service_status WHERE name='snapshot_collector';
 SELECT * INTO m FROM public.service_status WHERE name='collection_monitor';
 SELECT * INTO i FROM public.service_status WHERE name='collection_integrity';
 IF NOT coalesce(c.execution_mode='disabled' AND c.authorized_capital=0
   AND d.state='degraded' AND d.summary='Disconnected; waiting for bounded reconnect. Missing observations remain a coverage gap.'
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
 RETURN EXISTS(SELECT FROM public.coverage_gap WHERE source='pumpportal' AND pool IS NULL
      AND ended_at IS NULL AND started_at>=ends AND reason='stream_disconnect; backfill required')
   AND NOT EXISTS(SELECT FROM public.coverage_gap WHERE ended_at IS NULL
      AND (source IS DISTINCT FROM 'pumpportal' OR pool IS NOT NULL OR started_at<ends OR reason IS DISTINCT FROM 'stream_disconnect; backfill required'));
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;
REVOKE ALL ON FUNCTION research_frozen_discovery_available_v1() FROM PUBLIC;

CREATE OR REPLACE FUNCTION research_graph_health() RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path=pg_catalog,public AS $$
  WITH availability AS MATERIALIZED (SELECT public.research_frozen_discovery_available_v1() AS value)
  SELECT jsonb_build_object('research_running',c.research_running,'engineering_hash',c.research_engineering_hash,
    'collector_state',s.state,'collector_at',s.updated_at,
    'monitor_state',CASE WHEN m.state='degraded'
      AND m.details->>'version'='peritus_heartbeat_v1'
      AND CASE WHEN jsonb_typeof(m.details->'checks_failed')='array' THEN
        jsonb_array_length(m.details->'checks_failed')>0
        AND (m.details->'checks_failed' <@ '["monitor_unrecovered_gaps","monitor_overdue_verifications"]'::jsonb OR a.value)
        ELSE false END THEN 'healthy' ELSE m.state END,
    'frozen_scope_discovery_outage',a.value,'monitor_overall_state',m.state,'monitor_checks_failed',m.details->'checks_failed','monitor_at',m.updated_at,
    'integrity_state',i.state,'integrity_at',i.updated_at,'data',jsonb_build_object(
      'development_data_ready',i.details->'development_data_ready','development_dates',i.details->'development_dates',
      'development_begins_at',i.details->'development_begins_at','development_ends_at',i.details->'development_ends_at',
      'auditor_hash',i.details->'auditor_hash','audit_backlog',i.details->'audit_backlog',
      'integrity_failure_rounds',i.details->'integrity_failure_rounds',
      'accepted_dates',i.details->'accepted_dates','development_data_scope',i.details->'development_data_scope',
      'history_exception',i.details->'history_exception'),
    'trading_authorized',false,'qualification_eligible',false)
  FROM public.control c CROSS JOIN availability a LEFT JOIN public.service_status s ON s.name='snapshot_collector'
    LEFT JOIN public.service_status m ON m.name='collection_monitor'
    LEFT JOIN public.service_status i ON i.name='collection_integrity' WHERE c.singleton
$$;
