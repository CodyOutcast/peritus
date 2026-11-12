-- Expose the source-bound historical research exception without changing native
-- acceptance, original monitor severity, enablement or financial qualification.
CREATE OR REPLACE FUNCTION research_graph_health() RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path=pg_catalog,public AS $$
  SELECT jsonb_build_object('research_running',c.research_running,'engineering_hash',c.research_engineering_hash,
    'collector_state',s.state,'collector_at',s.updated_at,
    'monitor_state',CASE WHEN m.state='degraded'
      AND m.details->>'version'='peritus_heartbeat_v1'
      AND CASE WHEN jsonb_typeof(m.details->'checks_failed')='array' THEN
        jsonb_array_length(m.details->'checks_failed')>0
        AND m.details->'checks_failed' <@ '["monitor_unrecovered_gaps","monitor_overdue_verifications"]'::jsonb
        ELSE false END THEN 'healthy' ELSE m.state END,
    'monitor_overall_state',m.state,'monitor_checks_failed',m.details->'checks_failed','monitor_at',m.updated_at,
    'integrity_state',i.state,'integrity_at',i.updated_at,'data',jsonb_build_object(
      'development_data_ready',i.details->'development_data_ready','development_dates',i.details->'development_dates',
      'development_begins_at',i.details->'development_begins_at','development_ends_at',i.details->'development_ends_at',
      'auditor_hash',i.details->'auditor_hash','audit_backlog',i.details->'audit_backlog',
      'integrity_failure_rounds',i.details->'integrity_failure_rounds',
      'accepted_dates',i.details->'accepted_dates','development_data_scope',i.details->'development_data_scope',
      'history_exception',i.details->'history_exception'),
    'trading_authorized',false,'qualification_eligible',false)
  FROM public.control c LEFT JOIN public.service_status s ON s.name='snapshot_collector'
    LEFT JOIN public.service_status m ON m.name='collection_monitor'
    LEFT JOIN public.service_status i ON i.name='collection_integrity' WHERE c.singleton
$$;
