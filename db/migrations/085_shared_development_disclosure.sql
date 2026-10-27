-- One development-disclosure authority: unresolved financial reservations
-- remain private. Explicitly released/abandoned dates stay permanently consumed
-- and may inform development; existing commitment guards can never freeze them
-- as untouched again. A plan-only fixed calendar is not a source freeze.
CREATE OR REPLACE FUNCTION research_round_scope_clear(begins timestamptz,ends timestamptz) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT NOT EXISTS(SELECT FROM public.validation_commitment reserved WHERE reserved.begins_at<ends AND reserved.ends_at>begins
     AND NOT EXISTS(SELECT FROM public.research_disclosure d WHERE d.validation_id=reserved.id))
   AND NOT EXISTS(SELECT FROM public.finalist_commitment reserved WHERE reserved.begins_at<ends AND reserved.ends_at>begins
     AND NOT EXISTS(SELECT FROM public.research_disclosure d WHERE d.commitment_id=reserved.id))
$$;

CREATE OR REPLACE FUNCTION guard_research_disclosure() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE c record; owner_name name;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Disclosure guards require read committed isolation'; END IF;
    PERFORM pg_advisory_xact_lock(71933509);
    IF NEW.kind='development_catalog' THEN
        IF NOT public.research_round_scope_clear(NEW.begins_at,NEW.ends_at) THEN
            RAISE EXCEPTION 'Research window overlaps a reserved finalist holdout or validation';
        END IF;
    ELSE
        SELECT pg_get_userbyid(relowner) INTO STRICT owner_name FROM pg_class WHERE oid='research_disclosure'::regclass;
        IF current_user<>'peritus_evaluator' AND current_user<>owner_name THEN
            RAISE EXCEPTION 'Only the evaluator or owner may abandon a finalist or release evaluation';
        END IF;
        IF NEW.validation_id IS NOT NULL THEN SELECT * INTO STRICT c FROM validation_commitment WHERE id=NEW.validation_id;
        ELSE SELECT * INTO STRICT c FROM finalist_commitment WHERE id=NEW.commitment_id; END IF;
        IF NEW.begins_at<>c.begins_at OR NEW.ends_at<>c.ends_at THEN
            RAISE EXCEPTION 'Abandonment or release must consume the entire committed window';
        END IF;
        IF NEW.kind='released_evaluation' AND NOT EXISTS(SELECT FROM evaluation_release p JOIN evaluation_run r ON r.id=p.run_id
            WHERE r.finalist_id=NEW.commitment_id OR r.validation_id=NEW.validation_id) THEN
            RAISE EXCEPTION 'Release disclosure requires a completed publication';
        END IF;
    END IF;
    NEW.disclosed_at=clock_timestamp(); RETURN NEW;
END $$;


-- The shared predicate must remain attached to permanent disclosure records.
CREATE OR REPLACE FUNCTION research_round_guards_intact() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT NOT EXISTS(SELECT FROM (VALUES('research_round','research_round_guard'),('research_round','research_round_permanent'),
   ('research_round_trial','research_round_trial_guard'),('research_round_trial','research_round_trial_permanent'),
   ('strategy_trial','shared_research_trial'),('strategy_trial','strategy_trial_budget'),
   ('strategy_trial','strategy_trial_permanent'),('research_run','research_run_shared_round'),
   ('research_run_job','research_job_shared_round'),('research_disclosure','research_disclosure_guard'),
   ('research_disclosure','research_disclosure_permanent')) r(relation,name) WHERE NOT EXISTS(
     SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.relation) AND t.tgname=r.name
       AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')))
$$;

