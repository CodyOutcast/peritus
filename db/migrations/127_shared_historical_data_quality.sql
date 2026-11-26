-- New source-bound historical packets use the same daily quality standard for
-- fourteen development and seven sealed OOS days. Keep original native flags,
-- rows, legacy readers, financial gates and future live shadow unchanged.
CREATE FUNCTION research_historical_development_quality_valid(data jsonb,begins timestamptz,ends timestamptz)
 RETURNS boolean LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE h jsonb=data->'historical_quality'; day timestamptz; seconds jsonb;
BEGIN
 IF NOT (data ? 'historical_quality') THEN
   RETURN coalesce(data->'native_sol_seven_day_gate'='true'::jsonb,false);
 END IF;
 IF NOT coalesce(h->>'version'='historical_native_daily_v1' AND h->>'stage'='development'
   AND h->'passed'='true'::jsonb AND h->'reasons'='[]'::jsonb AND h->'trading_authorized'='false'::jsonb
   AND h->'required_snapshot_minutes_per_day'='1440'::jsonb
   AND h->'maximum_discovery_gap_seconds_per_day'='864'::jsonb
   AND h->'evidence_windows'=data->'evidence_windows'
   AND h->'evidence_windows'=jsonb_build_array(jsonb_build_object('begins_at',begins,'ends_at',ends))
   AND ends=begins+interval '14 days' AND begins=date_trunc('day',begins)
   AND data->>'integrity'='passed' AND data->'rounds'='20160'::jsonb
   AND data->'expected_rounds'='20160'::jsonb AND data->'observed_hours'='336'::jsonb
   AND data->'missing_rounds'='0'::jsonb AND data->'unverified_remote_artifacts'='0'::jsonb
   AND jsonb_typeof(data->'quality_counts')='object'
   AND coalesce(data#>>'{quality_counts,unobserved_selected_states}','0')::bigint=0
   AND coalesce(data#>>'{quality_counts,unusable_selected_states}','0')::bigint=0
   AND coalesce(data#>>'{quality_counts,unreviewed_selected_states}','0')::bigint=0
   AND jsonb_typeof(h->'daily_discovery_gap_seconds')='object'
   AND (SELECT count(*) FROM jsonb_object_keys(h->'daily_discovery_gap_seconds'))=14,false) THEN RETURN false;END IF;
 FOR day IN SELECT generate_series(begins,ends-interval '1 day',interval '1 day') LOOP
   seconds=h->'daily_discovery_gap_seconds'->(day::date::text);
   IF NOT coalesce(jsonb_typeof(seconds)='number' AND seconds::text::numeric BETWEEN 0 AND 864,false) THEN RETURN false;END IF;
 END LOOP;
 RETURN true;
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;
REVOKE ALL ON FUNCTION research_historical_development_quality_valid(jsonb,timestamptz,timestamptz) FROM PUBLIC;

DO $migration$
DECLARE d text; original text='r.summary->''data''->''native_sol_seven_day_gate''=''true''::jsonb';
BEGIN
 d=pg_get_functiondef('research_program_commitment_valid(jsonb,text)'::regprocedure);
 IF position(original IN d)=0 THEN RAISE EXCEPTION 'Original historical commitment quality guard changed';END IF;
 EXECUTE replace(d,original,'public.research_historical_development_quality_valid(r.summary->''data'',b.starts_at,b.development_end)');
END $migration$;
