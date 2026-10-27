-- Prospective shared search allowance. Existing trials/calendars/results remain
-- unchanged; permanent bindings place new work under one declared round.
CREATE TABLE research_round (
 id uuid PRIMARY KEY,
 anchor_batch_id uuid NOT NULL REFERENCES research_batch(id),
 starts_at timestamptz NOT NULL UNIQUE,
 development_end timestamptz NOT NULL CHECK(development_end=starts_at+interval '14 days'),
 policy_hash text NOT NULL CHECK(policy_hash~'^[0-9a-f]{64}$'),
 maximum_trials integer NOT NULL CHECK(maximum_trials BETWEEN 1 AND 10),
 manifest jsonb NOT NULL CHECK(octet_length(manifest::text)<=131072),
 manifest_hash text NOT NULL CHECK(manifest_hash~'^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE research_round_trial (
 round_id uuid NOT NULL REFERENCES research_round(id),
 batch_id uuid NOT NULL,
 variant_id uuid NOT NULL,
 calculation_hash text NOT NULL CHECK(calculation_hash~'^[0-9a-f]{64}$'),
 family_key text NOT NULL,
 family_allowance integer NOT NULL CHECK(family_allowance BETWEEN 1 AND 10),
 reserved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(batch_id,variant_id),
 UNIQUE(round_id,calculation_hash),
 FOREIGN KEY(batch_id,variant_id) REFERENCES strategy_trial(batch_id,variant_id)
);
CREATE TRIGGER research_round_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_round
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();
CREATE TRIGGER research_round_trial_permanent BEFORE UPDATE OR DELETE OR TRUNCATE ON research_round_trial
 FOR EACH STATEMENT EXECUTE FUNCTION permanent_research_record();

CREATE FUNCTION research_calculation_hash_v1(configuration jsonb) RETURNS text LANGUAGE sql IMMUTABLE
 RETURN encode(sha256(convert_to((configuration-ARRAY['name','mechanism','falsifier','maximum_trials'])::text,'UTF8')),'hex');

CREATE FUNCTION research_round_scope_clear(begins timestamptz,ends timestamptz) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT NOT EXISTS(SELECT FROM public.validation_commitment WHERE begins_at<ends AND ends_at>begins)
   AND NOT EXISTS(SELECT FROM public.finalist_commitment WHERE begins_at<ends AND ends_at>begins)
   AND NOT EXISTS(SELECT FROM public.research_batch WHERE calendar_version='fixed_v1'
     AND validation_end<ends AND holdout_end>begins)
$$;

CREATE FUNCTION guard_research_round() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE b public.research_batch; previous public.research_round; h jsonb; approval public.research_control_event;
BEGIN
 PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
 SELECT * INTO STRICT b FROM public.research_batch WHERE id=NEW.anchor_batch_id;
 SELECT * INTO previous FROM public.research_round ORDER BY starts_at DESC LIMIT 1;
 IF (NEW.starts_at IS DISTINCT FROM b.starts_at OR NEW.development_end IS DISTINCT FROM b.development_end
   OR NEW.policy_hash IS DISTINCT FROM b.policy_hash OR NEW.maximum_trials<>least(10,(b.policy->>'maximum_trials')::int)
   OR NEW.starts_at<>date_trunc('day',NEW.starts_at)
   OR NEW.manifest->>'version' IS DISTINCT FROM 'shared_research_round_v1'
   OR NEW.manifest->>'scope' IS DISTINCT FROM 'declared_development_search'
   OR NEW.manifest->'policy' IS DISTINCT FROM b.policy
   OR NEW.manifest->'native_development' IS DISTINCT FROM jsonb_build_object('begins_at',b.starts_at,'ends_at',b.development_end)
   OR NEW.manifest->'plan' IS DISTINCT FROM jsonb_build_object(
      'version','bounded_reviewed_experiments_v1','all_families_share_allowance',true,
      'screens_and_failures_count',true,'mandatory_references_and_coarse_neighbors_count',true,
      'no_generated_code',true,'configuration_and_prediction_frozen_before_compute',true,
      'data_readiness_is_separate',true)
   OR NEW.manifest->'trading_authorized' IS DISTINCT FROM 'false'::jsonb
   OR NEW.manifest_hash IS DISTINCT FROM encode(sha256(convert_to(NEW.manifest::text,'UTF8')),'hex')
   OR NOT public.research_round_scope_clear(NEW.starts_at,NEW.development_end)) IS NOT FALSE THEN
   RAISE EXCEPTION 'Shared round needs original development scope, frozen plan and unprotected dates'; END IF;
 IF previous.id IS NOT NULL THEN
   IF NEW.starts_at<previous.starts_at+interval '7 days' THEN RAISE EXCEPTION 'Shared round cannot reset within the seven-day step';END IF;
   -- Exhaustion/source/labels cannot declare another allowance. A subsequent
   -- round needs actual new accepted dates under the owner-approved auditor.
   h=public.research_graph_health();
   SELECT * INTO approval FROM public.research_control_event WHERE action='approve_source' ORDER BY revision DESC LIMIT 1;
   IF (NEW.development_end>clock_timestamp()-interval '2 minutes'
     OR NEW.starts_at IS DISTINCT FROM (h->'data'->>'development_begins_at')::timestamptz
     OR NEW.development_end IS DISTINCT FROM (h->'data'->>'development_ends_at')::timestamptz
     OR approval.id IS NULL OR h->>'engineering_hash' IS DISTINCT FROM approval.source_hash
     OR public.research_enable_blockers(approval.source_hash,approval.auditor_hash)<>'[]'::jsonb) IS NOT FALSE THEN
     RAISE EXCEPTION 'Next shared round requires genuinely new audited development dates and current source approval';END IF;
 END IF;
 NEW.created_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER research_round_guard BEFORE INSERT ON research_round FOR EACH ROW EXECUTE FUNCTION guard_research_round();

CREATE FUNCTION guard_research_round_trial() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public AS $$
DECLARE r public.research_round; b public.research_batch; v public.strategy_variant; ceiling integer; existing uuid;
BEGIN
 PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
 SELECT * INTO STRICT r FROM public.research_round WHERE id=NEW.round_id FOR SHARE;
 SELECT * INTO STRICT b FROM public.research_batch WHERE id=NEW.batch_id;
 SELECT * INTO STRICT v FROM public.strategy_variant WHERE id=NEW.variant_id;
 -- Current reviewed primitives all share the price-momentum lineage. Story/
 -- family labels do not grant authority to invent a different allowance.
 -- A new primitive/lineage requires reviewed source and an additive rule.
 IF (b.starts_at<>r.starts_at OR b.development_end<>r.development_end OR b.policy_hash<>r.policy_hash
   OR v.idea_id<>b.idea_id OR v.config->>'feature' NOT IN ('momentum','residual_momentum')
   OR NEW.calculation_hash IS DISTINCT FROM public.research_calculation_hash_v1(v.config)
   OR NEW.family_key IS DISTINCT FROM 'reviewed_price_momentum_v1'
   OR NEW.family_allowance<>least(10,(b.policy->>'maximum_trials')::int,coalesce((v.config->>'maximum_trials')::int,10))
   OR NOT public.research_round_scope_clear(r.starts_at,r.development_end)
   OR NOT EXISTS(SELECT FROM public.strategy_trial WHERE batch_id=b.id AND variant_id=v.id)) IS NOT FALSE THEN
   RAISE EXCEPTION 'Shared reservation requires its original batch, reviewed calculation and stricter family allowance';END IF;
 SELECT variant_id INTO existing FROM public.research_round_trial WHERE round_id=r.id AND calculation_hash=NEW.calculation_hash;
 IF existing IS NOT NULL THEN RAISE EXCEPTION 'Reuse original calculation variant %; cosmetic names or family labels cannot create another trial',existing;END IF;
 IF (SELECT count(*) FROM public.research_round_trial WHERE round_id=r.id)>=r.maximum_trials THEN
   RAISE EXCEPTION 'Shared research round allowance exhausted';END IF;
 SELECT least(NEW.family_allowance,coalesce(min(family_allowance),NEW.family_allowance)) INTO ceiling
   FROM public.research_round_trial WHERE round_id=r.id AND family_key=NEW.family_key;
 IF (SELECT count(*) FROM public.research_round_trial WHERE round_id=r.id AND family_key=NEW.family_key)>=ceiling THEN
   RAISE EXCEPTION 'Original family allowance exhausted; renaming cannot widen it';END IF;
 NEW.reserved_at=clock_timestamp();RETURN NEW;
END $$;
CREATE TRIGGER research_round_trial_guard BEFORE INSERT ON research_round_trial FOR EACH ROW EXECUTE FUNCTION guard_research_round_trial();

CREATE FUNCTION reserve_research_round_trial(batch_id uuid,variant_id uuid) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public SET timezone='UTC' AS $$
DECLARE b public.research_batch; v public.strategy_variant; r public.research_round; value jsonb; previous uuid;
BEGIN
 PERFORM pg_advisory_xact_lock(71933508);PERFORM pg_advisory_xact_lock(71933509);
 SELECT round_id INTO previous FROM public.research_round_trial t WHERE t.batch_id=$1 AND t.variant_id=$2;
 IF previous IS NOT NULL THEN RETURN previous;END IF;
 IF NOT public.research_round_guards_intact() THEN RAISE EXCEPTION 'Shared round guards missing';END IF;
 SELECT * INTO STRICT b FROM public.research_batch WHERE id=$1;
 SELECT * INTO STRICT v FROM public.strategy_variant WHERE id=$2;
 IF v.idea_id<>b.idea_id OR NOT EXISTS(SELECT FROM public.strategy_trial t WHERE t.batch_id=$1 AND t.variant_id=$2) THEN
   RAISE EXCEPTION 'Original counted trial required before shared reservation';END IF;
 SELECT * INTO r FROM public.research_round WHERE starts_at=b.starts_at;
 IF NOT FOUND THEN
   value=jsonb_build_object('version','shared_research_round_v1','scope','declared_development_search',
     'native_development',jsonb_build_object('begins_at',b.starts_at,'ends_at',b.development_end),'policy',b.policy,
     'plan',jsonb_build_object('version','bounded_reviewed_experiments_v1','all_families_share_allowance',true,
       'screens_and_failures_count',true,'mandatory_references_and_coarse_neighbors_count',true,
       'no_generated_code',true,'configuration_and_prediction_frozen_before_compute',true,'data_readiness_is_separate',true),
     'trading_authorized',false);
   INSERT INTO public.research_round(id,anchor_batch_id,starts_at,development_end,policy_hash,maximum_trials,manifest,manifest_hash)
     VALUES(gen_random_uuid(),b.id,b.starts_at,b.development_end,b.policy_hash,least(10,(b.policy->>'maximum_trials')::int),value,
       encode(sha256(convert_to(value::text,'UTF8')),'hex')) RETURNING * INTO r;
 END IF;
 INSERT INTO public.research_round_trial(round_id,batch_id,variant_id,calculation_hash,family_key,family_allowance)
   VALUES(r.id,b.id,v.id,public.research_calculation_hash_v1(v.config),'reviewed_price_momentum_v1',
     least(10,(b.policy->>'maximum_trials')::int,coalesce((v.config->>'maximum_trials')::int,10)));
 RETURN r.id;
END $$;
CREATE FUNCTION bind_new_research_trial() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 PERFORM public.reserve_research_round_trial(NEW.batch_id,NEW.variant_id);RETURN NEW;
END $$;
CREATE TRIGGER shared_research_trial AFTER INSERT ON strategy_trial FOR EACH ROW EXECUTE FUNCTION bind_new_research_trial();

CREATE FUNCTION guard_research_round_compute() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF TG_TABLE_NAME='research_run_job' THEN
   IF NEW.period='revalidation' OR TG_OP='UPDATE' THEN RETURN NEW;END IF;
 ELSE
   IF NEW.kind='fixed_revalidation' OR TG_OP='UPDATE' THEN RETURN NEW;END IF;
 END IF;
 IF NOT public.research_round_guards_intact() THEN RAISE EXCEPTION 'Shared round guards missing';END IF;
 IF NEW.batch_id IS NULL OR NEW.variant_id IS NULL OR NOT EXISTS(SELECT FROM public.research_round_trial
   WHERE batch_id=NEW.batch_id AND variant_id=NEW.variant_id) THEN
   RAISE EXCEPTION 'New compute requires its permanent shared round reservation';END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER research_run_shared_round BEFORE INSERT ON research_run FOR EACH ROW EXECUTE FUNCTION guard_research_round_compute();
CREATE TRIGGER research_job_shared_round BEFORE INSERT ON research_run_job FOR EACH ROW EXECUTE FUNCTION guard_research_round_compute();

CREATE FUNCTION research_round_guards_intact() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT NOT EXISTS(SELECT FROM (VALUES('research_round','research_round_guard'),('research_round','research_round_permanent'),
   ('research_round_trial','research_round_trial_guard'),('research_round_trial','research_round_trial_permanent'),
   ('strategy_trial','shared_research_trial'),('strategy_trial','strategy_trial_budget'),
   ('strategy_trial','strategy_trial_permanent'),('research_run','research_run_shared_round'),
   ('research_run_job','research_job_shared_round')) r(relation,name) WHERE NOT EXISTS(
     SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.relation) AND t.tgname=r.name
       AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
$$;

CREATE FUNCTION research_round_status() RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT coalesce((SELECT jsonb_build_object('version','shared_research_round_status_v1','round_id',r.id,
   'starts_at',r.starts_at,'development_end',r.development_end,'maximum_trials',r.maximum_trials,
   'used',(SELECT count(*) FROM public.research_round_trial t WHERE t.round_id=r.id),
   'remaining',r.maximum_trials-(SELECT count(*) FROM public.research_round_trial t WHERE t.round_id=r.id),
   'family_allowance',(SELECT min(family_allowance) FROM public.research_round_trial t WHERE t.round_id=r.id),
   'families',(SELECT coalesce(jsonb_agg(jsonb_build_object('family',family_key,'maximum_trials',maximum,
     'used',used,'remaining',maximum-used)),'[]'::jsonb) FROM (
       SELECT family_key,min(family_allowance) AS maximum,count(*) AS used FROM public.research_round_trial t
       WHERE t.round_id=r.id GROUP BY family_key) families),
   'scope','declared_development_search','data_readiness_is_separate',true,'trading_authorized',false)
   FROM public.research_round r ORDER BY r.starts_at DESC LIMIT 1),
   jsonb_build_object('version','shared_research_round_status_v1','round_id',null,'maximum_trials',10,
     'used',0,'remaining',10,'families','[]'::jsonb,'scope','no_declared_round','data_readiness_is_separate',true,'trading_authorized',false))
$$;
REVOKE ALL ON research_round,research_round_trial FROM PUBLIC;
REVOKE ALL ON FUNCTION research_calculation_hash_v1(jsonb),research_round_scope_clear(timestamptz,timestamptz),
 guard_research_round(),guard_research_round_trial(),reserve_research_round_trial(uuid,uuid),bind_new_research_trial(),guard_research_round_compute(),research_round_status(),research_round_guards_intact() FROM PUBLIC;
