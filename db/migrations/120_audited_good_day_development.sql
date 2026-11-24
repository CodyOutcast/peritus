-- Operator-authorized quality-only day replacement for exploratory research.
-- Old calendars, gaps, source approvals, counted trials and results remain exact.
CREATE FUNCTION research_development_windows_valid(w jsonb,begins timestamptz,ends timestamptz)
 RETURNS boolean LANGUAGE plpgsql IMMUTABLE SET timezone='UTC' AS $$
DECLARE item jsonb; a timestamptz; b timestamptz; previous timestamptz; total interval=interval '0';
BEGIN
 IF w IS NULL THEN RETURN ends=begins+interval '14 days';END IF;
 IF jsonb_typeof(w)<>'array' OR jsonb_array_length(w) NOT BETWEEN 2 AND 14
   OR ends-begins<=interval '14 days' OR ends-begins>interval '28 days' THEN RETURN false;END IF;
 FOR item IN SELECT value FROM jsonb_array_elements(w) LOOP
  IF jsonb_typeof(item)<>'object' OR (SELECT count(*) FROM jsonb_object_keys(item))<>2 THEN RETURN false;END IF;
  a=(item->>'begins_at')::timestamptz;b=(item->>'ends_at')::timestamptz;
  IF a IS NULL OR b IS NULL OR a<>date_trunc('day',a) OR b<>date_trunc('day',b) OR b<=a
    OR a<begins OR b>ends OR (previous IS NOT NULL AND a<=previous) THEN RETURN false;END IF;
  IF previous IS NULL AND a<>begins THEN RETURN false;END IF;
  total=total+b-a;previous=b;
 END LOOP;
 RETURN total=interval '14 days' AND previous=ends;
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;
CREATE FUNCTION research_good_day_dates_valid(dates jsonb,begins timestamptz,ends timestamptz)
 RETURNS boolean LANGUAGE plpgsql IMMUTABLE SET timezone='UTC' AS $$
