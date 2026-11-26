-- Operator correction, 26 November: count eligible days, never consecutive
-- calendar slots. Original programs, exposures, trials and results are retained.
CREATE TABLE research_program_eligible_plan (
 program_id uuid PRIMARY KEY REFERENCES research_program(id),
 source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
 auditor_hash text NOT NULL CHECK(auditor_hash~'^[0-9a-f]{64}$'),
 policy jsonb NOT NULL,policy_hash text NOT NULL,
 validation_begins_at timestamptz NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE research_program_oos_selection (
 program_id uuid PRIMARY KEY REFERENCES research_program(id),
 dates jsonb NOT NULL CHECK(jsonb_typeof(dates)='array' AND jsonb_array_length(dates)=7),
 source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
 auditor_hash text NOT NULL CHECK(auditor_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER research_program_eligible_plan_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_program_eligible_plan
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER research_program_oos_selection_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_program_oos_selection
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION research_eligible_windows_valid(w jsonb,begins timestamptz,ends timestamptz,days integer)
 RETURNS boolean LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE item jsonb; a timestamptz; b timestamptz; previous timestamptz; total interval=interval '0';
BEGIN
 IF days NOT IN (14,7) OR jsonb_typeof(w) IS DISTINCT FROM 'array' OR jsonb_array_length(w) NOT BETWEEN 1 AND days
  OR ends-begins>interval '28 days' THEN RETURN false;END IF;
 FOR item IN SELECT value FROM jsonb_array_elements(w) LOOP
  IF jsonb_typeof(item) IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_object_keys(item))<>2 THEN RETURN false;END IF;
  a=(item->>'begins_at')::timestamptz;b=(item->>'ends_at')::timestamptz;
  IF a IS NULL OR b IS NULL OR a<>date_trunc('day',a) OR b<>date_trunc('day',b) OR b<=a OR a<begins OR b>ends
    OR (previous IS NOT NULL AND a<=previous) OR (previous IS NULL AND a<>begins) THEN RETURN false;END IF;
  total=total+b-a;previous=b;
 END LOOP;
 RETURN coalesce(total=days*interval '1 day' AND previous=ends,false);
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;

CREATE FUNCTION research_dates_windows(dates jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
 WITH days AS (SELECT value::date AS day,row_number() OVER(ORDER BY value::date) AS n FROM jsonb_array_elements_text(dates)),
 blocks AS (SELECT min(day) AS a,max(day)+1 AS b FROM days GROUP BY day-n::int)
 SELECT coalesce(jsonb_agg(jsonb_build_object('begins_at',a::timestamp AT TIME ZONE 'UTC',
   'ends_at',b::timestamp AT TIME ZONE 'UTC') ORDER BY a),'[]'::jsonb) FROM blocks
$$;
CREATE FUNCTION research_windows_dates(windows jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
 SELECT coalesce(jsonb_agg(to_char(day,'YYYY-MM-DD') ORDER BY day),'[]'::jsonb)
 FROM jsonb_array_elements(windows) w CROSS JOIN LATERAL generate_series((w->>'begins_at')::timestamptz,
   (w->>'ends_at')::timestamptz-interval '1 day',interval '1 day') day
$$;
CREATE FUNCTION research_effective_program(identity uuid) RETURNS research_program LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE p public.research_program; a public.research_program_eligible_plan; selected jsonb;
BEGIN
 SELECT * INTO p FROM public.research_program WHERE id=identity;
 IF NOT FOUND THEN RETURN NULL;END IF;
 SELECT * INTO a FROM public.research_program_eligible_plan WHERE program_id=identity;
 IF FOUND THEN
  p.policy=a.policy;p.policy_hash=a.policy_hash;p.source_hash=a.source_hash;p.auditor_hash=a.auditor_hash;
  p.validation_begins_at=a.validation_begins_at;p.created_at=a.created_at;
 END IF;
 SELECT dates INTO selected FROM public.research_program_oos_selection WHERE program_id=identity;
 IF FOUND THEN
  p.validation_begins_at=(selected->>0)::date::timestamp AT TIME ZONE 'UTC';
  p.validation_ends_at=((selected->>-1)::date+1)::timestamp AT TIME ZONE 'UTC';
 END IF;
 RETURN p;
END $$;
CREATE FUNCTION research_program_validation_windows(identity uuid) RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE p public.research_program; selected jsonb;
BEGIN
 p=public.research_effective_program(identity);
 IF p.id IS NULL THEN RETURN NULL;END IF;
 IF p.policy->>'version'='historical_oos_program_v1' THEN
  RETURN jsonb_build_array(jsonb_build_object('begins_at',p.validation_begins_at,'ends_at',p.validation_ends_at));
 END IF;
 SELECT dates INTO selected FROM public.research_program_oos_selection WHERE program_id=identity;
 RETURN CASE WHEN FOUND THEN public.research_dates_windows(selected) ELSE NULL END;
END $$;
CREATE FUNCTION research_program_oos_available(identity uuid) RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE p public.research_program; report jsonb; selected jsonb; capture text;
BEGIN
 SELECT dates INTO selected FROM public.research_program_oos_selection WHERE program_id=identity;
 IF FOUND THEN RETURN selected;END IF;
 p=public.research_effective_program(identity);
 SELECT details INTO report FROM public.service_status WHERE name='collection_integrity';
 SELECT value->>'policy_version' INTO capture FROM jsonb_array_elements(report->'days') value
  WHERE value->>'date'=p.development_begins_at::date::text;
 SELECT coalesce(jsonb_agg(to_char(day,'YYYY-MM-DD') ORDER BY day),'[]'::jsonb) INTO selected FROM (
  SELECT day FROM generate_series(p.validation_begins_at,date_trunc('day',statement_timestamp())-interval '1 day',interval '1 day') day
  WHERE public.research_program_day_valid(day::date,report)
   AND EXISTS(SELECT FROM jsonb_array_elements(report->'days') d WHERE d->>'date'=day::date::text AND d->>'policy_version'=capture)
   AND NOT EXISTS(SELECT FROM public.research_disclosure d WHERE d.begins_at<day+interval '1 day' AND d.ends_at>day)
   AND NOT EXISTS(SELECT FROM public.research_program prior_program WHERE prior_program.id<>identity
      AND prior_program.validation_begins_at<day+interval '1 day' AND prior_program.validation_ends_at>day)
  ORDER BY day LIMIT 7) ready;
 RETURN selected;
END $$;
-- Repeat the coordinator's quality/exposure-only choice at the SQL boundary.
CREATE FUNCTION research_eligible_selection(report jsonb,clock timestamptz) RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE all_days date[]; recent date[]; unseen date[]; development date[]; prefix date; n integer;
BEGIN
 SELECT array_agg(day::date ORDER BY day) INTO all_days
 FROM generate_series(date_trunc('day',clock)-interval '28 days',date_trunc('day',clock)-interval '1 day',interval '1 day') day
 WHERE public.research_program_day_valid(day::date,report);
 n=coalesce(array_length(all_days,1),0);recent=all_days[greatest(1,n-20):n];
 SELECT array_agg(day ORDER BY day) INTO unseen FROM unnest(all_days) day WHERE
  NOT EXISTS(SELECT FROM public.research_disclosure d WHERE d.begins_at<(day+1)::timestamptz AND d.ends_at>day::timestamptz)
  AND NOT EXISTS(SELECT FROM public.research_program prior_program CROSS JOIN LATERAL public.research_effective_program(prior_program.id) p
   WHERE p.validation_begins_at<(day+1)::timestamptz AND p.validation_ends_at>day::timestamptz);
 IF n>=21 AND recent[15:21]<@coalesce(unseen,ARRAY[]::date[]) THEN
  development=recent[1:14];prefix=recent[15];
 ELSE
  n=coalesce(array_length(unseen,1),0);unseen=unseen[greatest(1,n-6):n];
  SELECT array_agg(day ORDER BY day) INTO unseen FROM unnest(unseen) day
   WHERE (SELECT count(*) FROM unnest(all_days) prior WHERE prior<day)>=14;
  prefix=coalesce(unseen[1],date_trunc('day',clock)::date);
  WHILE EXISTS(SELECT FROM public.research_disclosure d WHERE d.begins_at<(prefix+1)::timestamptz AND d.ends_at>prefix::timestamptz)
   OR EXISTS(SELECT FROM public.research_program prior_program CROSS JOIN LATERAL public.research_effective_program(prior_program.id) p
    WHERE p.validation_begins_at<(prefix+1)::timestamptz AND p.validation_ends_at>prefix::timestamptz) LOOP
   prefix=prefix+1;
  END LOOP;
  SELECT array_agg(day ORDER BY day) INTO development FROM (SELECT day FROM unnest(all_days) day WHERE day<prefix ORDER BY day DESC LIMIT 14) d;
 END IF;
 IF coalesce(array_length(development,1),0)<>14 THEN RETURN NULL;END IF;
 RETURN jsonb_build_object('development_windows',public.research_dates_windows(to_jsonb(development)),
   'validation_begins_at',prefix::timestamptz);
END $$;
CREATE FUNCTION research_program_v2_policy_valid(policy jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE AS $$
 SELECT coalesce(policy->>'version'='historical_oos_program_v2'
  AND policy->'qualification_requires_continuous_days'='false'::jsonb
  AND policy->'development_days'='14'::jsonb AND policy->'validation_days'='7'::jsonb AND policy->'shadow_days'='3'::jsonb
  AND policy->'lookback_days'='28'::jsonb AND policy->'maximum_pending'='16'::jsonb
  AND policy->'maximum_configurations_per_experiment'='10'::jsonb AND policy->'validation_candidates_per_program'='1'::jsonb
  AND policy->>'exploration_allowance'='existing_spend_and_compute_limits' AND policy->'trading_authorized'='false'::jsonb,false)
$$;
CREATE FUNCTION guard_research_program_eligible_plan() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE p public.research_program; report jsonb; day timestamptz; capture text; current_capture text; first_unused timestamptz;
BEGIN
 PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
 SELECT * INTO STRICT p FROM public.research_program WHERE id=NEW.program_id;
 SELECT details INTO STRICT report FROM public.service_status WHERE name='collection_integrity';
 IF p.policy->>'version'<>'historical_oos_program_v1' OR NOT public.research_program_v2_policy_valid(NEW.policy)
  OR NEW.policy_hash<>encode(sha256(convert_to(NEW.policy::text,'UTF8')),'hex')
  OR NEW.policy->'development_windows' IS DISTINCT FROM jsonb_build_array(jsonb_build_object('begins_at',p.development_begins_at,'ends_at',p.development_ends_at))
  OR EXISTS(SELECT FROM public.research_program_end WHERE program_id=p.id)
  OR EXISTS(SELECT FROM public.validation_commitment c JOIN public.research_batch b ON b.id=c.batch_id WHERE b.program_id=p.id)
  OR NOT EXISTS(SELECT FROM public.control WHERE research_engineering_hash=NEW.source_hash AND NOT research_running)
  OR NOT EXISTS(SELECT FROM public.research_control_event WHERE action='approve_source' AND source_hash=NEW.source_hash AND auditor_hash=NEW.auditor_hash)
  OR report->>'auditor_hash' IS DISTINCT FROM NEW.auditor_hash THEN
  RAISE EXCEPTION 'Eligible-day upgrade requires reviewed paused source, unchanged development and no OOS commitment';END IF;
 FOR day IN SELECT generate_series(p.development_begins_at,p.development_ends_at-interval '1 day',interval '1 day') LOOP
  IF NOT public.research_program_day_valid(day::date,report) THEN RAISE EXCEPTION 'Original development quality unavailable';END IF;
  SELECT value->>'policy_version' INTO current_capture FROM jsonb_array_elements(report->'days') value WHERE value->>'date'=day::date::text;
  capture=coalesce(capture,current_capture);IF capture IS DISTINCT FROM current_capture THEN RAISE EXCEPTION 'Mixed original capture policies';END IF;
 END LOOP;
 SELECT min(candidate) INTO first_unused FROM generate_series(p.development_ends_at,date_trunc('day',statement_timestamp())-interval '1 day',interval '1 day') candidate
 WHERE public.research_program_day_valid(candidate::date,report)
  AND NOT EXISTS(SELECT FROM public.research_disclosure d WHERE d.begins_at<candidate+interval '1 day' AND d.ends_at>candidate)
  AND NOT EXISTS(SELECT FROM public.research_program prior_program WHERE prior_program.id<>p.id AND prior_program.validation_begins_at<candidate+interval '1 day' AND prior_program.validation_ends_at>candidate);
 first_unused=coalesce(first_unused,date_trunc('day',statement_timestamp()));
 IF NEW.validation_begins_at IS DISTINCT FROM first_unused THEN RAISE EXCEPTION 'Upgrade must retain earliest unused eligible prefix';END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER research_program_eligible_plan_guard BEFORE INSERT ON research_program_eligible_plan
 FOR EACH ROW EXECUTE FUNCTION guard_research_program_eligible_plan();

CREATE FUNCTION guard_research_program_oos_selection() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE p public.research_program;
BEGIN
 PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
 p=public.research_effective_program(NEW.program_id);
 IF p.policy->>'version' IS DISTINCT FROM 'historical_oos_program_v2'
  OR NOT EXISTS(SELECT FROM public.control WHERE research_running AND research_engineering_hash=NEW.source_hash)
  OR NOT EXISTS(SELECT FROM public.research_control_event WHERE action='approve_source' AND source_hash=NEW.source_hash AND auditor_hash=NEW.auditor_hash)
  OR public.research_enable_blockers(NEW.source_hash,NEW.auditor_hash)<>'[]'::jsonb
  OR NEW.dates IS DISTINCT FROM public.research_program_oos_available(p.id)
  OR EXISTS(SELECT FROM public.validation_commitment c JOIN public.research_batch b ON b.id=c.batch_id WHERE b.program_id=p.id)
  OR EXISTS(SELECT FROM public.research_program_end WHERE program_id=p.id) THEN
  RAISE EXCEPTION 'OOS selection requires seven original eligible unseen dates under its prior source-bound protection';END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER research_program_oos_selection_guard BEFORE INSERT ON research_program_oos_selection
 FOR EACH ROW EXECUTE FUNCTION guard_research_program_oos_selection();

ALTER TABLE research_program DROP CONSTRAINT research_program_check;
ALTER TABLE research_program ADD CONSTRAINT research_program_check CHECK(
 validation_begins_at>=development_ends_at AND validation_ends_at>validation_begins_at AND
 CASE WHEN policy->>'version'='historical_oos_program_v2' THEN
  research_eligible_windows_valid(policy->'development_windows',development_begins_at,development_ends_at,14)
 ELSE development_ends_at=development_begins_at+interval '14 days' AND validation_ends_at=validation_begins_at+interval '7 days' END);

DO $migration$
DECLARE d text; old text;
BEGIN
 d=pg_get_functiondef('guard_research_program()'::regprocedure);
 old=' IF (NEW.policy->>''version'' IS DISTINCT FROM ''historical_oos_program_v1''';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original program version guard changed';END IF;
 d=replace(d,old,' IF NEW.policy->>''version''=''historical_oos_program_v2'' THEN
  IF NOT public.research_program_v2_policy_valid(NEW.policy)
   OR NEW.policy_hash<>encode(sha256(convert_to(NEW.policy::text,''UTF8'')),''hex'')
   OR NEW.source_hash IS DISTINCT FROM h->>''engineering_hash'' OR NEW.auditor_hash IS DISTINCT FROM h#>>''{data,auditor_hash}''
   OR public.research_enable_blockers(NEW.source_hash,NEW.auditor_hash)<>''[]''::jsonb
   OR NOT EXISTS(SELECT FROM public.research_control_event WHERE action=''approve_source'' AND source_hash=NEW.source_hash AND auditor_hash=NEW.auditor_hash)
   OR EXISTS(SELECT FROM public.research_program p WHERE NOT EXISTS(SELECT FROM public.research_program_end e WHERE e.program_id=p.id))
   OR NOT public.research_eligible_windows_valid(NEW.policy->''development_windows'',NEW.development_begins_at,NEW.development_ends_at,14)
   OR NOT public.research_round_scope_clear(NEW.development_begins_at,NEW.development_ends_at)
   OR jsonb_build_object(''development_windows'',NEW.policy->''development_windows'',''validation_begins_at'',NEW.validation_begins_at) IS DISTINCT FROM public.research_eligible_selection(report,statement_timestamp())
   OR NEW.validation_begins_at<>date_trunc(''day'',NEW.validation_begins_at) THEN
   RAISE EXCEPTION ''Eligible program requires exact reviewed source, fourteen eligible days and untouched chronological OOS'';END IF;
  FOR day IN SELECT value::date::timestamp AT TIME ZONE ''UTC'' FROM jsonb_array_elements_text(public.research_windows_dates(NEW.policy->''development_windows'')) LOOP
   IF NOT public.research_program_day_valid(day::date,report) THEN RAISE EXCEPTION ''Ineligible development date'';END IF;
   SELECT value->>''policy_version'' INTO current_capture FROM jsonb_array_elements(report->''days'') value WHERE value->>''date''=day::date::text;
   capture=coalesce(capture,current_capture);IF capture IS DISTINCT FROM current_capture THEN RAISE EXCEPTION ''Mixed capture policies'';END IF;
  END LOOP;
  NEW.created_at=clock_timestamp();RETURN NEW;
 END IF;
 IF (NEW.policy->>''version'' IS DISTINCT FROM ''historical_oos_program_v1''');
 EXECUTE d;
 d=pg_get_functiondef('research_round_scope_clear(timestamptz,timestamptz)'::regprocedure);
 EXECUTE replace(d,'SELECT NOT EXISTS(',
  'SELECT NOT EXISTS(SELECT FROM public.research_program x CROSS JOIN LATERAL public.research_effective_program(x.id) p
    WHERE p.policy->>''version''=''historical_oos_program_v2'' AND p.validation_begins_at<ends
      AND NOT EXISTS(SELECT FROM public.research_program_end e WHERE e.program_id=x.id)) AND NOT EXISTS(');
 d=pg_get_functiondef('guard_research_disclosure()'::regprocedure);
 old='IF NEW.kind=''development_catalog'' THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original disclosure guard changed';END IF;
 EXECUTE replace(d,old,old||'
  IF EXISTS(SELECT FROM public.research_program x CROSS JOIN LATERAL public.research_effective_program(x.id) p
    WHERE p.policy->>''version''=''historical_oos_program_v2'' AND p.validation_begins_at<NEW.ends_at
      AND NOT EXISTS(SELECT FROM public.research_program_end e WHERE e.program_id=x.id)) THEN
    RAISE EXCEPTION ''Eligible OOS prefix and future collection are protected from development'';END IF;');
END $migration$;

CREATE OR REPLACE FUNCTION research_program_batch_valid(identity uuid,begins timestamptz,ends timestamptz) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT EXISTS(SELECT FROM public.research_effective_program(identity) p CROSS JOIN LATERAL (SELECT public.research_graph_health() AS h) q
  WHERE p.id=identity AND p.development_begins_at=begins AND p.development_ends_at=ends
   AND NOT EXISTS(SELECT FROM public.research_program_end e WHERE e.program_id=p.id)
   AND public.research_enable_blockers(q.h->>'engineering_hash',q.h#>>'{data,auditor_hash}')='[]'::jsonb
   AND public.research_round_scope_clear(begins,ends))
$$;
DO $migration$
DECLARE d text; old text;
BEGIN
 d=pg_get_functiondef('guard_batch_calendar()'::regprocedure);
 old='NEW.development_windows IS NOT NULL OR NEW.calendar_version';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original program batch guard changed';END IF;
 EXECUTE replace(d,old,'(NEW.development_windows IS NOT NULL AND NEW.development_windows IS DISTINCT FROM
   (public.research_effective_program(NEW.program_id)).policy->''development_windows'') OR NEW.calendar_version');
 d=pg_get_functiondef('guard_good_day_batch()'::regprocedure);
 old=' IF NEW.development_windows IS NULL THEN RETURN NEW;END IF;';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original selected-day batch guard changed';END IF;
 EXECUTE replace(d,old,' IF NEW.program_id IS NOT NULL AND (public.research_effective_program(NEW.program_id)).policy->>''version''=''historical_oos_program_v2'' THEN
  IF NOT public.research_program_batch_valid(NEW.program_id,NEW.starts_at,NEW.development_end)
   OR (NEW.development_windows IS DISTINCT FROM (public.research_effective_program(NEW.program_id)).policy->''development_windows''
      AND NOT (NEW.development_windows IS NULL AND jsonb_array_length((public.research_effective_program(NEW.program_id)).policy->''development_windows'')=1)) THEN
   RAISE EXCEPTION ''Eligible program batch differs from frozen development dates'';END IF;RETURN NEW;
 END IF;'||old);
 d=pg_get_functiondef('guard_good_day_qualification()'::regprocedure);
 old=' IF EXISTS(SELECT FROM public.research_batch WHERE id=NEW.batch_id AND development_windows IS NOT NULL) THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original segmented qualification guard changed';END IF;
 EXECUTE replace(d,old,' IF EXISTS(SELECT FROM public.research_batch b WHERE b.id=NEW.batch_id AND b.development_windows IS NOT NULL
   AND NOT (b.program_id IS NOT NULL AND (public.research_effective_program(b.program_id)).policy->>''version''=''historical_oos_program_v2'')) THEN');
 d=pg_get_functiondef('research_evidence_windows(uuid,text)'::regprocedure);
 old='  IF batch.development_windows IS NOT NULL THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original evidence-window reader changed';END IF;
 EXECUTE replace(d,old,'  IF batch.program_id IS NOT NULL AND (public.research_effective_program(batch.program_id)).policy->>''version''=''historical_oos_program_v2'' THEN
   IF period=''calibration'' AND NOT EXISTS(SELECT FROM public.evaluation_release e JOIN public.validation_commitment v ON v.batch_id=e.batch_id
     WHERE e.batch_id=batch.id AND e.stage=''validation'' AND e.variant_id=v.variant_id AND e.config_hash=v.config_hash
       AND e.outcome=''exploratory_only'' AND e.summary->''numeric_gate''->>''outcome''=''passed'' AND e.summary->''coverage''->''complete''=''true''::jsonb) THEN
    RAISE EXCEPTION ''Direct shadow requires passing untouched OOS'';END IF;
   RETURN (public.research_effective_program(batch.program_id)).policy->''development_windows'';
  END IF;
  IF batch.development_windows IS NOT NULL THEN');
END $migration$;

-- New receipts retain original native flags; only the versioned eligible-day
-- branch accepts segmented evidence. Every financial predicate below is kept.
DO $migration$
DECLARE d text; old text;
BEGIN
 d=pg_get_functiondef('research_historical_development_quality_valid(jsonb,timestamptz,timestamptz)'::regprocedure);
 old=' IF NOT (data ? ''historical_quality'') THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original quality reader changed';END IF;
 EXECUTE replace(d,old,' IF h->>''version''=''historical_native_eligible_days_v2'' THEN
  IF NOT coalesce(data ?& ARRAY[''evidence_windows'',''integrity'',''rounds'',''expected_rounds'',''observed_hours'',''missing_rounds'',''unverified_remote_artifacts'',''quality_counts''] AND h ?& ARRAY[''stage'',''passed'',''reasons'',''trading_authorized'',''required_snapshot_minutes_per_day'',''maximum_discovery_gap_seconds_per_day'',''evidence_windows'',''daily_discovery_gap_seconds''] AND NOT EXISTS(SELECT FROM jsonb_each(data) v WHERE v.key=ANY(ARRAY[''evidence_windows'',''integrity'',''rounds'',''expected_rounds'',''observed_hours'',''missing_rounds'',''unverified_remote_artifacts'',''quality_counts'']) AND v.value=''null''::jsonb) AND NOT EXISTS(SELECT FROM jsonb_each(h) v WHERE v.value=''null''::jsonb),false) OR NOT public.research_eligible_windows_valid(data->''evidence_windows'',begins,ends,14)
   OR h->>''stage''<>''development'' OR h->''passed''<>''true''::jsonb OR h->''reasons''<>''[]''::jsonb
   OR h->''trading_authorized''<>''false''::jsonb OR h->''required_snapshot_minutes_per_day''<>''1440''::jsonb
   OR h->''maximum_discovery_gap_seconds_per_day''<>''864''::jsonb OR h->''evidence_windows''<>data->''evidence_windows''
   OR data->>''integrity''<>''passed'' OR data->''rounds''<>''20160''::jsonb OR data->''expected_rounds''<>''20160''::jsonb
   OR data->''observed_hours''<>''336''::jsonb OR data->''missing_rounds''<>''0''::jsonb OR data->''unverified_remote_artifacts''<>''0''::jsonb
   OR jsonb_typeof(data->''quality_counts'')<>''object'' OR coalesce(data#>>''{quality_counts,unobserved_selected_states}'',''0'')::bigint<>0
   OR coalesce(data#>>''{quality_counts,unusable_selected_states}'',''0'')::bigint<>0
   OR coalesce(data#>>''{quality_counts,unreviewed_selected_states}'',''0'')::bigint<>0
   OR jsonb_typeof(h->''daily_discovery_gap_seconds'')<>''object''
   OR (SELECT count(*) FROM jsonb_object_keys(h->''daily_discovery_gap_seconds''))<>14 THEN RETURN false;END IF;
  FOR seconds IN SELECT value FROM jsonb_array_elements(public.research_windows_dates(data->''evidence_windows'')) LOOP
   IF NOT coalesce(jsonb_typeof(h->''daily_discovery_gap_seconds''->(seconds#>>''{}''))=''number'' AND
     (h->''daily_discovery_gap_seconds''->>(seconds#>>''{}''))::numeric BETWEEN 0 AND 864,false) THEN RETURN false;END IF;
  END LOOP;RETURN true;
 END IF;'||old);
 d=pg_get_functiondef('research_program_commitment_valid(jsonb,text)'::regprocedure);
 d=replace(d,'SELECT * INTO STRICT p FROM public.research_program WHERE id=b.program_id;',
  'SELECT * INTO STRICT p FROM public.research_effective_program(b.program_id);');
 d=replace(d,'b.created_at>=p.created_at','b.created_at>=(SELECT created_at FROM public.research_program WHERE id=p.id)');
 d=replace(d,'AND a=date_trunc(''day'',a)',
  'AND (p.policy->>''version''<>''historical_oos_program_v2'' OR (public.research_program_validation_windows(p.id) IS NOT NULL
    AND r.summary#>>''{data,historical_quality,version}''=''historical_native_eligible_days_v2'')) AND a=date_trunc(''day'',a)');
 old='r.summary->''data''->''evidence_windows''=jsonb_build_array(jsonb_build_object(''begins_at'',b.starts_at,''ends_at'',b.development_end))';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original development commitment binding changed';END IF;
 EXECUTE replace(d,old,'r.summary->''data''->''evidence_windows''=CASE WHEN p.policy->>''version''=''historical_oos_program_v2''
  THEN p.policy->''development_windows'' ELSE jsonb_build_array(jsonb_build_object(''begins_at'',b.starts_at,''ends_at'',b.development_end)) END');
 d=pg_get_functiondef('guard_prospective_evaluation()'::regprocedure);
 d=replace(d,'''chronological_execution_v3'' END)',
  'CASE WHEN (public.research_effective_program(batch.program_id)).policy->>''version''=''historical_oos_program_v2'' THEN ''chronological_execution_v4'' ELSE ''chronological_execution_v3'' END END)');
 d=replace(d,'FROM research_program p WHERE p.id=batch.program_id','FROM public.research_effective_program(batch.program_id) p WHERE p.id=batch.program_id');
 d=replace(d,'  RETURN NEW;','  IF NEW.spec->>''version''=''chronological_execution_v4'' AND (NEW.spec->''validation_windows'' IS DISTINCT FROM public.research_program_validation_windows(batch.program_id)
   OR (NEW.spec->>''actual_development_end'')::timestamptz IS DISTINCT FROM batch.development_end) THEN
   RAISE EXCEPTION ''Eligible OOS spec differs from its immutable selected days'';END IF;
  RETURN NEW;');EXECUTE d;
 d=pg_get_functiondef('guard_strategy_qualification()'::regprocedure);
 EXECUTE replace(d,'FROM public.research_program program WHERE program.id=b.program_id','FROM public.research_effective_program(b.program_id) program WHERE program.id=b.program_id');
END $migration$;

ALTER FUNCTION research_program_status() RENAME TO research_program_contiguous_status_v1;
CREATE FUNCTION research_program_status() RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE p public.research_program; v public.validation_commitment; f public.finalist_commitment; e public.evaluation_release;
 ready jsonb; chosen jsonb; state text; end_hint timestamptz; report jsonb; excluded jsonb;
BEGIN
 SELECT * INTO p FROM public.research_program x WHERE NOT EXISTS(SELECT FROM public.research_program_end z WHERE z.program_id=x.id) ORDER BY created_at DESC,id DESC LIMIT 1;
 IF NOT FOUND THEN RETURN NULL;END IF;
 p=public.research_effective_program(p.id);
 IF p.policy->>'version'='historical_oos_program_v1' THEN RETURN public.research_program_contiguous_status_v1();END IF;
 ready=public.research_program_oos_available(p.id);chosen=public.research_program_validation_windows(p.id);
 SELECT details INTO report FROM public.service_status WHERE name='collection_integrity';
 SELECT coalesce(jsonb_object_agg(value->>'date',CASE
   WHEN EXISTS(SELECT FROM public.coverage_gap g WHERE g.recovered_at IS NULL AND g.started_at<((value->>'date')::date+1)::timestamptz
    AND coalesce(g.ended_at,statement_timestamp())>(value->>'date')::timestamptz
    AND (g.source<>'pumpportal' OR g.pool IS NOT NULL OR g.ended_at IS NULL OR g.ended_at<g.started_at)) THEN '["unsupported_or_open_gap"]'::jsonb
   WHEN (SELECT coalesce(sum(extract(epoch FROM upper(r)-lower(r))),0) FROM (
    SELECT unnest(range_agg(tstzrange(greatest(g.started_at,(value->>'date')::timestamptz),least(g.ended_at,((value->>'date')::date+1)::timestamptz),'[)'))) r
    FROM public.coverage_gap g WHERE g.recovered_at IS NULL AND g.started_at<((value->>'date')::date+1)::timestamptz AND g.ended_at>(value->>'date')::timestamptz) losses)>864
     THEN '["discovery_loss_exceeds_one_percent"]'::jsonb
   ELSE (coalesce(value->'development_blockers','[]'::jsonb)-'unrecovered_coverage_gap'-'reserved_untouched_period')||'["native_snapshot_or_archive_incomplete"]'::jsonb END),'{}'::jsonb) INTO excluded
  FROM jsonb_array_elements(report->'days') value WHERE (value->>'date')::date>=p.validation_begins_at::date
    AND NOT public.research_program_day_valid((value->>'date')::date,report);
 end_hint=CASE WHEN chosen IS NOT NULL THEN p.validation_ends_at ELSE date_trunc('day',statement_timestamp())+(7-jsonb_array_length(ready))*interval '1 day' END;
 SELECT c.* INTO v FROM public.validation_commitment c JOIN public.research_batch b ON b.id=c.batch_id WHERE b.program_id=p.id;
 IF FOUND THEN SELECT * INTO e FROM public.evaluation_release WHERE batch_id=v.batch_id AND stage='validation';
  SELECT * INTO f FROM public.finalist_commitment WHERE batch_id=v.batch_id;END IF;
 state=CASE WHEN f.id IS NOT NULL THEN 'shadow_tracker'
  WHEN e.run_id IS NOT NULL AND e.outcome='exploratory_only' AND e.summary#>>'{numeric_gate,outcome}'='passed' THEN 'shadow_readiness'
  WHEN e.run_id IS NOT NULL THEN 'validation_not_passed'
  WHEN v.id IS NOT NULL THEN 'validation_ready_to_evaluate'
  WHEN chosen IS NOT NULL THEN 'awaiting_passing_development_candidate'
  WHEN jsonb_array_length(ready)=7 THEN 'validation_days_ready_to_seal' ELSE 'validation_data_collecting' END;
 RETURN jsonb_build_object('program_id',p.id,'policy_hash',p.policy_hash,'sealed_at',p.created_at,'version','historical_oos_program_v2',
  'development_begins_at',p.development_begins_at,'development_ends_at',p.development_ends_at,
  'development_dates',public.research_windows_dates(p.policy->'development_windows'),'development_windows',p.policy->'development_windows',
  'validation_begins_at',p.validation_begins_at,'validation_ends_at',end_hint,'validation_end_is_estimate',chosen IS NULL,
  'validation_dates_ready',ready,'validation_windows',chosen,'excluded_validation_dates',excluded,
  'validation_days_ready',jsonb_array_length(ready),'validation_days_required',7,'validation_candidate_id',v.variant_id,
  'validation_commitment_id',v.id,'validation_outcome',e.outcome,'finalist_id',f.id,
  'shadow_begins_at',f.begins_at,'shadow_ends_at',f.ends_at,'state',state,'selection_rule','latest_21_eligible_days',
  'quality_eligible_days_total',(SELECT count(*) FROM jsonb_array_elements(report->'days') d WHERE public.research_program_day_valid((d->>'date')::date,report)),
  'development_unrecovered_gap_count',(SELECT count(*) FROM public.coverage_gap g WHERE g.recovered_at IS NULL AND g.started_at<p.development_ends_at AND coalesce(g.ended_at,p.development_ends_at)>p.development_begins_at),
  'exploration_allowance','existing_spend_and_compute_limits',
  'job_counts',(SELECT jsonb_build_object('queued',count(*) FILTER(WHERE j.state='queued'),'running',count(*) FILTER(WHERE j.state='running'),
    'completed',count(*) FILTER(WHERE j.state='completed'),'technical_failure',count(*) FILTER(WHERE j.state='technical_failure'))
    FROM public.research_run_job j JOIN public.research_batch b ON b.id=j.batch_id WHERE b.program_id=p.id),
  'new_oos_claim_for_exposed_history',false,'qualification_eligible',false,'trading_authorized',false);
END $$;
DO $migration$
DECLARE d text; old text;
BEGIN
 d=pg_get_functiondef('research_program_window_failed(uuid)'::regprocedure);
 old=' SELECT EXISTS(';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original failed-window reader changed';END IF;
 EXECUTE replace(d,old,' SELECT (public.research_effective_program(identity)).policy->>''version''<>''historical_oos_program_v2'' AND EXISTS(');
 d=pg_get_functiondef('research_program_guards_intact()'::regprocedure);
 EXECUTE replace(d,'SELECT EXISTS(',
  'SELECT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=''public.research_program_eligible_plan''::regclass AND tgname=''research_program_eligible_plan_guard'' AND tgenabled IN (''O'',''A''))
   AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=''public.research_program_oos_selection''::regclass AND tgname=''research_program_oos_selection_guard'' AND tgenabled IN (''O'',''A'')) AND (SELECT count(*)=2 FROM pg_trigger WHERE tgrelid IN (''public.research_program_eligible_plan''::regclass,''public.research_program_oos_selection''::regclass) AND tgname IN (''research_program_eligible_plan_permanent'',''research_program_oos_selection_permanent'') AND tgenabled IN (''O'',''A'')) AND EXISTS(');
 d=pg_get_functiondef('research_graph_health()'::regprocedure);
 old='''historical_validation'',i.details->''historical_validation''';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original research health data changed';END IF;
 EXECUTE replace(d,old,old||',''historical_data_quality'',i.details->''historical_data_quality''');
END $migration$;

REVOKE ALL ON research_program_eligible_plan,research_program_oos_selection FROM PUBLIC;
REVOKE ALL ON FUNCTION research_eligible_windows_valid(jsonb,timestamptz,timestamptz,integer),research_eligible_selection(jsonb,timestamptz),research_dates_windows(jsonb),research_windows_dates(jsonb),research_effective_program(uuid),
 research_program_validation_windows(uuid),research_program_oos_available(uuid),research_program_v2_policy_valid(jsonb),
 guard_research_program_eligible_plan(),guard_research_program_oos_selection(),research_program_contiguous_status_v1(),research_program_status() FROM PUBLIC;
GRANT SELECT ON research_program_eligible_plan,research_program_oos_selection TO peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_check;
GRANT INSERT ON research_program_oos_selection TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION research_effective_program(uuid),research_program_validation_windows(uuid),research_windows_dates(jsonb),research_dates_windows(jsonb)
 TO peritus_lab,peritus_research,peritus_agent,peritus_evaluator,peritus_check;
GRANT EXECUTE ON FUNCTION research_program_oos_available(uuid) TO peritus_evaluator;
GRANT EXECUTE ON FUNCTION research_program_status() TO peritus_evaluator,peritus_agent,peritus_lab;
