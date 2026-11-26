-- Explicit 25 November operator policy. Old rounds, trials and reports remain
-- immutable; new programs bind a withheld period before development admission.
CREATE TABLE research_program (
 id uuid PRIMARY KEY,
 source_hash text NOT NULL CHECK(source_hash~'^[0-9a-f]{64}$'),
 auditor_hash text NOT NULL CHECK(auditor_hash~'^[0-9a-f]{64}$'),
 policy jsonb NOT NULL,
 policy_hash text NOT NULL CHECK(policy_hash~'^[0-9a-f]{64}$'),
 development_begins_at timestamptz NOT NULL,
 development_ends_at timestamptz NOT NULL,
 validation_begins_at timestamptz NOT NULL,
 validation_ends_at timestamptz NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(development_begins_at,development_ends_at,validation_begins_at,validation_ends_at),
 CHECK(development_ends_at=development_begins_at+interval '14 days'
   AND validation_begins_at>=development_ends_at AND validation_ends_at=validation_begins_at+interval '7 days')
);
CREATE TRIGGER research_program_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_program
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION research_program_day_valid(day date,report jsonb) RETURNS boolean
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE d jsonb; a timestamptz=day::timestamp AT TIME ZONE 'UTC'; b timestamptz=a+interval '1 day'; loss numeric;
BEGIN
 IF a<date_trunc('day',statement_timestamp())-interval '28 days' OR b>statement_timestamp() THEN RETURN false;END IF;
 SELECT value INTO d FROM jsonb_array_elements(report->'days') value WHERE value->>'date'=day::text;
 IF NOT coalesce((d->>'rounds')::int=1440 AND (d->>'audited')::int=1440 AND (d->>'passed')::int=1440
   AND (d->>'missing_minutes')::int=0 AND (d->>'integrity_failures')::int=0 AND (d->>'unusable_rounds')::int=0
   AND d->'archive_verified'='true'::jsonb AND (d->>'observations')::bigint>0
   AND length(d->>'policy_version')>0
   AND ((d->'development_blockers')-'unrecovered_coverage_gap'-'reserved_untouched_period')='[]'::jsonb,false) THEN RETURN false;END IF;
 IF EXISTS(SELECT FROM public.coverage_gap WHERE recovered_at IS NULL AND started_at<b
   AND coalesce(ended_at,b)>a AND (source<>'pumpportal' OR pool IS NOT NULL OR ended_at IS NULL OR ended_at<started_at)) THEN RETURN false;END IF;
 SELECT coalesce(sum(extract(epoch FROM upper(r)-lower(r))),0) INTO loss FROM (
   SELECT unnest(range_agg(tstzrange(greatest(started_at,a),least(ended_at,b),'[)'))) AS r
   FROM public.coverage_gap WHERE recovered_at IS NULL AND started_at<b AND ended_at>a) unioned;
 RETURN loss<=864;
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;