DECLARE item jsonb; day date; previous date; first_day date;
BEGIN
 IF jsonb_typeof(dates)<>'array' OR jsonb_array_length(dates)<>14 THEN RETURN false;END IF;
 FOR item IN SELECT value FROM jsonb_array_elements(dates) LOOP
  IF jsonb_typeof(item)<>'string' THEN RETURN false;END IF;
  day=(item#>>'{}')::date;
  IF to_char(day,'YYYY-MM-DD')<>item#>>'{}' OR (previous IS NOT NULL AND day<=previous) THEN RETURN false;END IF;
  first_day=coalesce(first_day,day);previous=day;
 END LOOP;
 RETURN begins=first_day::timestamp AT TIME ZONE 'UTC' AND ends=(previous+1)::timestamp AT TIME ZONE 'UTC'
   AND ends-begins BETWEEN interval '15 days' AND interval '28 days';
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;
CREATE FUNCTION research_good_day_scope_valid(data jsonb) RETURNS boolean LANGUAGE plpgsql STABLE
 SECURITY DEFINER SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE e jsonb=data->'history_exception'; a timestamptz; b timestamptz; dates jsonb; expected jsonb; missing jsonb;
BEGIN
 a=(data->>'development_begins_at')::timestamptz;b=(data->>'development_ends_at')::timestamptz;
 dates=data->'development_dates';
 IF NOT coalesce(e->>'version'='audited_good_days_v3' AND e->>'policy_sha256'='f1f9e595cb6d76a8730ce0025f41b46e931d61d5fd8ff6f1206b334eb0cf5149'
   AND e->>'scope'='exploratory_observed_cohort' AND e->'eligible'='true'::jsonb
   AND e->'complete_history_accepted'='false'::jsonb AND e->'recovery_assumed_fixed'='false'::jsonb
   AND e->'qualification_eligible'='false'::jsonb AND e->'trading_authorized'='false'::jsonb
   AND e->'admission_blockers'='[]'::jsonb AND e->'required_snapshot_minutes'='1440'::jsonb
   AND e->'maximum_discovery_gap_seconds_per_day'='864'::jsonb
   AND e->>'selection_rule'='latest_fourteen_quality_eligible_days_within_28_utc_days'
   AND dates=e->'development_dates' AND a=(e->>'begins_at')::timestamptz AND b=(e->>'ends_at')::timestamptz
   AND b<=date_trunc('day',statement_timestamp()) AND a>=date_trunc('day',statement_timestamp())-interval '28 days'
   AND public.research_development_windows_valid(e->'evidence_windows',a,b)
   AND public.research_good_day_dates_valid(dates,a,b),false) THEN RETURN false;END IF;
 SELECT jsonb_agg(to_char(day,'YYYY-MM-DD') ORDER BY day) INTO expected
 FROM jsonb_array_elements(e->'evidence_windows') w
 CROSS JOIN LATERAL generate_series((w->>'begins_at')::timestamptz,(w->>'ends_at')::timestamptz-interval '1 day',interval '1 day') day;
 IF expected IS DISTINCT FROM dates OR jsonb_typeof(e->'daily_discovery_gap_seconds')<>'object'
   OR (SELECT count(*) FROM jsonb_object_keys(e->'daily_discovery_gap_seconds'))<>14 THEN RETURN false;END IF;
 IF EXISTS(SELECT FROM jsonb_array_elements_text(dates) day WHERE
   NOT coalesce(jsonb_typeof(e->'daily_discovery_gap_seconds'->day)='number'
     AND (e->'daily_discovery_gap_seconds'->>day)::numeric BETWEEN 0 AND 864,false)) THEN RETURN false;END IF;
 SELECT coalesce(jsonb_agg(to_char(day,'YYYY-MM-DD') ORDER BY day),'[]') INTO missing
 FROM generate_series(a,b-interval '1 day',interval '1 day') day WHERE NOT dates?to_char(day,'YYYY-MM-DD');
 IF jsonb_typeof(e->'excluded_dates')<>'object' OR
   (SELECT jsonb_agg(key ORDER BY key) FROM jsonb_object_keys(e->'excluded_dates') key) IS DISTINCT FROM missing
   OR EXISTS(SELECT FROM jsonb_each(e->'excluded_dates') row WHERE
     CASE WHEN jsonb_typeof(row.value)='array' THEN jsonb_array_length(row.value)=0 ELSE true END) THEN RETURN false;END IF;
 RETURN public.research_round_scope_clear(a,b);
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;
ALTER TABLE research_batch ADD COLUMN development_windows jsonb;
ALTER TABLE research_batch DROP CONSTRAINT research_batch_check;
ALTER TABLE research_batch ADD CONSTRAINT research_batch_check CHECK(
 research_development_windows_valid(development_windows,starts_at,development_end)
 AND validation_end=development_end+interval '7 days' AND holdout_end=validation_end+interval '3 days'
 AND (development_windows IS NULL OR calendar_version='prospective_v2'));
ALTER TABLE research_round DROP CONSTRAINT research_round_check;
ALTER TABLE research_round ADD CONSTRAINT research_round_check CHECK(
 research_development_windows_valid(manifest#>'{native_development,evidence_windows}',starts_at,development_end));

CREATE FUNCTION guard_good_day_batch() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
DECLARE h jsonb; previous public.research_round; actual jsonb;
BEGIN
 IF NEW.development_windows IS NULL THEN RETURN NEW;END IF;
 h=public.research_graph_health();
 SELECT * INTO previous FROM public.research_round ORDER BY starts_at DESC LIMIT 1;
 -- Another family can share the already frozen round, without a new allowance
 -- or changing its evidence to today's moving readiness projection.
 IF previous.id IS NOT NULL AND NEW.starts_at=previous.starts_at
   AND NEW.development_end=previous.development_end
   AND NEW.development_windows=previous.manifest#>'{native_development,evidence_windows}'
   AND public.research_round_scope_clear(NEW.starts_at,NEW.development_end)
   AND public.research_enable_blockers(h->>'engineering_hash',h#>>'{data,auditor_hash}')='[]'::jsonb
   AND EXISTS(SELECT FROM public.research_control_event WHERE action='approve_source'
     AND source_hash=h->>'engineering_hash' AND auditor_hash=h#>>'{data,auditor_hash}') THEN RETURN NEW;END IF;
 IF NOT public.research_good_day_scope_valid(h->'data')
   OR NEW.starts_at IS DISTINCT FROM (h->'data'->>'development_begins_at')::timestamptz
   OR NEW.development_end IS DISTINCT FROM (h->'data'->>'development_ends_at')::timestamptz
   OR NEW.development_windows IS DISTINCT FROM h#>'{data,history_exception,evidence_windows}'
   OR public.research_enable_blockers(h->>'engineering_hash',h#>>'{data,auditor_hash}')<>'[]'::jsonb
   OR NOT EXISTS(SELECT FROM public.research_control_event WHERE action='approve_source'
     AND source_hash=h->>'engineering_hash' AND auditor_hash=h#>>'{data,auditor_hash}') THEN
  RAISE EXCEPTION 'Selected development days require current audited source-bound quality evidence';END IF;
 SELECT * INTO previous FROM public.research_round ORDER BY starts_at DESC LIMIT 1;
 IF previous.id IS NOT NULL AND (NEW.starts_at<previous.starts_at+interval '7 days' OR
   (SELECT count(*) FROM jsonb_array_elements_text(h#>'{data,development_dates}') day
      WHERE day::date::timestamp AT TIME ZONE 'UTC'>=previous.development_end)<7) THEN
  RAISE EXCEPTION 'Selected development round requires seven genuinely new audited days';END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER research_good_day_batch_guard BEFORE INSERT ON research_batch
 FOR EACH ROW EXECUTE FUNCTION guard_good_day_batch();
CREATE FUNCTION guard_good_day_qualification() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
BEGIN
 IF EXISTS(SELECT FROM public.research_batch WHERE id=NEW.batch_id AND development_windows IS NOT NULL) THEN
  RAISE EXCEPTION 'Segmented development is exploratory only; strict qualification requires continuous evidence';END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER research_good_day_qualification_guard BEFORE INSERT ON validation_commitment
 FOR EACH ROW EXECUTE FUNCTION guard_good_day_qualification();
CREATE TRIGGER research_good_day_qualification_guard BEFORE INSERT ON finalist_commitment
 FOR EACH ROW EXECUTE FUNCTION guard_good_day_qualification();

-- Amend existing guards in place with exact reviewed source assertions. Their
-- existing privilege identities and all unrelated clauses remain unchanged.
DO $migration$
DECLARE definition text; old text; replacement text;
BEGIN
 definition=pg_get_functiondef('research_evidence_windows(uuid,text)'::regprocedure);
 old=$old$  IF period='development' THEN$old$;
 replacement=$new$  IF batch.development_windows IS NOT NULL THEN
    IF period<>'development' THEN RAISE EXCEPTION 'Segmented development is exploratory only';END IF;
    RETURN batch.development_windows;
  END IF;
  IF period='development' THEN$new$;
 IF position(old IN definition)=0 THEN RAISE EXCEPTION 'Original evidence window reader changed';END IF;
 EXECUTE replace(definition,old,replacement);
 definition=pg_get_functiondef('research_enable_blockers(text,text)'::regprocedure);
 old=$old$ IF (h->>'integrity_state' IS DISTINCT FROM 'ready'$old$;
 replacement=$new$ IF h#>>'{data,history_exception,version}'='audited_good_days_v3' THEN
  valid_dates=public.research_good_day_scope_valid(h->'data');
 END IF;
 IF (h->>'integrity_state' IS DISTINCT FROM 'ready'$new$;
 IF position(old IN definition)=0 THEN RAISE EXCEPTION 'Original enable blockers changed';END IF;
 EXECUTE replace(definition,old,replacement);
 definition=pg_get_functiondef('guard_research_round()'::regprocedure);
 old=$old$jsonb_build_object('begins_at',b.starts_at,'ends_at',b.development_end)$old$;
 replacement=$new$(jsonb_build_object('begins_at',b.starts_at,'ends_at',b.development_end)
    ||CASE WHEN b.development_windows IS NULL THEN '{}'::jsonb ELSE jsonb_build_object('evidence_windows',b.development_windows) END)$new$;
 IF position(old IN definition)=0 THEN RAISE EXCEPTION 'Original round guard changed';END IF;
 definition=replace(definition,old,replacement);
 old=$old$ NEW.created_at=clock_timestamp();RETURN NEW;$old$;
 replacement=$new$ IF previous.id IS NOT NULL AND
   (SELECT count(*) FROM jsonb_array_elements_text(public.research_graph_health()#>'{data,development_dates}') day
    WHERE day::date::timestamp AT TIME ZONE 'UTC'>=previous.development_end)<7 THEN
  RAISE EXCEPTION 'Next shared round requires seven genuinely new audited dates';END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;$new$;
 IF position(old IN definition)=0 THEN RAISE EXCEPTION 'Original round advancement changed';END IF;
 EXECUTE replace(definition,old,replacement);
 definition=pg_get_functiondef('reserve_research_round_trial(uuid,uuid)'::regprocedure);
 old=$old$jsonb_build_object('begins_at',b.starts_at,'ends_at',b.development_end)$old$;
 IF position(old IN definition)=0 THEN RAISE EXCEPTION 'Original round declaration changed';END IF;
 EXECUTE replace(definition,old,$new$(jsonb_build_object('begins_at',b.starts_at,'ends_at',b.development_end)
    ||CASE WHEN b.development_windows IS NULL THEN '{}'::jsonb ELSE jsonb_build_object('evidence_windows',b.development_windows) END)$new$);
 definition=pg_get_functiondef('guard_research_round_trial()'::regprocedure);
 old=$old$b.starts_at<>r.starts_at OR b.development_end<>r.development_end OR b.policy_hash<>r.policy_hash$old$;
 IF position(old IN definition)=0 THEN RAISE EXCEPTION 'Original shared trial binding changed';END IF;
 EXECUTE replace(definition,old,old||$new$
   OR b.development_windows IS DISTINCT FROM r.manifest#>'{native_development,evidence_windows}'$new$);
 definition=pg_get_functiondef('research_next_development_scope()'::regprocedure);
 old=$old$ RETURN jsonb_build_object('begins_at',begins,'ends_at',ends);$old$;
 IF position(old IN definition)=0 THEN RAISE EXCEPTION 'Original next-scope projection changed';END IF;
 EXECUTE replace(definition,old,$new$ IF EXISTS(
  SELECT FROM public.research_round previous WHERE previous.starts_at=(SELECT max(starts_at) FROM public.research_round)
  AND (SELECT count(*) FROM jsonb_array_elements_text(h#>'{data,development_dates}') day
    WHERE day::date::timestamp AT TIME ZONE 'UTC'>=previous.development_end)<7) THEN RETURN NULL;END IF;
 RETURN jsonb_build_object('begins_at',begins,'ends_at',ends);$new$);
END $migration$;
REVOKE ALL ON FUNCTION research_development_windows_valid(jsonb,timestamptz,timestamptz),
 research_good_day_dates_valid(jsonb,timestamptz,timestamptz),research_good_day_scope_valid(jsonb),
 guard_good_day_batch(),guard_good_day_qualification() FROM PUBLIC;
-- The existing tightly scoped current-outage fallback may also protect an
-- already audited segmented historical scope. Its live checks stay exact.
DO $migration$
DECLARE definition text; old text;
BEGIN
 definition=pg_get_functiondef('research_frozen_discovery_available_v1()'::regprocedure);
 old=$old$AND i.details#>>'{history_exception,version}'='near_complete_discovery_v2'
   AND i.details#>>'{history_exception,policy_sha256}'='889f2aa230526c05837fdd618c0850a97bd9672c9efe39064916770940c0212d'$old$;
 IF position(old IN definition)=0 THEN RAISE EXCEPTION 'Original frozen discovery policy changed';END IF;
 definition=replace(definition,old,$new$AND ((i.details#>>'{history_exception,version}'='near_complete_discovery_v2'
   AND i.details#>>'{history_exception,policy_sha256}'='889f2aa230526c05837fdd618c0850a97bd9672c9efe39064916770940c0212d')
   OR public.research_good_day_scope_valid(i.details))$new$);
 old=$old$ends-begins<>interval '14 days'$old$;
 IF position(old IN definition)=0 THEN RAISE EXCEPTION 'Original frozen discovery duration changed';END IF;
 definition=replace(definition,old,$new$(ends-begins<>interval '14 days' AND NOT public.research_good_day_scope_valid(i.details))$new$);
 EXECUTE definition;
END $migration$;
CREATE FUNCTION research_good_day_guards_intact() RETURNS boolean LANGUAGE sql STABLE
 SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT NOT EXISTS(SELECT FROM (VALUES('research_batch','research_good_day_batch_guard'),
  ('validation_commitment','research_good_day_qualification_guard'),
  ('finalist_commitment','research_good_day_qualification_guard')) r(relation,name)
 WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.relation)
   AND t.tgname=r.name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
 AND (SELECT count(*) FROM pg_constraint WHERE conrelid IN ('public.research_batch'::regclass,'public.research_round'::regclass)
   AND conname IN ('research_batch_check','research_round_check') AND convalidated
   AND position('research_development_windows_valid' IN pg_get_constraintdef(oid))>0)=2
$$;
REVOKE ALL ON FUNCTION research_good_day_guards_intact() FROM PUBLIC;
DO $migration$
DECLARE definition text; old text='SELECT NOT EXISTS(';
BEGIN
 definition=pg_get_functiondef('research_round_guards_intact()'::regprocedure);
 IF position(old IN definition)=0 THEN RAISE EXCEPTION 'Original metadata guard changed';END IF;
 EXECUTE replace(definition,old,'SELECT public.research_good_day_guards_intact() AND NOT EXISTS(');
END $migration$;
