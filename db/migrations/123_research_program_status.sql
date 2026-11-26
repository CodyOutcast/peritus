-- Audit/archive delays are waits; a closed excessive discovery loss is a
-- permanent ineligible date. Never consume a holdout merely for a late audit.
CREATE FUNCTION research_program_window_failed(identity uuid) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET timezone='UTC' AS $$
 SELECT EXISTS(SELECT FROM public.research_program p CROSS JOIN LATERAL
   generate_series(p.validation_begins_at,least(p.validation_ends_at,date_trunc('day',statement_timestamp()))-interval '1 day',interval '1 day') day
   WHERE p.id=identity AND (SELECT coalesce(sum(extract(epoch FROM upper(r)-lower(r))),0) FROM (
     SELECT unnest(range_agg(tstzrange(greatest(g.started_at,day),least(g.ended_at,day+interval '1 day'),'[)'))) AS r
     FROM public.coverage_gap g WHERE g.source='pumpportal' AND g.pool IS NULL AND g.recovered_at IS NULL
       AND g.ended_at IS NOT NULL AND g.started_at<day+interval '1 day' AND g.ended_at>day) loss)>864)
$$;
REVOKE ALL ON FUNCTION research_program_window_failed(uuid) FROM PUBLIC;
CREATE FUNCTION research_program_status() RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE p public.research_program; v public.validation_commitment; f public.finalist_commitment;
 e public.evaluation_release; report jsonb; ready integer; state text;
BEGIN
 SELECT * INTO p FROM public.research_program ORDER BY created_at DESC,id DESC LIMIT 1;
 IF NOT FOUND THEN RETURN NULL;END IF;
 SELECT details INTO report FROM public.service_status WHERE name='collection_integrity';
 SELECT count(*) INTO ready FROM generate_series(p.validation_begins_at,p.validation_ends_at-interval '1 day',interval '1 day') day
   WHERE public.research_program_day_valid(day::date,report);
 SELECT c.* INTO v FROM public.validation_commitment c JOIN public.research_batch b ON b.id=c.batch_id WHERE b.program_id=p.id;
 IF FOUND THEN
   SELECT * INTO e FROM public.evaluation_release WHERE batch_id=v.batch_id AND stage='validation';
   SELECT * INTO f FROM public.finalist_commitment WHERE batch_id=v.batch_id;
 END IF;
 state=CASE WHEN f.id IS NOT NULL THEN 'shadow_tracker'
   WHEN e.run_id IS NOT NULL AND e.outcome='exploratory_only' AND e.summary#>>'{numeric_gate,outcome}'='passed' THEN 'shadow_readiness'
   WHEN e.run_id IS NOT NULL THEN 'validation_not_passed'
   WHEN v.id IS NOT NULL AND statement_timestamp()>=p.validation_ends_at AND ready=7 THEN 'validation_ready_to_evaluate'
   WHEN v.id IS NOT NULL AND statement_timestamp()>=p.validation_ends_at THEN CASE WHEN public.research_program_window_failed(p.id) THEN 'validation_data_ineligible' ELSE 'validation_audit_pending' END
   WHEN statement_timestamp()<p.validation_ends_at THEN 'validation_data_collecting'
   WHEN ready=7 THEN 'awaiting_passing_development_candidate' WHEN public.research_program_window_failed(p.id) THEN 'validation_data_ineligible' ELSE 'validation_audit_pending' END;
 RETURN jsonb_build_object('program_id',p.id,'policy_hash',p.policy_hash,'sealed_at',p.created_at,
   'development_begins_at',p.development_begins_at,'development_ends_at',p.development_ends_at,
   'validation_begins_at',p.validation_begins_at,'validation_ends_at',p.validation_ends_at,
   'validation_days_ready',ready,'validation_days_required',7,'validation_candidate_id',v.variant_id,
   'validation_commitment_id',v.id,'validation_outcome',e.outcome,'finalist_id',f.id,
   'shadow_begins_at',f.begins_at,'shadow_ends_at',f.ends_at,'state',state,
   'exploration_allowance','existing_spend_and_compute_limits',
   'job_counts',(SELECT jsonb_build_object('queued',count(*) FILTER(WHERE j.state='queued'),
     'running',count(*) FILTER(WHERE j.state='running'),'completed',count(*) FILTER(WHERE j.state='completed'),
     'technical_failure',count(*) FILTER(WHERE j.state='technical_failure'))
     FROM public.research_run_job j JOIN public.research_batch b ON b.id=j.batch_id WHERE b.program_id=p.id),
   'new_oos_claim_for_exposed_history',false,
   'qualification_eligible',false,'trading_authorized',false);
END $$;
REVOKE ALL ON FUNCTION research_program_status() FROM PUBLIC;
-- A provider-directed retry wait keeps fresh local supervision while the
-- original strict frozen-data availability classifier checks all other gates.
DO $migration$
DECLARE d text; old text;
BEGIN
 d=pg_get_functiondef('research_frozen_discovery_available_v1()'::regprocedure);
 old='d.summary=''Disconnected; waiting for bounded reconnect. Missing observations remain a coverage gap.''';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original discovery classifier changed';END IF;
 EXECUTE replace(d,old,'d.summary IN (''Disconnected; waiting for bounded reconnect. Missing observations remain a coverage gap.'',
   ''Discovery is waiting for its next permitted retry; independent capture and reconciliation continue.'')');
END $migration$;