CREATE FUNCTION guard_research_program() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE h jsonb; report jsonb; day timestamptz; capture text; current_capture text;
BEGIN
 PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
 h=public.research_graph_health();
 SELECT details INTO STRICT report FROM public.service_status WHERE name='collection_integrity';
 IF (NEW.policy->>'version' IS DISTINCT FROM 'historical_oos_program_v1'
   OR NEW.policy->>'exploration_allowance' IS DISTINCT FROM 'existing_spend_and_compute_limits'
   OR NEW.policy->'development_days' IS DISTINCT FROM '14'::jsonb OR NEW.policy->'validation_days' IS DISTINCT FROM '7'::jsonb
   OR NEW.policy->'shadow_days' IS DISTINCT FROM '3'::jsonb OR NEW.policy->'lookback_days' IS DISTINCT FROM '28'::jsonb
   OR NEW.policy->'maximum_pending' IS DISTINCT FROM '16'::jsonb
   OR NEW.policy->'maximum_configurations_per_experiment' IS DISTINCT FROM '10'::jsonb
   OR NEW.policy->'validation_candidates_per_program' IS DISTINCT FROM '1'::jsonb
   OR NEW.policy->'qualification_requires_continuous_days' IS DISTINCT FROM 'true'::jsonb
   OR NEW.policy->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.policy_hash<>encode(sha256(convert_to(NEW.policy::text,'UTF8')),'hex')
   OR NEW.source_hash IS DISTINCT FROM h->>'engineering_hash'
   OR NEW.auditor_hash IS DISTINCT FROM h#>>'{data,auditor_hash}'
   OR public.research_enable_blockers(NEW.source_hash,NEW.auditor_hash)<>'[]'::jsonb
   OR NOT EXISTS(SELECT FROM public.research_control_event WHERE action='approve_source'
     AND source_hash=NEW.source_hash AND auditor_hash=NEW.auditor_hash)
   OR EXISTS(SELECT FROM public.research_program)
   OR NEW.development_begins_at<>date_trunc('day',NEW.development_begins_at)
   OR NEW.validation_begins_at<>date_trunc('day',NEW.validation_begins_at)
   OR NEW.validation_begins_at>date_trunc('day',clock_timestamp())+interval '1 day'
   OR EXISTS(SELECT FROM public.research_disclosure WHERE begins_at<NEW.validation_ends_at AND ends_at>NEW.validation_begins_at)
   OR NOT public.research_round_scope_clear(NEW.development_begins_at,NEW.validation_ends_at)) IS NOT FALSE THEN
   RAISE EXCEPTION 'Historical program needs exact source approval, original quality and genuinely withheld dates';END IF;
 FOR day IN SELECT generate_series(NEW.development_begins_at,NEW.development_ends_at-interval '1 day',interval '1 day') LOOP
   IF NOT public.research_program_day_valid(day::date,report) THEN RAISE EXCEPTION 'Development program day is not audited and eligible';END IF;
   SELECT value->>'policy_version' INTO current_capture FROM jsonb_array_elements(report->'days') value WHERE value->>'date'=day::date::text;
   capture=coalesce(capture,current_capture);
   IF capture IS DISTINCT FROM current_capture THEN RAISE EXCEPTION 'One original capture policy required';END IF;
 END LOOP;
 FOR day IN SELECT generate_series(NEW.validation_begins_at,least(NEW.validation_ends_at,date_trunc('day',clock_timestamp()))-interval '1 day',interval '1 day') LOOP
   IF NOT public.research_program_day_valid(day::date,report) THEN RAISE EXCEPTION 'Historical validation day is not audited and eligible';END IF;
   SELECT value->>'policy_version' INTO current_capture FROM jsonb_array_elements(report->'days') value WHERE value->>'date'=day::date::text;
   IF capture IS DISTINCT FROM current_capture THEN RAISE EXCEPTION 'Validation capture policy differs';END IF;
 END LOOP;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER research_program_guard BEFORE INSERT ON research_program FOR EACH ROW EXECUTE FUNCTION guard_research_program();

ALTER TABLE research_batch ADD COLUMN program_id uuid REFERENCES research_program(id);
ALTER TABLE research_round ADD COLUMN program_id uuid REFERENCES research_program(id);
ALTER TABLE research_batch DROP CONSTRAINT research_batch_idea_id_starts_at_key;
ALTER TABLE research_batch ADD UNIQUE NULLS NOT DISTINCT(idea_id,starts_at,program_id);
ALTER TABLE research_round DROP CONSTRAINT research_round_starts_at_key;
ALTER TABLE research_round ADD UNIQUE NULLS NOT DISTINCT(starts_at,program_id);

