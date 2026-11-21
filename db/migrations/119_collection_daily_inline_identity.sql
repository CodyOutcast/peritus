-- Reduce per-minute SQL function overhead and scattered proof I/O. Strict identity matching is unchanged.
CREATE OR REPLACE FUNCTION collection_daily_evidence(requested_day date) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE starts timestamptz; finishes timestamptz; settled timestamptz; result jsonb;
BEGIN
 IF requested_day IS NULL OR requested_day>(now() AT TIME ZONE 'Asia/Shanghai')::date
    OR requested_day<(now() AT TIME ZONE 'Asia/Shanghai')::date-6 THEN
   RAISE EXCEPTION 'Daily collection evidence requires a recent Shanghai calendar day';
 END IF;
 starts=requested_day::timestamp AT TIME ZONE 'Asia/Shanghai';
 finishes=starts+interval '1 day';
 settled=greatest(starts,least(finishes,date_trunc('minute',now())-interval '1 minute'));
 WITH valid AS MATERIALIZED (
   SELECT s.*,a.first_received AS capture_receipt FROM public.snapshot_round s JOIN public.artifact a ON a.id=s.id
   WHERE s.due_at>=starts AND s.due_at<settled AND s.due_at=date_trunc('minute',s.due_at)
     AND s.decided_at>=s.due_at AND s.decided_at<s.due_at+interval '1 minute'
 ), missing AS (
   SELECT at FROM generate_series(starts,settled-interval '1 minute',interval '1 minute') at
   WHERE NOT EXISTS(SELECT FROM valid v WHERE v.due_at=at)
 ), grouped AS (
   SELECT at,at-row_number() OVER(ORDER BY at)*interval '1 minute' AS batch FROM missing
 ), gaps AS (SELECT min(at) AS begins_at,max(at)+interval '1 minute' AS ends_at,count(*) AS minutes FROM grouped GROUP BY batch),
 identities AS MATERIALIZED (
   -- Identical native identity bytes, evaluated inline once per valid round.
   -- Disjoint UNION ALL branches retain the root exactly once even if its kind
   -- also belongs to the derived-artifact set. No cached proof is trusted.
   SELECT s.id,encode(sha256(convert_to(jsonb_build_object(
     'round',jsonb_build_object('id',s.id,'due_at',s.due_at,'decided_at',s.decided_at,
       'policy_version',s.policy_version,'selected_pools',s.selected_pools),
     'artifacts',(SELECT jsonb_agg(jsonb_build_object('id',a.id,'kind',a.kind,
       'relative_path',a.relative_path,'sha256',a.sha256,'byte_size',a.byte_size,
       'row_count',a.row_count) ORDER BY a.kind,a.id) FROM (
         SELECT a.id,a.kind,a.relative_path,a.sha256,a.byte_size,a.row_count FROM public.artifact a WHERE a.id=s.id
         UNION ALL
         SELECT a.id,a.kind,a.relative_path,a.sha256,a.byte_size,a.row_count FROM public.artifact a
           WHERE a.first_received=s.capture_receipt AND a.id<>s.id AND a.kind IN
             ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')
       ) a))::text,'UTF8')),'hex') AS input_hash FROM valid s
 ), audit AS (
   SELECT a.outcome FROM identities s JOIN LATERAL(SELECT a.outcome FROM public.collection_audit a
     WHERE a.round_id=s.id AND a.auditor_hash=(SELECT details->>'auditor_hash' FROM public.service_status WHERE name='collection_integrity')
       AND a.input_hash=s.input_hash
     ORDER BY a.id DESC LIMIT 1) a ON true
 ), archive_counts AS MATERIALIZED (
   SELECT count(*) AS n,coalesce(sum(byte_size),0) AS bytes,count(*) FILTER(WHERE verified_remote_at IS NOT NULL) AS verified
   FROM public.artifact WHERE created_at>=starts AND created_at<finishes
 )
 SELECT jsonb_build_object('date',requested_day,'timezone','Asia/Shanghai','begins_at',starts,'ends_at',finishes,
   'settled_until',settled,'calendar_complete',finishes<=now(),'generated_at',now(),
   'expected_minutes',extract(epoch FROM settled-starts)::integer/60,'successful_minutes',(SELECT count(*) FROM valid),
   'missing_minutes',(SELECT count(*) FROM missing),'missing_intervals',coalesce((SELECT jsonb_agg(g ORDER BY begins_at)
      FROM (SELECT * FROM gaps ORDER BY begins_at LIMIT 24) g),'[]'::jsonb),'missing_interval_count',(SELECT count(*) FROM gaps),
   'last_actual_success',(SELECT s.due_at FROM public.snapshot_round s JOIN public.artifact a ON a.id=s.id
      WHERE s.decided_at>=s.due_at AND s.decided_at<s.due_at+interval '1 minute' AND s.due_at<=now()
      ORDER BY s.due_at DESC LIMIT 1),
   'recorded_unrecovered_gaps',(SELECT count(*) FROM public.coverage_gap WHERE recovered_at IS NULL AND started_at<finishes
      AND coalesce(ended_at,now())>starts),
   'audit',jsonb_build_object('observed_current_auditor_rounds',(SELECT count(*) FROM audit),
      'passed',(SELECT count(*) FROM audit WHERE outcome='passed'),'unusable',(SELECT count(*) FROM audit WHERE outcome='unusable'),
      'integrity_failures',(SELECT count(*) FROM audit WHERE outcome='integrity_failure'),
      'status',(SELECT jsonb_build_object('state',state,'updated_at',updated_at,'auditor_hash',details->>'auditor_hash')
        FROM public.service_status WHERE name='collection_integrity')),
   'archives',jsonb_build_object('artifacts',(SELECT n FROM archive_counts),
      'bytes',(SELECT bytes FROM archive_counts),
      'verified',(SELECT verified FROM archive_counts),
      'current_overdue',(SELECT count(*) FROM public.artifact WHERE verified_remote_at IS NULL AND created_at<now()-interval '5 minutes'),
      'current_oldest_pending',(SELECT min(created_at) FROM public.artifact WHERE verified_remote_at IS NULL)),
   'database_bytes',pg_database_size(current_database()),
   'quota',jsonb_build_object('as_of',now(),'calendar','UTC','day',to_char(now(),'YYYY-MM-DD'),
      'daily',coalesce((SELECT details FROM public.provider_cursor WHERE source='helius_rpc_'||to_char(now(),'YYYY-MM-DD')),'{}'::jsonb),
      'monthly_calls',(SELECT coalesce(sum((details->>'calls')::bigint),0) FROM public.provider_cursor WHERE source LIKE 'helius_rpc_'||to_char(now(),'YYYY-MM-')||'%')),
   'verification',jsonb_build_object('pending',(SELECT count(*) FROM public.market WHERE verification_state='unverified'),
      'exhausted',(SELECT count(*) FROM public.market WHERE verification_state='unverified' AND verification_attempts>=8))) INTO result;
 RETURN result;
END $$;