-- Program dates are protected before any candidate exists, including from
-- generic catalogs and direct disclosure calls under the original window lock.
DO $migration$
DECLARE d text;
BEGIN
 d=pg_get_functiondef('research_round_scope_clear(timestamptz,timestamptz)'::regprocedure);
 IF position('SELECT NOT EXISTS(' IN d)=0 THEN RAISE EXCEPTION 'Original scope fence changed';END IF;
 EXECUTE replace(d,'SELECT NOT EXISTS(',
   'SELECT NOT EXISTS(SELECT FROM public.research_program p WHERE p.validation_begins_at<ends AND p.validation_ends_at>begins) AND NOT EXISTS(');
 d=pg_get_functiondef('guard_research_disclosure()'::regprocedure);
 IF position('IF NEW.kind=''development_catalog'' THEN' IN d)=0 THEN RAISE EXCEPTION 'Original disclosure guard changed';END IF;
 EXECUTE replace(d,'IF NEW.kind=''development_catalog'' THEN',
   'IF NEW.kind=''development_catalog'' THEN
      IF EXISTS(SELECT FROM research_program p WHERE p.validation_begins_at<NEW.ends_at AND p.validation_ends_at>NEW.begins_at) THEN
        RAISE EXCEPTION ''Withheld historical validation cannot be exported as development'';END IF;');
END $migration$;

CREATE FUNCTION research_program_batch_valid(identity uuid,begins timestamptz,ends timestamptz) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT EXISTS(SELECT FROM public.research_program p CROSS JOIN LATERAL (SELECT public.research_graph_health() AS h) q
   WHERE p.id=identity AND p.development_begins_at=begins AND p.development_ends_at=ends
     AND public.research_enable_blockers(q.h->>'engineering_hash',q.h#>>'{data,auditor_hash}')='[]'::jsonb
     AND public.research_round_scope_clear(begins,ends))
$$;

DO $migration$
DECLARE d text; old text;
BEGIN
 d=pg_get_functiondef('guard_batch_calendar()'::regprocedure);
 d=replace(d,'AND starts_at=NEW.starts_at) THEN RETURN NEW;',
   'AND starts_at=NEW.starts_at AND program_id IS NOT DISTINCT FROM NEW.program_id) THEN RETURN NEW;');
 old='IF latest IS NOT NULL AND NEW.starts_at<latest+interval ''7 days'' THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original batch step changed';END IF;
 d=replace(d,old,'IF NEW.program_id IS NULL AND latest IS NOT NULL AND NEW.starts_at<latest+interval ''7 days'' THEN');
 d=replace(d,'  RETURN NEW;','  IF NEW.program_id IS NOT NULL AND (NEW.development_windows IS NOT NULL OR NEW.calendar_version<>''prospective_v2'' OR NOT public.research_program_batch_valid(NEW.program_id,NEW.starts_at,NEW.development_end)) THEN RAISE EXCEPTION ''Program batch differs from original protected split'';END IF;
  RETURN NEW;');
 EXECUTE d;
 d=pg_get_functiondef('guard_trial_budget()'::regprocedure);
 old='AND (SELECT count(*) FROM strategy_trial WHERE batch_id=NEW.batch_id)>=least(10,(selected.policy->>''maximum_trials'')::int)';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original batch trial check changed';END IF;
 EXECUTE replace(d,old,'AND selected.program_id IS NULL '||old);
 d=pg_get_functiondef('guard_research_round()'::regprocedure);
 old='IF previous.id IS NOT NULL THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original round progression changed';END IF;
 d=replace(d,old,'IF previous.id IS NOT NULL AND b.program_id IS NULL THEN');
 d=replace(d,' IF previous.id IS NOT NULL AND',' IF previous.id IS NOT NULL AND b.program_id IS NULL AND');
 d=replace(d,' NEW.created_at=clock_timestamp();RETURN NEW;',
   ' IF b.program_id IS NOT NULL AND NOT public.research_program_batch_valid(b.program_id,b.starts_at,b.development_end) THEN RAISE EXCEPTION ''Unapproved exploration program'';END IF;
     NEW.program_id=b.program_id;NEW.created_at=clock_timestamp();RETURN NEW;');
 EXECUTE d;
 d=pg_get_functiondef('reserve_research_round_trial(uuid,uuid)'::regprocedure);
 old='WHERE starts_at=b.starts_at';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original round lookup changed';END IF;
 EXECUTE replace(d,old,old||' AND program_id IS NOT DISTINCT FROM b.program_id');
 d=pg_get_functiondef('guard_research_round_trial()'::regprocedure);
 old='IF (SELECT count(*) FROM public.research_round_trial WHERE round_id=r.id)>=r.maximum_trials THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original shared round cap changed';END IF;
 d=replace(d,old,'IF r.program_id IS NULL AND (SELECT count(*) FROM public.research_round_trial WHERE round_id=r.id)>=r.maximum_trials THEN');
 old='IF (SELECT count(*) FROM public.research_round_trial WHERE round_id=r.id AND family_key=NEW.family_key)>=ceiling THEN';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original family cap changed';END IF;
 d=replace(d,old,'IF r.program_id IS NULL AND (SELECT count(*) FROM public.research_round_trial WHERE round_id=r.id AND family_key=NEW.family_key)>=ceiling THEN');
 d=replace(d,'b.starts_at<>r.starts_at','b.program_id IS DISTINCT FROM r.program_id OR b.starts_at<>r.starts_at');
 EXECUTE d;
END $migration$;

-- Keep the historical ten-slot reader exact; a program reports cumulative
-- exposure and a per-experiment planning bound, never a fresh ten-slot balance.
ALTER FUNCTION research_round_status() RENAME TO research_legacy_round_status;
CREATE FUNCTION research_round_status() RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
DECLARE p public.research_program; r public.research_round; used bigint;
BEGIN
 SELECT * INTO p FROM public.research_program ORDER BY created_at DESC,id DESC LIMIT 1;
 IF NOT FOUND THEN RETURN public.research_legacy_round_status();END IF;
 SELECT * INTO r FROM public.research_round WHERE program_id=p.id ORDER BY created_at DESC LIMIT 1;
 SELECT count(*) INTO used FROM public.research_round_trial t JOIN public.research_round x ON x.id=t.round_id WHERE x.program_id=p.id;
 RETURN jsonb_build_object('version','budgeted_exploration_status_v1','program_id',p.id,'round_id',r.id,
   'starts_at',p.development_begins_at,'development_end',p.development_ends_at,'maximum_trials',null,
   'used',used,'remaining',10,'planning_configurations_per_experiment',10,'families','[]'::jsonb,
   'scope','continuous_budgeted_exploration','allowance_kind','existing_spend_and_compute_limits',
   'lifetime_counted_configurations',(SELECT count(*) FROM public.research_round_trial),
   'data_readiness_is_separate',true,'trading_authorized',false);
END $$;

CREATE FUNCTION research_program_guards_intact() RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
 SELECT NOT EXISTS(SELECT FROM (VALUES('research_program_guard'),('research_program_permanent')) r(name)
   WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid='public.research_program'::regclass
     AND t.tgname=r.name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
$$;
DO $migration$
DECLARE d text;
BEGIN
 d=pg_get_functiondef('research_round_guards_intact()'::regprocedure);
 IF position('SELECT public.research_good_day_guards_intact()' IN d)=0 THEN RAISE EXCEPTION 'Original guard chain changed';END IF;
 EXECUTE replace(d,'SELECT public.research_good_day_guards_intact()',
   'SELECT public.research_program_guards_intact() AND public.research_good_day_guards_intact()');
END $migration$;

-- A newly sealed program first waits for the ordinary integrity timer to
-- project its exact development scope. Neither a model nor a stale receipt can
-- spend against the previous rolling window while held-out days are protected.
DO $migration$
DECLARE d text; old text=' RETURN reasons;';
BEGIN
 d=pg_get_functiondef('research_enable_blockers(text,text)'::regprocedure);
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original enable blocker return changed';END IF;
 EXECUTE replace(d,old,' IF EXISTS(SELECT FROM public.research_program p WHERE p.id::text IS DISTINCT FROM h#>>''{data,program_id}'') THEN
   reasons=reasons||jsonb_build_array(''program_development_audit_pending'');END IF;
 RETURN reasons;');
 d=pg_get_functiondef('research_graph_health()'::regprocedure);
 old='''history_exception'',i.details->''history_exception''';
 IF position(old IN d)=0 THEN RAISE EXCEPTION 'Original health projection changed';END IF;
 EXECUTE replace(d,old,old||',''program_id'',i.details->''program_id'',''historical_validation'',i.details->''historical_validation''');
END $migration$;
REVOKE ALL ON research_program FROM PUBLIC;
REVOKE ALL ON FUNCTION research_program_day_valid(date,jsonb),guard_research_program(),
 research_program_batch_valid(uuid,timestamptz,timestamptz),research_program_guards_intact(),research_legacy_round_status(),research_round_status() FROM PUBLIC;
